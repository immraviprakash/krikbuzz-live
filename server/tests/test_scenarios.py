"""Integration cases use conftest's disposable database and no external transports."""

import asyncio
import json
import time

import pytest
from accounts import existing_fan

from app import ai, analysis, simulator
from app.db import engine, query, match, history
from app.realtime import hub, Client

path = "/api/matches/demo"


async def play(monkeypatch, outcome):
    monkeypatch.setattr(simulator, "draw", lambda *_: outcome)
    async with engine.begin() as conn:
        await query(conn, "UPDATE matches SET due=now() WHERE id='demo'")
    await simulator.tick()
    async with engine.connect() as conn:
        return await match(conn)


async def fresh(monkeypatch):
    # Reach a fresh cycle without resetting any rows.
    for _ in range(25):
        async with engine.connect() as conn:
            m = await match(conn)
        if m.state["result"]:
            break
        await play(monkeypatch, "0" if m.state["cards"][-1]["freeHit"] else "W")
    first = await play(monkeypatch, "4")
    assert first.state["cards"][0]["runs"] == 4
    return first


async def account(client, tag):
    r = await existing_fan(client, json={
            "name": "Fan",
            "email": tag + "@example.test",
            "password": "test-account-only",
        },
    )
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.mark.asyncio
async def test_slow_provider_transitions_and_deadline(client, monkeypatch):
    user = await account(client, "delayed")
    first = await fresh(monkeypatch)
    for _ in range(9):
        await play(monkeypatch, "W")
    monkeypatch.setattr(ai, "ready", lambda k: k == "commentary")
    final = await play(monkeypatch, "W")
    assert final.state["cards"][0]["ended"]
    monkeypatch.setattr(ai, "ready", lambda k: False)
    started = asyncio.Event()

    async def slow(*args):
        started.set()
        await asyncio.sleep(10)
        return "X is bowled by Y."

    monkeypatch.setattr(ai, "generate", slow)
    viewer = Client()
    hub.clients.add(viewer)
    start = time.monotonic()
    task = asyncio.create_task(ai.process(["commentary"]))
    await asyncio.wait_for(started.wait(), 2)
    pick = {"cycle": first.state["cycle"], "innings": 2, "over": 1, "bucket": "0-5"}
    try:
        assert (
            await client.post(path + "/predictions", headers=user, json=pick)
        ).status_code == 200
        monkeypatch.setattr(simulator, "draw", lambda *_: "1")
        gaps = []
        commits = []
        sends = []
        for _ in range(3):
            await asyncio.sleep(await simulator.tick())
            await simulator.tick()
            gaps.append(time.monotonic() - start)
            commits.append(simulator.metrics["commit"])
            sends.append(simulator.metrics["publish"])
        assert not task.done() and all(b - a < 3 for a, b in zip([0] + gaps, gaps))
        assert (
            await client.post(path + "/predictions", headers=user, json=pick)
        ).status_code == 409
        for _ in range(3):
            await play(monkeypatch, "0")
        leaderboard = (await client.get(path + "/leaderboard")).json()
        assert leaderboard["leaderboard"][0]["points"] == 10
        closed = await play(monkeypatch, "4")
        assert closed.state["result"]
        recap = (await client.get(path + "/summaries")).json()
        assert (
            len(recap["summaries"]) == 2
            and closed.state["result"] in recap["latest"]["text"]
        )
        new = await play(monkeypatch, "2")
        assert await task
        assert new.state["cycle"] == first.state["cycle"] + 1
        items = [
            json.loads(viewer.queue.get_nowait()[1])
            for _ in range(viewer.queue.qsize())
        ]
        updates = [item for item in items if item["type"] == "commentary"]
        assert len(updates) == 1 and updates[0]["seq"] == final.seq
        assert (
            updates[0]["commentStatus"] == "ai" and "is bowled by" in updates[0]["text"]
        )
        assert (
            updates[0]["cycle"] == first.state["cycle"] and updates[0]["innings"] == 1
        )
        assert (await history(final.seq - 1, final.seq))[0]["comment"] == updates[0][
            "text"
        ]
        assert (await history(new.seq - 1, new.seq))[0][
            "commentStatus"
        ] == "deterministic"
        previous = (await client.get(path + "/summaries")).json()
        assert previous["latest"] == recap["latest"] and not previous["summaries"]
        print(
            "mock elapsed",
            time.monotonic() - start,
            "ticks",
            gaps,
            "max commit/publish",
            max(commits),
            max(sends),
        )
    finally:
        hub.clients.discard(viewer)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_ask_isolation_concurrency_and_outage(client, monkeypatch):
    await fresh(monkeypatch)
    m = await play(monkeypatch, "1")
    a = await account(client, "askfan")
    b = await account(client, "otherfan")

    async def ask(user, q, context=None):
        return await client.post(
            path + "/ask", headers=user, json={"question": q, "context": context}
        )

    leader = (await ask(a, "Who is the top scorer?")).json()
    assert leader["source"]["seq"] == m.seq
    token = leader["context"]
    assert token
    q = "How many balls has he faced?"
    top=max(m.state["cards"][0]["bat"].items(), key=lambda item:item[1]["r"])[0]
    assert top in leader["answer"]
    assert top in (await ask(a, q, token)).json()["answer"]
    assert "Which player" in (await ask(b, q, token)).json()["answer"]
    calls = []

    async def delay(kind, system, data):
        calls.append(kind)
        await asyncio.sleep(0.15)
        return "1"

    monkeypatch.setattr(ai, "generate", delay)
    monkeypatch.setattr(ai, "ready", lambda k: k == "ask")
    results = await asyncio.gather(
        ask(a, "match summary"), ask(b, "match summary"), ask(a, "wickets")
    )
    assert calls == ["ask"] and all(r.json()["source"]["seq"] == m.seq for r in results)
    assert (
        results[0].json()["mode"] == "ai"
        and results[-1].json()["mode"] == "deterministic"
    )

    async def unavailable(*_):
        raise ai.Unavailable()

    monkeypatch.setattr(ai, "generate", unavailable)
    await play(monkeypatch, "0")
    assert (await ask(a, "match summary")).json()["mode"] == "unavailable"
    assert (
        await client.post(path + "/chat", headers=a, json={"text": "might get nasty"})
    ).status_code == 503
    assert (
        await client.post(path + "/chat", headers=a, json={"text": "Great over!"})
    ).status_code == 200
    batch = await asyncio.gather(*(ask(a, "wickets") for _ in range(10)))
    assert sorted(r.status_code for r in batch) == [200] * 7 + [429] * 3
    await analysis.shutdown()
