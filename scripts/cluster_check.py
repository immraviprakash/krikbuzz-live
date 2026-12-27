"""Rehearse the Linux release on loopback with disposable volumes and a local CA."""

import asyncio
import json
import os
import re
import secrets
import ssl
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, ExitStack
from datetime import datetime
from pathlib import Path

import httpx
from websockets.asyncio.client import connect as async_connect
from websockets.sync.client import connect
from websockets.exceptions import InvalidStatus

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://127.0.0.1"
MATCH = "/api/matches/demo"
project = "kriktest" + secrets.token_hex(8)
prefix = f"10.233.{secrets.randbelow(250) + 1}"
env = dict(
    os.environ,
    KRIK_MAIL_FILE="./deploy/mail.env.example",
    KRIK_AI_FILE="./deploy/ai.env.example",
    APP_TAG=project,
    PUBLIC_HOST="127.0.0.1",
    PROXY_NETWORK=prefix,
)
for key in ("KRIK_DB_PASSWORD", "PG_SUPERUSER_PASSWORD", "JWT_SECRET"):
    env[key] = secrets.token_hex(48)
compose = [
    "compose",
    "-p",
    project,
    "--env-file",
    "deploy/production.env.example",
    "-f",
    "compose.production.yaml",
]


def docker(*args):
    result = subprocess.run(
        ["docker", *args],
        cwd=ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        check=True,
        timeout=300,
    )
    return result.stdout.strip()


def stack(*args):
    return docker(*compose, *args)


def sql(statement):
    return stack(
        "exec",
        "-T",
        "db",
        "psql",
        "-At",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        "krik",
        "-d",
        "krik",
        "-c",
        statement,
    )


def redis(*args):
    return stack("exec", "-T", "redis", "redis-cli", "--raw", *args)


def wait_for(test, seconds=20):
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        try:
            if test():
                return
        except httpx.TransportError:
            pass
        time.sleep(0.35)
    raise TimeoutError(test)


class Fan:
    def __init__(self, sockets, url, since=0, **opts):
        self.cursor = since
        self.socket = sockets.enter_context(
            connect(
                url.replace("http", "ws", 1)
                + f"/ws?matchId=demo&since={since}&ready=1",
                proxy=None,
                **opts,
            )
        )
        assert self.read("ready")["lastSeq"] == self.cursor

    def read(self, kind):
        deadline = time.monotonic() + 10
        while True:
            event = json.loads(self.socket.recv(timeout=deadline - time.monotonic()))
            if event["type"] == "ball":
                self.cursor += 1
                assert event["seq"] == self.cursor, (self.cursor, event["seq"])
                self.last = event
            if event["type"] == kind:
                return event


def synchronized(a, b):
    target = max(a.cursor, b.cursor) + 1
    for fan in (a, b):
        while fan.cursor < target:
            fan.read("ball")
    assert a.last == b.last
    return target


