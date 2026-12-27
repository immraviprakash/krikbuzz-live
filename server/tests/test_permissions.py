"""HTTP permission and ownership checks in conftest's disposable schema."""

import asyncio
import secrets
import time
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import jwt
import pytest
from accounts import existing_fan
from app import ai, auth, picks, push, simulator
from app.db import engine, match, query
from app.main import app
from argon2 import PasswordHasher

MATCH = "/api/matches/demo"
PICKS = MATCH + "/predictions"
CHAT = MATCH + "/chat"
ALERTS = "/api/alerts"
SESSION = "/api/auth/session"
LOGOUT = "/api/auth/logout"


def bearer(token):
    return {"Authorization": "Bearer " + token}


async def account(client, role="fan"):
    credentials = dict(email=uuid4().hex + "@example.test", password="isolated-fixture")
    response = await existing_fan(client, json=dict(credentials, name="अमित O’Neil")
    )
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {"token", "user"}
    assert set(data["user"]) == {
        "id", "name", "role", "username", "verified", "email_verified", "provisional"
    }
    assert data["user"]["email_verified"] is data["user"]["verified"]
    assert data["user"]["provisional"] is False
    assert data["user"]["role"] == "fan"
    uid = data["user"]["id"]
    if role == "admin":
        # Use only the server-side provisioning mechanism. Promotion revokes
        # both the original fan token and the original restoration cookie.
        async with engine.begin() as conn:
            await query(
                conn,
                "UPDATE users SET role='admin', version=version+1 WHERE id=:uid",
                uid=uid,
            )
        assert (
            await client.get(PICKS, headers=bearer(data["token"]))
        ).status_code == 401
        assert (await client.post(SESSION)).json() is None
        data = (await client.post("/api/auth/login", json=credentials)).json()
        assert data["user"]["role"] == "admin"
    return uid, bearer(data["token"])


def subscription():
    # No delivery worker runs in this fixture.
    return {
        "endpoint": "https://fcm.googleapis.com/fcm/send/" + uuid4().hex,
        "keys": {"p256dh": "A" * 87, "auth": "B" * 22},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["anonymous", "fan", "admin"])
async def test_permission_matrix(client, monkeypatch, role):
    monkeypatch.setattr(push, "enabled", True)
    monkeypatch.setenv("VAPID_PUBLIC", "fixture-public-key")
    tick = AsyncMock()
    monkeypatch.setattr(auth, "tick", tick)
    uid, headers = (None, {}) if role == "anonymous" else await account(client, role)
    state = (await client.get(MATCH + "/snapshot")).json()
    pick = dict(state["window"], bucket="6-10")
    sub = subscription()
    # Expected statuses in anonymous, fan, administrator order.
    operations = [
        ("GET", PICKS, None, (401, 200, 200)),
        ("POST", PICKS, pick, (401, 200, 200)),
        ("POST", CHAT, {"text": "शानदार शॉट"}, (401, 200, 200)),
        ("GET", ALERTS, None, (401, 200, 200)),
        ("POST", ALERTS, sub, (401, 200, 200)),
        ("POST", ALERTS, {"endpoint": sub["endpoint"]}, (401, 200, 200)),
        ("POST", MATCH + "/simulate", {}, (401, 403, 200)),
        ("POST", MATCH + "/ask", {"question": "Score?"}, (200, 200, 200)),
        ("GET", CHAT, None, (200, 200, 200)),
        ("GET", MATCH + "/leaderboard", None, (200, 200, 200)),
        ("POST", LOGOUT, {}, (401, 200, 200)),
    ]
    index = ("anonymous", "fan", "admin").index(role)
    for method, url, body, expected in operations:
        response = await client.request(method, url, headers=headers, json=body)
        assert response.status_code == expected[index], (
            method,
            url,
            role,
            response.text,
        )
        assert "no-store" in response.headers["cache-control"]
        if method == "POST" and url == CHAT and uid:
            assert response.json()["uid"] == uid
        if url == ALERTS and method == "GET" and uid:
            assert response.json() == {"key": "fixture-public-key"}
    assert tick.await_count == int(role == "admin")
    assert (await client.post(SESSION)).json() is None
    if uid:
        for method, url, body, expected in operations:
            if expected[0] == 401:
                response = await client.request(method, url, headers=headers, json=body)
                assert response.status_code == 401


