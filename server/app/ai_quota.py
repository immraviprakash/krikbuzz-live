"""Short serialized PostgreSQL reservations. No lock is held during HTTP."""

from dataclasses import dataclass, replace
from math import ceil
import os
from time import monotonic

from app.db import engine, query
from app import ai_config as config


class Unavailable(Exception):
    def __init__(self, retry=1, reason="unavailable", permanent=False):
        super().__init__(reason)
        self.retry = retry
        self.reason = reason
        self.permanent = permanent


@dataclass(frozen=True)
class Limits:
    rpm: int
    rpd: int
    input_tpm: int
    output_tpm: int
    tpd: int
    neurons: int
    concurrency: int
    hourly: int
    hourly_tokens: int


def after_reserve(value):
    return value * (100 - config.reserve_percent) // 100


def limits(name, pool):
    def cap(key, high=100_000_000):
        value = config.number(name.upper() + "_" + key, 0, 0, high)
        if name == "groq":
            # Free gpt-oss-20b organization ceilings, even with stale settings.
            value = min(
                value,
                {
                    "RPM": 10,
                    "RPD": 100,
                    "INPUT_TPM": 8000,
                    "OUTPUT_TPM": 8000,
                    "TPD": 200000,
                }[key],
            )
        elif name == "gemini":
            # Owner-observed Flash-Lite ceilings are upper bounds only.
            # Operators still have to fund every dimension for this project.
            ceiling = {"RPM": 15, "RPD": 500, "INPUT_TPM": 250_000}.get(key)
            if ceiling is not None:
                value = min(value, ceiling)
        return after_reserve(value)

    hourly, tokens = config.budgets(pool)
    return Limits(
        cap("RPM"),
        cap("RPD"),
        cap("INPUT_TPM"),
        cap("OUTPUT_TPM"),
        cap("TPD"),
        cap("NEURONS_PER_DAY", 10_000) if name == "cloudflare" else 1,
        config.number(name.upper() + "_CONCURRENCY", 2, 1, 16),
        hourly,
        tokens,
    )


def neurons(model, inp, out):
    # Store micro-Neurons to avoid rounding down thousands of small calls.
    if model == config.GRANITE:
        return 1542 * inp + 10158 * out
    if model == config.CLEF:
        return 3455 * inp
    return 0


def cloudflare_share(daily, moderation):
    # When both are routed here, reserve a tenth for real-time review and
    # prevent a chat spike from spending the commentary allocation.
    return daily // 10 if moderation else daily - daily // 10


