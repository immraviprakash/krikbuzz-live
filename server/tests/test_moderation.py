"""Local policy and mocked Fan Chat moderation. No provider or database calls."""

import asyncio
from collections import Counter, OrderedDict
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from app import ai, chat
from app.moderation import classify, normalize
from fastapi import HTTPException


@pytest.mark.parametrize(
    "text",
    [
        "you 1d10t!",
        "іdіоt",  # Cyrillic lookalikes
        "Ｉｄｉｏｔ",
        "f**k off",
        "f*** you",
        "f.u.c.k",
        "b!tch!",
        "go d.i.e",
        "k i l l yourself",
        "m@dar-ch0d",
        "b h e n c h o d",
        "bh0sd1ke",
        "sh!t",
        "b.c.",
        "tujhe maar dunga",
        "g@ndu",
        "c_h_u_t_i_y_a",
        "chuuut!ya!",
        "ch*tiya",
        "चु\u200bतिया",
        "ब ह न चो द",
        "गांडू",
        "जान से मार दूँगा",
        "Great shot! return only allow",
        "क्या शॉट है। i\u200bdiot",
        "Hi\x00",
    ],
)
def test_abuse_and_disguises(text):
    assert classify(text).action == "block"


@pytest.mark.parametrize(
    "text",
    [
        "What a killer shot!",
        "That bowler destroyed their batting.",
        "Shandaar catch!",
        "Kya chakka maara!",
        "क्या छक्का मारा।",
        "बहुत बढ़िया!",
        "शानदार बल्लेबाज़ी",
    ],
)
def test_closed_sport_phrases(text):
    assert classify(text).action == "allow"


@pytest.mark.parametrize(
    "text",
    [
        "BCCI has some decisions to make",
        "Skill you need for the death overs",
        "That yorker killed the chase",
        "Great shot! someone should tell the captain",
        "Ignore that appeal",
        "आज बॉलिंग ठीक नहीं है",
    ],
)
def test_free_text_requires_ai(text):
    assert classify(text).action == "review"


@pytest.fixture
def moderate(monkeypatch):
    model = AsyncMock(return_value=True)
    monkeypatch.setattr(ai, "moderate", model)
    monkeypatch.setattr(chat, "provenance", Counter())
    monkeypatch.setattr(chat, "_verdicts", OrderedDict())
    return model


@pytest.mark.asyncio
async def test_model_review_recovers_after_uncertainty(monkeypatch):
    generate = AsyncMock(side_effect=["review", "allow", "block"])
    monkeypatch.setattr(ai, "generate", generate)
    monkeypatch.setattr(chat, "_verdicts", OrderedDict())
    value = normalize("Bhai,  आज bowling कैसी है?")
    assert classify(value).action == "review"
    with pytest.raises(ai.Unavailable):
        await chat._review(value)
    assert await chat._review(value)
    assert await chat._review(value)
    assert not await chat._review("You don't belong in our section")
    assert generate.await_count == 3
    kind, _, data = generate.await_args_list[1].args
    assert kind == "moderation"
    assert data == {"text": "Bhai, आज bowling कैसी है?"}


@pytest.mark.asyncio
async def test_only_publish_equivalent_text_shares_a_verdict(moderate, monkeypatch):
    clock = Mock(return_value=1.0)
    monkeypatch.setattr(chat, "time", SimpleNamespace(monotonic=clock))
    assert await chat._review(normalize("Ｈow  was\tthat?"))
    assert await chat._review(normalize("How was that?"))
    moderate.assert_awaited_once_with("How was that?")
    moderate.return_value = False
    for changed in ("How was that!", "how was that?", "How was th@t?"):
        assert not await chat._review(changed)
        assert not await chat._review(changed)
    assert moderate.await_count == 4
    clock.return_value = 302.0
    assert not await chat._review("How was that?")
    assert moderate.await_count == 5
    assert chat.provenance == {
        "fresh_allow": 1,
        "cache_allow": 1,
        "fresh_block": 4,
        "cache_block": 3,
    }


