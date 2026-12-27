"""Competition smoke test over loopback HTTP and WebSocket, in a fresh schema.

Run with the server virtualenv from the project root. Only fixture setup has
access to the database and server modules. The scheduler is paused, so a real
admin POST can drive each scripted delivery without racing a wall clock.
"""

import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
import httpx
import uvicorn
from dotenv import dotenv_values
from websockets.asyncio.client import connect

ROOT = Path(__file__).resolve().parents[1]
MATCH = "/api/matches/demo"
PICKS = MATCH + "/predictions"
CHAT = MATCH + "/chat"
SIMULATE = MATCH + "/simulate"
BOARD = MATCH + "/leaderboard"


async def receive(ws, kind):
    async with asyncio.timeout(5):
        while True:
            event = json.loads(await ws.recv())
            if event["type"] in ("sync", "comments", "rankings"):
                continue
            assert event["type"] == kind, (kind, event["type"])
            if kind == "ball":
                assert type(event["seq"]) is int
            return event


def verify_ball(event, seq, outcome):
    assert event["type"] == "ball" and event["matchId"] == "demo"
    assert type(event["seq"]) is int and event["seq"] == seq
    assert event["outcome"] == outcome
    assert event["striker"] and event["bowler"]
    assert event["striker"] in event["comment"] and event["bowler"] in event["comment"]
    assert event["commentStatus"] == "deterministic"
    assert {"runs", "wickets", "legalBalls"} <= event["score"].keys()
    assert {"bat", "bowl", "active", "partnership", "wd", "nb", "freeHit"} <= event[
        "patch"
    ].keys()
    assert {
        "cycle",
        "innings",
        "over",
        "ballInOver",
        "overRuns",
        "complete",
        "ended",
        "window",
        "result",
    } <= event.keys()
    assert event["wicket"] is (outcome == "W")
    assert event["legal"] is (outcome not in ("wd", "nb", "nb4"))
    assert event["extras"] == int(not event["legal"])
    runs = {"wd": 0, "nb": 0, "nb4": 4, "W": 0}.get(outcome, outcome)
    assert event["batterRuns"] == int(runs)
    assert event["totalRuns"] == int(runs) + event["extras"]


