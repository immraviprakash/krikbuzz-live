import asyncio
import json
from pathlib import Path
import runpy
from unittest.mock import AsyncMock
import httpx
import pytest
from app import ai_config as cfg, providers as p
from app.ai_quota import (
    Unavailable,
    Limits,
    reserve,
    finish,
    gemini_summary_hold,
    neurons,
)
from app.db import query, engine
from app.domain import commentator


@pytest.fixture
def permitted(monkeypatch):
    monkeypatch.setattr(cfg, "enabled", True)
    monkeypatch.setattr(cfg, "feature_hourly", dict.fromkeys(cfg.feature_hourly, 5000))
    monkeypatch.setattr(cfg, "free_only", True)
    monkeypatch.setattr(cfg, "reserve_percent", 0)
    for name in ("GROQ", "GEMINI", "CLOUDFLARE"):
        for key in ("RPM", "RPD", "INPUT_TPM", "OUTPUT_TPM", "TPD"):
            monkeypatch.setenv(name + "_" + key, "50000")
    for group in cfg.groups:
        for key in ("_PER_HOUR", "_TOKENS_PER_HOUR"):
            monkeypatch.setenv(group.upper() + key, "50000")
    for key in ("GROQ_API_KEY", "GEMINI_API_KEY", "CLOUDFLARE_API_TOKEN"):
        monkeypatch.setenv(key, "synthetic")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "1" * 32)
    monkeypatch.setenv("CLOUDFLARE_NEURONS_PER_DAY", "200")
    monkeypatch.setenv("AI_MODEL", cfg.GROQ)
    monkeypatch.setenv("AI_ENDPOINT", cfg.GROQ_URL)
    monkeypatch.setenv("GEMINI_MODEL", cfg.GEMINI)
    monkeypatch.setenv("CLOUDFLARE_MODEL", cfg.GRANITE)
    monkeypatch.setenv("CLOUDFLARE_MODERATION_MODEL", cfg.CLEF)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,kind,path,payload,expected",
    [
        (
            "cloudflare",
            "moderation",
            "/clef-flash",
            {
                "success": True,
                "result": {"answers": {"unsafe": 0.01}, "usage": {"input_tokens": 10}},
            },
            "allow",
        ),
        (
            "cloudflare",
            "commentary",
            "/granite-4.0-h-micro",
            {
                "success": True,
                "result": {
                    "response": "1",
                    "usage": {"prompt_tokens": 9, "completion_tokens": 2},
                },
            },
            "Dot ball",
        ),
        (
            "gemini",
            "ask",
            ":generateContent",
            {
                "candidates": [
                    {"finishReason": "STOP", "content": {"parts": [{"text": "Six"}]}}
                ],
                "usageMetadata": {"totalTokenCount": 13, "promptTokenCount": 11},
            },
            "Six",
        ),
        (
            "groq",
            "summary",
            "/chat/completions",
            {
                "choices": [{"finish_reason": "stop", "message": {"content": "Tied"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 1},
            },
            "Tied",
        ),
    ],
)
async def test_dispatch(permitted, monkeypatch, name, kind, path, payload, expected):
    monkeypatch.setenv("AI_" + kind.upper() + "_PROVIDER", name)

    async def reply(req):
        assert str(req.url).endswith(path)
        assert "synthetic" not in str(req.url)
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        monkeypatch.setattr(p, "_client", client)
        data = (
            {"text": "Good over"} if kind == "moderation" else {"allowed": [expected]}
        )
        assert await p.generate(kind, "Select one", data) == expected
    async with engine.connect() as c:
        row = (
            await query(
                c,
                "SELECT * FROM ai_usage WHERE kind=:k ORDER BY id DESC LIMIT 1",
                k=kind,
            )
        ).one()
        assert row.outcome == "ok" and row.input_actual > 0 and row.output_actual >= 0
        assert row.neuron_estimate <= row.neuron_max


@pytest.mark.asyncio
async def test_review_deadline_leaves_time_to_charge_uncertain_calls(
    permitted, monkeypatch
):
    monkeypatch.setenv("AI_MODERATION_PROVIDER", "cloudflare")
    monkeypatch.setattr(cfg, "timeout", 1.0)
    claim, settle = AsyncMock(return_value=42), AsyncMock(return_value=True)
    monkeypatch.setattr(p, "reserve", claim)
    monkeypatch.setattr(p, "finish", settle)

    async def stalled(request):
        await asyncio.sleep(2)
        raise AssertionError("deadline missed")

    async with httpx.AsyncClient(transport=httpx.MockTransport(stalled)) as http:
        monkeypatch.setattr(p, "_client", http)
        clock = asyncio.get_running_loop().time
        token = p.review_deadline.set(clock() + 0.05)
        try:
            with pytest.raises(Unavailable, match="busy"):
                await p.generate("moderation", "", {"text": "Review"})
            claim.assert_not_awaited()
            p.review_deadline.set(clock() + 0.4)
            with pytest.raises(Unavailable, match="timeout"):
                await p.generate("moderation", "", {"text": "Review"})
            claim.assert_awaited_once()
            settle.assert_awaited_once_with(42, "timeout", None, 2)
        finally:
            p.review_deadline.reset(token)


@pytest.mark.asyncio
async def test_parallel_limit_and_abandoned_lease():
    cap = Limits(1, 3, 100, 100, 200, 1, 1, 5000, 100000)

    async def attempt():
        return await reserve("test", "t", "ask", 80, 20, cap)

    outcomes = await asyncio.gather(
        *[attempt() for _ in range(5)], return_exceptions=True
    )
    assert sum(isinstance(x, Unavailable) for x in outcomes) == 4
    ticket = next(x for x in outcomes if type(x) is int)
    async with engine.begin() as c:
        await query(
            c,
            "UPDATE ai_usage SET expires=now()-interval '1 second' WHERE id=:t",
            t=ticket,
        )
    assert not await finish(ticket, "ok", (20, 10))
    with pytest.raises(Unavailable, match="minute_quota"):
        await attempt()
    second = await reserve("test2", "t", "ask", 80, 20, cap)
    assert await finish(second, "ok", (20, 10))
    assert not await finish(second, "ok", (5, 2))
    async with engine.connect() as c:
        row = (await query(c, "SELECT * FROM ai_usage WHERE id=:t", t=ticket)).one()
        assert row.outcome == "uncertain" and row.input_actual is None


@pytest.mark.asyncio
async def test_disabled_and_quota(monkeypatch, permitted):
    monkeypatch.setenv("AI_ASK_PROVIDER", "gemini")
    monkeypatch.setenv("ASK_TOKENS_PER_HOUR", "0")
    assert not p.ready("ask")
    with pytest.raises(Unavailable):
        await p.generate("ask", "", {})
    monkeypatch.setenv("ASK_TOKENS_PER_HOUR", "50000")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert not p.ready("ask")


@pytest.mark.asyncio
async def test_safe_fallback_only_on_transient_failure(permitted, monkeypatch):
    monkeypatch.setattr(cfg, "fallback", True)
    monkeypatch.setenv("AI_ASK_PROVIDER", "gemini")
    hits = []

    async def respond(req):
        hits.append(req.url.host)
        if req.url.host == "generativelanguage.googleapis.com":
            return httpx.Response(500)
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": "1"}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(p, "_client", client)
        assert (
            await p.generate("ask", "choose", {"allowed": ["verified"]}) == "verified"
        )
    assert hits == ["generativelanguage.googleapis.com", "api.groq.com"]


def test_gemini_ceiling_is_not_a_grant(permitted, monkeypatch):
    monkeypatch.setattr(cfg, "reserve_percent", 20)
    monkeypatch.setenv("GEMINI_INPUT_TPM", "500000")
    cap = p.limits("gemini", "ask")
    assert (cap.rpm, cap.rpd, cap.input_tpm) == (12, 400, 200000)
    monkeypatch.setenv("GEMINI_RPD", "50")
    monkeypatch.setenv("GEMINI_INPUT_TPM", "0")
    cap = p.limits("gemini", "ask")
    assert (cap.rpd, cap.input_tpm) == (40, 0)


def test_gemini_keeps_funded_summary_share(permitted, monkeypatch):
    monkeypatch.setenv("AI_SUMMARY_PROVIDER", "gemini")
    assert gemini_summary_hold(400, 0) == 80
    assert gemini_summary_hold(400, 5) == 75
    assert gemini_summary_hold(400, 81) == 0
    monkeypatch.setitem(cfg.feature_hourly, "summary", 0)
    assert gemini_summary_hold(400, 5) == 75
    monkeypatch.setitem(cfg.feature_hourly, "match_summary", 0)
    assert gemini_summary_hold(400, 5) == 0
    monkeypatch.setitem(cfg.feature_hourly, "summary", 5)
    monkeypatch.setenv("BACKGROUND_PER_HOUR", "0")
    assert gemini_summary_hold(400, 5) == 0
    monkeypatch.setenv("BACKGROUND_PER_HOUR", "100")
    monkeypatch.setenv("AI_SUMMARY_PROVIDER", "off")
    assert gemini_summary_hold(400, 5) == 0


@pytest.mark.parametrize(
    "key,invalid",
    [("GEMINI_API_KEY", ""), ("GEMINI_RPD", "0"), ("GEMINI_MODEL", "other")],
)
def test_fallback_requires_funded_primary(permitted, monkeypatch, key, invalid):
    monkeypatch.setattr(cfg, "fallback", True)
    monkeypatch.setenv("AI_ASK_PROVIDER", "gemini")
    monkeypatch.setenv(key, invalid)
    assert not p.ready("ask")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason",
    [
        "billing",
        "accounting",
        "uncertain",
        "grounding",
        "invalid_response",
        "hourly_quota",
        "cooldown",
        "timeout",
        "network",
    ],
)
async def test_ambiguous_or_blocked_primary_stops_fallback(
    permitted, monkeypatch, reason
):
    monkeypatch.setattr(cfg, "fallback", True)
    monkeypatch.setenv("AI_ASK_PROVIDER", "gemini")
    dispatch = AsyncMock(side_effect=Unavailable(reason=reason))
    monkeypatch.setattr(p, "dispatch", dispatch)
    with pytest.raises(Unavailable, match=reason):
        await p.generate("ask", "choose", {"allowed": ["verified"]})
    dispatch.assert_awaited_once()
    assert dispatch.await_args.args[0].name == "gemini"


