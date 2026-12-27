"""Local-only checks for presence, pacing, reset windows and restart behavior."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app import ai, ai_quota as quota, presence
from app.db import engine, query


@pytest.mark.asyncio
async def test_shared_lease_and_partition(monkeypatch):
    # Simulate separate process clocks sharing only one expiring Redis key.
    now = 0
    keys = {}

    class Store:
        async def set(self, key, value, ex):
            assert value == "1" and ex == presence.GRACE
            keys[key] = now + ex

        async def exists(self, key):
            return keys.get(key, 0) > now

    redis = Store()
    monkeypatch.setattr(presence, "time", type("Clock", (), {"monotonic": lambda: now}))
    left, right = presence.Presence(), presence.Presence()
    now += presence.GRACE + 1
    assert not right.active([])
    await left.heartbeat(redis, "room", [object()])
    await right.heartbeat(redis, "room", [])
    assert right.active([]) and left.active([object()])
    # Abrupt exit leaves no durable count. Page navigation retains a grace period.
    right.touch()
    now += presence.GRACE - 1
    await right.heartbeat(redis, "room", [])
    assert right.active([])
    now += 2
    await right.heartbeat(redis, "room", [])
    assert not right.active([])
    redis.exists = AsyncMock(side_effect=ConnectionError())
    await right.heartbeat(redis, "room", [])
    assert right.active([])
    await right.heartbeat(Store(), "room", [])
    assert not right.active([])
    now += 4
    assert right.active([])  # heartbeat loop stalled
    assert presence.Presence().active([])  # fresh process


def test_cloudflare_task_caps_and_burst_headroom(monkeypatch):
    monkeypatch.setattr(quota.config, "reserve_percent", 20)
    assert quota.cloudflare_rpm(1000, False, True) == 240
    assert quota.cloudflare_rpm(1000, True, True) == 400
    assert quota.cloudflare_rpm(280, True, False) == 280
    # One burst of 250, 24 regular deliveries and a small margin for retries.
    assert quota.cloudflare_rpm(280, True, True) == 252
    assert quota.cloudflare_rpm(80, True, True) == 72


def test_pacing_and_late_arrival():
    budget, review = [quota.cloudflare_share(8_000_000_000, x) for x in (False, True)]
    assert quota.paced_limit(review, 0, True) >= 250 * quota.neurons(
        quota.config.CLEF, 120, 0
    )
    assert quota.paced_limit(budget, 0, False) < budget / 10
    assert quota.paced_limit(budget, 86399, False) == budget
    assert quota.active_size(budget, 72000, 4_000_000_000, 7000, 220000) == 1
    assert quota.active_size(budget, 72000, 6_000_000_000, 7000, 245000) == 2
    assert quota.active_size(budget, 72000, 6_000_000_000, 7000, 245000, 430000) == 3
    assert quota.active_size(budget, 72000, 6_200_000_000, 7000, 245000) == 4
    assert quota.active_size(budget, 0, 0, 6000, 100000) == 4
    assert quota.batch_size(False) == 6


@pytest.mark.asyncio
async def test_independent_clock_boundaries():
    # The Pacific reset moves with DST, while UTC and rolling guards do not.
    async with engine.connect() as c:
        rows = await query(
            c,
            """SELECT t,
            date_trunc('day',t,'UTC') AS cloud,
            date_trunc('day',t,'America/Los_Angeles') AS gemini,
            t-interval '24 hours' AS rolling
            FROM unnest(ARRAY['2026-06-12 00:01Z','2026-12-12 00:01Z',
                        '2026-12-12 08:01Z']::timestamptz[]) t""",
        )
    summer, winter, later = rows
    assert summer.gemini.hour == 7 and winter.gemini.hour == 8
    assert winter.cloud == later.cloud and winter.gemini < later.gemini
    assert (later.rolling - winter.rolling).total_seconds() == 28800


@pytest.mark.asyncio
async def test_pool_recovers_after_backend_loss():
    # Terminate only our own idle test connection, never another session.
    async with engine.connect() as c:
        pid = (await query(c, "SELECT pg_backend_pid() AS pid")).one().pid
        schema = (await query(c, "SELECT current_schema() AS s")).one().s
        assert schema.startswith("test_")
        async with engine.connect() as control:
            assert (
                (
                    await query(
                        control,
                        "SELECT pg_terminate_backend(:pid, 2000) AS stopped",
                        pid=pid,
                    )
                )
                .one()
                .stopped
            )
        from sqlalchemy.exc import DBAPIError

        with pytest.raises(DBAPIError):
            await query(c, "SELECT 1")
    await ai.reconcile()
    async with engine.connect() as c:
        assert (await query(c, "SELECT current_schema() AS s")).one().s == schema


@pytest.mark.asyncio
async def test_one_provider_does_not_starve_another():
    cap = quota.Limits(50, 500, 2000, 2000, 20000, 1, 4, 5000, 100000)

    async def hit(i):
        return await quota.reserve("isolated" + str(i % 2), "test", "ask", 20, 1, cap)

    results = await asyncio.gather(*(hit(i) for i in range(12)), return_exceptions=True)
    assert sum(type(x) is int for x in results) == 8
    for x in results:
        if type(x) is int:
            assert await quota.finish(x, "ok", (10, 1))
        else:
            assert isinstance(x, quota.Unavailable) and x.reason == "busy"
