"""One short-lived viewer signal per match, never on the scoring path."""

import asyncio
import time

from app import ai_config

GRACE = ai_config.number("AI_VIEWER_GRACE_SECONDS", 30, 3, 600)


class Presence:
    def __init__(self):
        self.shared = False
        self.checked = None
        self.remote = False
        self.touch()

    def touch(self):
        self.last = time.monotonic()

    def active(self, clients):
        now = time.monotonic()
        if clients or now - self.last < GRACE:
            return True
        # Prefer prompt updates under a partition. Quotas remain in PostgreSQL.
        return self.shared and (
            self.checked is None or now - self.checked > 3 or self.remote
        )

    async def heartbeat(self, redis, key, clients):
        self.shared = True
        try:
            async with asyncio.timeout(1):
                if clients:
                    # Never delete a shared lease on disconnect. Other instances
                    # may still be serving viewers and refreshing this same key.
                    await redis.set(key, "1", ex=GRACE)
                    self.remote = True
                else:
                    self.remote = bool(await redis.exists(key))
            self.checked = time.monotonic()
        except Exception:
            self.checked = None


viewers = Presence()
running = False


def active():
    from app.realtime import hub

    # The production simulator and WebSockets run in one process. Idle
    # grace, a failed heartbeat and a new process are not proof of viewing.
    if ai_config.viewers_only:
        return running and bool(hub.viewing)
    # Standalone replayers and ad-hoc process() calls have no viewer monitor.
    return not running or viewers.active(hub.clients)


async def monitor(redis, channel, clients):
    try:
        while True:
            await viewers.heartbeat(redis, channel + ":viewers", clients)
            await asyncio.sleep(1)
    finally:
        viewers.shared = False
        viewers.checked = None