@pytest.mark.asyncio
async def test_late_transient_failure_preserves_billing_stop():
    cap = Limits(10, 10, 1000, 1000, 10000, 1, 2, 5000, 100000)

    async def claim():
        return await reserve("overlap", "test", "ask", 50, 1, cap)

    first, late = await claim(), await claim()
    assert await finish(first, "billing")
    assert not await finish(late, "upstream")
    with pytest.raises(Unavailable, match="cooldown") as error:
        await claim()
    assert error.value.permanent
    async with engine.connect() as c:
        row = (await query(c, "SELECT outcome FROM ai_usage WHERE id=:t", t=late)).one()
        assert row.outcome == "upstream"


@pytest.mark.asyncio
async def test_auth_breaker(permitted, monkeypatch):
    monkeypatch.setenv("AI_ASK_PROVIDER", "groq")
    calls = []

    async def reply(req):
        calls.append(1)
        return httpx.Response(401)

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        monkeypatch.setattr(p, "_client", client)
        for reason in ("credentials", "cooldown"):
            with pytest.raises(Unavailable, match=reason):
                await p.generate("ask", "", {})
    assert len(calls) == 1


def test_workers_model_output_and_envelope():
    granite = p.Route("cloudflare", cfg.GRANITE, None)
    clef = p.Route("cloudflare", cfg.CLEF, None)
    result = {"response": "1", "usage": {"input_tokens": 12, "output_tokens": 1}}
    for payload in (result, {"result": result}, {"result": result, "success": True}):
        assert p.decode(granite, payload) == ("1", (12, 1))
    assert p.decode(clef, {"answers": {"unsafe": 0.02}}) == ("allow", None)
    for invalid in (
        {"success": False},
        {"errors": [{}]},
        {"error": "failed"},
        {"result": None},
    ):
        with pytest.raises(ValueError):
            p.decode(granite, {**result, **invalid})


