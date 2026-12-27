"""Authenticated bursts against conftest's disposable schema and simulated providers."""

import asyncio
import time
from collections import Counter, OrderedDict
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app import ai, analysis, auth, chat, simulator
from app.db import engine, match, query
from app.domain.cricket import advance, initial
from app.domain.intelligence import answer, UNSUPPORTED
from app.domain.questions import needs_history


async def fans(count=50):
    async with engine.begin() as conn:
        users = list(
            await query(
                conn,
                """INSERT INTO users(name,email,digest)
               SELECT 'Fan', :prefix || n || '@example.test', 'unused'
               FROM generate_series(1,CAST(:count AS integer)) n RETURNING id,version""",
                prefix=uuid4().hex,
                count=count,
            )
        )
    return {
        u.id: {"Authorization": "Bearer " + auth.issue(u, "access", 600)} for u in users
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(("shared", "slots"), [(True, 32), (False, 32), (False, 2)])
async def test_250_chat(client, monkeypatch, shared, slots):
    users = await fans()
    calls = []
    capacity = asyncio.Semaphore(slots)

    async def provider(kind, system, data):
        assert kind == "moderation"
        async with capacity:
            calls.append(data["text"])
            await asyncio.sleep(0.05)
            return "allow"

    monkeypatch.setattr(ai, "generate", provider)
    monkeypatch.setattr(chat, "_verdicts", OrderedDict())
    url = "/api/matches/demo/chat"
    start = time.monotonic()
    responses = await asyncio.gather(
        *(
            client.post(
                url,
                headers=headers,
                json={
                    "text": f"What about this appeal {n} for {0 if shared else uid}?"
                },
            )
            for uid, headers in users.items()
            for n in range(5)
        )
    )
    seconds = time.monotonic() - start
    status = Counter(r.status_code for r in responses)
    print(
        "Chat 250",
        "shared" if shared else "unique",
        slots,
        seconds,
        status,
        "provider calls",
        len(calls),
    )
    assert status == {200: 250}
    assert len({r.json()["id"] for r in responses}) == 250
    assert len(calls) == (5 if shared else 250)
    assert not chat._pending
    extra = await asyncio.gather(
        *(
            client.post(url, headers=headers, json={"text": "Great shot!"})
            for headers in users.values()
        )
    )
    assert all(r.status_code == 429 for r in extra)


@pytest.mark.asyncio
async def test_mixed_chat_burst(client, monkeypatch):
    users = await fans()
    calls = Counter()
    approved = ["Great shot!", "क्या छक्का मारा।", "Shandaar catch!"]
    rejected = ["іdіоt", "ब ह न चो द", "m@dar-ch0d"]

    async def provider(kind, system, data):
        assert kind == "moderation"
        text = data["text"]
        calls[text] += 1
        if text.startswith("Close call"):
            await asyncio.sleep(0.03)
            return "allow"
        if text.startswith("That one"):
            await asyncio.sleep(0.08)
            return "block"
        if int(text.split()[-1]) % 2:
            raise ai.Unavailable(3600, "hourly_quota")
        raise TimeoutError()

    publish = Mock()
    monkeypatch.setattr(chat, "hub", SimpleNamespace(publish=publish))
    monkeypatch.setattr(ai, "generate", provider)
    monkeypatch.setattr(chat, "_verdicts", OrderedDict())
    texts = [
        (uid, text, status)
        for uid in users
        for text, status in [
            (approved[uid % 3], 200),
            (rejected[uid % 3], 422),
            (f"Close call {uid}", 200),
            ("That one crosses the line", 422),
            (f"Should that count {uid}", 503),
        ]
    ]
    responses = await asyncio.gather(
        *(
            client.post(
                "/api/matches/demo/chat", headers=users[uid], json={"text": text}
            )
            for uid, text, _ in texts
        )
    )
    result = [r.status_code for r in responses]
    print("Mixed chat 250", Counter(result), "provider calls", calls.total())
    assert result == [expected for _, _, expected in texts]
    assert calls.total() == 101 and calls["That one crosses the line"] == 1
    assert not chat._pending and not chat._waiting and not chat._fan_locks
    async with engine.connect() as conn:
        rows = list(
            await query(
                conn,
                "SELECT id,uid,body FROM chat WHERE uid=ANY(CAST(:ids AS bigint[])) ORDER BY id",
                ids=list(users),
            )
        )
    assert [(row.uid, row.body) for row in rows] == [
        (call.args[0]["message"]["uid"], call.args[0]["message"]["text"])
        for call in publish.call_args_list
    ]
    assert [row.id for row in rows] == sorted(
        r.json()["id"] for r in responses if r.status_code == 200
    )
    assert {(row.uid, row.body) for row in rows} == {
        (uid, text) for uid, text, status in texts if status == 200
    }


@pytest.mark.asyncio
async def test_review_capacity_and_fairness(monkeypatch):
    gate = asyncio.Event()
    active = []

    async def wait(text):
        active.append(text.split()[0])
        await gate.wait()
        return True

    monkeypatch.setattr(ai, "moderate", wait)
    monkeypatch.setattr(chat, "_verdicts", OrderedDict())
    batch = [
        asyncio.create_task(chat._review(f"{uid} review {n}", uid))
        for uid in range(50)
        for n in range(5)
    ]
    await asyncio.sleep(0)
    try:
        assert len(chat._pending) == 250
        assert len(active) == len(set(active)) == 32
        with pytest.raises(ai.Unavailable):
            await chat._review("Busy", 51)
    finally:
        gate.set()
        assert all(await asyncio.gather(*batch))
    assert not chat._pending and not chat._waiting and not chat._fan_locks


@pytest.mark.asyncio
async def test_message_key_takes_precedence_over_recent_body(client, monkeypatch):
    headers = next(iter((await fans(1)).values()))
    publish = Mock()
    monkeypatch.setattr(chat, "hub", SimpleNamespace(publish=publish))
    key = str(uuid4())

    async def post(text, request_id):
        return await client.post(
            "/api/matches/demo/chat",
            headers=headers,
            json={"text": text, "requestId": request_id},
        )

    first = await post("Nice bowling", key)
    second = await post("Great over", str(uuid4()))
    assert first.status_code == second.status_code == 200
    assert (await post("Great over", key)).status_code == 409
    assert (await post("Nice bowling", key)).json() == first.json()
    assert publish.call_count == 2


@pytest.mark.asyncio
async def test_stored_history_projection(monkeypatch):
    # Exercise the actual PostgreSQL projection without changing simulator time.
    await analysis.shutdown()
    async with engine.connect() as conn:
        source = await match(conn)
    if not source.seq:
        monkeypatch.setattr(simulator, "draw", lambda *_: "4")
        await simulator.tick()
        async with engine.connect() as conn:
            source = await match(conn)
    async with engine.connect() as conn:
        event = (
            (
                await query(
                    conn,
                    "SELECT event FROM deliveries WHERE match='demo' AND seq=:seq",
                    seq=source.seq,
                )
            )
            .one()
            .event
        )
    try:
        rows = await analysis._deliveries(
            (event["cycle"], event["innings"], source.seq)
        )
        assert rows[-1] == {
            k: event.get(k)
            for k in (
                "cycle",
                "innings",
                "over",
                "ballInOver",
                "outcome",
                "striker",
                "bowler",
                "decisions",
                "dismissal",
                "extraRuns",
                "batterRuns",
            )
        }
        earlier = await analysis._deliveries(
            (event["cycle"], event["innings"], source.seq - 1)
        )
        assert earlier == rows[:-1]
    finally:
        await analysis.shutdown()


LEADERS = [
    "Who is the highest scorer?",
    "Who is the top scorer?",
    "Which batter has scored the most?",
    "Who has the most runs?",
]


@pytest.mark.asyncio
async def test_50_ask(client, monkeypatch):
    # Keep a known scorecard and event sequence while running real HTTP
    # authentication, scopes, limits and context generation for 50 users.
    users = await fans()
    state, rows = initial(), []
    for outcome in ["4"] + ["0"] * 59:
        state, event = advance(state, outcome)
        rows.append(SimpleNamespace(event=event))
    snapshot = SimpleNamespace(state=state, seq=60, stamp=None)
    history = AsyncMock(return_value=rows)
    computed = Mock(wraps=answer)
    calls = []

    async def provider(kind, system, data):
        assert kind == "ask"
        calls.append(data)
        await asyncio.sleep(0.05)
        return "The pair have added 4 runs from 60 legal balls."

    monkeypatch.setattr(analysis, "match", AsyncMock(return_value=snapshot))
    monkeypatch.setattr(analysis, "query", history)
    monkeypatch.setattr(analysis, "answer", computed)
    monkeypatch.setattr(ai, "ready", lambda kind: kind == "ask")
    monkeypatch.setattr(ai, "generate", provider)

    async def burst(label, questions):
        await analysis.shutdown()
        computed.reset_mock()
        history.reset_mock()
        calls.clear()
        start = time.monotonic()
        responses = await asyncio.gather(
            *(
                client.post(
                    "/api/matches/demo/ask",
                    headers=headers,
                    json={"question": question},
                )
                for headers, question in zip(users.values(), questions, strict=True)
            )
        )
        print(
            label,
            time.monotonic() - start,
            Counter(r.status_code for r in responses),
            "computed",
            computed.call_count,
            "history scans",
            history.await_count,
            "provider calls",
            len(calls),
        )
        assert all(r.status_code == 200 for r in responses)
        return [r.json() for r in responses]

    try:
        for label, questions in [
            ("Identical", [LEADERS[0]] * 50),
            ("Equivalent", [LEADERS[i % 4] for i in range(50)]),
        ]:
            replies = await burst(label, questions)
            assert computed.call_count == 1 and not calls
            assert len({r["context"] for r in replies}) == 50
            for uid, reply in zip(users, replies):
                assert "S. Kale (4 runs)" in reply["answer"]
                assert (
                    analysis.previous(reply["context"], f"demo/1/1/{uid}/0")
                    == "S. Kale"
                )
        summaries = await burst("Recaps", ["match summary"] * 50)
        assert len(calls) == computed.call_count == 1
        assert all(
            r["mode"] == "ai" and r["assistance"] == "phrasing" for r in summaries
        )
        scenarios = await burst(
            "Unique", [f"What if they take {n} singles?" for n in range(1, 51)]
        )
        assert computed.call_count == 50 and not calls and not history.await_count
        for n, r in enumerate(scenarios, 1):
            assert r["answer"].startswith(
                f"Hypothetically, {4 + n}/0 after {(60 + n) // 6}.{n % 6} overs."
            )
        deliveries = await burst(
            "History", [f"What happened at {n // 6}.{n % 6 + 1}?" for n in range(50)]
        )
        assert computed.call_count == 50 and history.await_count == 1 and not calls
        for n, reply in enumerate(deliveries):
            b = rows[n].event
            assert (
                reply["answer"]
                == f"{b['bowler']} to {b['striker']}: {'dot ball' if n else 'four'}."
            )
        dots = await burst("Dot balls", ["How many dots?"] * 50)
        assert computed.call_count == history.await_count == 1 and not calls
        assert all(r["answer"] == "59 dot balls." for r in dots)
    finally:
        await analysis.shutdown()


@pytest.mark.parametrize(
    "question",
    [
        "Who scored the most runs in the last over?",
        "What was the score after over 2?",
        "What was the score at 12.4?",
        "What was the score last match?",
        "How many runs in the past innings?",
    ],
)
def test_refuse_unsupported_time_slices(question):
    state, event = advance(initial(), "4")
    assert answer(state, question, [event]) == (UNSUPPORTED, None, False)


def test_card_and_history_requirements():
    for q in [
        "last wicket",
        "last 4 overs",
        "last two completed overs",
        "what if they hit 3 dots",
    ]:
        assert not needs_history(q)
    for q in ["last over", "last two balls", "at 2.1", "dots", "first innings over 1"]:
        assert needs_history(q)


@pytest.mark.asyncio
async def test_public_facts_follow_snapshot_and_innings(client, monkeypatch):
    headers = next(iter((await fans(1)).values()))
    snapshot = SimpleNamespace(state=initial(), seq=0, stamp=None)
    monkeypatch.setattr(analysis, "match", AsyncMock(return_value=snapshot))

    async def ask(q):
        r = await client.post(
            "/api/matches/demo/ask", headers=headers, json={"question": q}
        )
        assert r.status_code == 200
        return r.json()

    def play(outcome):
        snapshot.state, _ = advance(snapshot.state, outcome)
        snapshot.seq += 1

    await analysis.shutdown()
    try:
        play("4")
        assert "S. Kale (4 runs)" in (await ask(LEADERS[0]))["answer"]
        play("2")
        assert "S. Kale (6 runs)" in (await ask(LEADERS[0]))["answer"]
        for _ in range(10):
            play("W")
        play("1")
        first = await ask("Who is the top scorer in the first innings?")
        second = await ask("Who is the top scorer in the second innings?")
        assert first["source"]["seq"] == second["source"]["seq"] == 13
        assert first["source"]["innings"] == 1 and "S. Kale (6 runs)" in first["answer"]
        assert second["source"]["innings"] == 2 and "N. Rao (1 run)" in second["answer"]
        play("6")
        play("2")
        fresh = await ask(LEADERS[0])
        assert fresh["source"]["cycle"] == 2 and "S. Kale (2 runs)" in fresh["answer"]
    finally:
        await analysis.shutdown()
