"""Accelerated model of the worker queue, in seconds. No HTTP or real provider data."""

from collections import Counter
from functools import lru_cache
from heapq import heappop, heappush
from random import Random
from statistics import mean, quantiles
from types import SimpleNamespace

from app import ai, ai_config as cfg, ai_quota as q, providers
from app.domain import commentator, cricket


PER_DAY = 34560
BUDGET = q.cloudflare_share(8000 * 10**6, False)


@lru_cache
def stream():
    state, rng = cricket.initial(), Random(231)
    events = []
    for seq in range(1, PER_DAY + 1):
        state, b = cricket.advance(state, cricket.draw(state, rng))
        events.append(
            {
                k: b[k]
                for k in ("outcome", "bowler", "striker", "ended", "cycle", "innings")
            }
            | {"seq": seq}
        )
    return events


def viewing(mode, t):
    if mode == "idle":
        return False
    if mode == "late":
        return t >= 23 * 3600
    if mode == "variable":
        # Three evaluation windows, including a late six-hour peak. Include grace.
        return any(
            start * 3600 <= t < stop * 3600 + 30
            for start, stop in [(1, 1.25), (11, 13), (17, 23)]
        )
    return True


def simulate(mode, tokens, faults=False, metered=True, seed=231):
    # Each multi-line request includes compact keys, delimiters and line breaks.
    # Real tokenizer and acceptance rates remain unknown until live validation.
    route = providers.Route("cloudflare", cfg.GRANITE, None)
    rng = Random(seed)
    events = stream()
    counts = Counter()
    pending, running, latency = [], [], []
    now = cursor = spent = peak = oldest = retries = denied = expired = 0
    singles = single_cost = pairs = pair_cost = cooldown = total_calls = (
        total_tokens
    ) = 0
    target = 1
    while cursor < PER_DAY or pending or running:
        while cursor < PER_DAY and cursor * 2.5 <= now:
            e = events[cursor]
            pending.append(
                SimpleNamespace(
                    kind="commentary",
                    seq=e["seq"],
                    cycle=e["cycle"],
                    innings=e["innings"],
                    ended=e["ended"] or cursor == PER_DAY - 1,
                    attempts=0,
                    arrived=cursor * 2.5,
                    due=cursor * 2.5,
                )
            )
            cursor += 1
        while running and running[0][0] <= now:
            at, _, jobs, cost, maximum, failed, slow = heappop(running)
            spent += cost - maximum
            if len(jobs) == 1:
                singles += 1
                single_cost += cost
            elif len(jobs) == 2:
                pairs += 1
                pair_cost += cost
            for job in jobs:
                if job.seq not in failed:
                    latency.append(at - job.arrived)
                elif job.attempts == 1 and not slow:
                    job.due = at + 2
                    pending.append(job)
                    retries += 1
                else:
                    counts["failed"] += 1
        peak = max(peak, len(pending) + sum(len(r[2]) for r in running))
        if pending and len(running) < 2:
            live = viewing(mode, now)
            eligible = []
            for job in pending.copy():
                job.age = now - job.arrived
                oldest = max(oldest, job.age)
                if job.age >= 65:
                    pending.remove(job)
                    expired += 1
                elif job.due <= now:
                    eligible.append(job)
            size = {"single": 1, "pairs": 2, "four": 4}.get(mode, target if live else 6)
            jobs = ai.select_work(sorted(eligible, key=lambda j: -j.seq), live, size)
            if jobs:
                for job in jobs:
                    pending.remove(job)
                    job.attempts += 1
                n = len(jobs)
                group = [events[j.seq - 1] for j in jobs]
                prompt, payload = (
                    (commentator.PROMPT, commentator.payload(group[0]))
                    if n == 1
                    else (commentator.BATCH_PROMPT, commentator.batch_payload(group))
                )
                *_, bound, limit = providers.request(
                    route, "commentary", prompt, payload
                )
                maximum = q.neurons(cfg.GRANITE, bound, limit)
                elapsed = min(int(now), 86399)
                target = q.active_size(
                    BUDGET,
                    elapsed,
                    spent,
                    48000 - total_calls,
                    single_cost / max(1, singles),
                    pair_cost / max(1, pairs),
                )
                if now < cooldown or spent + maximum > q.paced_limit(
                    BUDGET, elapsed, False
                ):
                    denied += n
                else:
                    total_calls += 1
                    counts[n] += 1
                    spent += maximum
                    assert spent <= BUDGET
                    inp, out = tokens
                    if n > 1:
                        inp += 8 + 5 * (n - 1)
                        out = n * (out + 2)
                    assert inp <= bound and out <= limit
                    delay = rng.uniform(0.35, 1.35) + 0.08 * (n - 1)
                    slow = timeout = False
                    failed = set()
                    if faults:
                        # One restart-like upstream outage and scattered bad items.
                        slow = 42000 <= now < 42060
                        timeout = not slow and rng.random() < 0.01
                        if slow:
                            cooldown = now + 60
                        if timeout:
                            delay = 3.4
                        failed = {
                            j.seq
                            for j in jobs
                            if slow or timeout or rng.random() < 0.03
                        }
                    known = metered and not (slow or timeout)
                    cost = q.neurons(cfg.GRANITE, inp, out) if known else maximum
                    total_tokens += inp + out if known else bound + limit
                    heappush(
                        running,
                        (now + delay, total_calls, jobs, cost, maximum, failed, slow),
                    )
        now += 0.45
    assert len(latency) + counts["failed"] + denied + expired == PER_DAY
    assert peak <= 30 and spent <= BUDGET
    return dict(
        calls=total_calls,
        tokens=total_tokens,
        neurons=round(spent / 1e6, 2),
        accepted=len(latency),
        failed=counts["failed"],
        denied=denied,
        expired=expired,
        retries=retries,
        peak=peak,
        oldest=round(oldest, 2),
        mean=round(mean(latency), 2),
        p95=round(quantiles(latency, n=100)[94], 2),
    )


def test_daily_profiles(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "1" * 32)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "offline")
    for mode in (
        "single",
        "pairs",
        "four",
        "active",
        "idle",
        "late",
        "variable",
    ):
        for tokens in ((52, 7), (64, 9), (80, 12)):
            if mode in ("pairs", "four", "late") and tokens != (64, 9):
                continue
            result = simulate(mode, tokens)
            print(mode, tokens, result)
            if mode != "single" or tokens == (64, 9):
                assert result["accepted"] == PER_DAY
    for day, mode in enumerate(["variable", "late", "active"]):
        result = simulate(mode, (64, 9), faults=True, seed=day)
        print("fault day", day + 1, mode, result)
        assert result["denied"] and result["retries"]
    for mode in ("idle", "active"):
        result = simulate(mode, (64, 9), metered=False)
        print("unmetered", mode, result)
        assert result["denied"] and result["accepted"] < PER_DAY