def gemini_summary_hold(daily, used):
    # Only protect the unused portion of the existing daily summary allowance.
    # All summary reservations, including retries, count toward it.
    if (
        config.provider("summary") == "gemini"
        and (config.feature_hourly["summary"] or config.feature_hourly["match_summary"])
        and all(config.budgets("background"))
    ):
        return max(0, daily // 5 - used)
    return 0


def cloudflare_rpm(combined, moderation, shared):
    # System One and text generation have separate limits. Keep the operator's
    # combined cap as well, with room for one minute of live balls and retries.
    headroom = min(30, combined // 10) if shared and moderation else 0
    return min(combined - headroom, after_reserve(500 if moderation else 300))


DAY = 86400
_hint = (0.0, 1)


def paced_limit(budget, elapsed, moderation):
    """Bank unspent capacity and allow short spikes, without borrowing tomorrow's quota."""
    # One hour of background work or ~480 typical reviews available at reset.
    # Preserve small test allocations and never exceed the real daily ceiling.
    burst = max(10_000_000, budget // (4 if moderation else 24))
    return min(budget, burst + budget * elapsed // DAY)


def active_size(budget, elapsed, used, calls_left, mean_single, mean_pair=0):
    """Use delivered usage when known, with feedback for failed or unmetered work."""
    remaining = max(1, ceil((DAY - elapsed) / 2.5))
    # Leave room for the final in-flight maximum and short innings-end batches.
    allowance = max(0, budget - used - 2_000_000) / remaining
    ahead = used - budget * elapsed // DAY
    if calls_left * 2 < remaining or ahead > budget / 48:
        return 4
    if calls_left < remaining or ahead > budget / 96 or mean_single > allowance:
        return 3 if mean_pair > 2 * allowance else 2
    return 1


def batch_size(viewing: bool):
    if not viewing:
        return 6
    # Hints affect latency only. The shared transaction below always authorizes
    # spending, even when a replica is new or its local hint has expired.
    expires, size = _hint
    return size if config.enabled and monotonic() < expires else 1


_CAMPAIGN_START = "2026-12-23 00:00:00+00"


async def _campaign_limit(c, name, kind):
    """Phase 3 acceptance only. Both probes and application calls share the ledger."""
    # The four earlier Phase 2 probes predate this fixed UTC boundary. Never
    # derive it from process start, a rolling day or a provider's reset time.
    usage = (
        await query(
            c,
            """SELECT count(*) AS attempts,
            count(*) FILTER (WHERE provider=:p AND (provider='gemini' OR kind=:k)) AS workload
           FROM ai_usage WHERE started >= CAST(:start AS text)::timestamptz""",
            start=_CAMPAIGN_START,
            p=name,
            k=kind,
        )
    ).one()
    maximum = {
        ("cloudflare", "commentary"): 15,
        ("cloudflare", "moderation"): 12,
        ("groq", "ask"): 10,
        ("gemini", "ask"): 3,
        ("gemini", "summary"): 3,
        ("gemini", "match_summary"): 3,
    }.get((name, kind), 0)
    if usage.attempts >= 40 or usage.workload >= maximum:
        raise Unavailable(86400, "campaign_limit", True)


async def _rehearsal_limit(c, kind):
    # One bounded production exercise, including failures. Restarting or
    # crossing an hour boundary cannot replenish this allowance.
    maximum = {"commentary": 4, "summary": 1, "moderation": 1, "ask": 1}
    state = (
        await query(
            c,
            """
        SELECT clock_timestamp() < to_timestamp(:until) AS open,
          count(*) FILTER (WHERE NOT validation AND kind=:kind) AS used,
          count(*) FILTER (WHERE validation) AS probes
        FROM ai_usage WHERE started >= CAST(:start AS text)::timestamptz
        """,
            until=config.rehearsal_until,
            kind=kind,
            start=_CAMPAIGN_START,
        )
    ).one()
    if not state.open or state.probes < 4 or state.used >= maximum.get(kind, 0):
        raise Unavailable(86400, "rehearsal_limit", True)


async def reserve(name, model, kind, inp, out, cap, validation=False):
    global _hint
    pool = config.group(kind)
    if (
        not validation
        and config.granite_window
        and kind == "commentary"
        and model == config.GRANITE
    ):
        # Isolate the one-shot route from Gemini's much smaller summary pool.
        # Provider, model, minute, day and shared Neuron checks below still apply.
        pool = "granite"
        cap = replace(
            cap, hourly=min(config.feature_hourly[kind], 1500), hourly_tokens=150000
        )
    estimate = neurons(model, inp, out)
    async with engine.begin() as c:
        await query(c, "SET LOCAL lock_timeout='750ms'")
        # Serialize the short check-and-insert even for previously empty buckets.
        await query(c, "SELECT pg_advisory_xact_lock(280013741)")
        if config.rehearsal_until:
            if validation:
                raise Unavailable(86400, "rehearsal_limit", True)
            await _rehearsal_limit(c, kind)
        if config.rehearsal_until or os.getenv("AI_LIVE_VALIDATION_ENABLED") == "1":
            # A fresh fixture schema must never grant a new campaign budget.
            ledger = await query(
                c,
                """SELECT current_schema()='public'
                    AND to_regclass('ai_usage')=to_regclass('public.ai_usage')
                    AND statement_timestamp() >= CAST(:start AS text)::timestamptz
                    AS valid""",
                start=_CAMPAIGN_START,
            )
            if not ledger.one().valid:
                raise Unavailable(86400, "campaign_ledger", True)
            await _campaign_limit(c, name, kind)
        await query(
            c,
            """UPDATE ai_usage SET outcome='uncertain'
            WHERE outcome='reserved' AND expires<=clock_timestamp()""",
        )
        health = (
            await query(
                c,
                """SELECT reason,extract(epoch FROM retry_at-clock_timestamp()) AS wait
            FROM ai_health WHERE provider=:p AND model=:m AND retry_at>clock_timestamp()""",
                p=name,
                m=model,
            )
        ).first()
        if health:
            raise Unavailable(
                max(1, ceil(health.wait)), "cooldown", health.reason in PERMANENT
            )
        # Compute reset boundaries once per statement, not per ledger row.
        # Keep the validation guard independent of deployment, pacing and resets.
        zone = {"gemini": "America/Los_Angeles", "cloudflare": "UTC"}.get(name)
        usage = (
            await query(
                c,
                """WITH windows AS MATERIALIZED (
            SELECT statement_timestamp()-interval '60 seconds' AS minute,
              statement_timestamp()-interval '3 hours' AS recent_start,
              statement_timestamp()-interval '24 hours' AS rolling_start,
              coalesce(date_trunc('day',statement_timestamp(),CAST(:zone AS text)),
                       statement_timestamp()-interval '24 hours') AS day
            )
            SELECT extract(epoch FROM statement_timestamp()-date_trunc('day',statement_timestamp(),'UTC'))::int AS elapsed,
              count(*) FILTER(WHERE started>=minute) AS rpm,
              count(*) FILTER(WHERE started>=minute AND kind='moderation') AS review_rpm,
              count(*) FILTER(WHERE started>=day) AS rpd,
              coalesce(sum(coalesce(input_actual,input_max)) FILTER(WHERE started>=minute),0) AS inp,
              coalesce(sum(coalesce(output_actual,output_max)) FILTER(WHERE started>=minute),0) AS out,
              coalesce(sum(coalesce(input_actual+output_actual,input_max+output_max))
                  FILTER(WHERE started>=day),0) AS total,
              coalesce(sum(coalesce(neuron_estimate,neuron_max)) FILTER(WHERE started>=day),0) AS units,
              coalesce(sum(coalesce(neuron_estimate,neuron_max))
                  FILTER(WHERE started>=day AND kind='moderation'),0) AS reviewed,
              CASE WHEN :adaptive THEN coalesce(avg(coalesce(neuron_estimate,neuron_max))
                  FILTER(WHERE started>=day AND kind='commentary' AND output_max=18
                   AND outcome!='reserved' AND NOT validation),0) END AS single,
              CASE WHEN :adaptive THEN coalesce(avg(coalesce(neuron_estimate,neuron_max))
                  FILTER(WHERE started>=day AND kind='commentary' AND output_max=36
                   AND outcome!='reserved' AND NOT validation),0) END AS pair,
              count(*) FILTER(WHERE started>=day AND kind IN ('summary','match_summary')) AS summaries,
              count(*) FILTER(WHERE started>=recent_start) AS recent,
              count(*) FILTER(WHERE outcome='reserved') AS live,
              count(*) FILTER(WHERE outcome='reserved' AND kind='moderation') AS live_reviews,
              count(*) FILTER(WHERE validation AND model=:model AND started>rolling_start) AS smoke
            FROM ai_usage CROSS JOIN windows WHERE provider=:p
              AND started>=least(day,CASE WHEN :validation THEN rolling_start ELSE minute END)""",
                zone=zone,
                p=name,
                model=model,
                validation=validation,
                adaptive=kind == "commentary",
            )
        ).one()
        if validation and usage.smoke:
            raise Unavailable(86400, "already_validated", True)
        if usage.live >= cap.concurrency:
            raise Unavailable(1, "busy")
        if name == "cloudflare" and not validation:
            moderation = kind == "moderation"
            budget = cap.neurons * 1_000_000
            used = usage.units
            shared = (
                config.provider("moderation") == config.provider("commentary") == name
            )
            recent = usage.review_rpm if moderation else usage.rpm - usage.review_rpm
            if recent >= cloudflare_rpm(cap.rpm, moderation, shared):
                raise Unavailable(60, "minute_quota")
            if shared:
                used = usage.reviewed if moderation else usage.units - usage.reviewed
                budget = cloudflare_share(budget, moderation)
                # An active commentary call already occupies its protected slot.
                if (
                    moderation
                    and cap.concurrency >= 3
                    and usage.live_reviews >= cap.concurrency - 1
                ):
                    raise Unavailable(1, "busy")
            if kind == "commentary":
                size = active_size(
                    budget,
                    usage.elapsed,
                    used,
                    cap.rpd - usage.rpd,
                    float(usage.single),
                    float(usage.pair),
                )
                _hint = (monotonic() + min(60, DAY - usage.elapsed), size)
            if used + estimate > budget:
                raise Unavailable(3600, "daily_quota")
            if used + estimate > paced_limit(budget, usage.elapsed, moderation):
                raise Unavailable(90, "pacing")
        if name == "groq" and not validation:
            # A rolling day has no midnight refill. Allow an interactive burst
            # but keep capacity for later arrivals, including after failover.
            if usage.recent >= max(cap.rpm, cap.rpd // 4):
                raise Unavailable(180, "pacing")
        if not validation and kind in ("summary", "match_summary"):
            if name == config.provider("ask") or (name == "groq" and config.fallback):
                if usage.summaries >= cap.rpd // 5:
                    raise Unavailable(3600, "summary_quota")
        held = (
            gemini_summary_hold(cap.rpd, usage.summaries)
            if name == "gemini" and kind == "ask" and not validation
            else 0
        )
        if (
            usage.rpd + held >= cap.rpd
            or usage.total + inp + out > cap.tpd
            or usage.units + estimate > cap.neurons * 1_000_000
        ):
            raise Unavailable(3600, "daily_quota")
        if (
            usage.rpm >= cap.rpm
            or usage.inp + inp > cap.input_tpm
            or usage.out + out > cap.output_tpm
            # Groq's TPM is combined, even when separate ITPM/OTPM apply.
            or (
                name == "groq"
                and usage.inp + usage.out + inp + out
                > max(cap.input_tpm, cap.output_tpm)
            )
        ):
            raise Unavailable(60, "minute_quota")
        if not validation and pool == "background":
            # Per-feature sublimits share the pool cap across providers. The
            # same reservation lock protects both checks, including retries.
            feature_limit = config.feature_hourly[kind]
            if feature_limit < cap.hourly:
                used = (
                    (
                        await query(
                            c,
                            """SELECT count(*) n FROM ai_usage
                   WHERE pool='background' AND kind=:kind
                   AND started>=date_trunc('hour',statement_timestamp())""",
                            kind=kind,
                        )
                    )
                    .one()
                    .n
                )
                if used >= feature_limit:
                    raise Unavailable(3600, "hourly_quota")
        if inp + out > cap.hourly_tokens or not cap.hourly:
            raise Unavailable(3600, "hourly_quota")
        if (
            await query(
                c,
                """INSERT INTO quota VALUES(date_trunc('hour',statement_timestamp()),:pool,1,:cost)
            ON CONFLICT(hour,kind) DO UPDATE SET requests=quota.requests+1, tokens=quota.tokens+:cost
            WHERE quota.requests<:requests AND quota.tokens<=:remaining RETURNING hour""",
                pool=pool,
                cost=inp + out,
                requests=cap.hourly,
                remaining=cap.hourly_tokens - inp - out,
            )
        ).first() is None:
            raise Unavailable(3600, "hourly_quota")
        return (
            (
                await query(
                    c,
                    """INSERT INTO ai_usage
            (provider,model,kind,pool,validation,expires,input_max,output_max,neuron_max)
            VALUES(:p,:m,:k,:pool,:v,clock_timestamp()+interval '40 seconds',:i,:o,:n)
            RETURNING id""",
                    p=name,
                    m=model,
                    k=kind,
                    pool=pool,
                    v=validation,
                    i=inp,
                    o=out,
                    n=estimate,
                )
            )
            .one()
            .id
        )


PERMANENT = {"credentials", "billing", "unsupported", "model", "overrun"}


async def finish(ticket, outcome, actual=None, retry=0):
    # Compare-and-set blocks duplicate refunds. An abandoned reservation stays
    # charged at its full estimate, even after the concurrency lease expires.
    async with engine.begin() as c:
        row = (
            await query(
                c,
                """SELECT * FROM ai_usage WHERE id=:t AND outcome='reserved'
            AND expires>clock_timestamp() FOR UPDATE""",
                t=ticket,
            )
        ).first()
        if not row:
            return False
        inp, out = actual if actual is not None else (None, None)
        units = None
        if actual is not None:
            units = neurons(row.model, inp, out)
            if inp > row.input_max or out > row.output_max:
                outcome = "overrun"
            await query(
                c,
                """UPDATE quota SET tokens=tokens+:delta
                WHERE hour=date_trunc('hour',CAST(:started AS timestamptz)) AND kind=:pool""",
                delta=inp + out - row.input_max - row.output_max,
                started=row.started,
                pool=row.pool,
            )
        await query(
            c,
            """UPDATE ai_usage SET outcome=:status,input_actual=:i,output_actual=:o,
            neuron_estimate=:n,duration_ms=extract(epoch FROM clock_timestamp()-started)*1000
            WHERE id=:t""",
            status=outcome,
            i=inp,
            o=out,
            n=units,
            t=ticket,
        )
        if outcome == "ok":
            await query(
                c,
                """UPDATE ai_health SET failures=0,reason=NULL,retry_at=NULL
                WHERE provider=:p AND model=:m AND (retry_at IS NULL OR retry_at<=:start)""",
                p=row.provider,
                m=row.model,
                start=row.started,
            )
        else:
            delay = 86400 if outcome in PERMANENT else retry if outcome == "rate" else 0
            # A late transient failure must not mask an active billing or
            # credentials stop, or trigger a second provider for this request.
            health = await query(
                c,
                """INSERT INTO ai_health(provider,model,failures,reason,retry_at)
                VALUES(:p,:m,1,:reason,clock_timestamp()+make_interval(secs=>:delay))
                ON CONFLICT(provider,model) DO UPDATE SET failures=ai_health.failures+1,
                reason=CASE WHEN ai_health.retry_at>clock_timestamp()
                    AND ai_health.reason=ANY(CAST(:permanent AS text[]))
                    THEN ai_health.reason ELSE excluded.reason END,
                retry_at=greatest(ai_health.retry_at,excluded.retry_at,
                CASE WHEN ai_health.failures>=2 THEN clock_timestamp()+interval '1 minute' END)
                RETURNING reason""",
                p=row.provider,
                m=row.model,
                reason=outcome,
                delay=float(delay),
                permanent=list(PERMANENT),
            )
            if health.one().reason in PERMANENT and outcome not in PERMANENT:
                return False
        return outcome != "overrun"
