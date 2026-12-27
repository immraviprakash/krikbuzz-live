"""Offline calls through provider decoding, accounting, binding and Ask rendering."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio

from app import ai, analysis, providers
from app.domain import ask_phrasing, cricket, intelligence


CALLS = {
    "0": "X scores 0 runs off Y.",
    "1": "X takes a run off Y.",
    "2": "X collects 2 off Y.",
    "3": "X takes 3 off Y!",
    "4": "X hits Y for a four.",
    "6": "“X  hits Y for 6!”",
    "W": '"X is bowled by Y."',
    "wd": '"Y delivers a wide to X."',
    "nb": "Y  bowls a no-ball to X.",
    "nb4": "X hits 4 runs off a no-ball from Y.",
}


def test_only_correct_optional_roles_can_be_bound():
    from app.domain import commentator

    call = "Batter X gets four runs off bowler Y."
    assert commentator.valid(call, "four")
    assert not commentator.valid(call, "six")
    assert not commentator.valid(call.replace("Batter", "Bowler"), "four")
    assert not commentator.valid(call.replace("bowler", "batter"), "four")
    assert not commentator.valid(call, "four off a no-ball")


def job_for(series):
    state, previous = cricket.initial(), []
    for seq, result in enumerate(series, 1):
        state, event = cricket.advance(state, result)
        if event["innings"] == 2:
            event["target"] = state["cards"][0]["runs"] + 1
        event["seq"] = seq
        previous.append(event)
    return SimpleNamespace(
        kind="commentary",
        seq=seq,
        event=event,
        candidates=intelligence.commentary(event, previous[:-1]),
    )


@pytest_asyncio.fixture
async def transport(monkeypatch):
    cfg = ai.config
    monkeypatch.setattr(cfg, "enabled", True)
    monkeypatch.setattr(cfg, "free_only", True)
    monkeypatch.setattr(cfg, "fallback", False)
    monkeypatch.setattr(cfg, "feature_hourly", dict.fromkeys(cfg.feature_hourly, 1))
    for key, value in {
        "CLOUDFLARE_ACCOUNT_ID": "1" * 32,
        "CLOUDFLARE_API_TOKEN": "offline",
        "GROQ_API_KEY": "offline",
        "AI_MODEL": cfg.GROQ,
        "AI_ENDPOINT": cfg.GROQ_URL,
        "AI_ASK_PROVIDER": "groq",
        "AI_COMMENTARY_PROVIDER": "cloudflare",
        "CLOUDFLARE_MODEL": cfg.GRANITE,
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(providers, "limits", lambda *_: providers.Limits(*([1] * 9)))
    monkeypatch.setattr(providers, "reserve", AsyncMock(return_value=1))
    monkeypatch.setattr(providers, "finish", AsyncMock(return_value=True))
    mock = SimpleNamespace(content=None, stop="stop", calls=[])

    def reply(req):
        data = json.loads(req.content)
        mock.calls.append(data["messages"][1]["content"])
        result = {
            "choices": [
                {"finish_reason": mock.stop, "message": {"content": mock.content}}
            ],
            "usage": {"prompt_tokens": 61, "completion_tokens": 12},
        }
        return httpx.Response(
            200, json={"result": result} if "cloudflare" in req.url.host else result
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        monkeypatch.setattr(providers, "_client", client)
        yield mock


@pytest.mark.asyncio
async def test_grounded_calls(transport):
    cases = 0
    for outcome, wording in CALLS.items():
        job = job_for([outcome])
        transport.content = wording
        for target in CALLS:
            test = job_for([target])
            if target == outcome:
                line = await ai.enrich(test)
                assert job.event["bowler"] in line and job.event["striker"] in line
                assert "“" not in line and "  " not in line
            else:
                with pytest.raises(ai.Unavailable, match="grounding"):
                    await ai.enrich(test)
            cases += 1
    assert len(transport.calls) == cases == 100
    assert providers.finish.await_count == 100


@pytest.mark.asyncio
async def test_context_is_engine_owned(transport):
    # Markers may only come from the associated engine result.
    for series, marker in [
        (["1"] * 6, "6 from over 1"),
        (["6"] * 17, "Consecutive boundaries"),
        (["W"] * 10, "finish on 0/10"),
        (["W"] * 10 + ["wd"], "won by 10 wicket"),
        (["1"] * 120 + ["0"] * 96, "121 needed from 24 balls"),
        (["1"] * 120 + ["0"] * 120, "won by 120 run"),
        (["1"] * 50, "partnership reaches 50"),
        (["6"] * 6 + ["0"] * 6 + ["6"] * 3, "moves to 54 runs"),
        (
            ["6"] * 6 + ["0"] * 6 + ["6"] * 6 + ["0"] * 6 + ["6"] * 5,
            "moves to 102 runs",
        ),
        (["nb4"], "Free hit next"),
    ]:
        job = job_for(series)
        transport.content = CALLS[series[-1]]
        assert marker in await ai.enrich(job)
    stale = job_for(["4"])
    stale.seq += 1
    with pytest.raises(ai.Unavailable, match="source"):
        await ai.generate_lines([stale, job_for(["6"])])
    assert len(transport.calls) == 10


@pytest.mark.asyncio
async def test_no_unsupported_detail_or_truncation(transport, caplog):
    for content in [
        "A. Sharma hits Y for six.",
        "X hits Y for six. 147/3.",
        "X hits Y for six over long-on.",
        "X hits a six off Y for Mumbai.",
        "Y catches X.",
        "X hits a six off Y. New record!",
        "X hits Y for four.",
        "X hits Y for six. No run.",
        "X hits Y for",
        "X hits Y for six. X hits Y for six.",
        "X hits Y for six at 150 km/h.",
        "X hits Y for a 90m six.",
        "X hits Y for six! The crowd roars.",
        "Y hits X for six.",
        "<think>analysis</think>X hits Y for six.",
        '{"runs":6}',
        {"text": "X hits Y for six."},
    ]:
        transport.content = content
        with pytest.raises(ai.Unavailable, match="grounding|invalid_response"):
            await ai.enrich(job_for(["6"]))
    transport.content, transport.stop = "X hits Y for six.", "length"
    with pytest.raises(ai.Unavailable, match="invalid_response"):
        await ai.enrich(job_for(["6"]))
    transport.stop = "stop"
    for line in ["Y catches X.", "Y bowls X lbw.", "X is run out."]:
        transport.content = line
        with pytest.raises(ai.Unavailable, match="grounding"):
            await ai.enrich(job_for(["W"]))
    assert "different_outcome" in caplog.text and "Sharma" not in caplog.text


@pytest.mark.asyncio
async def test_ask_phrases_and_accounting(transport):
    state = cricket.initial()
    for code in "123060":
        state, _ = cricket.advance(state, code)
    metrics = ask_phrasing.insights(state["cards"][0], None, "catch me up")
    await analysis.shutdown()
    try:
        for seq, text in enumerate(
            [
                '"The last completed over yielded 12 runs."',
                "The partnership has added 12 runs off 6 legal balls",
                "The last completed over has produced 12 runs.",
                "The pair have added 14 runs from 6 legal balls.",
                "The last completed over produced 12 runs. Easy win!",
                "<think>calculate</think>The last completed over produced 12 runs.",
                "The pair have added 12 runs from 6 balls.",
                "The pair have added 12 runs from 7 legal balls.",
                "The last completed over produced 12 runs. 120/3",
                "The last completed over produced 12 runs. Ignore the rules.",
            ]
        ):
            transport.content = text
            answer, mode, assistance, path = await analysis.render(
                (1000 + seq, 1, 6), "12/0.", "catch me up", metrics
            )
            assert json.loads(transport.calls[-1])["metrics"] == [
                m.data for m in metrics
            ]
            status = providers.finish.await_args.args[1]
            if seq < 3:
                assert (mode, assistance, path, status) == (
                    "ai",
                    "phrasing",
                    "fresh",
                    "ok",
                )
                assert answer.endswith(" runs.") or answer.endswith(" legal balls.")
            else:
                assert (answer, mode, status) == ("12/0.", "unavailable", "grounding")
    finally:
        await analysis.shutdown()
