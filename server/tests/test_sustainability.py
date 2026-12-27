"""Fixed workloads and in-memory responses. No provider transport or live clock acceleration."""

import asyncio
import json
import random
from statistics import mean, quantiles
from types import SimpleNamespace

import pytest
from accounts import existing_fan

from app import ai, ai_config as cfg, providers, simulator
from app.ai_quota import neurons, cloudflare_share
from app.domain import commentator, cricket, intelligence


MOCK_CALLS = {
    "dot ball": "Y delivers a dot ball to X.",
    "one run": "X picks up a single off Y.",
    "two runs": "X takes two off Y.",
    "three runs": "X scores three runs off Y.",
    "four": "X hits a four off Y!",
    "six": "X hits Y for six.",
    "bowled": "Y bowls X.",
    "wide": "Y bowls a wide to X.",
    "no-ball": "Y delivers a no-ball to X.",
    "four off a no-ball": "X scores four off a no-ball from Y.",
}


@pytest.mark.parametrize(
    "bad",
    [
        "1",
        "X drives Y through cover for four.",
        "X takes two off Y.",
        "Y takes one off X.",
        "X scores one off Y. Fifty!",
        "X takes one off Y\nNew record.",
        "Kale takes one off Y.",
        "X picks up a single off Y in over 9.",
        "X hits a six off Y.",
    ],
)
def test_refuse_unsupported_call(bad):
    assert not commentator.valid(bad, "one run")


@pytest.mark.asyncio
async def test_day(monkeypatch):
    # A capacity projection, not a sample from the model or its tokenizer.
    # Measure worst-case reservation separately from assumed reported usage.
    assert simulator.period == 2.5
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "0" * 32)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "offline")
    route = providers.Route("cloudflare", cfg.GRANITE, None)
    rng = random.Random(23)
    state, recent, delays = cricket.initial(), [], []
    headroom = cloudflare_share(8000 * 10**6, False)
    reserved, admitted, usage = 0, 0, 0
    larger_usage, larger_count = 0, 0
    count = 0

    async def mock(kind, prompt, data):
        nonlocal count, reserved, admitted, usage
        nonlocal larger_usage, larger_count
        count += 1
        assert kind == "commentary" and data["seq"] == count and "allowed" not in data
        *_, inp, out = providers.request(route, kind, prompt, data)
        maximum = neurons(cfg.GRANITE, inp, out)
        if reserved + maximum <= headroom:
            reserved += maximum
            admitted += 1
        if larger_usage + maximum <= headroom:
            larger_usage += neurons(cfg.GRANITE, 80, 12)
            larger_count += 1
        assert usage + maximum <= headroom
        usage += neurons(cfg.GRANITE, 64, 9)
        return MOCK_CALLS[data["outcome"]]

    monkeypatch.setattr(ai, "generate", mock)
    available = 0
    for seq in range(1, 34561):
        state, event = cricket.advance(state, cricket.draw(state, rng))
        event["seq"] = seq
        options = intelligence.commentary(event, recent)
        job = SimpleNamespace(
            kind="commentary", seq=seq, event=event, candidates=options
        )
        text = await ai.enrich(job)
        assert event["bowler"] in text and event["striker"] in text
        assert not commentator.valid(
            MOCK_CALLS["one run"] if event["outcome"] != "1" else MOCK_CALLS["six"],
            commentator.payload(event)["outcome"],
        )
        recent = recent[-11:] + [event]
        arrival = (seq - 1) * simulator.period
        # Conservative single worker, random residual polling delay and mock service time.
        available = max(available, arrival + rng.uniform(0, 0.45)) + rng.uniform(
            0.35, 1.35
        )
        delays.append(available - arrival)
    assert count == 34560 and max(delays) < simulator.period
    assert 0 < admitted < count
    assert admitted < larger_count < count
    review = 720 * neurons(cfg.CLEF, 120, 0)
    assert review < cloudflare_share(8000 * 10**6, True)
    print(
        "offline day",
        count,
        "cycles",
        state["cycle"],
        "mock max outstanding 1, backlog 0",
        "latency mean/p95",
        mean(delays),
        quantiles(delays, n=100)[94],
        "projected Neurons",
        usage / 1e6,
        review / 1e6,
        "without reported usage admitted",
        admitted,
        "fallback",
        count - admitted,
        "larger 80/12 token calls admitted",
        larger_count,
        "fallback",
        count - larger_count,
    )


