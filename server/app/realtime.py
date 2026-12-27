import asyncio
import json
import logging
from dataclasses import dataclass, field

from app.db import ReadGroup, engine, history, query
from app.presence import viewers
from fastapi import WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

log = logging.getLogger("uvicorn.error")


async def boundary(conn):
    return (await query(conn, "SELECT seq FROM matches WHERE id='demo'")).one().seq


@dataclass(eq=False)
class Client:
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(128))
    overflow: bool = False


class Hub:
    def __init__(self):
        self.clients = set()
        self.viewing = set()
        self.audience_start = 0
        self.high = 0
        self.repairs = 0
        self.bus = None
        self.dirty = False
        self.boundaries = ReadGroup()

    def publish(self, event, remote=False):
        payload = json.dumps(event, separators=(",", ":"))
        if self.bus is not None and not remote:
            try:
                self.bus.put_nowait(payload)
            except asyncio.QueueFull:
                self.dirty = True
        seq = event["seq"] if event["type"] == "ball" else 0
        self.high = max(self.high, seq)
        message = (seq, payload)
        for client in self.clients:
            try:
                client.queue.put_nowait(message)
            except asyncio.QueueFull:
                client.overflow = True

    async def monitor(self):
        checks = 0
        previous = None
        while True:
            await asyncio.sleep(0.4)
            if not self.clients:
                continue
            try:
                checks += 1
                async with engine.connect() as conn:
                    high = await boundary(conn)
                    if checks % 5 == 0:
                        secondary = (
                            await query(
                                conn,
                                """SELECT
                            (SELECT max(id) FROM chat WHERE match='demo') AS msg,
                            (SELECT max(finished) FROM jobs WHERE match='demo'
                             AND finished IS NOT NULL) AS comment""",
                            )
                        ).one()
                        if (
                            self.dirty
                            or previous is None
                            or previous.msg != secondary.msg
                        ):
                            self.publish({"type": "sync"}, remote=True)
                        if previous is None or previous.comment != secondary.comment:
                            self.publish({"type": "comments"}, remote=True)
                        previous = secondary
                        self.dirty = False
                if high > self.high:
                    # A node may have been idle for days. Signal the newest
                    # commit only. Writers repair from their own cursors.
                    (ball,) = await history(high - 1, high)
                    if high > self.high:
                        skipped = high > self.high + 1
                        self.publish(ball, remote=True)
                        if skipped or ball["complete"] or ball["ended"]:
                            self.publish({"type": "rankings"}, remote=True)
            except Exception:
                log.warning("High-water check unavailable")

    async def connect(self, ws: WebSocket, since: int):
        client = Client()
        self.clients.add(client)
        cursor = since

        async def replay(high):
            nonlocal cursor
            while cursor < high:
                batch = await history(cursor, high)
                for ball in batch:
                    async with asyncio.timeout(5):
                        await ws.send_json(ball)
                    cursor += 1
                    if cursor % 32 == 0:
                        # ASGI sends can complete without yielding to the simulator.
                        await asyncio.sleep(0)

        async def write():
            nonlocal cursor
            high = await self.boundaries.run(boundary)
            if cursor > high:
                await ws.close(1008, "Cursor ahead of match")
                return
            await replay(high)
            # A large replay may outlast the notification queue. Rebase
            # atomically on the newest observed commit, then ask for fresh
            # secondary data. New notifications enter the replacement queue.
            refresh = client.overflow
            while client.overflow:
                client.queue = asyncio.Queue(client.queue.maxsize)
                client.overflow = False
                await replay(self.high)
            if ws.query_params.get("ready") == "1":
                await asyncio.wait_for(
                    ws.send_json({"type": "ready", "lastSeq": cursor}), 5
                )
            if refresh:
                for kind in ("sync", "comments", "rankings"):
                    await asyncio.wait_for(ws.send_json({"type": kind}), 5)
            # Charge only for deliveries after a viewer has caught up. Health
            # probes still exercise live WSS but never start paid-capable work.
            if ws.query_params.get("health") != "1":
                if not self.viewing:
                    self.audience_start = max(self.high, cursor)
                self.viewing.add(client)
            while not client.overflow:
                seq, payload = await client.queue.get()
                if seq and seq <= cursor:
                    continue
                if seq > cursor + 1:
                    self.repairs += 1
                    await replay(seq - 1)
                await asyncio.wait_for(ws.send_text(payload), 5)
                if seq:
                    cursor = seq
            await ws.close(1013, "Reconnect with last sequence")

        async def read():
            while True:
                if (await ws.receive())["type"] == "websocket.disconnect":
                    return

        tasks = []
        try:
            await ws.accept()
            tasks = [asyncio.create_task(f()) for f in (read, write)]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except TimeoutError:
            try:
                await asyncio.wait_for(
                    ws.close(1013, "Reconnect with last sequence"), 1
                )
            except (WebSocketDisconnect, OSError, RuntimeError, TimeoutError):
                pass
        except (WebSocketDisconnect, OSError):
            pass
        except RuntimeError as exc:
            # Uvicorn can close the transport in receive() just before the
            # concurrent writer runs. Never hide unrelated replay failures.
            if not (
                getattr(ws, "client_state", None) is WebSocketState.DISCONNECTED
                and str(exc).startswith(
                    "Unexpected ASGI message 'websocket.send', after sending 'websocket.close'"
                )
            ):
                raise
        finally:
            self.clients.discard(client)
            self.viewing.discard(client)
            viewers.touch()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


hub = Hub()
