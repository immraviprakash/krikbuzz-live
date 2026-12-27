"""Synthetic provider replies, real job leases in conftest's disposable schema."""

import asyncio
import random
from types import SimpleNamespace

import httpx
import pytest

from app import ai, ai_config, providers, simulator
from app.db import engine, history, match, query
from app.domain import commentator, cricket


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [2, 4, 6])
async def test_seeded_batch_faults(monkeypatch, size):
    """Same corrupted source positions across sizes. Retry only rejected rows."""
    replies = {
        "dot ball": "Y delivers a dot ball to X.",
        "one run": "X takes one off Y.",
        "two runs": "X takes two off Y.",
        "three runs": "X scores three runs off Y.",
        "four": "X hits Y for four.",
        "six": "X hits Y for six.",
        "wide": "Y bowls a wide to X.",
        "no-ball": "Y bowls a no-ball to X.",
        "four off a no-ball": "X scores four off a no-ball from Y.",
        "bowled": "Y bowls X.",
    }
    rng = random.Random(231)
    group, state = [], cricket.initial()
    calls = repairs = damaged = accepted = 0

    async def respond(kind, prompt, data):
        nonlocal calls
        calls += 1
        if "items" not in data:
            return replies[data["outcome"]]
        lines = []
        for (key, value), job in zip(data["items"].items(), group, strict=True):
            defect = job.seq % 50 if inject else 0
            line = replies[value]
            if defect == 1:
                continue
            if defect == 2:
                lines.append(f"{key} {line}")
            if defect == 4:
                line = replies["four" if value == "six" else "six"]
            lines.append(f"{key} {line}")
        return "\n".join(reversed(lines))

    monkeypatch.setattr(ai, "generate", respond)
    for seq in range(1, 2401):
        state, event = cricket.advance(state, cricket.draw(state, rng))
        event["seq"] = seq
        group.append(
            SimpleNamespace(seq=seq, event=event, kind="commentary", candidates=[])
        )
        if len(group) < size and not event["ended"] and seq != 2400:
            continue
        inject = len(group) > 1
        expected = {}
        for job in group:
            ball = job.event
            text = replies[commentator.payload(ball)["outcome"]]
            expected[job.seq] = text.replace("X", ball["striker"]).replace(
                "Y", ball["bowler"]
            )
        lines = await ai.generate_lines(group)
        missed = [j for j in group if inject and j.seq % 50 in (1, 2, 4)]
        assert set(lines) == expected.keys() - {j.seq for j in missed}
        if missed:
            repairs += 1
            damaged += len(missed)
            group, inject = missed, False
            lines.update(await ai.generate_lines(group))
        assert lines == expected
        accepted += len(lines)
        group = []
    assert accepted == 2400 and damaged == 144
    assert 0 < repairs <= damaged
    assert calls < 2400
    print(
        "mock size/initial calls/damaged lines/repair calls/accepted",
        size,
        calls - repairs,
        damaged,
        repairs,
        accepted,
    )


def test_keys_and_independent_grounding():
    items = {"A": "one run", "B": "four", "C": "six", "D": "wide"}
    parse = commentator.parse_batch
    text = "D Y bowls a wide to X.\nB X hits Y for four.\nA X takes one off Y."
    assert parse(text, items) == {
        "A": "X takes one off Y.",
        "B": "X hits Y for four.",
        "D": "Y bowls a wide to X.",
    }
    # Never borrow an adjacent fact, trust invented identifiers or pick
    # between duplicate keys (including an invalid first or last variant).
    text += "\nC X hits Y for four.\nB X scores four off Y.\nZ X hits Y for six."
    text += "\nA X takes two off Y.\nC X hits Y for six."
    assert parse(text, items) == {"D": "Y bowls a wide to X."}
    assert not parse(text * 100, items)
    assert not parse(None, items)
    assert not parse("A X takes one off Y. C X hits Y for six.", items)


def test_compact_wire_reservation(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "1" * 32)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "offline")
    route = providers.Route("cloudflare", ai_config.GRANITE, None)
    state, events = cricket.initial(), []
    for seq, value in enumerate(["1", "2", "4", "6", "wd", "nb4"], 1):
        state, event = cricket.advance(state, value)
        events.append(dict(event, seq=seq))
    single_input = sum(
        providers.request(
            route, "commentary", commentator.PROMPT, commentator.payload(event)
        )[-2]
        for event in events
    )
    data = commentator.batch_payload(events)
    _, _, body, inp, out = providers.request(
        route, "commentary", commentator.BATCH_PROMPT, data
    )
    assert body["messages"][1]["content"] == (
        "A one run\nB two runs\nC four\nD six\nE wide\nF four off a no-ball"
    )
    assert (
        inp
        == len(httpx.Request("POST", "https://mock.invalid", json=body).content) + 256
    )
    assert out == body["max_tokens"] == 108
    assert inp * 4 < single_input
    assert "seq" not in str(data) and "allowed" not in str(data)
    with pytest.raises(ValueError):
        commentator.batch_payload(events * 2)
    print("six deliveries, input reservation singles/batched", single_input, inp)


