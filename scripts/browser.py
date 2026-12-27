"""Disposable schema for browser checks. No test users in the demo."""

import asyncio
import os
import secrets
import subprocess
import sys
import uuid
from pathlib import Path

import asyncpg
import uvicorn
from dotenv import load_dotenv

root = Path(__file__).resolve().parents[1]
os.chdir(root / "server")
sys.path.insert(0, str(root / "server"))
load_dotenv(root / ".env")
schema = "browser_" + uuid.uuid4().hex
os.environ.update(
    TEST_SCHEMA=schema,
    APP_ENV="development",
    MAIL_TRANSPORT="disabled",
    JWT_SECRET=secrets.token_hex(40),
    AI_ENABLED="0",
    AI_LIVE_VALIDATION_ENABLED="0",
    PUSH_ENABLED="0",
    ORIGINS="http://127.0.0.1:8013",
    REDIS_URL="",
)


def mock_ai():
    """Exercise the actual workers and adapters with only in-memory HTTP responses."""
    import httpx
    import json

    os.environ.update(
        KRIKBUZZ_MOCK_AI="1",
        AI_COMMENTARY_MODE="all",
        AI_FREE_ONLY_CONFIRMED="1",
        AI_COMMENTARY_PROVIDER="cloudflare",
        AI_ASK_PROVIDER="gemini",
        AI_SUMMARY_PROVIDER="groq",
        AI_MODERATION_PROVIDER="cloudflare",
        AI_PROVIDER_FALLBACK_ENABLED="0",
        GROQ_API_KEY="mock",
        GEMINI_API_KEY="mock",
        CLOUDFLARE_API_TOKEN="mock",
        CLOUDFLARE_ACCOUNT_ID="1" * 32,
        CLOUDFLARE_NEURONS_PER_DAY="500",
        CLOUDFLARE_MODEL="@cf/ibm-granite/granite-4.0-h-micro",
        CLOUDFLARE_MODERATION_MODEL="@cf/cloudflare/clef-flash",
        AI_MODEL="openai/gpt-oss-20b",
        GEMINI_MODEL="gemini-3.1-flash-lite",
        DELIVERY_INTERVAL_SECONDS="0.6",
    )
    for name in ("GROQ", "GEMINI", "CLOUDFLARE"):
        for suffix in ("RPM", "RPD", "INPUT_TPM", "OUTPUT_TPM", "TPD"):
            os.environ[name + "_" + suffix] = "100000"
    for pool in ("BACKGROUND", "MODERATION", "ASK"):
        for suffix in ("PER_HOUR", "TOKENS_PER_HOUR"):
            os.environ[pool + "_" + suffix] = "100000"
    from app import providers, simulator
    from itertools import chain, repeat

    sequence = chain(["4"] + ["W"] * 10 + ["6"], repeat("1"))
    simulator.draw = lambda *_: next(sequence)

    calls = {
        "four": "X hits a four off Y.",
        "bowled": "Y bowls X.",
        "six": "X hits Y for six.",
        "one run": "X takes a single off Y.",
    }

    async def reply(req):
        await asyncio.sleep(0.12)
        if req.url.host == "api.cloudflare.com":
            if req.url.path.endswith("clef-flash"):
                result = {"answers": {"unsafe": {"type": "noul", "noul": 0.01}}}
            else:
                # The adaptive worker may switch between single and keyed
                # multi-delivery prompts even within this short match.
                prompt = json.loads(req.content)["messages"][1]["content"]
                if "\n" in prompt:
                    lines = [row.split(" ", 1) for row in prompt.splitlines()]
                    result = {
                        "response": "\n".join(f"{k} {calls[v]}" for k, v in lines)
                    }
                else:
                    result = {"response": calls[prompt]}
            data = dict(success=True, result=result)
        elif req.url.host == "generativelanguage.googleapis.com":
            payload = json.loads(
                json.loads(req.content)["contents"][0]["parts"][0]["text"]
            )
            pair = next(m for m in payload["metrics"] if m.startswith("pair: "))
            # Let the real simulator advance while this synthetic answer is pending.
            await asyncio.sleep(0.75)
            phrase = "The pair have added " + pair.removeprefix("pair: ") + "."
            data = {
                "candidates": [
                    {"finishReason": "STOP", "content": {"parts": [{"text": phrase}]}}
                ]
            }
        else:
            assert req.url.host == "api.groq.com"
            data = {"choices": [{"finish_reason": "stop", "message": {"content": "1"}}]}
        return httpx.Response(200, json=data)

    providers._client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    # Exercise only the in-memory adapter. The process environment stays offline.
    assert not providers.config.enabled and os.environ["AI_ENABLED"] == "0"
    providers.config.enabled = True