@pytest.mark.parametrize(
    "name,model,kind,data",
    [
        ("cloudflare", cfg.CLEF, "moderation", {"text": "आज का मैच 👏"}),
        ("cloudflare", cfg.GRANITE, "commentary", {"seq": 8, "outcome": "wide"}),
        ("groq", cfg.GROQ, "ask", {"metrics": ['"quoted"\ntext']}),
        ("gemini", cfg.GEMINI, "summary", {"allowed": ["ओवर", "score"]}),
    ],
)
def test_wire_bound_matches_httpx(permitted, name, model, kind, data):
    _, _, body, inp, _ = p.request(p.Route(name, model, None), kind, "Use facts", data)
    wire = httpx.Request("POST", "https://mock.invalid", json=body).content
    assert inp == len(wire) + 256


def test_clef_abstains():
    route = p.Route("cloudflare", cfg.CLEF, None)
    for probability, decision in ((0.99, "block"), (0.2, "review"), (0.01, "allow")):
        assert (
            p.decode(
                route, {"success": True, "result": {"answers": {"unsafe": probability}}}
            )[0]
            == decision
        )
    for value in (None, True, -1, "allow", float("nan")):
        with pytest.raises(ValueError):
            p.decode(route, {"success": True, "result": {"answers": {"unsafe": value}}})