@pytest.mark.asyncio
async def test_personal_records_are_scoped_even_for_administrators(client, monkeypatch):
    monkeypatch.setattr(push, "enabled", True)
    owner, fan = await account(client)
    other, admin = await account(client, "admin")
    target = (await client.get(MATCH + "/snapshot")).json()["window"]
    sub = subscription()
    key = str(uuid4())
    for headers, uid, bucket in ((fan, owner, "0-5"), (admin, other, "11+")):
        pick = dict(target, bucket=bucket)
        assert (await client.post(PICKS, headers=headers, json=pick)).status_code == 200
        chat = await client.post(
            CHAT, headers=headers, json={"text": "Great over", "requestId": key}
        )
        assert chat.json()["uid"] == uid
    for headers, requested, expected in ((admin, owner, "11+"), (fan, other, "0-5")):
        private = (
            await client.get(PICKS, headers=headers, params={"uid": requested})
        ).json()
        assert [p["bucket"] for p in private["picks"]] == [expected]
        for url, body in (
            (PICKS, dict(target, bucket="6-10")),
            (CHAT, {"text": "Great shot"}),
            (ALERTS, sub),
        ):
            result = await client.post(
                url, headers=headers, json=dict(body, uid=requested)
            )
            assert result.status_code == 422
    public = (await client.get(MATCH + "/leaderboard")).json()
    assert set(public) == {"cycle", "leaderboard"}
    assert all(
        set(r) == {"id", "name", "rank", "points", "total", "correct"}
        for r in public["leaderboard"]
    )
    assert (await client.post(ALERTS, headers=fan, json=sub)).status_code == 200
    assert (await client.post(ALERTS, headers=admin, json=sub)).status_code == 409
    delete = {"endpoint": sub["endpoint"]}
    assert (await client.post(ALERTS, headers=admin, json=delete)).status_code == 200
    async with engine.connect() as conn:
        stored = await query(
            conn, "SELECT uid FROM subscriptions WHERE endpoint=:e", e=sub["endpoint"]
        )
        assert stored.one().uid == owner
    assert (await client.post(LOGOUT, headers=fan)).status_code == 200
    assert (await client.get(PICKS, headers=admin)).status_code == 200
    async with engine.connect() as conn:
        assert not (
            await query(conn, "SELECT uid FROM subscriptions WHERE uid=:u", u=owner)
        ).first()


@pytest.mark.asyncio
async def test_expiry_and_separate_bearer_and_restore_credentials(client):
    assert (await client.post(SESSION)).json() is None
    uid, headers = await account(client)
    cookie = client.cookies["session"]
    assert (await client.post(SESSION)).json()["user"]["id"] == uid
    assert (await client.get(PICKS)).status_code == 401
    claims = dict(sub=str(uid), kind="access", v=0, exp=int(time.time()) + 60)
    invalid = [
        cookie,
        "invalid",
        "a" * 1025,
        jwt.encode(claims, secrets.token_hex(40), algorithm="HS256"),
        *(
            jwt.encode(dict(claims, **override), auth.secret, algorithm="HS256")
            for override in (
                {"exp": int(time.time()) - 60},
                {"exp": []},
                {"v": 2**32},
                {"v": False},
                {"sub": str(2**63)},
                {"kind": "match-followup"},
            )
        ),
    ]
    for token in invalid:
        assert (await client.get(PICKS, headers=bearer(token))).status_code == 401
    repeated = list(headers.items()) * 2
    assert (await client.get(PICKS, headers=repeated)).status_code == 401
    assert (
        await client.post(
            MATCH + "/ask", headers=bearer(cookie), json={"question": "Score?"}
        )
    ).status_code == 401
    assert (await client.post(LOGOUT, headers=headers)).status_code == 200
    expired = jwt.encode(
        dict(claims, kind="restore", exp=int(time.time()) - 1),
        auth.secret,
        algorithm="HS256",
    )
    for bad in (cookie, expired, headers["Authorization"][7:]):
        result = await client.post(SESSION, headers={"Cookie": "session=" + bad})
        assert result.json() is None
        assert "Max-Age=0" in result.headers["set-cookie"]


@pytest.mark.asyncio
async def test_logout_during_moderation_cancels_pending_write(client, monkeypatch):
    uid, headers = await account(client)
    started, released = asyncio.Event(), asyncio.Event()

    async def review(_):
        started.set()
        await released.wait()
        return True

    monkeypatch.setattr(ai, "moderate", review)
    task = asyncio.create_task(
        client.post(CHAT, headers=headers, json={"text": f"Review this appeal {uid}?"})
    )
    try:
        await asyncio.wait_for(started.wait(), 3)
        assert (await client.post(LOGOUT, headers=headers)).status_code == 200
    finally:
        released.set()
    assert (await task).status_code == 401
    async with engine.connect() as conn:
        assert not (
            await query(conn, "SELECT id FROM chat WHERE uid=:u", u=uid)
        ).first()