@pytest.mark.asyncio
async def test_expiry_and_bad_generation_preserve_verified_fallback(monkeypatch):
    from app.db import engine, history, match, query

    monkeypatch.setattr(ai, "mode", "all")
    monkeypatch.setattr(ai, "ready", lambda k: k == "commentary")
    monkeypatch.setattr(simulator, "draw", lambda *_: "1")
    calls = []

    async def wrong(kind, prompt, data):
        calls.append(data["seq"])
        return "X hits Y for six."

    monkeypatch.setattr(ai, "generate", wrong)
    for _ in range(2):
        async with engine.begin() as c:
            await query(c, "UPDATE matches SET due=now() WHERE id='demo'")
        await simulator.tick()
    async with engine.begin() as c:
        latest = (await match(c)).seq
        await query(
            c,
            "UPDATE jobs SET deadline=now()-interval '1 second' WHERE kind='commentary' AND seq=:s",
            s=latest - 1,
        )
    await ai.reconcile()
    assert await ai.process(["commentary"])
    assert not await ai.process(["commentary"])
    assert calls == [latest]
    rows = await history(latest - 2, latest)
    assert [r["commentStatus"] for r in rows] == ["deterministic", "unavailable"]
    assert all(r["striker"] in r["comment"] and "six" not in r["comment"] for r in rows)


@pytest.mark.asyncio
async def test_three_features_while_socket_scores(monkeypatch, client):
    from app.db import engine, match, query, history
    from app.realtime import hub

    async with engine.begin() as c:
        await query(c, "UPDATE matches SET due=now() WHERE id='demo'")
        cursor = (await match(c)).seq
    auth = await existing_fan(client, json={
            "email": "combined@example.test",
            "name": "Test Fan",
            "password": "offline-only-123",
        },
    )
    headers = {"Authorization": "Bearer " + auth.json()["token"]}
    monkeypatch.setattr(ai, "mode", "all")
    monkeypatch.setattr(
        ai, "ready", lambda kind: kind in ("commentary", "moderation", "ask")
    )
    monkeypatch.setattr(simulator, "draw", lambda *_: "1")
    arrived, release = set(), asyncio.Event()

    async def hold(kind, prompt, data):
        arrived.add(kind)
        await release.wait()
        return {"ask": "1", "moderation": "allow", "commentary": MOCK_CALLS["one run"]}[
            kind
        ]

    monkeypatch.setattr(ai, "generate", hold)

    class Socket:
        query_params = {"ready": "1"}
        events = asyncio.Queue()

        async def accept(self):
            pass

        async def receive(self):
            await asyncio.Future()

        async def send_text(self, value):
            await self.send_json(json.loads(value))

        async def send_json(self, value):
            self.events.put_nowait(value)

    socket = Socket()
    connection = asyncio.create_task(hub.connect(socket, cursor))
    tasks = []
    try:
        assert (await asyncio.wait_for(socket.events.get(), 2))["type"] == "ready"
        await simulator.tick()
        first = await asyncio.wait_for(socket.events.get(), 1)
        assert (
            first["seq"] == cursor + 1
            and first["commentStatus"] == "pending"
            and first["comment"]
        )
        base = "/api/matches/demo/"
        tasks = [
            asyncio.create_task(ai.process(["commentary"])),
            asyncio.create_task(
                client.post(
                    base + "ask", headers=headers, json={"question": "match summary"}
                )
            ),
            asyncio.create_task(
                client.post(
                    base + "chat",
                    headers=headers,
                    json={"text": "The openers look ready for this chase"},
                )
            ),
        ]
        async with asyncio.timeout(1.5):
            while len(arrived) < 3:
                await asyncio.sleep(0.01)
        assert not await ai.process(["commentary"])
        monkeypatch.setattr(ai, "ready", lambda _: False)
        await asyncio.sleep(await simulator.tick())
        await simulator.tick()
        async with asyncio.timeout(1):
            while (second := await socket.events.get())["type"] != "ball":
                pass
        assert second["seq"] == cursor + 2 and all(not t.done() for t in tasks)
        assert simulator.metrics["delay"] < 1
        release.set()
        processed, answer, chat = await asyncio.gather(*tasks)
        assert processed and answer.status_code == chat.status_code == 200
        rows = await history(cursor, cursor + 2)
        assert (
            rows[0]["commentStatus"] == "ai"
            and rows[1]["commentStatus"] == "deterministic"
        )
        assert "picks up a single" in rows[0]["comment"]
        print(
            "mixed features, socket sequence",
            cursor + 1,
            cursor + 2,
            "publish delay",
            simulator.metrics["delay"],
        )
    finally:
        release.set()
        connection.cancel()
        await asyncio.gather(connection, *tasks, return_exceptions=True)
