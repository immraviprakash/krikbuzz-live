import asyncio
import hashlib
import os
import secrets
import re
import time
from typing import Annotated

import jwt
from app.db import engine, query
from app.simulator import tick
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

router = APIRouter(prefix="/api")


def signing_secret():
    value = os.getenv("JWT_SECRET", "")
    production = os.getenv("APP_ENV") == "production"
    if (
        len(value.strip()) < 32
        or production
        and (
            value != value.strip()
            or len(set(value)) < 10
            or any(
                word in value.lower()
                for word in ("change_me", "changeme", "replace_me", "placeholder")
            )
        )
    ):
        raise RuntimeError("Configure a random JWT_SECRET of at least 32 characters")
    if production and os.getenv("SECURE_COOKIE") != "1":
        raise RuntimeError("Production requires SECURE_COOKIE=1")
    return value


secret = signing_secret()
secure_cookie = os.getenv("SECURE_COOKIE") == "1"
hasher = PasswordHasher()
hash_slots = asyncio.Semaphore(3)
_prune_after = 0.0


async def limit(scope, cap=5, seconds=10):
    # The per-scope row lock serializes attempts even on different servers.
    global _prune_after
    async with engine.begin() as conn:
        if time.monotonic() >= _prune_after:
            _prune_after = time.monotonic() + 60
            # Keep the longest rolling window, including the daily mail cap.
            await query(
                conn,
                """DELETE FROM limits WHERE scope IN (
                    SELECT scope FROM limits
                    WHERE hits[cardinality(hits)] < now() - interval '24 hours'
                    LIMIT 512 FOR UPDATE SKIP LOCKED)""",
            )
        # ON CONFLICT locks the current scope before testing its hits. Use
        # the clock after that wait, even when another instance owns the row.
        # A rejected request leaves its window intact and returns no row.
        row = (
            await query(
                conn,
                """INSERT INTO limits AS l(scope,hits)
                SELECT :s, ARRAY[clock_timestamp()] WHERE :cap > 0
                ON CONFLICT (scope) DO UPDATE
                SET hits=array_append(ARRAY(
                    SELECT t FROM unnest(l.hits) t
                    WHERE t>clock_timestamp()-make_interval(secs=>:secs)
                ),clock_timestamp())
                WHERE (SELECT count(*) FROM unnest(l.hits) t
                       WHERE t>clock_timestamp()-make_interval(secs=>:secs)) < :cap
                RETURNING scope""",
                s=scope,
                secs=float(seconds),
                cap=cap,
            )
        ).first()
    if not row:
        raise HTTPException(
            429,
            f"Too many attempts. Retry in {seconds} seconds.",
            headers={"Retry-After": str(seconds)},
        )


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def normalize(email):
    try:
        normalized = validate_email(
            email.strip(), test_environment=True, check_deliverability=False
        ).normalized.casefold()
        if len(normalized) > 254:
            raise ValueError("Invalid email")
        return normalized
    except EmailNotValidError as e:
        raise ValueError("Invalid email") from e


class Login(Body):
    # Keep the existing wire name for email clients.
    email: str = Field(max_length=254)
    password: str = Field(min_length=8, max_length=128)


class Address(Body):
    email: str = Field(max_length=254)
    _email = field_validator("email")(normalize)


RESERVED = frozenset(
    "admin administrator root system support staff moderator mod krikbuzz krikbuzzlive official security help info api postmaster abuse noreply webmaster guest anonymous bot".split()
)


class Handle(Body):
    username: str = Field(pattern=r"^[A-Za-z0-9_]{3,20}$")

    @field_validator("username")
    @classmethod
    def available(cls, value):
        key = value.lower().replace("_", "")
        if (
            not key
            or key in RESERVED
            or re.fullmatch(r"guest[0-9a-f]{14}", key)
            or re.fullmatch(
                r"(?:admin|administrator|root|system|moderator|support)[0-9]+", key
            )
        ):
            raise ValueError("Reserved username")
        return value


