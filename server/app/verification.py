"""Email ownership proofs. Only opaque attempt handles cross the browser boundary."""

import asyncio
import hashlib
import hmac
import logging
import os
import secrets
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import Field

from app import auth, mail
from app.db import engine, query

router = APIRouter(prefix="/api/auth")
Purpose = Literal["signup", "reset"]
log = logging.getLogger("uvicorn.error")
key = hmac.digest(auth.secret.encode(), b"krikbuzz/email/v1", "sha256")
invalid = "Invalid or expired code. Request a new code if needed."


class Attempt(auth.Body):
    attempt: str = Field(pattern=r"^[0-9a-f]{64}$")


class Proof(Attempt):
    code: str = Field(pattern=r"^[0-9]{6}$")


class Reset(Attempt):
    password: str = Field(min_length=8, max_length=128)


def mac(purpose, handle, code=""):
    return hmac.digest(key, f"{purpose}:{handle}:{code}".encode(), "sha256")


async def cleanup():
    while True:
        try:
            async with engine.begin() as conn:
                await query(conn, "DELETE FROM email_challenges WHERE expires <= now()")
        except Exception:
            log.warning("Email challenge cleanup deferred")
        await asyncio.sleep(60)


async def dispatch(email, purpose, attempt, code):
    # No database connection held during SMTP. Failed deliveries never become usable.
    try:
        await mail.deliver(email, purpose, code)
        async with engine.begin() as conn:
            await query(
                conn,
                "UPDATE email_challenges SET ready=true WHERE attempt=:id",
                id=attempt,
            )
    except Exception:
        log.warning("Verification delivery failed")


async def budget(request, email, purpose):
    mail.require_delivery()
    address = hashlib.sha256(email.encode()).hexdigest()
    await auth.limit("mail:ip:" + request.client.host, 15, 600)
    await auth.limit(f"mail:cooldown:{purpose}:" + address, 1, 60)
    await auth.limit("mail:address:" + address, 5, 3600)
    if os.getenv("MAIL_TRANSPORT") == "ses":
        await auth.limit("mail:pace", 1, 1)
    try:
        cap = int(os.getenv("MAIL_DAILY_LIMIT", "150"))
    except ValueError:
        raise HTTPException(503, "Email verification unavailable.") from None
    await auth.limit("mail:daily", min(cap, 150), 86400)


async def start(purpose, request, tasks, body=None, previous=None):
    # A resend needs the last attempt handle. It cannot be requested by email alone.
    if previous:
        async with engine.connect() as conn:
            old = (
                await query(
                    conn,
                    """SELECT email,name,username,digest FROM email_challenges
                    WHERE attempt=:id AND purpose=:p AND proof IS NOT NULL AND expires>now()""",
                    id=mac(purpose, previous),
                    p=purpose,
                )
            ).first()
        if not old:
            raise HTTPException(400, invalid)
        email = old.email
    else:
        email = body.email
    if purpose == "signup" and not previous:
        async with engine.connect() as conn:
            if (
                await query(
                    conn,
                    "SELECT 1 FROM users WHERE lower(username)=lower(:u)",
                    u=body.username,
                )
            ).first():
                raise HTTPException(409, "Username unavailable. Choose another.")
    await budget(request, email, purpose)
    name = username = digest = None
    if purpose == "signup":
        if previous:
            name, username, digest = old.name, old.username, old.digest
        else:
            name, username = body.name, body.username
            async with auth.hash_slots:
                digest = await asyncio.to_thread(auth.hasher.hash, body.password)

    handle = secrets.token_hex(32)
    attempt = mac(purpose, handle)
    code = f"{secrets.randbelow(1_000_000):06d}"
    async with engine.begin() as conn:
        if previous:
            found = (
                await query(
                    conn,
                    """SELECT 1 FROM email_challenges WHERE attempt=:id
                AND proof IS NOT NULL AND expires>clock_timestamp() FOR UPDATE""",
                    id=mac(purpose, previous),
                )
            ).first()
            if not found:
                raise HTTPException(400, invalid)
        user = (
            await query(
                conn, "SELECT id,version FROM users WHERE email=:email", email=email
            )
        ).first()
        timing = (
            await query(
                conn,
                """INSERT INTO email_challenges
            (email,purpose,attempt,proof,expires,name,username,digest,uid,version)
            VALUES (:email,:p,:id,:proof,now()+interval '5 minutes',:name,:username,:digest,:uid,:v)
            ON CONFLICT(email,purpose) DO UPDATE SET
                attempt=excluded.attempt,proof=excluded.proof,expires=excluded.expires,
                name=excluded.name,username=excluded.username,digest=excluded.digest,
                uid=excluded.uid,version=excluded.version,ready=false,failures=0
            RETURNING expires,clock_timestamp() AS server_time""",
                email=email,
                p=purpose,
                id=attempt,
                proof=mac(purpose, handle, code),
                name=name,
                username=username,
                digest=digest,
                uid=user.id if user else None,
                v=user.version if user else None,
            )
        ).one()
    # Return the same shape and run delivery after the response for unknown
    # reset accounts and duplicate emails. Neither can activate a challenge.
    if (purpose == "reset") == bool(user):
        tasks.add_task(dispatch, email, purpose, attempt, code)
    return {
        "attempt": handle,
        "destination": email[0] + "•••@" + email.rsplit("@", 1)[1],
        "retryAfter": 60,
        "expiresAt": timing.expires,
        "serverTime": timing.server_time,
    }