@pytest.mark.asyncio
async def test_signins_and_login_limit_on_a_shared_address(monkeypatch):
    # Exercise the real HTTP and database limits. Keep hashing small only for
    # this concurrency fixture. Other tests use the production hasher.
    monkeypatch.setattr(
        auth, "hasher", PasswordHasher(memory_cost=1024, time_cost=1, parallelism=1)
    )
    address = ("192.0.2.9", 4567)
    transport = httpx.ASGITransport(app=app, client=address)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

        async def join():
            login = dict(
                email=uuid4().hex + "@example.test", password="test-account-only"
            )
            signup = await existing_fan(client, json=dict(login, name="Fan"))
            signed_in = await client.post("/api/auth/login", json=login)
            assert signup.status_code == signed_in.status_code == 200
            assert signup.json()["user"] == signed_in.json()["user"]
            return login

        users = await asyncio.gather(*(join() for _ in range(50)))
        for _ in range(8):
            attempt = await client.post(
                "/api/auth/login", json=dict(users[0], password="incorrect")
            )
            assert attempt.status_code == 401
        blocked = await client.post("/api/auth/login", json=users[0])
        assert blocked.status_code == 429 and blocked.headers["retry-after"] == "60"
        assert (await client.post("/api/auth/login", json=users[1])).status_code == 200
    elsewhere = httpx.ASGITransport(app=app, client=("192.0.2.10", 4567))
    async with httpx.AsyncClient(transport=elsewhere, base_url="http://test") as client:
        assert (await client.post("/api/auth/login", json=users[0])).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("extra", "legal", "actual", "awards"),
    [
        ("wd", "0", 1, (10, 3, 0)),
        ("nb4", "1", 11, (0, 3, 10)),
    ],
)
async def test_first_extra_locks_and_scores_once(
    client, monkeypatch, extra, legal, actual, awards
):
    async def bowl(outcome):
        monkeypatch.setattr(simulator, "draw", lambda *_: outcome)
        async with engine.begin() as conn:
            await query(conn, "UPDATE matches SET due=now() WHERE id='demo'")
        await simulator.tick()

    # Complete an over already in progress in the shared disposable fixture.
    async with engine.connect() as conn:
        card = (await match(conn)).state["cards"][-1]
    for _ in range(6 * len(card["overs"]) - card["legalBalls"]):
        await bowl("0")
    state = (await client.get(MATCH + "/snapshot")).json()
    target = dict(state["window"], cycle=state["cycle"])
    players = [await account(client) for _ in range(4)]

    async def submit(headers, bucket):
        return await client.post(
            PICKS, headers=headers, json=dict(target, bucket=bucket)
        )

    accepted = await asyncio.gather(
        *(
            submit(headers, bucket)
            for (_, headers), bucket in zip(
                players[:3], ("0-5", "6-10", "11+"), strict=True
            )
        )
    )
    assert [r.status_code for r in accepted] == [200] * 3
    await bowl(extra)
    expired = await submit(players[3][1], "0-5")
    assert (
        expired.status_code == 409
        and expired.json()["detail"] == "Prediction window closed"
    )
    for _ in range(6):
        await bowl(legal)
    # Re-delivery of a settlement cannot change an already awarded score.
    async with engine.begin() as conn:
        latest = (
            await query(
                conn, "SELECT cycle,event FROM deliveries ORDER BY seq DESC LIMIT 1"
            )
        ).one()
        assert latest.event["complete"] and latest.event["overRuns"] == actual
        await picks.settle(conn, latest.cycle, dict(latest.event, overRuns=8))
    ranks = (await client.get(MATCH + "/leaderboard")).json()["leaderboard"]
    for (uid, headers), points in zip(players[:3], awards, strict=True):
        entry = next(r for r in ranks if r["id"] == uid)
        assert (entry["points"], entry["total"], entry["correct"]) == (
            points,
            1,
            int(points == 10),
        )
        saved = (await client.get(PICKS, headers=headers)).json()["picks"]
        assert len(saved) == 1 and saved[0]["status"] == "settled"
        assert (saved[0]["actual"], saved[0]["points"]) == (actual, points)


def test_production_auth_configuration(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECURE_COOKIE", "1")
    for invalid in ("", "too-short", "a" * 64, "CHANGE_ME-" + secrets.token_hex(32)):
        monkeypatch.setenv("JWT_SECRET", invalid)
        with pytest.raises(RuntimeError, match="JWT_SECRET"):
            auth.signing_secret()
    value = secrets.token_hex(48)
    monkeypatch.setenv("JWT_SECRET", value)
    assert auth.signing_secret() == value
    monkeypatch.delenv("SECURE_COOKIE")
    with pytest.raises(RuntimeError, match="SECURE_COOKIE"):
        auth.signing_secret()
