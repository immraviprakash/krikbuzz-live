"""Exercise admission and delivery scheduling on the disposable schema."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app import auth, db, simulator


@pytest.mark.asyncio
async def test_delivery_while_all_fan_connections_are_busy(monkeypatch):
    async with db.engine.begin() as conn:
        before = await db.match(conn)
        await db.query(conn, "UPDATE matches SET due=now() WHERE id='demo'")
    published = []
    monkeypatch.setattr(simulator, "draw", lambda *_: "0")
    monkeypatch.setattr(simulator.hub, "publish", published.append)
    async with AsyncExitStack() as stack:
        for _ in range(db.engine.pool.size()):
            await stack.enter_async_context(db.engine.connect())
        assert db.engine.pool.checkedout() == db.engine.pool.size()
        assert db.engine.pool.size() + db.simulation_engine.pool.size() == 10
        await asyncio.wait_for(simulator.tick(), 2)
        assert db.simulation_engine.pool.checkedout() == 0
        assert published[0]["type"] == "ball"
        assert published[0]["seq"] == before.seq + 1
    assert (await db.history(before.seq, before.seq + 1))[0] == published[0]


@pytest.mark.asyncio
async def test_shared_read_detaches_before_sql_and_survives_disconnect():
    group = db.ReadGroup()
    acquired, dispatched, release = (asyncio.Event() for _ in range(3))
    calls = []

    @asynccontextmanager
    async def connect():
        await acquired.wait()
        yield None

    async def read(conn):
        calls.append(conn)
        if len(calls) == 1:
            dispatched.set()
            await release.wait()
            return 100
        return 101

    try:
        async with asyncio.timeout(2):
            burst = [
                asyncio.create_task(group.run(read, connect=connect)) for _ in range(50)
            ]
            await asyncio.sleep(0)
            burst[0].cancel()
            acquired.set()
            await dispatched.wait()
            assert await group.run(read, connect=connect) == 101
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await burst[0]
            assert await asyncio.gather(*burst[1:]) == [100] * 49
            assert len(calls) == 2
    finally:
        await group.close()


@pytest.mark.asyncio
async def test_concurrent_limit_is_exact_and_evicts_only_expired_hits():
    scope = "burst:" + uuid4().hex

    async def attempt():
        try:
            await auth.limit(scope)
        except HTTPException as exc:
            assert exc.status_code == 429 and exc.headers["Retry-After"] == "10"
            return 0
        return 1

    assert sum(await asyncio.gather(*(attempt() for _ in range(50)))) == 5
    async with db.engine.begin() as conn:
        await db.query(
            conn,
            "UPDATE limits SET hits[1]=now()-interval '11 seconds' WHERE scope=:scope",
            scope=scope,
        )
    assert sum(await asyncio.gather(*(attempt() for _ in range(10)))) == 1
    async with db.engine.connect() as conn:
        row = (
            await db.query(conn, "SELECT hits FROM limits WHERE scope=:s", s=scope)
        ).one()
    assert len(row.hits) == 5 and sorted(row.hits) == row.hits