def test_retry_after():
    with pytest.raises(Unavailable) as error:
        p.classify(httpx.Response(429, headers={"Retry-After": "110"}))
    assert error.value.retry == 110


@pytest.mark.asyncio
async def test_feature_cap_is_atomic_across_providers(monkeypatch):
    cap = Limits(50, 50, 10000, 10000, 10000, 1, 3, 5000, 100000)
    monkeypatch.setitem(cfg.feature_hourly, "match_summary", 1)
    results = await asyncio.gather(
        *(
            reserve(name, "test", "match_summary", 10, 10, cap)
            for name in ["first", "second"]
        ),
        return_exceptions=True,
    )
    assert sum(type(r) is int for r in results) == 1
    assert [r.reason for r in results if isinstance(r, Unavailable)] == ["hourly_quota"]


@pytest.mark.asyncio
async def test_generated_call_and_provider_recovery(permitted, monkeypatch):
    monkeypatch.setenv("AI_COMMENTARY_PROVIDER", "cloudflare")
    data = {"seq": 111, "outcome": "one run"}
    seen = []

    async def reply(req):
        body = json.loads(req.content)
        assert body["messages"][1]["content"] == data["outcome"]
        assert body["max_tokens"] == 18
        seen.append(1)
        if len(seen) == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        text = "X gets one off Y." if len(seen) == 2 else "X hits a six off Y."
        return httpx.Response(
            200,
            json={
                "result": {
                    "response": text,
                    "usage": {"prompt_tokens": 64, "completion_tokens": 9},
                }
            },
        )

    async def call():
        return await p.generate("commentary", commentator.PROMPT, data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        monkeypatch.setattr(p, "_client", client)
        for error in ("rate", "cooldown"):
            with pytest.raises(Unavailable, match=error):
                await call()
        assert len(seen) == 1
        await asyncio.sleep(1.05)
        assert await call() == "X gets one off Y."
        with pytest.raises(Unavailable, match="grounding"):
            await call()
        assert len(seen) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "order",
    [
        ("commentary", "moderation", "moderation"),
        ("moderation", "commentary", "moderation"),
        ("moderation", "moderation", "commentary"),
        ("moderation", "moderation"),
        ("commentary", "moderation"),
        ("moderation", "commentary"),
    ],
)
async def test_shared_cloudflare_concurrency(monkeypatch, order):
    monkeypatch.setenv("AI_COMMENTARY_PROVIDER", "cloudflare")
    monkeypatch.setenv("AI_MODERATION_PROVIDER", "cloudflare")
    monkeypatch.setitem(cfg.feature_hourly, "commentary", 20000)
    cap = Limits(80, 80, 50000, 50000, 100000, 100, len(order), 20000, 500000)

    async def claim(kind):
        model = cfg.CLEF if kind == "moderation" else cfg.GRANITE
        return await reserve("cloudflare", model, kind, 10, 1, cap)

    tickets = []
    try:
        for kind in order:
            if len(order) == 3 and kind == "commentary" and len(tickets) == 2:
                with pytest.raises(Unavailable, match="busy"):
                    await claim("moderation")
            tickets.append(await claim(kind))
        for kind in ("moderation", "commentary"):
            with pytest.raises(Unavailable, match="busy"):
                await claim(kind)
    finally:
        for ticket in tickets:
            await finish(ticket, "ok", (10, 1))