async def check(client, ws_url, promote, schedule, inbox):
    async def api(path, body=None, token=None, status=200):
        headers = {"Authorization": "Bearer " + token} if token else {}
        reply = await client.request(
            "GET" if body is None else "POST", path, headers=headers, json=body
        )
        assert reply.status_code == status, (path, reply.status_code, status)
        assert reply.headers["content-type"].startswith("application/json")
        if status == 429:
            assert reply.headers["retry-after"] == "10"
        return reply.json()

    async def account(name, admin=False):
        login = dict(email=name + "@example.test", password=secrets.token_hex(16))
        if not admin:
            result = await api("/api/auth/signup", dict(login, name=name))
            assert result["user"]["role"] == "fan" and result["user"]["username"]
            assert result["user"]["email_verified"] is False and result["user"]["provisional"]
            assert (await api(PICKS, token=result["token"]))["picks"] == []
            session = await api("/api/auth/login", login)
            assert session["user"] == result["user"]
            return result["user"]["id"], session["token"]
        pending = await api("/api/auth/signup", dict(login, name=name, username=name))
        code = await asyncio.wait_for(inbox.get(), 5)
        signup = await api(
            "/api/auth/signup/verify", dict(attempt=pending["attempt"], code=code)
        )
        uid = signup["user"]["id"]
        assert type(uid) is int and uid > 0
        assert signup["user"] == dict(
            id=uid, name=name, verified=True, email_verified=True, provisional=False, username=name, role="fan"
        )
        assert (await api(PICKS, token=signup["token"]))["picks"] == []
        if admin:
            await promote(uid)
        session = await api("/api/auth/login", login)
        assert session["user"] == dict(
            id=uid,
            name=name,
            verified=True,
            email_verified=True,
            provisional=False,
            username=name,
            role="admin" if admin else "fan",
        )
        assert isinstance(session["token"], str) and session["token"]
        return uid, session["token"]

    assert await api("/api/health") == {"status": "ok"}
    (demo,) = await api("/api/matches")
    assert demo["id"] == "demo" and demo["lastSeq"] == 0
    fans = [await account(name) for name in ("First", "Second", "Third")]
    _, admin = await account("Operator", admin=True)
    uid, fan = fans[0]
    await api(SIMULATE, {}, status=401)
    await api(SIMULATE, {}, fan, 403)
    await api(PICKS, token="invalid", status=401)
    await api(CHAT, {"text": "Great shot"}, status=401)

    outcomes = []

    async def bowl(*script):
        for outcome in script:
            await schedule(outcome)
            assert await api(SIMULATE, {}, admin) == {"status": "running"}
            outcomes.append(outcome)

    async def history(since):
        data = await api(MATCH + f"/balls?since={since}")
        assert set(data) == {"balls"} and isinstance(data["balls"], list)
        return data["balls"]

    async with connect(ws_url + "0", proxy=None) as ws:
        await bowl("1")
        first = await receive(ws, "ball")
        verify_ball(first, 1, "1")
        assert first["window"] == {"innings": 1, "over": 2}
        target = {"innings": 1, "over": 2}
        picks = [dict(target, bucket=b) for b in ("0-5", "6-10", "11+")]
        await api(PICKS, picks[1], status=401)
        await api(PICKS, dict(target, bucket="other"), fan, 422)
        for (_, token), pick in zip(fans, picks, strict=True):
            assert await api(PICKS, pick, token) == dict(
                pick, cycle=1, status="accepted"
            )
        await api(PICKS, picks[1], fan, 409)
        assert (await api(BOARD))["leaderboard"] == []

        await api(CHAT, {"text": "idiot"}, admin, 422)
        await api(CHAT, {"text": "might get nasty"}, admin, 503)
        sent = []
        for n in range(5):
            body = {"text": "Great shot" + "!" * n}
            msg = await api(CHAT, body, fan)
            assert msg["text"] == body["text"] and msg["uid"] == uid
            assert (await receive(ws, "chat"))["message"] == msg
            sent.append(msg["id"])
        await api(CHAT, {"text": "Great over"}, fan, 429)
        copy = {"text": "Nice bowling"}
        saved = await api(CHAT, copy, fans[1][1])
        assert await api(CHAT, copy, fans[1][1]) == saved
        assert (await receive(ws, "chat"))["message"] == saved
        sent.append(saved["id"])
        assert [m["id"] for m in (await api(CHAT))["messages"]] == sent

        await bowl("2", "3", "0", "0", "0")
        opening = [first] + [await receive(ws, "ball") for _ in range(5)]
        assert opening == await history(0)
        assert opening[-1]["score"] == dict(runs=6, wickets=0, legalBalls=6)

    # The client goes offline at 1.0 overs. Closing a window on an illegal
    # first delivery must reject even an account with no previous prediction.
    await bowl("wd")
    denied = await api(PICKS, picks[0], admin, 409)
    assert denied["detail"] == "Prediction window closed"
    await bowl("nb4", "6", "0", "W", "1", "2", "0")
    snapshot = await api(MATCH + "/snapshot")
    assert snapshot["lastSeq"] == len(outcomes)
    assert snapshot["balls"] == await history(0)
    assert snapshot["cards"][0]["overs"] == [6, 15]
    assert snapshot["totals"] == [dict(runs=21, wickets=1, legalBalls=12)]
    assert snapshot["balls"][-1]["score"] == snapshot["totals"][0]
    board = await api(BOARD)
    assert board["cycle"] == 1
    assert [r["id"] for r in board["leaderboard"]] == [u for u, _ in reversed(fans)]
    for (user, token), pick, points in zip(fans, picks, (0, 3, 10), strict=True):
        private = await api(PICKS, token=token)
        assert private["leaderboard"] == board["leaderboard"]
        assert private["picks"] == [
            dict(pick, status="settled", actual=15, points=points)
        ]
        row = next(r for r in board["leaderboard"] if r["id"] == user)
        assert (row["points"], row["correct"], row["total"]) == (
            points,
            int(points == 10),
            1,
        )

    async def ask(question):
        reply = await api(MATCH + "/ask", {"question": question})
        assert reply["source"]["seq"] == len(outcomes)
        assert isinstance(reply["answer"], str) and reply["answer"]
        return reply["answer"]

    assert "21/1 in 2.0 overs" in await ask("Score?")
    assert "only answer questions grounded" in await ask("Where is Paris?")
    await bowl(*["W"] * 6)
    await api(PICKS, dict(picks[0], over=4), fan)
    await bowl("W", "W", "W")
    assert (await api(PICKS, token=fan))["picks"][0]["status"] == "void"
    assert await api(BOARD) == board
    await bowl("6")
    assert "Target 22" in await ask("Target?")
    await bowl("6", "6", "4")
    first_end = len(outcomes)
    # A full tied match makes the reconnect span two database batches.
    await bowl("1")
    await api(PICKS, dict(picks[0], cycle=1), fan, 409)
    assert await api(BOARD) == {"cycle": 2, "leaderboard": []}
    assert (await api(PICKS, token=fan))["picks"] == []
    await bowl(*["1"] * 239)
    archive = await history(0)
    assert archive[:6] == opening and len(archive) == len(outcomes)
    for seq, (event, outcome) in enumerate(zip(archive, outcomes, strict=True), 1):
        verify_ball(event, seq, outcome)
        assert event["cycle"] == (1 if seq <= first_end else 2)
    assert (
        archive[first_end - 1]["result"]
        == snapshot["battingOrder"][1] + " won by 10 wicket(s)"
    )
    assert archive[-1]["result"] == "Match tied"
    assert archive[first_end - 1]["upcoming"] == archive[first_end]["toss"]
    for cursor in (6, first_end - 1, first_end, 255, 256, len(archive)):
        assert await history(cursor) == archive[cursor:]
    async with connect(ws_url + "6", proxy=None, max_queue=1) as ws:
        assert await receive(ws, "ball") == archive[6]
        # Publish again before draining the replay on this same connection.
        await bowl("4")
        for event in archive[7:]:
            assert await receive(ws, "ball") == event
        live = await receive(ws, "ball")
        verify_ball(live, len(outcomes), "4")
        assert live["cycle"] == 3 and live["score"] == dict(
            runs=4, wickets=0, legalBalls=1
        )
        assert await history(len(archive)) == [live]
        (latest,) = await api("/api/matches")
        assert latest["id"] == "demo" and latest["lastSeq"] == len(outcomes)
        assert latest["totals"] == [live["score"]]
        # Require a later chat event so a duplicate of the last delivery
        # cannot go unnoticed when the socket closes.
        message = await api(CHAT, {"text": "Great over!"}, fans[2][1])
        assert (await receive(ws, "chat"))["message"] == message
        assert [m["id"] for m in (await api(CHAT))["messages"]] == [message["id"]]
        sent.append(message["id"])
    print(
        f"Contract passed: {len(outcomes)} deliveries, 3 cycles, {len(archive) - 6} replayed, {len(sent)} chats"
    )