def test_compact_wire_keeps_identity_local():
    # The claim binds identical outcomes to distinct deliveries. Injected
    # line breaks and keys must never become a second instruction or item.
    one = {"seq": 123456, "outcome": "one run"}
    assert commentator.wire_input(one) == "one run"
    assert one["seq"] == 123456
    items = {"A": "one run", "B": "one run"}
    assert commentator.wire_input({"items": items}) == "A one run\nB one run"
    for invalid in (
        {"outcome": "one run\nB six"},
        {"items": {"A": "one run", "B": "two runs\nC six"}},
        {"items": {"A": "one run", "Z": "six"}},
        {"items": items, **one},
    ):
        with pytest.raises(ValueError):
            commentator.wire_input(invalid)


def test_age_and_innings_boundaries():
    def row(seq, cycle=1, innings=1, age=0, ended=False):
        return SimpleNamespace(
            kind="commentary",
            seq=seq,
            cycle=cycle,
            innings=innings,
            age=age,
            ended=ended,
            attempts=0,
        )

    live = row(5, cycle=2)
    old = row(4, innings=2, age=25, ended=True)
    end = row(3, age=10, ended=True)
    before = row(2, age=12)
    assert ai.select_work([live, old, end, before], True, 1) == [live]
    assert ai.select_work([live, end, before], False, 6) == [before, end]
    assert ai.select_work([old], True, 1) == []
    assert ai.select_work([old], False, 6) == [old]
    assert ai.select_work([live], True, 4) == []
    live.age = 8
    assert ai.select_work([live], True, 4) == [live]
    assert ai.select_work([live], False, 6) == []
    live.age = 14
    assert ai.select_work([live], False, 6) == [live]


async def queue(monkeypatch, values):
    monkeypatch.setattr(ai, "mode", "all")
    monkeypatch.setattr(ai, "ready", lambda kind: kind == "commentary")
    monkeypatch.setattr(ai.presence, "active", lambda: False)
    async with engine.connect() as conn:
        cursor = (await match(conn)).seq
    for value in values:
        monkeypatch.setattr(simulator, "draw", lambda *_, result=value: result)
        async with engine.begin() as conn:
            await query(conn, "UPDATE matches SET due=now() WHERE id='demo'")
        await simulator.tick()
    return cursor


async def make_due(cursor):
    async with engine.begin() as conn:
        await query(
            conn,
            """UPDATE jobs SET due=now()-interval '1 second'
            WHERE match='demo' AND seq>:cursor AND kind='commentary'
            AND status IN ('pending','running')""",
            cursor=cursor,
        )


@pytest.mark.asyncio
async def test_partial_batch_and_one_bounded_retry(monkeypatch):
    cursor = await queue(monkeypatch, ["1", "2", "4", "6", "wd", "0"])
    requests, published = [], []
    monkeypatch.setattr(ai.hub, "publish", published.append)

    async def respond(kind, instruction, data):
        requests.append(data)
        if len(requests) == 1:
            return (
                "F Y delivers a dot ball to X.\nE Y bowls a wide to X.\n"
                "C X hits Y for six.\nB X scores two off Y.\nA X takes one off Y."
            )
        return "A X hits Y for four.\nB X takes two off Y."

    monkeypatch.setattr(ai, "generate", respond)
    assert await ai.process(["commentary"])
    assert [p["seq"] - cursor for p in published] == [1, 2, 5, 6]
    assert not await ai.process(["commentary"])
    await make_due(cursor)
    assert await ai.process(["commentary"])
    await make_due(cursor)
    assert not await ai.process(["commentary"])
    assert len(requests) == 2
    assert requests[1] == {"items": {"A": "four", "B": "six"}}
    assert [p["seq"] - cursor for p in published] == [1, 2, 5, 6, 3, 4]
    rows = await history(cursor, cursor + 6)
    assert [row["commentStatus"] for row in rows] == [
        "ai",
        "ai",
        "ai",
        "unavailable",
        "ai",
        "ai",
    ]
    assert all(
        row["striker"] in row["comment"] and row["bowler"] in row["comment"]
        for row in rows
    )
    assert "four" in rows[2]["comment"] and "six" in rows[3]["comment"]