class Signup(Address):
    # Asking for a permanent handle starts the existing email proof flow.
    username: str | None = None

    @field_validator("username")
    @classmethod
    def handle(cls, value):
        return Handle(username=value).username if value is not None else None

    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=1, max_length=48)

    @field_validator("name")
    @classmethod
    def clean(cls, value):
        if not value.strip() or not value.isprintable():
            raise ValueError("Invalid name")
        return value.strip()


# This namespace cannot be a normalized email or an admin/reset lookup.
PROVISIONAL = "provisional:"


def alias(email):
    return PROVISIONAL + hashlib.sha256(email.encode()).hexdigest()


async def lock_address(conn, email):
    await query(conn, "SELECT pg_advisory_xact_lock(441,hashtext(:e))", e=email)


async def provisional(body, request):
    await limit("signup:ip:" + request.client.host, 15, 600)
    key = alias(body.email)
    # Never publish a caller-selected identity or reserve a permanent handle.
    suffix = secrets.token_hex(7)
    async with hash_slots:
        digest = await asyncio.to_thread(hasher.hash, body.password)
    async with engine.begin() as conn:
        await lock_address(conn, body.email)
        row = (await query(
            conn,
            """INSERT INTO users(email,name,username,digest)
            SELECT :key,:name,:handle,:digest
            WHERE NOT EXISTS (SELECT FROM users WHERE email=:email)
            ON CONFLICT DO NOTHING
            RETURNING id,name,role,version,username,verified_at,email""",
            email=body.email, key=key, digest=digest,
            name="Guest " + suffix, handle="guest_" + suffix,
        )).first()
        if not row:
            raise HTTPException(409, "Log in or request verified registration with a username.")
    return session(row)


async def retire_provisional(conn, email):
    # Preserve prior picks and chat under their original fan ID.
    await query(conn, """UPDATE users SET digest='', version=version+1
        WHERE email=:key AND verified_at IS NULL AND role='fan'""", key=alias(email))


def issue(user, kind, seconds):
    return jwt.encode(
        dict(
            sub=str(user.id), v=user.version, kind=kind, exp=int(time.time()) + seconds
        ),
        secret,
        algorithm="HS256",
    )


async def resolve(token, kind="access"):
    if not token or len(token) > 1024 or not token.isascii():
        raise HTTPException(401, "Please log in again")
    try:
        data = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            options={"require": ["sub", "exp", "v", "kind"]},
        )
        uid = int(data["sub"])
        if (
            data["kind"] != kind
            or type(data["exp"]) is not int
            or str(uid) != data["sub"]
            or not 0 < uid < 2**63
            or type(data["v"]) is not int
            or not 0 <= data["v"] < 2**31
        ):
            raise ValueError
    except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError):
        raise HTTPException(401, "Please log in again") from None
    async with engine.connect() as conn:
        row = (
            await query(
                conn,
                "SELECT id,name,role,version,username,verified_at,email FROM users WHERE id=:id AND version=:v AND digest<>''",
                id=uid,
                v=data["v"],
            )
        ).first()
    if not row:
        raise HTTPException(401, "Please log in again")
    return row


async def check_session(conn, user):
    # Serialize delayed writes with logout without locking during moderation.
    if not (
        await query(
            conn,
            "SELECT 1 FROM users WHERE id=:id AND version=:v FOR SHARE",
            id=user.id,
            v=user.version,
        )
    ).first():
        raise HTTPException(401, "Please log in again")


async def identity(request: Request):
    headers = request.headers.getlist("Authorization")
    if len(headers) != 1 or headers[0][:7].lower() != "bearer ":
        raise HTTPException(401, "Log in to continue")
    return await resolve(headers[0][7:])


User = Annotated[object, Depends(identity)]


def is_provisional(user):
    return getattr(user, "email", "").startswith(PROVISIONAL)


