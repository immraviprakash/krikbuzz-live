"""Server-only operator snapshot. No credentials, questions or account fields."""

import asyncio

from app import ai, ai_config as config, ai_quota, db, providers


async def status():
    async with db.engine.connect() as conn:
        await db.query(conn, "SET TRANSACTION READ ONLY")
        print(
            "AI enabled",
            config.enabled,
            "reserve %",
            config.reserve_percent,
            "rehearsal cutoff (epoch)",
            config.rehearsal_until,
        )
        for kind in config.features:
            print(
                kind,
                "local CPU configured"
                if kind == "commentary" and ai.local
                else " -> ".join(r.name for r in providers.routes(kind))
                or "no external route",
            )
        for provider, zone in (
            ("cloudflare", "UTC"),
            ("gemini", "America/Los_Angeles"),
            ("groq", None),
        ):
            cap = ai_quota.limits(provider, "ask")
            row = (
                await db.query(
                    conn,
                    """
            SELECT count(*) AS used, coalesce(sum(coalesce(input_actual+output_actual,input_max+output_max)),0) AS tokens,
               coalesce(sum(coalesce(neuron_estimate,neuron_max)),0) AS units,
               count(*) FILTER (WHERE validation) AS diagnostics
            FROM ai_usage WHERE provider=:provider AND started>=coalesce(
              date_trunc('day',now(),CAST(:zone AS text)),now()-interval '24 hours')
            """,
                    provider=provider,
                    zone=zone,
                )
            ).one()
            print(
                provider,
                zone or "rolling 24h",
                "remaining requests",
                max(0, cap.rpd - row.used),
                "tokens",
                max(0, cap.tpd - row.tokens),
                "diagnostics counted",
                row.diagnostics,
            )
            if provider == "cloudflare":
                print(
                    "remaining estimated Neurons",
                    max(0, cap.neurons - int(row.units) / 1e6),
                )
        for row in await db.query(
            conn,
            """SELECT provider,reason,retry_at FROM ai_health WHERE retry_at>now()""",
        ):
            print("breaker", *row.values())
        for row in await db.query(
            conn,
            """SELECT provider,kind,outcome,count(*) FROM ai_usage
            WHERE started>=now()-interval '1 hour' AND NOT validation GROUP BY provider,kind,outcome""",
        ):
            print("last 60 minutes", *row.values())
        for pool in config.groups:
            cap, tokens = config.budgets(pool)
            row = (
                await db.query(
                    conn,
                    """SELECT coalesce(sum(requests),0) n, coalesce(sum(tokens),0) t
             FROM quota WHERE hour=date_trunc('hour',now()) AND kind=:pool""",
                    pool=pool,
                )
            ).one()
            print(
                "hourly remaining",
                pool,
                "requests",
                max(0, cap - row.n),
                "tokens",
                max(0, tokens - row.t),
            )
        print(
            "pending or running",
            (
                await db.query(
                    conn,
                    "SELECT count(*) AS n FROM jobs WHERE status IN ('pending','running')",
                )
            )
            .one()
            .n,
        )
    await db.engine.dispose()


if __name__ == "__main__":
    asyncio.run(status())