@pytest.mark.asyncio
async def test_reconnect_and_reclaimed_batch(monkeypatch):
    # Three successive singles guarantee a strike change even across an over.
    cursor = await queue(monkeypatch, ["1", "1", "1"])
    assert not await ai.process(["commentary"])
    monkeypatch.setattr(ai.presence, "active", lambda: True)
    started, release = asyncio.Event(), asyncio.Event()
    requests, published = [], []
    monkeypatch.setattr(ai.hub, "publish", published.append)

    async def respond(kind, instruction, data):
        requests.append(data)
        if len(requests) == 1:
            started.set()
            await release.wait()
            return "A X gets one off Y.\nB X gets one off Y.\nC X gets one off Y."
        return "B X takes one off Y.\nA X takes one off Y.\nC X takes one off Y."

    monkeypatch.setattr(ai, "generate", respond)
    stale = asyncio.create_task(ai.process(["commentary"]))
    try:
        await asyncio.wait_for(started.wait(), 2)
        assert not await ai.process(["commentary"])
        await make_due(cursor)
        await ai.reconcile()
        # A competing scanner has only reached the newest row. Do not split
        # the remaining two into a separate, billable retry or wait on it.
        async with engine.begin() as conn:
            await query(
                conn,
                "SELECT pg_advisory_xact_lock('jobs'::regclass::int, hashtext('demo'))",
            )
            await query(
                conn,
                "SELECT seq FROM jobs WHERE match='demo' AND kind='commentary' AND seq=:seq FOR UPDATE",
                seq=cursor + 3,
            )
            assert not await asyncio.wait_for(ai.process(["commentary"]), 2)
            assert len(requests) == 1
        attempts = await asyncio.gather(*(ai.process(["commentary"]) for _ in range(4)))
        assert sum(attempts) == 1
    finally:
        release.set()
        await stale
    assert len(requests) == 2
    assert [p["seq"] for p in published] == [cursor + 1, cursor + 2, cursor + 3]
    rows = await history(cursor, cursor + 3)
    assert len({row["striker"] for row in rows}) == 2
    assert all(row["striker"] + " takes one" in row["comment"] for row in rows)


@pytest.mark.asyncio
async def test_lifespan_restart_with_interrupted_and_expired_jobs(monkeypatch):
    from app import main

    async def paused_simulator():
        await asyncio.Event().wait()

    started, published = asyncio.Event(), asyncio.Event()
    requests = []

    async def respond(kind, instruction, data):
        requests.append(data)
        if len(requests) == 1:
            started.set()
            await asyncio.Event().wait()
        return "X takes one off Y."

    cursor = await queue(monkeypatch, ["4", "1"])
    async with engine.begin() as conn:
        await query(
            conn,
            """UPDATE jobs SET deadline=now()-interval '1 second'
            WHERE match='demo' AND kind='commentary' AND seq=:seq""",
            seq=cursor + 1,
        )
    monkeypatch.setattr(main, "simulate", paused_simulator)
    monkeypatch.setattr(ai, "generate", respond)
    monkeypatch.setattr(ai.presence, "active", lambda: True)
    monkeypatch.setattr(ai.ai_quota, "batch_size", lambda _: 1)
    monkeypatch.setattr(ai_config, "attempts", 2)
    monkeypatch.setattr(ai.hub, "publish", lambda event: published.set())
    async with main.lifespan(main.app):
        await asyncio.wait_for(started.wait(), 5)
    assert not published.is_set()
    # Advance only the lease in the disposable schema, leaving the job intact.
    await make_due(cursor)
    async with main.lifespan(main.app):
        await asyncio.wait_for(published.wait(), 5)
    assert requests == [{"seq": cursor + 2, "outcome": "one run"}] * 2
    rows = await history(cursor, cursor + 2)
    assert [row["commentStatus"] for row in rows] == ["deterministic", "ai"]
    async with engine.connect() as conn:
        jobs = await query(
            conn,
            """SELECT status, attempts FROM jobs WHERE match='demo'
            AND kind='commentary' AND seq>:cursor ORDER BY seq""",
            cursor=cursor,
        )
        assert [(job.status, job.attempts) for job in jobs] == [
            ("superseded", 0),
            ("done", 2),
        ]
