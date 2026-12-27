"""Read-only proxy smoke test. Run on stdin in the app container."""

import asyncio
import json
import os
import ssl
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlsplit

from websockets.asyncio.client import connect

origin = os.environ["ORIGINS"]
host = urlsplit(origin).hostname
tls = ssl.create_default_context()


class Proxy(HTTPSConnection):
    def connect(self):
        # Test the local reverse proxy even before DNS caches have converged.
        # Keep certificate validation and the real public SNI.
        self.sock = tls.wrap_socket(
            self._create_connection(("caddy", 443), timeout=5), server_hostname=host
        )


def get(path, secure=True):
    conn = Proxy(host, timeout=6) if secure else HTTPConnection("caddy", timeout=6)
    try:
        conn.request("GET", path, headers={"Host": host})
        response = conn.getresponse()
        body = response.read()
        if not secure:
            assert (
                response.status == 308
                and response.headers["Location"] == f"https://{host}/"
            )
        else:
            assert response.status == 200, (path, response.status)
            if path.startswith("/api/"):
                assert response.headers["Cache-Control"] == "no-store"
                return json.loads(body)
            assert response.headers["Cache-Control"] == "no-cache"
            return body
    finally:
        conn.close()


async def main():
    get("/", secure=False)
    assert b'id="root"' in get("/scorecard")
    assert b"krik-shell-" in get("/sw.js")
    assert get("/api/health")["status"] == "ok"
    path = "/api/matches/demo/snapshot"
    seq = get(path)["lastSeq"]
    async with asyncio.timeout(15):
        async with connect(
            f"wss://{host}/ws?matchId=demo&since={seq}&health=1",
            host="caddy",
            port=443,
            origin=origin,
            ssl=tls,
            proxy=None,
        ) as ws:
            received = 0
            while received < 2:
                event = json.loads(await ws.recv())
                if event["type"] == "ball":
                    received += 1
                    assert event["seq"] == seq + received
    assert get(path)["lastSeq"] >= seq + received
    print("HTTPS, shell, API and WSS passed through sequence", seq + received)


if not __debug__:
    raise SystemExit("Run with Python assertions enabled")
asyncio.run(main())