@pytest.mark.asyncio
async def test_shared_cloudflare_pools_and_combined_tpm(monkeypatch):
    monkeypatch.setenv("AI_COMMENTARY_PROVIDER", "cloudflare")
    monkeypatch.setenv("AI_MODERATION_PROVIDER", "cloudflare")
    cap = Limits(80, 80, 50000, 50000, 100000, 100, 8, 20000, 500000)

    # Independently exercise both sides of the split, including a race for
    # the final review reservation. Use the disposable schema only.
    async def review():
        return await reserve("cloudflare", cfg.CLEF, "moderation", 1900, 0, cap)

    attempts = await asyncio.gather(review(), review(), return_exceptions=True)
    assert sum(type(t) is int for t in attempts) == 1
    assert [t.reason for t in attempts if isinstance(t, Unavailable)] == ["daily_quota"]
    assert await reserve("cloudflare", cfg.GRANITE, "commentary", 300, 18, cap)
    with pytest.raises(Unavailable, match="daily_quota"):
        await reserve("cloudflare", cfg.GRANITE, "commentary", 58000, 18, cap)
    # Distinct test model avoids the credentials breaker from test_auth_breaker.
    small = Limits(80, 80, 8000, 8000, 200000, 1, 8, 20000, 500000)
    with pytest.raises(Unavailable, match="minute_quota"):
        await reserve("groq", "fixture", "ask", 4500, 3600, small)


@pytest.mark.asyncio
async def test_rolling_validation_guard_with_two_workers():
    cap = Limits(20, 20, 5000, 5000, 50000, 1, 3, 5000, 100000)

    async def probe():
        return await reserve(
            "test-only", "fixture", "ask", 50, 20, cap, validation=True
        )

    attempts = await asyncio.gather(probe(), probe(), return_exceptions=True)
    assert sum(type(t) is int for t in attempts) == 1
    assert [t.reason for t in attempts if isinstance(t, Unavailable)] == [
        "already_validated"
    ]


@pytest.fixture
def validator(monkeypatch):
    # Run the CLI module without invoking its entry point.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    return runpy.run_path(
        str(Path(__file__).resolve().parents[2] / "scripts" / "validate_ai.py")
    )


