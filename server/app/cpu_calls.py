"""One constrained local decoder. No provider fallback, fan data or internet URLs."""

import asyncio
from collections import defaultdict, deque
import os
import json

import httpx

from app.domain import reaction

# Only fixed loopback or the private Compose service, with no proxy or redirects.
HOSTS = {"loopback": "http://127.0.0.1:18544", "compose": "http://commentator:8080"}


class LocalCalls:
    def __init__(self):
        self.client = None
        self.library = defaultdict(lambda: deque(maxlen=6))
        self.last = ""
        self.scope = None

    async def close(self):
        if self.client:
            await self.client.aclose()
            self.client = None
        self.library.clear()
        self.last = ""
        self.scope = None

    async def prepare(self):
        # HTTPX initializes its trust store synchronously. Keep that work off
        # both the event loop and the first delivery's deadline.
        if self.client is None:
            self.client = await asyncio.to_thread(
                httpx.AsyncClient,
                base_url=HOSTS[os.getenv("LOCAL_COMMENTARY_HOST", "loopback")],
                trust_env=False,
                timeout=2.25,
                limits=httpx.Limits(max_connections=1),
            )

    async def decode(self, ball):
        await self.prepare()
        async with self.client.stream(
            "POST", "/v1/chat/completions", json=reaction.request(ball, self.last)
        ) as response:
            response.raise_for_status()
            data = bytearray()
            async for block in response.aiter_bytes():
                data.extend(block)
                if len(data) > 8192:
                    return None
        result = json.loads(data)
        (choice,) = result["choices"]
        if choice["finish_reason"] == "stop":
            return choice["message"]["content"]

    async def call(self, ball, remaining):
        scope = ball["matchId"], ball["cycle"], ball["innings"]
        if scope != self.scope:
            self.library.clear()
            self.scope, self.last = scope, ""
        entries = self.library[reaction.category(ball)]
        try:
            async with asyncio.timeout(min(2.25, remaining - 0.12)):
                text = await self.decode(ball)
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError):
            text = None
        line = reaction.bind(ball, text)
        if line and text != self.last:
            self.last = text
            if text not in entries:
                entries.append(text)
            return line, "done"
        # Only reuse validated words. Never cache the names, scores or dismissal.
        for _ in range(len(entries)):
            text = entries[0]
            entries.rotate(-1)
            if text != self.last and (line := reaction.bind(ball, text)):
                self.last = text
                return line, "cached"
        return None, "failed"


decoder = LocalCalls()