async def run():
    from local_mail import check_local, install

    check_local()
    conn = await asyncpg.connect(os.environ["DATABASE_URL"].replace("+asyncpg", ""))
    await conn.execute("CREATE SCHEMA " + schema)
    try:
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
        if "--restart" in sys.argv:
            from argon2 import PasswordHasher

            await conn.execute(
                f"INSERT INTO {schema}.users(name,email,digest) VALUES ('Restart Fan','restart@example.test',$1)",
                PasswordHasher().hash("test-restart-only"),
            )
            os.environ["KRIKBUZZ_TEST_PYTHON"] = sys.executable
            return (
                await asyncio.to_thread(
                    subprocess.run, ["node", "restart.mjs"], cwd=root / "web"
                )
            ).returncode
        if "--toss" in sys.argv:
            os.environ.update(DELIVERY_INTERVAL_SECONDS="2.5")
            from app import simulator
            from itertools import cycle

            # Short but complete fixtures under the normal clock. The real
            # engine still performs every transition, toss, commit and push.
            outcomes = cycle(["W"] * 10 + ["wd"])
            simulator.draw = lambda *_: next(outcomes)
        elif "--chat-cycles" in sys.argv:
            os.environ.update(DELIVERY_INTERVAL_SECONDS="0.6", KRIKBUZZ_CHAT_CYCLES="1")
            from app import simulator

            simulator.draw = lambda *_: "W"
        elif "--mock-ai" in sys.argv:
            mock_ai()
        else:
            # Keep the real clock, scorer, settlement and WebSocket paths. Only
            # the isolated schema's draw is fixed so an over always opens on a
            # wide and finishes with seven runs.
            from itertools import cycle
            from app import simulator

            outcomes = cycle(("wd", "1", "0", "4", "0", "0", "1"))
            simulator.draw = lambda *_: next(outcomes)
            os.environ["KRIKBUZZ_BROWSER_FIXTURE"] = "1"
        install(root / ".local" / schema)
        server = uvicorn.Server(
            uvicorn.Config(
                "app.main:app",
                port=8013,
                timeout_graceful_shutdown=3,
                access_log=False,
                log_level="warning",
            )
        )
        job = asyncio.create_task(server.serve())
        while not server.started:
            if job.done():
                await job
                raise RuntimeError("Test server did not start")
            await asyncio.sleep(0.1)
        try:
            cmd = ["node", "node_modules/@playwright/test/cli.js", "test"]
            if "--toss" in sys.argv:
                cmd = ["node", "../scripts/toss-timing.cjs"]
            elif "--chat-cycles" in sys.argv:
                cmd.extend(["--grep", "Fan Chat lifecycle"])
            elif "--mock-ai" in sys.argv:
                cmd.extend(["--grep", "mocked adapters"])
            elif "--grep" in sys.argv:
                cmd.extend(["--grep", sys.argv[sys.argv.index("--grep") + 1]])
            result = await asyncio.to_thread(subprocess.run, cmd, cwd=root / "web")
            if "--toss" in sys.argv and result.returncode == 0:
                from app.db import audit

                await audit()
            if "--mock-ai" in sys.argv and result.returncode == 0:
                rows = await conn.fetch(
                    "SELECT kind,count(*) n FROM "
                    + schema
                    + ".ai_usage WHERE outcome='ok' GROUP BY kind"
                )
                print("Mock HTTP calls", {r["kind"]: r["n"] for r in rows})
                assert {r["kind"] for r in rows} == {
                    "commentary",
                    "summary",
                    "match_summary",
                    "ask",
                    "moderation",
                }
        finally:
            server.should_exit = True
            await asyncio.wait_for(job, 12)
    finally:
        await conn.execute("DROP SCHEMA " + schema + " CASCADE")
        await conn.close()
    return result.returncode


# The Windows proactor may leave closed Chrome transports registered on rapid reload.
sys.exit(asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop))