async def serve(db):
    from app import main, simulator, mail

    inbox = asyncio.Queue()

    async def capture(email, purpose, code):
        await inbox.put(code)

    mail.require_delivery = lambda: None
    mail.deliver = capture

    async def promote(uid):
        await db.execute(
            "UPDATE users SET role='admin',version=version+1 WHERE id=$1", uid
        )

    async def schedule(outcome):
        simulator.draw = lambda *_: outcome
        await db.execute("UPDATE matches SET due=now() WHERE id='demo'")

    main.simulate = asyncio.Event().wait
    assert not main.ai.config.enabled and simulator.period == 2.5
    config = uvicorn.Config(main.app, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{sock.getsockname()[1]}"
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(20):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("Local server failed to start")
                    await asyncio.sleep(0.05)
            async with httpx.AsyncClient(
                base_url="http://" + address, trust_env=False
            ) as client:
                await check(
                    client,
                    f"ws://{address}/ws?matchId=demo&since=",
                    promote,
                    schedule,
                    inbox,
                )
        finally:
            server.should_exit = True
            await task


async def run():
    url = dotenv_values(ROOT / ".env")["DATABASE_URL"]
    parsed = urlsplit(url)
    if parsed.hostname not in ("localhost", "127.0.0.1", "::1") or parsed.query:
        raise ValueError("Use a local PostgreSQL URL without connection overrides")
    schema = "contract_" + secrets.token_hex(16)
    os.environ.update(
        DATABASE_URL=url,
        TEST_SCHEMA=schema,
        JWT_SECRET=secrets.token_hex(48),
        AI_ENABLED="0",
        REDIS_URL="",
        PUSH_ENABLED="0",
        PYTHON_DOTENV_DISABLED="1",
        APP_ENV="development",
        MAIL_TRANSPORT="disabled",
        DELIVERY_INTERVAL_SECONDS="2.5",
    )
    db = await asyncpg.connect(
        url.replace("+asyncpg", ""), server_settings={"search_path": schema}
    )
    try:
        await db.execute("CREATE SCHEMA " + schema)
        try:
            assert await db.fetchval("SELECT current_schema()") == schema
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"], check=True
            )
            await serve(db)
        finally:
            await db.execute("DROP SCHEMA " + schema + " CASCADE")
    finally:
        await db.close()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization to enable assertions")
    os.chdir(ROOT / "server")
    sys.path.insert(0, str(Path.cwd()))
    asyncio.run(run())