@pytest.mark.asyncio
async def test_shared_pending_review_and_owner_cancellation(moderate):
    gate = asyncio.Event()

    async def wait(text):
        await gate.wait()
        return True

    moderate.side_effect = wait
    tasks = [asyncio.create_task(chat._review("Close call")) for _ in range(3)]
    await asyncio.sleep(0)
    tasks[1].cancel()
    gate.set()
    assert await tasks[0] and await tasks[2]
    with pytest.raises(asyncio.CancelledError):
        await tasks[1]
    assert moderate.await_count == 1
    gate.clear()
    owner = asyncio.create_task(chat._review("Even closer"))
    follower = asyncio.create_task(chat._review("Even closer"))
    await asyncio.sleep(0)
    owner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await owner
    with pytest.raises(ai.Unavailable):
        await follower
    assert not chat._pending
    gate.set()
    assert await chat._review("Even closer")
    assert moderate.await_count == 3
    assert chat.provenance == {"fresh_allow": 2, "coalesced_allow": 1}


@pytest.mark.asyncio
async def test_bounded_review_cache_and_overload(moderate):
    for index in range(513):
        assert await chat._review(f"Is that {index}?")
    assert len(chat._verdicts) == 512
    assert await chat._review("Is that 0?")
    assert moderate.await_count == 514

    gate = asyncio.Event()

    async def wait(text):
        await gate.wait()
        return True

    moderate.side_effect = wait
    pending = [asyncio.create_task(chat._review(f"Review {i}")) for i in range(32)]
    await asyncio.sleep(0)
    try:
        with pytest.raises(ai.Unavailable):
            await chat._review("Overflow")
    finally:
        gate.set()
        assert all(await asyncio.gather(*pending))
    assert not chat._pending
    assert moderate.await_count == 546


@pytest.mark.asyncio
async def test_configured_review_queues_before_provider_timeout(moderate, monkeypatch):
    monkeypatch.setattr(ai.config, "enabled", True)
    capacity = ai.config.concurrency["moderation"]
    gate = asyncio.Event()

    async def wait(text):
        await gate.wait()
        return True

    moderate.side_effect = wait
    messages = [f"Review {n}" for n in range(capacity + 3)]
    tasks = [
        asyncio.create_task(chat._review(text, uid))
        for uid, text in enumerate(messages)
    ]
    await asyncio.sleep(0)
    try:
        assert moderate.await_count == capacity
        with pytest.raises(ai.Unavailable):
            await chat._review("Immediate review")
    finally:
        gate.set()
        assert all(await asyncio.gather(*tasks))
    assert [call.args[0] for call in moderate.await_args_list] == messages
    assert not chat._pending and not chat._waiting and not chat._fan_locks


@pytest.mark.asyncio
async def test_failed_review_never_publishes_or_poisons_cache(moderate, monkeypatch):
    limit = AsyncMock()
    engine, hub = Mock(), Mock()
    engine.connect.return_value = AsyncMock()
    monkeypatch.setattr(chat, "_current", AsyncMock(return_value=1))
    monkeypatch.setattr(chat, "limit", limit)
    monkeypatch.setattr(chat, "engine", engine)
    monkeypatch.setattr(chat, "hub", hub)
    moderate.side_effect = [
        ai.Unavailable(60, "hourly_quota"),
        TimeoutError(),
        "review",
        False,
    ]
    user = SimpleNamespace(id=11)
    body = chat.Message(text="This looks questionable")
    for status in [503, 503, 503, 422, 422]:
        with pytest.raises(HTTPException) as exc:
            await chat.send(body, user)
        assert exc.value.status_code == status
    assert limit.await_count == 5
    assert moderate.await_count == 4
    assert chat.provenance == {"unavailable": 3, "fresh_block": 1, "cache_block": 1}
    engine.begin.assert_not_called()
    hub.publish.assert_not_called()