@router.post("/signup")
async def signup(body: auth.Signup, request: Request, tasks: BackgroundTasks):
    if body.username is None:
        return await auth.provisional(body, request)
    return await start("signup", request, tasks, body=body)


@router.post("/reset")
async def forgot(body: auth.Address, request: Request, tasks: BackgroundTasks):
    return await start("reset", request, tasks, body=body)


@router.post("/{purpose}/resend")
async def resend(
    purpose: Purpose, body: Attempt, request: Request, tasks: BackgroundTasks
):
    await auth.limit("mail:resend:" + request.client.host, 30, 600)
    return await start(purpose, request, tasks, previous=body.attempt)


@router.post("/{purpose}/verify")
async def verify(purpose: Purpose, body: Proof, request: Request, response: Response):
    await auth.limit("mail:verify:" + request.client.host, 60, 600)
    attempt = mac(purpose, body.attempt)
    async with engine.begin() as conn:
        row = (
            await query(
                conn,
                """SELECT * FROM email_challenges
            WHERE attempt=:id AND purpose=:p AND proof IS NOT NULL
            AND failures<5 AND expires>clock_timestamp() FOR UPDATE""",
                id=attempt,
                p=purpose,
            )
        ).first()
        if not row:
            raise HTTPException(400, invalid)
        if not row.ready or not hmac.compare_digest(
            row.proof, mac(purpose, body.attempt, body.code)
        ):
            await query(
                conn,
                "UPDATE email_challenges SET failures=failures+1 WHERE attempt=:id",
                id=attempt,
            )
        elif purpose == "reset" and row.uid:
            grant = secrets.token_hex(32)
            await query(
                conn,
                """UPDATE email_challenges SET proof=NULL, attempt=:grant,
                  expires=now()+interval '5 minutes' WHERE attempt=:id""",
                grant=mac("grant", grant),
                id=attempt,
            )
            return {"attempt": grant}
        elif purpose == "signup" and not row.uid:
            await auth.lock_address(conn, row.email)
            await query(
                conn, "DELETE FROM email_challenges WHERE attempt=:id", id=attempt
            )
            user = (
                await query(
                    conn,
                    """INSERT INTO users(email,name,username,digest,role,verified_at)
                 VALUES (:e,:n,:u,:d,'fan',now()) ON CONFLICT DO NOTHING
                 RETURNING id,name,role,version,username,verified_at""",
                    e=row.email,
                    n=row.name,
                    u=row.username,
                    d=row.digest,
                )
            ).first()
            if user:
                await auth.retire_provisional(conn, row.email)
                return auth.session(user, response)
            raise HTTPException(
                409, "Account details unavailable. Change your username or log in."
            )
    # Commit the failed attempt before raising.
    raise HTTPException(400, invalid)


@router.post("/reset/complete")
async def complete(body: Reset, request: Request, response: Response):
    await auth.limit("mail:complete:" + request.client.host, 20, 600)
    grant = mac("grant", body.attempt)
    async with engine.connect() as conn:
        if not (
            await query(
                conn,
                "SELECT 1 FROM email_challenges WHERE attempt=:g AND proof IS NULL AND expires>now()",
                g=grant,
            )
        ).first():
            raise HTTPException(400, invalid)
    async with auth.hash_slots:
        digest = await asyncio.to_thread(auth.hasher.hash, body.password)
    async with engine.begin() as conn:
        row = (
            await query(
                conn,
                """DELETE FROM email_challenges WHERE attempt=:g
              AND purpose='reset' AND proof IS NULL AND expires>clock_timestamp()
              RETURNING uid,version,email""",
                g=grant,
            )
        ).first()
        if not row:
            raise HTTPException(400, invalid)
        updated = (
            await query(
                conn,
                """UPDATE users SET digest=:d,version=version+1,
            verified_at=coalesce(verified_at,now()) WHERE id=:uid AND email=:e AND version=:v
            RETURNING id""",
                uid=row.uid,
                v=row.version,
                e=row.email,
                d=digest,
            )
        ).first()
        if not updated:
            raise HTTPException(400, invalid)
        await query(conn, "DELETE FROM subscriptions WHERE uid=:uid", uid=row.uid)
    auth.clear_session(response)
    return {"ok": True}