@pytest.mark.asyncio
async def test_validation_plan_is_bounded_and_dry(
    permitted, monkeypatch, validator, capsys
):
    async def never_dispatch(*args, **kwargs):
        pytest.fail("dry run attempted dispatch")

    monkeypatch.setattr(p, "dispatch", never_dispatch)
    await validator["run"](False)
    assert "Dry run" in capsys.readouterr().out
    await validator["run"](False, only=["ask"])
    output = capsys.readouterr().out
    assert "groq ask" in output and "cloudflare" not in output
    await validator["run"](False, only=["gemini-ask", "clef-abuse"])
    output = capsys.readouterr().out
    assert "gemini ask" in output and "cloudflare moderation" in output
    for pair in (["gemini-ask", "summary"], ["moderation", "clef-abuse"]):
        with pytest.raises(SystemExit, match="one probe per model"):
            await validator["run"](False, only=pair)
    with pytest.raises(SystemExit, match="disabled"):
        await validator["run"](True)
    monkeypatch.setenv("AI_MODEL", "wrong")
    with pytest.raises(SystemExit, match="Unexpected model"):
        await validator["run"](False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason",
    [
        "billing",
        "credentials",
        "rate",
        "timeout",
        "already_validated",
        "uncertain",
        "invalid_response",
        "unmetered",
    ],
)
async def test_validator_stops_at_first_failure(validator, monkeypatch, reason):
    calls = []

    async def fake(route, kind, instruction, data, *, validation):
        assert validation
        calls.append(kind)
        if reason == "unmetered":
            return "X hits a six off Y.", None
        raise Unavailable(reason=reason)

    monkeypatch.setattr(p, "dispatch", fake)
    tasks = [
        (p.Route(name, model, None), kind, prompt, data)
        for name, model, kind, prompt, data in validator["PLAN"]
    ]
    with pytest.raises(SystemExit, match="Stopped|Missing usage"):
        await validator["execute"](tasks)
    assert calls == ["commentary"]


@pytest.mark.parametrize(
    "probability,decision", [(0.05, "allow"), (0.06, "review"), (0.9, "block")]
)
def test_documented_clef_schema_and_usage(probability, decision):
    # Synthetic example based on Cloudflare clef-flash/schema-output.json.
    result = {
        "model": "clef-flash",
        "answers": {"unsafe": {"type": "noul", "noul": probability}},
        "usage": {"input_tokens": 102, "output_tokens": 1},
    }
    route = p.Route("cloudflare", cfg.CLEF, None)
    for payload in (result, {"success": True, "result": result, "errors": []}):
        line, usage = p.decode(route, payload)
        assert line == decision and usage == (102, 1)
        assert neurons(cfg.CLEF, *usage) == 102 * 3455
    assert p.decode(route, {**result, "usage": {"input_tokens": 102}})[1] is None


@pytest.mark.parametrize(
    "answer",
    [
        {"type": "choice", "probability": 0.01},
        {"type": "noul", "noul": False},
        {"type": "score", "noul": 0.01},
        {"type": "noul", "noul": 0.01, "probability": 0.99},
        {"type": "noul", "noul": "0.01"},
        {"noul": 0.01},
    ],
)
def test_clef_never_allows_ambiguous_decisions(answer):
    with pytest.raises(ValueError):
        p.decode(p.Route("cloudflare", cfg.CLEF, None), {"answers": {"unsafe": answer}})


def test_structural_diagnostics_are_allowlisted():
    shape = p.structure(
        {
            "secret": "private",
            "result": {
                "answers": {"unsafe": {"type": "noul", "noul": 0.0134}},
                "response": "private",
                "unknown": "private",
            },
        }
    )
    assert shape == {
        "result": {
            "answers": {"unsafe": {"type": "str", "noul": "float"}},
            "response": "str",
        }
    }


def test_live_clef_greeting_meter_and_decision():
    result = {
        "answers": {"unsafe": {"type": "noul", "noul": 0.0465}},
        "usage": {"input_tokens": 190, "output_tokens": 0},
    }
    route = p.Route("cloudflare", cfg.CLEF, None)
    assert p.decode(route, {"success": True, "result": result}) == ("allow", (190, 0))
    with pytest.raises(ValueError):
        p.decode(route, {**result, "choices": [{"message": {"content": "allow"}}]})


