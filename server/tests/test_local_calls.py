"""Ball binding, cache isolation, failure paths and durable one-shot delivery."""

import asyncio
from contextlib import asynccontextmanager
import json
from datetime import datetime, timezone
from random import Random
from unittest.mock import AsyncMock

import pytest
from app import ai, db
from app.db import engine, history, match, query
from app.domain import cricket, reaction
from app.domain.commentator import provenance
from app.domain.squads import toss
from app.cpu_calls import LocalCalls


def ball(code):
    now = datetime.now(timezone.utc)
    start = cricket.start(toss(1, now, now, Random(42)))
    _, event = cricket.advance(start, code)
    return dict(event, seq=1)


@pytest.mark.parametrize(
    "code,kind",
    [
        ("0", "dot"),
        ("1", "single"),
        ("2", "two"),
        ("3", "three"),
        ("4", "four"),
        ("6", "six"),
        ("W", "wicket"),
        ("wd", "wide"),
        ("nb", "no-ball"),
        ("b1", "bye"),
        ("lb1", "leg bye"),
        ("nbb1", "extras"),
        ("nb4", "four"),
        ("wd:st", "wicket"),
        ("nb:roS", "wicket"),
        ("1:roN", "wicket"),
    ],
)
def test_ball_only(code, kind):
    event = ball(code)
    assert reaction.category(event) == kind
    payload = reaction.request(event)
    assert event["bowler"] not in str(payload) and event["striker"] not in str(payload)
    for unsafe in [
        "The batter hits a splendid six to long on.",
        "He lost 20 runs.",
        "An amazing catch!",
        "Mike hits a six!",
        "The striker takes a handy run.\nSix!",
    ]:
        assert not reaction.bind(event, unsafe)
    if event["wicket"]:
        line = reaction.bind(event, "The fielding side claims a big wicket!")
        assert event["dismissal"]["kind"] in line
        assert event["dismissal"]["batter"] in line
    if kind != "six":
        assert not reaction.bind(event, "The batter hits a splendid six!")


@pytest.mark.asyncio
async def test_cache_is_rebound_and_never_crosses_innings():
    worker = LocalCalls()
    worker.decode = AsyncMock(
        side_effect=[
            "A fine six for the batting side!",
            "bad",
            "The striker takes a handy run.",
            TimeoutError(),
            TimeoutError(),
            TimeoutError(),
        ]
    )
    six = ball("6")
    assert (await worker.call(six, 2))[1] == "done"
    assert (await worker.call(six, 2))[1] == "failed"  # no immediate repeat
    assert (await worker.call(ball("1"), 2))[1] == "done"
    line, status = await worker.call(dict(ball("nb6"), striker="New batter"), 2)
    assert status == "cached" and "New batter" in line and "no-ball" in line
    assert (await worker.call(dict(six, innings=2), 2))[1] == "failed"
    assert (await worker.call(dict(six, cycle=2), 2))[1] == "failed"
    assert [provenance(s) for s in ("done", "batched", "cached", "failed")] == [
        "AI_FRESH",
        "AI_BATCHED",
        "AI_CACHED",
        "DETERMINISTIC",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("direct", [False, True])
async def test_isolated_local_claim_and_replay(monkeypatch, direct):
    calls = []
    updates = []
    monkeypatch.setattr(ai, "local", not direct)
    monkeypatch.setattr(ai, "direct", direct)
    monkeypatch.setattr(ai.config, "granite_window", -1)

    async def remote(kind, prompt, payload):
        assert kind == "commentary" and payload["reaction"] == "single"
        await decode(event)
        await query(conn, "UPDATE matches SET seq=seq+1 WHERE id='demo'")
        return "A handy single!"

    monkeypatch.setattr(ai, "generate", remote)
    monkeypatch.setattr(ai, "decoder", LocalCalls())
    monkeypatch.setattr(ai.hub, "publish", updates.append)
    # Keep the synthetic head in a transaction that never touches other tests.
    async with engine.connect() as conn:

        @asynccontextmanager
        async def reuse():
            yield conn

        class Isolated:
            begin = connect = staticmethod(reuse)

        monkeypatch.setattr(ai, "engine", Isolated())
        monkeypatch.setattr(db, "engine", Isolated())
        current = await match(conn)
        event = dict(ball("1"), cycle=current.state["cycle"], seq=current.seq + 1)
        await query(
            conn,
            """INSERT INTO deliveries
            SELECT 'demo',:seq,id,1,:e,now() FROM cycles WHERE number=:n AND match='demo'""",
            seq=event["seq"],
            e=json.dumps(event),
            n=event["cycle"],
        )
        await query(
            conn, "UPDATE matches SET seq=:seq WHERE id='demo'", seq=event["seq"]
        )
        await ai.enqueue(conn, event, "commentary", ["Verified fallback"])

        async def decode(b):
            calls.append(b["seq"])
            assert not await ai.process(["commentary"], one_shot=True)
            await asyncio.sleep(0.025)
            return "The striker takes a handy run."

        monkeypatch.setattr(ai.decoder, "decode", decode)
        assert not await ai.process(["commentary"])
        assert await ai.process(["commentary"], one_shot=True)
        assert calls == [event["seq"]]
        (item,) = await history(current.seq, event["seq"])
        assert (
            updates[0]["seq"] == item["seq"] and updates[0]["text"] == item["comment"]
        )
        assert item["commentStatus"] == "ai"


@pytest.mark.parametrize(
    "code,valid",
    [
        ("0", "A tidy dot ball!"),
        ("1", "Precious single!"),
        ("2", "That's a handy couple!"),
        ("W", "A big wicket!"),
        ("wd", "Costly wide!"),
        ("nb", "What a poor no-ball!"),
        ("wd:st", "A welcome wicket!"),
        ("nb4", "What a superb four!"),
        ("6", "A fine six!"),
        ("1:roN", "That's a valuable wicket!"),
    ],
)
def test_granite_binding(code, valid):
    from app.domain import granite

    event = ball(code)
    assert valid in granite.bind(event, valid)
    for lie in (
        "A terrific four to cover!",
        "Smith scores 100",
        "A useful wicket at 12/2",
        valid + " Six!",
    ):
        assert not granite.bind(event, lie)
    assert not granite.bind(
        event, "A terrific six!" if code != "6" else "A welcome wicket!"
    )


def test_granite_fence(monkeypatch):
    for start, seq, expected in [
        (100, 100, False),
        (100, 101, True),
        (100, 150, True),
        (100, 151, False),
        (0, 1, False),
        (-1, 151, True),
    ]:
        monkeypatch.setattr(ai.config, "granite_window", start)
        assert ai.config.granite_eligible(seq) is expected
