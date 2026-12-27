"""Run only on localhost. Two real processes and an isolated synthetic moderator."""

import asyncio
import json
import os
import secrets
import subprocess
import sys
import uuid
from pathlib import Path

import asyncpg
import httpx
from dotenv import load_dotenv
from redis.asyncio import Redis
from websockets.asyncio.client import connect

root = Path(__file__).resolve().parents[1]
os.chdir(root / "server")
sys.path.insert(0, str(root / "server"))
load_dotenv(root / ".env")


def child(port):
    import threading

    import uvicorn
    from app import ai, bus

    async def synthetic(text):
        return text == "test shot"

    ai.moderate = synthetic
    bus.identifier = str(port)
    server = uvicorn.Server(
        uvicorn.Config(
            "app.main:app",
            port=port,
            access_log=False,
            log_level="error",
            timeout_graceful_shutdown=3,
        )
    )

    def stop():
        sys.stdin.readline()
        server.should_exit = True

    threading.Thread(target=stop, daemon=True).start()
    server.run()


async def recv(ws, kind):
    while True:
        e = json.loads(await asyncio.wait_for(ws.recv(), 8))
        if e["type"] == kind:
            return e


async def run():
    schema = "nodes_" + uuid.uuid4().hex
    os.environ.update(
        TEST_SCHEMA=schema,
        AI_ENABLED="0",
        MAIL_TRANSPORT="disabled",
        PUSH_ENABLED="0",
        JWT_SECRET=secrets.token_hex(40),
        REDIS_URL="redis://127.0.0.1:56379",
    )
    conn = await asyncpg.connect(os.environ["DATABASE_URL"].replace("+asyncpg", ""))
    await conn.execute("CREATE SCHEMA " + schema)
    procs = {}
    urls = {p: f"http://127.0.0.1:{p}/api" for p in (8015, 8016)}
    try:
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
        async with (
            Redis.from_url(os.environ["REDIS_URL"], decode_responses=True) as r,
            httpx.AsyncClient() as client,
            r.pubsub() as sub,
        ):
            await sub.subscribe("krikbuzz:" + schema)
            for port in urls:
                procs[port] = subprocess.Popen(
                    [sys.executable, __file__, str(port)], stdin=subprocess.PIPE
                )
            for url in urls.values():
                for _ in range(80):
                    try:
                        if (await client.get(url + "/health")).is_success:
                            break
                    except httpx.HTTPError:
                        pass
                    await asyncio.sleep(0.15)
                else:
                    raise RuntimeError("Node boot failed")
            first, second = urls.values()
            from argon2 import PasswordHasher

            await conn.execute(
                f"INSERT INTO {schema}.users (name,email,digest) VALUES ('Synthetic','nodes@example.test',$1)",
                PasswordHasher().hash("nodes-only-test"),
            )
            user = (
                await client.post(
                    first + "/auth/login",
                    json=dict(
                        email="nodes@example.test",
                        password="nodes-only-test",
                    ),
                )
            ).json()
            h = {"Authorization": "Bearer " + user["token"]}

            async def fan(port):
                return await connect(
                    f"ws://127.0.0.1:{port}/ws?matchId=demo&since=0", proxy=None
                )

            a, b = await asyncio.gather(fan(8015), fan(8016))
            path = "/matches/demo"
            m = (await client.get(second + "/matches")).json()[0]
            assert (
                await client.post(
                    first + path + "/predictions",
                    headers=h,
                    json=dict(**m["window"], bucket="6-10"),
                )
            ).is_success
            assert (
                await client.post(
                    second + path + "/chat", headers=h, json={"text": "test shot"}
                )
            ).is_success
            x, y = await asyncio.gather(recv(a, "chat"), recv(b, "chat"))
            assert x == y
            for _ in range(m["lastSeq"] + 1):
                x, y = await asyncio.gather(recv(a, "ball"), recv(b, "ball"))
            assert x["seq"] == y["seq"]
            while True:
                item = await sub.get_message(ignore_subscribe_messages=True, timeout=4)
                if item:
                    p, raw = item["data"].split(" ", 1)
                    if json.loads(raw).get("seq") == x["seq"]:
                        break
            last = x["seq"]
            print("Owner", p, "exiting after", last)
            procs[int(p)].stdin.close()
            survivor = b if int(p) == 8015 else a
            await asyncio.to_thread(procs[int(p)].wait, 8)
            while True:
                msg = await recv(survivor, "ball")
                assert msg["seq"] == last + 1
                last += 1
                if msg["over"] == m["window"]["over"] and msg["complete"]:
                    break
            await recv(survivor, "rankings")
            url = second if int(p) == 8015 else first
            assert (await client.get(url + path + "/leaderboard")).json()[
                "leaderboard"
            ][0]["total"] == 1
            await survivor.close()
            print("Recovered through", last, "with settled pick")
    finally:
        for proc in procs.values():
            if not proc.stdin.closed:
                proc.stdin.close()
            await asyncio.to_thread(proc.wait, 10)
        await conn.execute("DROP SCHEMA " + schema + " CASCADE")
        await conn.close()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        child(int(sys.argv[1]))
    else:
        asyncio.run(asyncio.wait_for(run(), 75))
