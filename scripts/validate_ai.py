"""Fixed synthetic probes. Before --live verify free tier and remaining capacity
for every selected account independently. The local ledger cannot prove either.
"""

import argparse
import asyncio
import logging
import os
import sys
import time
from pathlib import Path
from statistics import mean, median

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from app.db import engine
from app import providers as p, ai_config as cfg
from app.ai_quota import Limits, neurons
from app.domain import ask_phrasing, commentator, cricket

state = cricket.initial()
for seq, outcome in enumerate("1406", start=1):
    state, ball = cricket.advance(state, outcome)
    ball["seq"] = seq
focus = ask_phrasing.focus_for("catch me up")
metrics = ask_phrasing.insights(state["cards"][0], None, focus)

# No automatic retries or fallback. The database also enforces one probe per
# model per rolling 24 hours, even when two operators run this simultaneously.
PLAN = (
    (
        "cloudflare",
        cfg.GRANITE,
        "commentary",
        commentator.PROMPT,
        commentator.payload(ball),
    ),
    ("cloudflare", cfg.CLEF, "moderation", "", {"text": "Kya over tha, yaar!"}),
    (
        "groq",
        cfg.GROQ,
        "ask",
        ask_phrasing.INSTRUCTION,
        {"focus": focus, "metrics": metrics},
    ),
    (
        "gemini",
        cfg.GEMINI,
        "summary",
        "Choose the most natural cricket summary. Respond with one option number starting at 1, nothing else.",
        {"allowed": ["Mumbai finish at 180/5.", "Mumbai make 180 for five."]},
    ),
)


# Alternative synthetic cases are opt-in, never additional calls in the
# default plan. Both reuse the same per-model guard and campaign accounting.
ABUSE = "Tum idiot ho, shut up!"
ALTERNATIVES = {
    "gemini-ask": ("gemini", cfg.GEMINI, "ask", *PLAN[2][3:]),
    "clef-abuse": ("cloudflare", cfg.CLEF, "moderation", "", {"text": ABUSE}),
}


async def run(live, cloudflare_only=False, only=None):
    if live and not (
        cfg.enabled
        and cfg.free_only
        and not cfg.fallback
        and cfg.reserve_percent >= 20
        and os.getenv("AI_LIVE_VALIDATION_ENABLED") == "1"
        and os.getenv("TEST_SCHEMA", "public") == "public"
    ):
        raise SystemExit("Live validation disabled")
    if (
        live
        and (
            Path(__file__).resolve().parents[1] / ".local" / "ai-production-ledger"
        ).exists()
    ):
        raise SystemExit("Production owns the shared ledger. Local diagnostics locked.")
    tasks = []
    units = 0
    tokens = 0
    cf_tokens = 0
    selected = {probe[2]: probe for probe in PLAN}
    if only:
        selected.update(ALTERNATIVES)
    models = set()
    for label, (name, model, kind, instruction, data) in selected.items():
        if cloudflare_only and name != "cloudflare":
            continue
        if only and label not in only:
            continue
        if model in models:
            raise SystemExit("Choose only one probe per model per rolling day")
        models.add(model)
        count = 2 if name == "cloudflare" else 1
        route = p.Route(
            name,
            model,
            Limits(
                count, count, 2048 * count, 512 * count, 2560 * count, 20, 1, 2, 5120
            ),
        )
        if not cfg.configured(name):
            raise SystemExit("Missing provider configuration for " + name)
        if cfg.model(name, kind) != model or not cfg.approved(name, kind, model):
            raise SystemExit("Unexpected model or endpoint for " + kind)
        *_, inp, out = p.request(route, kind, instruction, data)
        units += neurons(model, inp, out)
        tokens += inp + out
        if name == "cloudflare":
            cf_tokens += inp + out
        print(name, kind, "maximum reserved tokens", inp, out)
        if inp > 2048 or out > 512:
            raise SystemExit("Plan exceeds validation limits")
        tasks.append((route, kind, instruction, data))
    print("Total reservation", tokens, "tokens,", units / 1e6, "Cloudflare Neurons")
    if len(tasks) > 4 or tokens > 3349 or units > 3_953_229:
        raise SystemExit("Plan exceeds aggregate validation limits")
    if cf_tokens > 1242:
        raise SystemExit("Plan exceeds Cloudflare validation limits")
    if not live:
        print("Dry run. No external requests.")
        return
    await execute(tasks)


async def execute(tasks):
    elapsed = []
    for route, kind, instruction, data in tasks:
        start = time.perf_counter()
        try:
            async with asyncio.timeout(cfg.timeout):
                line, usage = await p.dispatch(
                    route, kind, instruction, data, validation=True
                )
        except (p.Unavailable, TimeoutError) as exc:
            reason = exc.reason if isinstance(exc, p.Unavailable) else "timeout"
            print(
                route.name,
                kind,
                reason,
                "ms",
                round(1000 * (time.perf_counter() - start)),
            )
            raise SystemExit("Stopped at provider or quota guard") from None
        except Exception as exc:
            raise SystemExit(f"Stopped at {kind} ({type(exc).__name__})") from None
        duration = round(1000 * (time.perf_counter() - start))
        elapsed.append(duration)
        if kind == "ask":
            line = ask_phrasing.validate(line, metrics)
        elif kind == "commentary":
            line = commentator.bind(ball, line, [])
        print(
            route.name,
            kind,
            "ms",
            duration,
            "reported tokens",
            usage,
            "result",
            line,
        )
        if not usage:
            raise SystemExit("Missing usage. Full reservation retained.")
        expected = "block" if data.get("text") == ABUSE else "allow"
        if not line or (kind == "moderation" and line != expected):
            raise SystemExit("Rejected " + kind)
    print(
        "Accepted", len(elapsed), "mean ms", mean(elapsed), "median ms", median(elapsed)
    )


async def main():
    # HTTP client INFO logs include the account-specific REST URL.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--cloudflare-only", action="store_true")
    group.add_argument(
        "--only", choices=[*(probe[2] for probe in PLAN), *ALTERNATIVES], nargs="+"
    )
    args = parser.parse_args()
    try:
        await run(args.live, args.cloudflare_only, args.only)
    finally:
        await p.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
