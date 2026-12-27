"""Replay must survive fan activity, out-of-order notifications and idle nodes."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from app import ai, bus, db, presence, realtime, simulator


def test_gap_metric_excludes_intervening_peer_commits(monkeypatch):
    monkeypatch.setattr(simulator, "metrics", {"gaps": 0})
    simulator.record_commit(10, 100.0)
    simulator.record_commit(12, 105.0)
    simulator.record_commit(13, 107.5)
    assert simulator.metrics["gaps"] == 0
    simulator.record_commit(14, 111.0)
    assert simulator.metrics["gaps"] == 1


def ball(seq):
    return dict(type="ball", seq=seq, complete=False, ended=False)


class Socket:
    query_params = {"ready": "1"}

    def __init__(self):
        self.events = asyncio.Queue()
        self.stalled = asyncio.Event()
        self.release = asyncio.Event()
        self.disconnect = asyncio.Event()

    async def accept(self):
        pass

    async def receive(self):
        await self.disconnect.wait()
        return {"type": "websocket.disconnect"}

    async def send_json(self, event):
        if event.get("seq") == 2:
            self.stalled.set()
            await self.release.wait()
        self.events.put_nowait(event)

    async def send_text(self, raw):
        await self.send_json(json.loads(raw))


@pytest.mark.asyncio
async def test_disconnected_writer_only_ignores_closed_transport(monkeypatch):
    hub, ws = realtime.Hub(), Socket()

    async def boundary(conn):
        return 0

    async def closed(event):
        raise RuntimeError(error)

    monkeypatch.setattr(realtime, "boundary", boundary)
    monkeypatch.setattr(ws, "send_json", closed)
    error = "Unexpected ASGI message 'websocket.send', after sending 'websocket.close' or response already completed."
    ws.client_state = realtime.WebSocketState.CONNECTED
    with pytest.raises(RuntimeError, match="Unexpected ASGI"):
        await hub.connect(ws, 0)
    ws.client_state = realtime.WebSocketState.DISCONNECTED
    await hub.connect(ws, 0)
    error = "Missing durable sequence"
    with pytest.raises(RuntimeError, match=error):
        await hub.connect(ws, 0)
    assert not hub.clients


@pytest.mark.asyncio
async def test_replay_overflow_and_live_gap(monkeypatch):
    hub, ws = realtime.Hub(), Socket()

    async def boundary(conn):
        return 300

    async def page(cursor, high):
        return [ball(i) for i in range(cursor + 1, min(cursor + 256, high) + 1)]

    monkeypatch.setattr(realtime, "boundary", boundary)
    monkeypatch.setattr(realtime, "history", page)
    connection = asyncio.create_task(hub.connect(ws, 0))
    try:
        async with asyncio.timeout(3):
            await ws.stalled.wait()
            assert db.engine.pool.checkedout() == 0
            for i in range(300):
                hub.publish(dict(type="chat", message=i))
            hub.publish(ball(303), remote=True)
            assert next(iter(hub.clients)).overflow
            ws.release.set()
            for seq in range(1, 304):
                assert await ws.events.get() == ball(seq)
            assert await ws.events.get() == dict(type="ready", lastSeq=303)
            for kind in ("sync", "comments", "rankings"):
                assert await ws.events.get() == dict(type=kind)
            for seq in (304, 304, 306, 305, 307):
                hub.publish(ball(seq), remote=True)
            for seq in range(304, 308):
                assert await ws.events.get() == ball(seq)
            assert hub.repairs == 1
    finally:
        ws.disconnect.set()
        await asyncio.wait_for(connection, 1)
    assert not hub.clients and ws.events.empty()


@pytest.mark.asyncio
async def test_idle_node_recovers_from_latest_commit(monkeypatch):
    hub, client = realtime.Hub(), realtime.Client()
    hub.clients.add(client)
    reads = []

    async def boundary(conn):
        return 1_555_200

    async def page(cursor, high):
        reads.append((cursor, high))
        return [ball(high)]

    monkeypatch.setattr(realtime, "boundary", boundary)
    monkeypatch.setattr(realtime, "history", page)
    monitor = asyncio.create_task(hub.monitor())
    try:
        seq, _ = await asyncio.wait_for(client.queue.get(), 2)
        assert reads == [(1_555_199, 1_555_200)] and seq == hub.high == 1_555_200
    finally:
        monitor.cancel()
        await asyncio.gather(monitor, return_exceptions=True)


@pytest.mark.asyncio
async def test_missing_durable_tail_releases_connection():
    async with db.engine.connect() as conn:
        cursor = await realtime.boundary(conn)
    with pytest.raises(RuntimeError, match="Missing durable sequence"):
        await db.history(cursor, cursor + 1)
    assert db.engine.pool.checkedout() == 0


async def bowl(monkeypatch, outcome):
    monkeypatch.setattr(simulator, "draw", lambda *_: outcome)
    async with db.engine.begin() as conn:
        await db.query(conn, "UPDATE matches SET due=now() WHERE id='demo'")
    await simulator.tick()
    async with db.engine.connect() as conn:
        return await db.match(conn)


async def finish_cycle(monkeypatch):
    # Tests share the disposable history. Reach a boundary by playing through it.
    async with db.engine.connect() as conn:
        row = await db.match(conn)
    for _ in range(21):  # At most twenty wickets plus an existing free hit.
        if row.state["result"]:
            break
        free = row.state["cards"][-1]["freeHit"]
        row = await bowl(monkeypatch, "0" if free else "W")
    assert row.state["result"]
    return row.seq


@pytest.mark.asyncio
async def test_viewers_only_replays_idle_innings_without_backfill(monkeypatch):
    start = await finish_cycle(monkeypatch)
    monkeypatch.setattr(ai.config, "viewers_only", True)
    monkeypatch.setattr(ai, "mode", "all")
    monkeypatch.setattr(ai, "ready", lambda _: True)
    monkeypatch.setattr(presence, "active", lambda: False)
    for outcome in ["W"] * 10 + ["wd"]:
        row = await bowl(monkeypatch, outcome)
    assert row.state["result"]
    end = row.seq
    assert end == start + 11
    async with db.engine.connect() as conn:
        records = list(
            await db.query(
                conn,
                "SELECT status, fallback, candidates FROM jobs WHERE seq>:s",
                s=start,
            )
        )
    assert len(records) == 14  # eleven balls, two innings and one match summary
    assert all(
        r.status == "deterministic" and r.fallback and not r.candidates for r in records
    )
    monkeypatch.setattr(presence, "active", lambda: True)
    assert not await ai.process(["commentary", "summary", "match_summary"])
    replay = await db.history(start, end)
    assert all(b["comment"] and b["commentStatus"] == "deterministic" for b in replay)

    calls = []

    async def respond(kind, prompt, data):
        calls.append(data["seq"])
        return "Y delivers a dot ball to X."

    monkeypatch.setattr(ai, "generate", respond)
    monkeypatch.setattr(ai.ai_quota, "batch_size", lambda _: 1)
    await bowl(monkeypatch, "0")
    assert await ai.process(["commentary"])
    assert calls == [end + 1]


@pytest.mark.asyncio
async def test_idle_batch_and_simultaneous_return(monkeypatch):
    cursor = await finish_cycle(monkeypatch)
    now = 0
    monkeypatch.setattr(presence, "time", SimpleNamespace(monotonic=lambda: now))
    viewers = presence.Presence()
    monkeypatch.setattr(presence, "running", True)
    monkeypatch.setattr(presence, "viewers", viewers)
    monkeypatch.setattr(realtime, "viewers", viewers)
    monkeypatch.setattr(ai, "mode", "all")
    monkeypatch.setattr(ai, "ready", lambda kind: kind == "commentary")
    requests = []

    async def generate(kind, prompt, data):
        requests.append(data)
        line = "Y delivers a dot ball to X."
        if "items" in data:
            return "\n".join(f"{k} {line}" for k in data["items"])
        return line

    monkeypatch.setattr(ai, "generate", generate)
    now += presence.GRACE + 1
    assert not presence.active()
    for count in range(1, 8):
        row = await bowl(monkeypatch, "0")
        assert row.seq == cursor + count
        assert await ai.process(["commentary"]) == (count == 6)
    assert len(requests) == 1 and len(requests[0]["items"]) == 6
    # Replaying seven balls to several viewers must not generate seven calls.
    sockets = [Socket() for _ in range(4)]
    tasks = [asyncio.create_task(realtime.hub.connect(ws, cursor)) for ws in sockets]
    try:
        async with asyncio.timeout(3):
            for ws in sockets:
                for seq in range(cursor + 1, cursor + 8):
                    event = await ws.events.get()
                    assert event["seq"] == seq and event["comment"]
                assert await ws.events.get() == dict(type="ready", lastSeq=row.seq)
            assert presence.active()
            owners = await asyncio.gather(
                *(ai.process(["commentary"]) for _ in sockets)
            )
            assert sum(owners) == 1 and len(requests) == 2
            assert requests[1]["seq"] == row.seq
            now += presence.GRACE + 1  # A silent, still-connected tab remains active.
            assert presence.active()
            for ws in sockets:
                comment = await ws.events.get()
                assert comment["type"] == "commentary" and comment["seq"] == row.seq
    finally:
        for ws in sockets:
            ws.disconnect.set()
        await asyncio.wait_for(asyncio.gather(*tasks), 2)
    assert presence.active()
    now += presence.GRACE + 1
    assert not presence.active()


@pytest.mark.asyncio
async def test_redis_publish_failure_and_reconnect_across_rollover(monkeypatch):
    await finish_cycle(monkeypatch)
    for _ in range(9):
        prior = await bowl(monkeypatch, "W")
    # Independent gateways, real PostgreSQL, one failed Redis publication.
    origin, peer = realtime.Hub(), realtime.Hub()
    peer.high = prior.seq
    origin.bus = asyncio.Queue(256)
    monkeypatch.setattr(simulator, "hub", origin)
    monkeypatch.setattr(bus, "hub", origin)
    failed, restored = asyncio.Event(), asyncio.Event()

    class Relay:
        async def publish(self, channel, payload):
            if not failed.is_set():
                failed.set()
                raise ConnectionError("simulated Redis outage")
            peer.publish(json.loads(payload.split(" ", 1)[1]), remote=True)
            restored.set()

    async def next_score(ws):
        while (event := await ws.events.get())["type"] not in ("ball", "ready"):
            pass
        return event

    first, returned = Socket(), Socket()
    tasks = [
        asyncio.create_task(bus.send(Relay())),
        asyncio.create_task(peer.monitor()),
    ]
    connection = asyncio.create_task(peer.connect(first, prior.seq))
    try:
        async with asyncio.timeout(5):
            assert (await next_score(first))["type"] == "ready"
            end = await bowl(monkeypatch, "W")
            await failed.wait()
            repaired = await next_score(first)
            assert repaired["ended"] and repaired["seq"] == end.seq
            assert origin.dirty
            first.disconnect.set()
            await connection
            won = await bowl(monkeypatch, "1")
            opening = await bowl(monkeypatch, "0")
            connection = asyncio.create_task(peer.connect(returned, end.seq))
            chase, fresh = await next_score(returned), await next_score(returned)
            assert chase["seq"] == won.seq and chase["innings"] == 2 and chase["result"]
            assert fresh["seq"] == opening.seq and fresh["cycle"] == chase["cycle"] + 1
            assert await next_score(returned) == dict(type="ready", lastSeq=opening.seq)
            await restored.wait()
            # Delayed publications must not duplicate the already replayed balls.
            live = await bowl(monkeypatch, "2")
            assert (await next_score(returned))["seq"] == live.seq == opening.seq + 1
    finally:
        for task in [*tasks, connection]:
            task.cancel()
        await asyncio.gather(*tasks, connection, return_exceptions=True)


@pytest.mark.asyncio
async def test_strict_audience_excludes_health_startup_and_missed_work(monkeypatch):
    cursor = await finish_cycle(monkeypatch)
    gateway = realtime.Hub()
    monkeypatch.setattr(ai, "hub", gateway)
    monkeypatch.setattr(realtime, "hub", gateway)
    monkeypatch.setattr(presence, "running", True)
    monkeypatch.setattr(ai.config, "viewers_only", True)
    monkeypatch.setattr(ai, "mode", "all")
    monkeypatch.setattr(ai, "ready", lambda kind: kind == "commentary")
    assert not presence.active()

    async def connect(health, seq):
        ws = Socket()
        ws.query_params = {"ready": "1", "health": str(int(health))}
        task = asyncio.create_task(gateway.connect(ws, seq))
        assert (await asyncio.wait_for(ws.events.get(), 3))["type"] == "ready"
        return ws, task

    first = cursor
    for health in [True, False, False]:
        ws, task = await connect(health, cursor)
        try:
            assert presence.active() is not health
            assert not await ai.claim(
                ["commentary"], "00000000-0000-0000-0000-000000000001"
            )
            cursor = (await bowl(monkeypatch, "0")).seq
        finally:
            ws.disconnect.set()
            await asyncio.wait_for(task, 2)
        assert not presence.active()
        assert not await ai.process(["commentary"])
    # Simulate lease expiry for the two unclaimed viewer jobs so subsequent
    # batch tests cannot accidentally claim them in the shared test schema.
    async with db.engine.begin() as conn:
        await db.query(conn, """UPDATE jobs SET deadline=now()-interval '1 second'
            WHERE match='demo' AND kind='commentary' AND seq>:first AND seq<=:last
            AND status='pending'""", first=first, last=cursor)
    await ai.reconcile()
    async with db.engine.connect() as conn:
        assert (await db.query(conn, """SELECT count(*) AS n FROM jobs
            WHERE match='demo' AND kind='commentary' AND seq>:first AND seq<=:last
            AND status='superseded'""", first=first, last=cursor)).one().n == 2