def test_granite_rejects_ambiguous_chat_completions():
    route = p.Route("cloudflare", cfg.GRANITE, None)
    message = {"role": "assistant", "content": "X hits Y for six."}
    choice = {"finish_reason": "stop", "message": message}
    for choices in (
        [],
        [choice, choice],
        [None],
        [{"message": message}],
        [{**choice, "finish_reason": "content_filter"}],
        [{**choice, "message": {**message, "role": "user"}}],
        [{**choice, "message": {**message, "tool_calls": [{}]}}],
        [{**choice, "message": {**message, "refusal": "declined"}}],
    ):
        with pytest.raises(ValueError):
            p.decode(route, {"result": {"choices": choices}})
    for key in ("response", "answers"):
        with pytest.raises(ValueError):
            p.decode(route, {"result": {"choices": [choice], key: "other"}})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason,text,error",
    [
        ("stop", "X hits Y for six.", None),
        ("stop", "X hits Y for four.", "grounding"),
        ("stop", "X hits Y for six over long-on.", "grounding"),
        ("length", "X hits Y for six.", "invalid_response"),
    ],
)
async def test_granite_rest_envelope(permitted, monkeypatch, reason, text, error):
    # Live envelope and meters. Text and finish reason are synthetic because
    # the failed probe recorded their types only.
    monkeypatch.setenv("AI_COMMENTARY_PROVIDER", "cloudflare")
    settle = AsyncMock(return_value=True)
    monkeypatch.setattr(p, "reserve", AsyncMock(return_value=123))
    monkeypatch.setattr(p, "finish", settle)
    result = {
        "model": cfg.GRANITE,
        "choices": [{"finish_reason": reason, "message": {"content": text}}],
        "usage": {"prompt_tokens": 40, "completion_tokens": 18, "total_tokens": 58},
    }

    async def reply(req):
        return httpx.Response(
            200, json={"success": True, "errors": [], "result": result}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        monkeypatch.setattr(p, "_client", client)
        call = p.generate(
            "commentary", commentator.PROMPT, {"seq": 4, "outcome": "six"}
        )
        if error:
            with pytest.raises(Unavailable, match=error):
                await call
        else:
            assert await call == text
    settle.assert_awaited_once_with(123, error or "ok", (40, 18), 5 if error else 0)


def test_cloudflare_rejects_ambiguous_usage_and_errors():
    route = p.Route("cloudflare", cfg.GRANITE, None)
    usage = {"prompt_tokens": 22, "completion_tokens": 4, "total_tokens": 26}
    result = {"response": "hello", "usage": usage}
    assert p.decode(route, {"result": result}) == ("hello", (22, 4))
    for invalid in (
        {"result": {**result, "success": False}},
        {"result": {**result, "errors": ["failed"]}},
        {"result": {**result, "tool_calls": [{}]}},
        {"result": result, "response": "hello"},
        {"result": result, "usage": {"prompt_tokens": 10}},
        {**result, "usage": {**usage, "input_tokens": 10}},
        {**result, "usage": {**usage, "output_tokens": 10}},
        {**result, "usage": {**usage, "total_tokens": 10}},
        {"response": " "},
        {"response": ["hello"]},
    ):
        with pytest.raises(ValueError):
            p.decode(route, invalid)


@pytest.mark.asyncio
async def test_duplicate_response_keys_are_ambiguous():
    async def reply(req):
        return httpx.Response(200, content=b'{"answers":{"unsafe":0.99,"unsafe":0.01}}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        with pytest.raises(ValueError):
            await p.read_response(client, "https://mock.invalid", {}, {})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,usage,expected",
    [
        ("groq", {"prompt_tokens": 40, "completion_tokens": 256}, (40, 256)),
        (
            "groq",
            {"prompt_tokens": 40, "completion_tokens": 257, "total_tokens": 297},
            (40, 257),
        ),
        ("groq", {"prompt_tokens": 40}, None),
        ("groq", {"prompt_tokens": 40, "completion_tokens": 0}, None),
        (
            "groq",
            {"prompt_tokens": 40, "completion_tokens": 256, "total_tokens": 10},
            None,
        ),
        (
            "gemini",
            {
                "promptTokenCount": 40,
                "candidatesTokenCount": 364,
                "thoughtsTokenCount": 20,
                "totalTokenCount": 424,
            },
            (40, 384),
        ),
        ("gemini", {"promptTokenCount": 40, "candidatesTokenCount": 364}, None),
        (
            "gemini",
            {
                "promptTokenCount": 40,
                "candidatesTokenCount": 364,
                "thoughtsTokenCount": 20,
                "totalTokenCount": 404,
            },
            None,
        ),
    ],
)
async def test_truncation_accounts_without_publishing(
    permitted, monkeypatch, name, usage, expected
):
    monkeypatch.setenv("AI_ASK_PROVIDER", name)
    route = next(p.routes("ask"))
    reserve_mock, finish_mock = (
        AsyncMock(return_value=123),
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(p, "reserve", reserve_mock)
    monkeypatch.setattr(p, "finish", finish_mock)

    async def reply(req):
        if name == "gemini":
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "finishReason": "MAX_TOKENS",
                            "content": {"parts": [{"text": "1"}]},
                        }
                    ],
                    "usageMetadata": usage,
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "length", "message": {"content": "1"}}],
                "usage": usage,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        monkeypatch.setattr(p, "_client", client)
        with pytest.raises(Unavailable, match="invalid_response"):
            await p.dispatch(route, "ask", "Choose", {"metrics": []})
    reserve_mock.assert_awaited_once()
    finish_mock.assert_awaited_once_with(123, "invalid_response", expected, 5)