def session(user, response=None):
    if response is not None:
        response.set_cookie(
            "session",
            issue(user, "restore", 86400),
            max_age=86400,
            httponly=True,
            secure=secure_cookie,
            samesite="strict",
            path="/api/auth",
        )
    return {
        "user": dict(
            id=user.id,
            name=user.name,
            role=user.role,
            username=user.username,
            verified=user.verified_at is not None,
            email_verified=user.verified_at is not None,
            provisional=is_provisional(user),
        ),
        "token": issue(user, "access", 1800),
    }


@router.post("/auth/username")
async def claim(body: Handle, user: User):
    if is_provisional(user):
        raise HTTPException(403, "Verify your email through signup first.")
    from sqlalchemy.exc import IntegrityError

    try:
        async with engine.begin() as conn:
            row = (
                await query(
                    conn,
                    """UPDATE users SET username=:handle
                WHERE id=:uid AND version=:v AND username IS NULL
                RETURNING id,name,role,version,username,verified_at""",
                    uid=user.id,
                    v=user.version,
                    handle=body.username,
                )
            ).first()
    except IntegrityError:
        row = None
    if not row:
        raise HTTPException(409, "Username unavailable or already claimed.")
    return session(row)


@router.post("/auth/login")
async def login(body: Login, request: Request, response: Response):
    await limit("auth:" + request.client.host, 120, 60)
    identifier = body.email.strip()
    try:
        email = normalize(identifier) if "@" in identifier else None
    except ValueError:
        email = None
    handle = (
        identifier.lower() if re.fullmatch(r"[a-zA-Z0-9_]{3,20}", identifier) else None
    )
    async with engine.connect() as conn:
        row = (
            await query(
                conn,
                """SELECT * FROM users WHERE digest<>'' AND
                (email=:e OR email=:guest OR lower(username)=:u)
                ORDER BY (email=:e) DESC LIMIT 1""",
                guest=alias(email) if email else None,
                e=email,
                u=handle,
            )
        ).first()
    # One account bucket across aliases, in addition to the IP ceiling.
    key = row.email if row else identifier.casefold()
    account = hashlib.sha256(key.encode()).hexdigest()
    await limit(f"login:{request.client.host}:{account}", 10, 60)
    async with hash_slots:
        try:
            if row and await asyncio.to_thread(
                hasher.verify, row.digest, body.password
            ):
                return session(row, response)
            if not row:
                await asyncio.to_thread(hasher.hash, body.password)
        except (VerificationError, InvalidHashError):
            pass
    raise HTTPException(401, "Invalid email, username or password.")


def clear_session(response):
    response.delete_cookie(
        "session",
        path="/api/auth",
        secure=secure_cookie,
        httponly=True,
        samesite="strict",
    )


@router.post("/auth/session")
async def restore(request: Request, response: Response):
    if not request.cookies.get("session"):
        return None
    try:
        return session(await resolve(request.cookies["session"], "restore"))
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        clear_session(response)
        return None


@router.post("/auth/logout")
async def logout(user: User, response: Response):
    async with engine.begin() as conn:
        if not (
            await query(
                conn,
                "UPDATE users SET version=version+1 WHERE id=:id AND version=:v RETURNING id",
                id=user.id,
                v=user.version,
            )
        ).first():
            raise HTTPException(401, "Please log in again")
        await query(conn, "DELETE FROM subscriptions WHERE uid=:id", id=user.id)
    clear_session(response)
    return {"ok": True}


@router.post("/matches/demo/simulate")
async def simulate_now(user: User):
    if is_provisional(user) or user.role != "admin":
        raise HTTPException(403, "Administrator required")
    await tick()
    return {"status": "running"}


async def provision():
    email = normalize(input("Existing account email: "))
    async with engine.begin() as conn:
        if not (
            await query(
                conn,
                "UPDATE users SET role='admin',version=version+1 WHERE email=:e RETURNING id",
                e=email,
            )
        ).first():
            raise SystemExit("No such account")
    print("Access granted. Log in again.")


if __name__ == "__main__":
    asyncio.run(provision())