def proxy_check(client, https, tls):
    http = "http://" + stack("port", "caddy", "80")
    assert client.get(http + "/api/health").status_code == 308
    health = client.get(https + "/api/health")
    assert (
        health.json() == {"status": "ok"}
        and health.headers["cache-control"] == "no-store"
    )
    home = client.get(https + "/")
    assert "content-security-policy" in home.headers
    assert "strict-transport-security" in home.headers
    assert client.get(https + "/profile").content == home.content
    for path in ("/sw.js", "/appearance.js", "/index.html"):
        assert (
            client.get(https + path).raise_for_status().headers["cache-control"]
            == "no-cache"
        )
    assets = re.findall(r'"/assets/[^"]+"', home.text)
    assert assets
    for path in assets:
        assert (
            "immutable"
            in client.get(https + path.strip('"'))
            .raise_for_status()
            .headers["cache-control"]
        )
    assert client.get(https + "/.env").status_code == 404
    assert client.post(https + MATCH + "/ask", content=b"x" * 8193).status_code == 413
    with ExitStack() as sockets:
        try:
            Fan(sockets, https, ssl=tls, origin="https://untrusted.invalid")
        except InvalidStatus as exc:
            assert exc.response.status_code == 403
        else:
            raise AssertionError("Untrusted WebSocket origin accepted")
        Fan(sockets, https, ssl=tls, origin=ORIGIN).read("ball")
    from argon2 import PasswordHasher

    password = secrets.token_hex(16)
    digest = PasswordHasher().hash(password)
    sql(
        f"INSERT INTO users(name,email,digest) VALUES ('Fixture','fixture@example.test','{digest}')"
    )
    assert (
        client.post(
            https + "/api/auth/reset", json={"email": "fixture@example.test"}
        ).status_code
        == 503
    )
    account = client.post(
        https + "/api/auth/login",
        headers={"Origin": ORIGIN, "X-Forwarded-For": "192.0.2.123"},
        json=dict(email="fixture@example.test", password=password),
    )
    cookie = account.raise_for_status().headers["set-cookie"].lower()
    assert all(s in cookie for s in ("secure", "httponly", "samesite=strict"))
    address = sql("SELECT scope FROM limits WHERE scope LIKE 'auth:%'")
    assert address.startswith("auth:") and address not in (
        "auth:192.0.2.123",
        f"auth:{prefix}.2",
    ), address
    print(
        "HTTPS, WSS, origins, forwarded address, private files, caching and secure session passed"
    )
    return {"Authorization": "Bearer " + account.json()["token"]}


async def wss_smoke(https, tls, since):
    url = https.replace("https", "wss", 1) + f"/ws?matchId=demo&since={since}&ready=1"
    start = time.monotonic()
    async with asyncio.timeout(20), AsyncExitStack() as sockets:

        async def join():
            ws = await sockets.enter_async_context(
                async_connect(url, proxy=None, origin=ORIGIN, ssl=tls)
            )
            cursor = since
            while True:
                event = json.loads(await ws.recv())
                if event["type"] == "ball":
                    cursor += 1
                    assert event["seq"] == cursor
                if event["type"] == "ready":
                    assert cursor == event["lastSeq"]
                    return ws, cursor

        fans = await asyncio.gather(*(join() for _ in range(50)))
        elapsed = time.monotonic() - start
        high = max(cursor for _, cursor in fans)
        lags = []

        async def receive(ws, cursor):
            while cursor < high + 3:
                event = json.loads(await ws.recv())
                if event["type"] == "ball":
                    cursor += 1
                    assert event["seq"] == cursor
                    if cursor > high:
                        lags.append(
                            time.time()
                            - datetime.fromisoformat(event["committedAt"]).timestamp()
                        )

        await asyncio.gather(*(receive(*fan) for fan in fans))
        print(
            f"50 WSS ready in {elapsed:.3f}s. {len(lags)}/150 live receipts for seq "
            f"{high + 1}-{high + 3}, delivery lag {min(lags) * 1000:.1f} to {max(lags) * 1000:.1f}ms"
        )
        assert len(lags) == 150 and max(lags) < 1


def check_workers():
    # A synthetic eligible row and a one-request ledger. No generation or provider code.
    sql("""UPDATE jobs SET status='pending', deadline=now()+interval '60 seconds'
           WHERE kind='commentary' AND seq=(SELECT max(seq) FROM deliveries)""")
    probe = """
import asyncio, uuid
from app import ai, ai_quota as q
async def probe():
    jobs = await ai.claim(["commentary"], uuid.uuid4())
    try:
        await q.reserve("fixture", "offline", "ask", 10, 2, q.Limits(1,10,100,100,100,1,2,10,100))
        budget = "allowed"
    except q.Unavailable as exc:
        budget = exc.reason
    print(len(jobs), budget)
    await ai.engine.dispose()
asyncio.run(probe())
"""

    def once(index):
        return stack(
            "exec", "-T", "--index", str(index), "app", "python", "-c", probe
        ).split()

    with ThreadPoolExecutor(2) as workers:
        claims, budgets = zip(*workers.map(once, (1, 2)))
    assert sorted(claims) == ["0", "1"] and sorted(budgets) == [
        "allowed",
        "minute_quota",
    ]
    print("Two processes shared one job lease and one offline reservation")