@pytest.mark.parametrize(
    "code,reason",
    [
        (401, "credentials"),
        (402, "billing"),
        (403, "credentials"),
        (408, "timeout"),
        (429, "rate"),
        (500, "upstream"),
    ],
)
def test_provider_http_failures(code, reason):
    with pytest.raises(Unavailable, match=reason) as error:
        p.classify(httpx.Response(code))
    assert error.value.permanent == (code in (401, 402, 403))


def test_ask_failover_does_not_authorize_groq_summaries(permitted, monkeypatch):
    monkeypatch.setattr(cfg, "fallback", True)
    monkeypatch.setenv("AI_ASK_PROVIDER", "gemini")
    monkeypatch.setenv("AI_SUMMARY_PROVIDER", "gemini")
    assert [r.name for r in p.routes("ask")] == ["gemini", "groq"]
    for kind in ("summary", "match_summary"):
        assert [r.name for r in p.routes(kind)] == ["gemini"]


def test_reject_mixed_gemini_answers():
    route = p.Route("gemini", cfg.GEMINI, None)
    answer = {
        "content": {"role": "model", "parts": [{"text": "1"}]},
        "finishReason": "STOP",
    }
    for response in (
        {"candidates": [answer, answer]},
        {"candidates": [answer], "promptFeedback": {"blockReason": "SAFETY"}},
        {
            "candidates": [
                {**answer, "content": {"parts": [{"text": "1", "functionCall": {}}]}}
            ]
        },
    ):
        with pytest.raises(ValueError):
            p.decode(route, response)


@pytest.mark.asyncio
async def test_granite_pool_charges_and_stops(monkeypatch):
    monkeypatch.setattr(cfg, "granite_window", 100)
    monkeypatch.setitem(cfg.feature_hourly, "commentary", 1)
    monkeypatch.setenv("AI_COMMENTARY_PROVIDER", "cloudflare")
    monkeypatch.setenv("AI_MODERATION_PROVIDER", "cloudflare")
    cap = Limits(32, 36800, 19200, 3840, 3200000, 8000, 3, 3, 15000)

    async def attempt():
        return await reserve("cloudflare", cfg.GRANITE, "commentary", 530, 12, cap)

    ticket = await attempt()
    assert await finish(ticket, "ok", (53, 6))
    with pytest.raises(Unavailable, match="hourly_quota"):
        await attempt()
    async with engine.connect() as conn:
        row = (
            await query(
                conn,
                "SELECT pool,neuron_estimate FROM ai_usage WHERE id=:id",
                id=ticket,
            )
        ).one()
        assert (row.pool, row.neuron_estimate) == ("granite", 142674)
