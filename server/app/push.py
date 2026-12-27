import asyncio
import json
import logging
import os
from urllib.parse import urlsplit

import requests
from app.auth import Body, User, check_session, is_provisional, limit
from app.db import engine, query
from fastapi import APIRouter, HTTPException
from pydantic import Field
from pywebpush import WebPushException, webpush

router = APIRouter(prefix="/api/alerts")
enabled = os.getenv("PUSH_ENABLED") == "1" and all(
    os.getenv(k) for k in ("VAPID_PUBLIC", "VAPID_PRIVATE", "VAPID_SUBJECT")
)


class Keys(Body):
    p256dh: str = Field(pattern=r"^[A-Za-z0-9_-]{87}$")
    auth: str = Field(pattern=r"^[A-Za-z0-9_-]{22}$")


class Subscription(Body):
    endpoint: str = Field(max_length=1800)
    keys: Keys | None = None


@router.get("")
async def config(user: User):
    return {"key": os.getenv("VAPID_PUBLIC") if enabled else None}


@router.post("")
async def register(body: Subscription, user: User):
    if is_provisional(user):
        raise HTTPException(403, "Verify your email before enabling alerts.")
    await limit(f"alerts:{user.id}")
    try:
        url = urlsplit(body.endpoint)
    except ValueError:
        raise HTTPException(422, "Invalid endpoint")
    if (
        not body.endpoint.isascii()
        or not body.endpoint.isprintable()
        or " " in body.endpoint
        or url.fragment
        or not url.path.strip("/")
        or url.scheme != "https"
        or url.netloc
        not in (
            "fcm.googleapis.com",
            "updates.push.services.mozilla.com",
            "web.push.apple.com",
        )
    ):
        raise HTTPException(422, "Unsupported push service")
    async with engine.begin() as conn:
        await check_session(conn, user)
        if body.keys:
            if not enabled:
                raise HTTPException(503, "Alerts disabled")
            saved = await query(
                conn,
                """INSERT INTO subscriptions(uid,endpoint,keys) VALUES (:u,:e,:k)
                ON CONFLICT(endpoint) DO UPDATE SET keys=excluded.keys
                WHERE subscriptions.uid=excluded.uid RETURNING id""",
                u=user.id,
                e=body.endpoint,
                k=body.keys.model_dump_json(),
            )
            if not saved.first():
                raise HTTPException(409, "Subscription unavailable")
        else:
            await query(
                conn,
                "DELETE FROM subscriptions WHERE uid=:u AND endpoint=:e",
                u=user.id,
                e=body.endpoint,
            )
    return {"subscribed": bool(body.keys)}


class Direct(requests.Session):
    def request(self, *args, **kwargs):
        kwargs["allow_redirects"] = False
        return super().request(*args, **kwargs)


def deliver(row):
    try:
        with Direct() as session:
            webpush(
                subscription_info=dict(endpoint=row.endpoint, keys=row.keys),
                data=json.dumps(
                    {
                        "seq": row.seq,
                        "text": row.event["striker"]
                        + " bowled by "
                        + row.event["bowler"],
                    }
                ),
                vapid_private_key=os.environ["VAPID_PRIVATE"],
                vapid_claims={"sub": os.environ["VAPID_SUBJECT"]},
                timeout=5,
                ttl=60,
                requests_session=session,
            )
    except WebPushException as exc:
        if exc.response is not None and exc.response.status_code in (404, 410):
            return False
        raise
    return True


async def dispatch():
    # Dequeue before I/O for at-most-once attempts, including process failures.
    async with engine.begin() as conn:
        rows = await query(
            conn,
            """WITH taken AS (
            DELETE FROM alerts WHERE (subscription,match,seq) IN
            (SELECT subscription,match,seq FROM alerts ORDER BY seq LIMIT 4 FOR UPDATE SKIP LOCKED)
            RETURNING *)
            SELECT s.id,s.keys,s.endpoint,d.seq,d.event FROM taken t JOIN subscriptions s ON t.subscription=s.id
            JOIN deliveries d ON d.match=t.match AND d.seq=t.seq
            WHERE d.created>now()-interval '90 seconds'""",
        )
        batch = list(rows)

    async def handle(row):
        if not await asyncio.to_thread(deliver, row):
            async with engine.begin() as conn:
                await query(conn, "DELETE FROM subscriptions WHERE id=:i", i=row.id)

    await asyncio.gather(*(handle(row) for row in batch))
    return len(batch)


async def worker():
    while True:
        try:
            if not await dispatch():
                await asyncio.sleep(0.8)
        except Exception:
            logging.getLogger("uvicorn.error").warning("Wicket alert unavailable")
            await asyncio.sleep(1)
