"""Redis only shortens notification latency. Every durable record remains in PostgreSQL."""

import asyncio
import json
import logging
import os
import uuid

from app.realtime import hub
from app import presence
from redis.asyncio import Redis

channel = "krikbuzz:" + os.getenv("TEST_SCHEMA", "demo")
identifier = uuid.uuid4().hex
log = logging.getLogger("uvicorn.error")


async def send(redis):
    while True:
        payload = await hub.bus.get()
        try:
            # A half-open publisher must not strand the queue. Idle
            # subscribers can legitimately wait indefinitely between balls.
            async with asyncio.timeout(2):
                await redis.publish(channel, identifier + " " + payload)
        except Exception:
            hub.dirty = True
            await asyncio.sleep(1)


async def run(url):
    hub.bus = asyncio.Queue(256)
    async with Redis.from_url(
        url, decode_responses=True, socket_connect_timeout=2
    ) as redis:
        publisher = asyncio.create_task(send(redis))
        heartbeat = asyncio.create_task(presence.monitor(redis, channel, hub.clients))
        try:
            while True:
                try:
                    async with redis.pubsub() as sub:
                        await sub.subscribe(channel)
                        async for msg in sub.listen():
                            if msg["type"] != "message":
                                continue
                            source, raw = msg["data"].split(" ", 1)
                            if source != identifier:
                                hub.publish(json.loads(raw), remote=True)
                except Exception:
                    log.warning("Redis unavailable, using database recovery")
                    hub.dirty = True
                    await asyncio.sleep(2)
        finally:
            publisher.cancel()
            heartbeat.cancel()
            await asyncio.gather(publisher, heartbeat, return_exceptions=True)
            hub.bus = None
