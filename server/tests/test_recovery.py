import asyncio
import json

import pytest
from accounts import existing_fan
from app import ai, push, simulator
from app.db import audit, engine, history, match, query
from app.domain.cricket import advance, initial
from app.domain.facts import facts
from app.realtime import Client, hub


@pytest.mark.asyncio
async def test_jobs(monkeypatch, client):
    await existing_fan(
        client,
        json=dict(
            email="push@example.test", name="Push test", password="push-test-only"
        ),
    )
    monkeypatch.setattr(ai, "mode", "all")
    monkeypatch.setattr(ai, "ready", lambda kind: kind == "commentary")
    monkeypatch.setattr(simulator, "draw", lambda *_: "0")
    async with engine.begin() as conn:
        await query(conn, "UPDATE matches SET due=now()")
    await simulator.tick()
    async with engine.connect() as conn:
        delivery_seq = (await match(conn)).seq
    monkeypatch.setattr(ai, "ready", lambda _: False)

    async def offline(*args):
        raise ai.Unavailable(12)

    monkeypatch.setattr(ai, "generate", offline)
    assert await ai.process(["commentary"])
    async with engine.begin() as conn:
        row = (
            await query(
                conn,
                """SELECT seq,due>now()+interval '10 seconds' AS delayed
            FROM jobs WHERE attempts=1 AND kind='commentary' AND seq=:seq""",
                seq=delivery_seq,
            )
        ).one()
        assert row.delayed
        await query(
            conn,
            "UPDATE jobs SET due=now()-interval '10 seconds' WHERE seq=:s",
            s=row.seq,
        )

    async def valid(kind, system, data):
        await asyncio.sleep(0.02)
        assert data == {"seq": delivery_seq, "outcome": "dot ball"}
        return "Y delivers a dot ball to X."

    monkeypatch.setattr(ai, "generate", valid)
    await ai.process(["commentary"])
    ball = (await history(row.seq - 1, row.seq))[0]
    assert ball["commentStatus"] == "ai" and ball["striker"] in ball["comment"]
    async with engine.connect() as conn:
        m = await match(conn)
    if not m.state["cards"][-1]["freeHit"]:
        async with engine.begin() as conn:
            await query(conn, "UPDATE matches SET due=now()")
        monkeypatch.setattr(simulator, "draw", lambda *_: "W")
        monkeypatch.setattr(push, "enabled", True)
        async with engine.begin() as conn:
            await query(
                conn,
                """INSERT INTO subscriptions(uid,endpoint,keys)
                SELECT id,'https://fcm.googleapis.com/test','{}' FROM users LIMIT 1""",
            )
        monkeypatch.setattr(push, "deliver", lambda row: False)
        await simulator.tick()
        assert await push.dispatch() == 1
        assert await push.dispatch() == 0
        async with engine.connect() as conn:
            assert not (await query(conn, "SELECT * FROM subscriptions")).first()


def test_slow_consumer():
    slow, fast = Client(), Client()
    hub.clients.update((slow, fast))
    try:
        for i in range(140):
            hub.publish({"type": "chat", "message": i})
            assert json.loads(fast.queue.get_nowait()[1])["message"] == i
        assert slow.overflow and not fast.overflow
    finally:
        hub.clients.clear()


@pytest.mark.asyncio
async def test_contract(client):
    health = await client.get("/api/health")
    assert health.status_code == 200 and health.json() == {"status": "ok"}
    response = await client.get("/api/wrong")
    assert response.status_code == 404 and response.json()["detail"]
    m = (await client.get("/api/matches")).json()[0]
    assert sorted(m["battingOrder"]) == ["Bengaluru Bulls", "Mumbai Waves"]
    snapshot = (await client.get("/api/matches/demo/snapshot")).json()
    assert snapshot["battingOrder"] == m["battingOrder"]
    seq = m["lastSeq"]
    assert (await client.get(f"/api/matches/demo/balls?since={seq}")).json() == {
        "balls": []
    }
    rows = (await client.get("/api/matches/demo/balls?since=0")).json()["balls"]
    assert [b["seq"] for b in rows] == list(range(1, seq + 1))
    await audit()


@pytest.mark.asyncio
async def test_draw_edge():
    s = initial()
    for x in ["0"] * 119 + ["4"] + ["1", "1", "1", "1", "wd"]:
        s, b = advance(s, x)
    assert b["ended"] and not b["complete"] and s["result"]
    assert facts(s, "What is the required rate?").endswith(s["result"])
    assert "No completed overs" in facts(s, "Highest over")
    assert facts(s, "who will win") is None