def exercise(client, https, headers):
    def app(index):
        return "http://" + stack("port", "--index", str(index), "app", "8000")

    left, right = app(1), app(2)
    channel = "krikbuzz:demo"
    wait_for(lambda: redis("pubsub", "numsub", channel).endswith("\n2"))
    with ExitStack() as sockets:
        a, b = Fan(sockets, left), Fan(sockets, right)
        synchronized(a, b)
        wait_for(lambda: redis("get", channel + ":viewers") == "1")
        snapshot = client.get(left + MATCH + "/snapshot").json()
        assert snapshot == client.get(right + MATCH + "/snapshot").json()
        pick = dict(**snapshot["window"], bucket="6-10")
        for url, status in ((left, 200), (right, 409)):
            assert (
                client.post(
                    url + MATCH + "/predictions", headers=headers, json=pick
                ).status_code
                == status
            )
        texts = [
            "Great shot",
            "Nice catch",
            "Great shot",
            "Lovely bowling",
            "Wow",
            "Go team",
        ]
        for i, text in enumerate(texts):
            response = client.post(
                (left, right)[i % 2] + MATCH + "/chat",
                headers=headers,
                json={"text": text},
            )
            assert response.status_code == (429 if i == 5 else 200)
            if i not in (2, 5):
                assert a.read("chat") == b.read("chat")
        assert len(client.get(right + MATCH + "/chat").json()["messages"]) == 4
        print(
            "Shared snapshots, ownership, chat publication, deduplication and rate limit passed"
        )
        stack("stop", "redis")
        start = synchronized(a, b)
        end = synchronized(a, b)
        stack("start", "redis")
        wait_for(lambda: redis("pubsub", "numsub", channel).endswith("\n2"))
        print(
            f"Redis outage covered sequences {start}-{end}, both subscribers recovered"
        )
        stopped = stack("ps", "-q", "app").splitlines()
        assert len(stopped) == 2
        first = next(
            cid
            for cid in stopped
            if docker("inspect", "-f", "{{.Name}}", cid).endswith("-1")
        )
        cursor = synchronized(a, b)
        docker("stop", first)
        b.read("ball")
        other = Fan(sockets, right, cursor)
        assert other.cursor >= b.cursor
        other.socket.close()
        docker("start", first)
        left = app(1)
        wait_for(lambda: client.get(left + "/api/health").is_success)
        a = Fan(sockets, left, cursor)
        synchronized(a, b)
        assert client.post(
            left + MATCH + "/chat", headers=headers, json={"text": "Perfect shot"}
        ).is_success
        assert a.read("chat") == b.read("chat")
        print(
            f"Backend restart and cross-instance replay from {cursor} through {a.cursor} passed"
        )

        def mine(url):
            return (
                client.get(url + MATCH + "/predictions", headers=headers)
                .raise_for_status()
                .json()
            )

        wait_for(lambda: mine(left)["picks"][0]["status"] == "settled", seconds=50)
        result = mine(right)
        assert mine(left) == result and len(result["picks"]) == 1
        assert result["leaderboard"][0]["total"] == 1
        assert result["leaderboard"][0]["points"] == result["picks"][0]["points"]
        check_workers()
        seq = synchronized(a, b)
        stack("restart", "db")
        wait_for(lambda: client.get(https + "/api/health").is_success)
        assert synchronized(a, b) > seq
        assert mine(right) == result
        print(
            f"PostgreSQL reconnect and exactly one settled prediction verified at sequence {a.cursor}"
        )
    wait_for(lambda: redis("exists", channel + ":viewers") == "0")
    stack(
        "up",
        "-d",
        "--no-build",
        "--no-deps",
        "--force-recreate",
        "--wait",
        "--scale",
        "app=1",
        "app",
    )
    wait_for(lambda: client.get(https + "/api/health").is_success)
    assert client.post(https + "/api/auth/session").json()["user"]["name"] == "Fixture"
    assert mine(https) == result
    balls = client.get(https + MATCH + "/balls?since=0").json()["balls"]
    assert len(balls) > a.cursor and [x["seq"] for x in balls] == list(
        range(1, len(balls) + 1)
    )
    stamps = [datetime.fromisoformat(ball["committedAt"]) for ball in balls]
    gaps = [(y - x).total_seconds() for x, y in zip(stamps, stamps[1:])]
    normal = gaps[: seq - 1]  # Stop this window just before the intentional DB restart.
    print(
        f"First {seq} deliveries: min {min(normal):.3f}s, max {max(normal):.3f}s. "
        f"Including DB restart and replacement: max {max(gaps):.3f}s"
    )
    assert min(gaps) >= 2.4 and max(normal) <= 3
    print(
        "Presence expiry, single-node replacement, persistent login and history passed through",
        len(balls),
    )