@pytest.mark.asyncio
async def test_rollover(client, monkeypatch):
    # Force an all-out on both sides, including a void over, through the real transaction.
    path = "/api/matches/demo"
    user = (
        await existing_fan(
            client,
            json=dict(
                name="Cycle", email="roll@example.test", password="cycle-test-only"
            ),
        )
    ).json()
    auth = {"Authorization": "Bearer " + user["token"]}

    async def play(outcome):
        monkeypatch.setattr(
            simulator,
            "draw",
            lambda s, _: "0" if s["cards"][-1]["freeHit"] else outcome,
        )
        async with engine.begin() as conn:
            await query(conn, "UPDATE matches SET due=now()")
        await simulator.tick()

    async def state():
        return (await client.get("/api/matches")).json()[0]

    async def pick(target):
        return (
            await client.post(
                path + "/predictions", headers=auth, json=dict(**target, bucket="0-5")
            )
        ).status_code

    monkeypatch.setattr(ai, "ready", lambda kind: kind == "summary")
    start = await state()
    if not start["result"]:
        for _ in range(24):
            await play("W")
            if (await state())["result"]:
                break
    from app.db import seed

    final = await state()
    assert final["result"]
    upcoming = final["upcoming"]
    await asyncio.gather(seed(2.5), seed(2.5))
    assert (await state())["upcoming"] == upcoming
    # Two simulator contenders for one due delivery still produce one sequence.
    monkeypatch.setattr(simulator, "draw", lambda *_: "0")
    async with engine.begin() as conn:
        await query(conn, "UPDATE matches SET due=now()")
    await asyncio.gather(simulator.tick(), simulator.tick())
    first = await state()
    assert first["toss"] == upcoming and first["lastSeq"] == final["lastSeq"] + 1
    assert first["battingOrder"] == upcoming["order"]
    assert first["cards"][0]["active"] == upcoming["openers"]
    assert first["cards"][0]["bowler"] == upcoming["opener"]
    assert first["cycle"] == start["cycle"] + 1
    target = first["window"]
    assert await pick(target) == 200
    for _ in range(5):
        await play("W")
    await play("wd")
    assert await pick(target) == 409
    for _ in range(5):
        await play("W")
    record = (await client.get(path + "/predictions", headers=auth)).json()
    assert record["picks"][0]["status"] == "void" and not record["leaderboard"]
    for _ in range(10):
        await play("W")
    await play("0")
    assert await pick(dict(**target, cycle=first["cycle"])) == 409
    assert await pick(target) == 200
    await audit()
    async with engine.begin() as conn:
        matches = (
            await query(conn, "SELECT fallback FROM jobs WHERE kind='match_summary'")
        ).all()
        assert matches and all(m.fallback for m in matches)

    async def grounded(kind, system, data):
        assert kind == "summary"
        return data["allowed"][0]

    monkeypatch.setattr(ai, "generate", grounded)
    assert await ai.process(["summary"])
    async with engine.connect() as conn:
        summary = (
            (
                await query(
                    conn,
                    "SELECT result FROM jobs WHERE kind='summary' AND status='done'",
                )
            )
            .one()
            .result
        )
    assert "finished" in summary and "Highest score" in summary and "over" in summary
    # Earlier innings can still have eligible summaries in this shared test
    # schema. Finish them with the mock and verify none leak into the new cycle.
    for _ in range(4):
        if not await ai.process(["summary"]):
            break
    else:
        pytest.fail("unexpected summary backlog after rollover")
    assert not (await client.get(path + "/summaries")).json()["summaries"]


@pytest.mark.asyncio
async def test_interrupted_lease(monkeypatch):
    monkeypatch.setattr(ai, "mode", "all")
    monkeypatch.setattr(ai, "ready", lambda k: k == "commentary")
    monkeypatch.setattr(simulator, "draw", lambda *_: "1")
    async with engine.begin() as conn:
        await query(conn, "UPDATE matches SET due=now()")
    await simulator.tick()
    claimed = asyncio.Event()

    async def interrupt(*args):
        claimed.set()
        await asyncio.sleep(20)

    monkeypatch.setattr(ai, "generate", interrupt)
    task = asyncio.create_task(ai.process(["commentary"]))
    await asyncio.wait_for(claimed.wait(), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not await ai.process(["commentary"])
    async with engine.begin() as conn:
        row = (
            await query(
                conn,
                "UPDATE jobs SET due=now()-interval '1 second' WHERE status='running' RETURNING seq",
            )
        ).one()

    async def recover(*args):
        return "X picks up a single off Y."

    monkeypatch.setattr(ai, "generate", recover)
    results = await asyncio.gather(
        ai.process(["commentary"]), ai.process(["commentary"])
    )
    assert sorted(results) == [False, True]
    async with engine.connect() as conn:
        job = (
            await query(
                conn,
                "SELECT * FROM jobs WHERE kind='commentary' AND seq=:seq",
                seq=row.seq,
            )
        ).one()
        assert job.attempts == 2 and job.status == "done" and job.result != job.fallback
        assert "picks up a single" in job.result