def rehearse(directory):
    # Explicitly force local issuance and never install the throwaway root in a trust store.
    proxy = directory / "Caddyfile"
    proxy.write_text(
        (ROOT / "deploy/Caddyfile")
        .read_text()
        .replace(
            "{\n",
            "{\n\tlocal_certs\n\tdefault_sni 127.0.0.1\n\tskip_install_trust\n",
            1,
        )
    )
    override = directory / "test.yaml"
    override.write_text(f"""services:
  app:
    restart: "no"
    environment:
      AI_VIEWER_GRACE_SECONDS: "3"
    ports: ["127.0.0.1::8000"]
  caddy:
    restart: "no"
    volumes:
      - "{proxy.as_posix()}:/etc/caddy/Caddyfile:ro"
    ports: !override ["127.0.0.1::80", "127.0.0.1::443"]
  db:
    restart: "no"
  redis:
    restart: "no"
""")
    stack("config", "--quiet")
    compose.extend(["-f", str(override)])
    services = json.loads(stack("config", "--format", "json"))["services"]
    for service in services.values():
        for port in service.get("ports", []):
            if port.get("host_ip") != "127.0.0.1":
                raise RuntimeError("Unsafe port binding")
    stack("build", "app")
    try:
        stack(
            "up",
            "-d",
            "--wait",
            "--wait-timeout",
            "100",
            "--no-build",
            "--scale",
            "app=2",
        )
        assert sql("SELECT rolsuper FROM pg_roles WHERE rolname=current_user") == "f"
        print(
            "New database at migration", sql("SELECT version_num FROM alembic_version")
        )
        https = "https://" + stack("port", "caddy", "443")
        ca = stack(
            "exec", "-T", "caddy", "cat", "/data/caddy/pki/authorities/local/root.crt"
        )
        tls = ssl.create_default_context(cadata=ca)
        with httpx.Client(verify=tls, trust_env=False) as client:
            headers = proxy_check(client, https, tls)
            since = client.get(https + MATCH + "/snapshot").json()["lastSeq"]
            asyncio.run(wss_smoke(https, tls, since))
            exercise(client, https, headers)
    finally:
        stack("down", "--volumes")
        docker("image", "rm", "krikbuzz:" + project)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O so all acceptance assertions are active")
    if env.get("DOCKER_CONTEXT"):
        env.pop("DOCKER_HOST", None)
    endpoint = env.get("DOCKER_HOST") or docker(
        "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
    )
    if not endpoint.startswith(("unix://", "npipe:////./pipe/")):
        raise SystemExit("Local Docker is required")
    with tempfile.TemporaryDirectory(prefix=project) as tmp:
        rehearse(Path(tmp))
