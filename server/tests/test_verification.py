"""Ownership and recovery through the public HTTP boundary, in disposable schemas."""

import asyncio
import os
import subprocess
import sys
import uuid
from datetime import datetime
from unittest.mock import AsyncMock
import asyncpg
import pytest
import pytest_asyncio
from accounts import existing_fan
from app import auth, mail
from app.db import engine, query

pytestmark = pytest.mark.asyncio
base = "/api/auth/"
signup = base + "signup"
reset = base + "reset"
pwd = "synthetic-fixture"


def details(name):
    return dict(
        name="Test Fan",
        username=name,
        email=name.lower() + "@example.test",
        password=pwd,
    )


async def post(client, path, **data):
    return await client.post(path, json=data)


async def login(client, email, password=pwd):
    return await post(client, base + "login", email=email, password=password)


async def send(client, mailbox, name):
    body = details(name)
    response = await post(client, signup, **body)
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {
        "attempt",
        "destination",
        "retryAfter",
        "expiresAt",
        "serverTime",
    }
    ttl = datetime.fromisoformat(data["expiresAt"]) - datetime.fromisoformat(
        data["serverTime"]
    )
    assert 295 < ttl.total_seconds() <= 300
    assert data["destination"] != body["email"] and data["retryAfter"] == 60
    return dict(attempt=data["attempt"], code=mailbox.pop(body["email"]))


@pytest_asyncio.fixture(autouse=True)
async def isolate_limits():
    assert os.environ["TEST_SCHEMA"].startswith("test_")
    async with engine.begin() as conn:
        await query(conn, "DELETE FROM limits WHERE scope LIKE 'mail:%'")


async def age():
    async with engine.begin() as conn:
        await query(
            conn,
            "UPDATE limits SET hits=ARRAY[now()-interval '61 seconds'] WHERE scope LIKE 'mail:cooldown:%'",
        )


@pytest.mark.parametrize(
    "handle",
    [
        "a",
        "a" * 21,
        "__admin__",
        "Root",
        "SuPport4",
        "ad min",
        "foo.bar",
        "ééé",
        " a_b",
        "guest",
        "___",
    ],
)
async def test_username_validation(client, mailbox, handle):
    assert (
        await post(client, signup, **dict(details("User1"), username=handle))
    ).status_code == 422
    assert not mailbox


async def test_activation_race(client, mailbox):
    proof = await send(client, mailbox, "NewFan_9")
    email = details("NewFan_9")["email"]
    assert (await login(client, email)).status_code == 401
    assert (await post(client, base + "session")).json() is None
    assert (await post(client, reset + "/verify", **proof)).status_code == 400
    results = await asyncio.gather(
        *(post(client, signup + "/verify", **proof) for _ in range(6))
    )
    assert sorted(r.status_code for r in results) == [200] + [400] * 5
    account = next(r.json()["user"] for r in results if r.status_code == 200)
    assert account["verified"] and account["username"] == "NewFan_9"
    for ident in [email.upper(), "NEWFAN_9"]:
        assert (await login(client, ident)).json()["user"] == account
    assert (await login(client, email, "invalid-pass")).json() == (
        await login(client, "missing_new")
    ).json()
    assert (
        await post(client, signup, **dict(details("other"), username="newfan_9"))
    ).status_code == 409
    await age()
    duplicate = await post(client, signup, **dict(details("other"), email=email))
    assert duplicate.status_code == 200 and not mailbox
    assert (await post(client, signup + "/verify", **proof)).status_code == 400


async def test_duplicate_handle_race(client, mailbox):
    first = await send(client, mailbox, "Conflict")
    body = dict(details("OtherEmail"), username="coNfLict")
    second = await post(client, signup, **body)
    other = dict(attempt=second.json()["attempt"], code=mailbox.pop(body["email"]))
    results = await asyncio.gather(
        *(post(client, signup + "/verify", **p) for p in [first, other])
    )
    assert sorted(r.status_code for r in results) == [200, 409]


async def test_limits_expiry_and_replacement(client, mailbox):
    proof = await send(client, mailbox, "Replace")
    attempt = proof["attempt"]
    assert (await post(client, signup + "/resend", attempt=attempt)).status_code == 429
    assert (await post(client, signup, **details("Replace"))).status_code == 429
    wrong = dict(proof, code=f"{(int(proof['code']) + 1) % 1000000:06d}")
    for _ in range(5):
        assert (await post(client, signup + "/verify", **wrong)).status_code == 400
    assert (await post(client, signup + "/verify", **proof)).status_code == 400
    await age()
    resent = await post(client, signup + "/resend", attempt=attempt)
    assert resent.status_code == 200 and resent.json()["attempt"] != attempt
    assert (await post(client, signup + "/verify", **proof)).status_code == 400
    await age()
    fresh = await send(client, mailbox, "Replace")
    async with engine.begin() as conn:
        await query(
            conn,
            "UPDATE email_challenges SET expires=now() WHERE email='replace@example.test'",
        )
    assert (await post(client, signup + "/verify", **fresh)).status_code == 400
    assert (
        await post(client, signup + "/resend", attempt=fresh["attempt"])
    ).status_code == 400


async def test_mailbox_owner_restarts(client, mailbox):
    old = await send(client, mailbox, "Initial")
    await age()
    body = dict(
        details("Owner"), email="initial@example.test", password="newownerpassword"
    )
    replacement = await post(client, signup, **body)
    code = mailbox[body["email"]]
    assert (
        await post(client, signup + "/verify", attempt=old["attempt"], code=code)
    ).status_code == 400
    assert (
        await post(
            client, signup + "/verify", attempt=replacement.json()["attempt"], code=code
        )
    ).status_code == 200
    assert (await login(client, body["email"])).status_code == 401
    assert (await login(client, "owner", body["password"])).status_code == 200


async def test_recovery_legacy_and_revocation(client, mailbox):
    email = "legacy@example.test"
    fan = (
        await existing_fan(client, json=dict(name="Fan", email=email, password=pwd))
    ).json()
    assert not fan["user"]["verified"] and fan["user"]["username"] is None
    headers = {"Authorization": "Bearer " + fan["token"]}
    path = base + "username"
    for status in (200, 409):
        r = await client.post(path, json={"username": "Existing_1"}, headers=headers)
        assert r.status_code == status
    assert (await login(client, "existing_1")).json()["user"]["id"] == fan["user"]["id"]
    cookie = client.cookies["session"]
    denied = await post(client, reset, email="notfound@example.test")
    assert not mailbox
    issued = await post(client, reset, email=email)
    assert (
        denied.status_code == issued.status_code == 200
        and denied.json().keys() == issued.json().keys()
    )
    proof = dict(attempt=issued.json()["attempt"], code=mailbox[email])
    assert (await post(client, signup + "/verify", **proof)).status_code == 400
    assert (
        await post(client, reset + "/complete", attempt=proof["attempt"], password=pwd)
    ).status_code == 400
    grant = (await post(client, reset + "/verify", **proof)).json()
    assert (await post(client, reset + "/verify", **proof)).status_code == 400
    new = "new-password-for-test"
    res = await asyncio.gather(
        *(post(client, reset + "/complete", **grant, password=new) for _ in range(2))
    )
    assert sorted(r.status_code for r in res) == [200, 400]
    assert (
        await client.post(path, json={"username": "other"}, headers=headers)
    ).status_code == 401
    client.cookies.set("session", cookie, path="/api/auth")
    assert (await post(client, base + "session")).json() is None
    assert (await login(client, email)).status_code == 401
    user = (await login(client, email, new)).json()["user"]
    assert user["id"] == fan["user"]["id"] and user["verified"]


async def test_disabled(client):
    assert (await post(client, signup, **details("CannotSend"))).status_code == 503
    assert (await post(client, reset, email="disabled@example.test")).status_code == 503


async def test_provider_error(client, mailbox, monkeypatch):
    broken = AsyncMock(side_effect=OSError("unavailable"))
    monkeypatch.setattr(mail, "deliver", broken)
    r = await post(client, signup, **details("Failure"))
    assert r.status_code == 200
    code = broken.await_args.args[-1]
    assert (
        await post(client, signup + "/verify", attempt=r.json()["attempt"], code=code)
    ).status_code == 400


async def test_ip_address_and_daily(client, mailbox, monkeypatch):
    for _ in range(5):
        assert (
            await post(client, reset, email="quota@example.test")
        ).status_code == 200
        await age()
    assert (await post(client, reset, email="quota@example.test")).status_code == 429
    monkeypatch.setenv("MAIL_DAILY_LIMIT", "5")
    assert (await post(client, reset, email="quota2@example.test")).status_code == 429
    monkeypatch.setenv("MAIL_DAILY_LIMIT", "150")
    for i in range(8):
        assert (
            await post(client, reset, email=f"ip{i}@example.test")
        ).status_code == 200
    assert (await post(client, reset, email="ip9@example.test")).status_code == 429


async def test_upgrade_from_007():
    schema = "test_" + uuid.uuid4().hex
    conn = await asyncpg.connect(os.environ["DATABASE_URL"].replace("+asyncpg", ""))

    async def upgrade(rev):
        await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-m", "alembic", "upgrade", rev],
            env=dict(os.environ, TEST_SCHEMA=schema),
            check=True,
        )

    await conn.execute("CREATE SCHEMA " + schema)
    try:
        await conn.execute("SET search_path TO " + schema)
        await upgrade("007")
        old = await conn.fetchrow(
            "INSERT INTO users(name,email,digest,version) VALUES ('Before','before@example.test',$1,4) RETURNING *",
            auth.hasher.hash(pwd),
        )
        await upgrade("008")
        row = await conn.fetchrow("SELECT * FROM users WHERE id=$1", old["id"])
        assert all(old[k] == row[k] for k in old.keys())
        assert row["verified_at"] is None and row["username"] is None
        assert await conn.fetchval("SELECT version_num FROM alembic_version") == "008"
    finally:
        await conn.execute("DROP SCHEMA " + schema + " CASCADE")
        await conn.close()


async def test_grant_expiry_and_cleanup(client, mailbox):
    from app import verification

    email = "expiry@example.test"
    await existing_fan(client, json=dict(name="Test", email=email, password=pwd))
    sent = await post(client, reset, email=email)
    grant = (
        await post(
            client,
            reset + "/verify",
            attempt=sent.json()["attempt"],
            code=mailbox[email],
        )
    ).json()
    async with engine.begin() as conn:
        await query(
            conn,
            "UPDATE email_challenges SET expires=now() WHERE email=:email",
            email=email,
        )
    assert (
        await post(client, reset + "/complete", **grant, password="new-password")
    ).status_code == 400
    assert (await login(client, email)).status_code == 200
    job = asyncio.create_task(verification.cleanup())
    try:
        async with asyncio.timeout(3):
            while True:
                await asyncio.sleep(0.03)
                async with engine.connect() as conn:
                    if not (
                        await query(
                            conn,
                            "SELECT 1 FROM email_challenges WHERE email=:email",
                            email=email,
                        )
                    ).first():
                        break
    finally:
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)


async def test_smtp_adapter_without_network(monkeypatch):
    from unittest.mock import MagicMock
    import ssl

    for k, v in dict(
        MAIL_TRANSPORT="ses",
        MAIL_FROM="sender@example.test",
        SES_SMTP_USER="fixture",
        SES_SMTP_PASSWORD="fixture",
    ).items():
        monkeypatch.setenv(k, v)
    tls = MagicMock()
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", tls)
    await mail.deliver("receiver@example.test", "reset", "000000")
    assert tls.call_args.args == ("email-smtp.ap-south-1.amazonaws.com", 465)
    assert tls.call_args.kwargs["context"].verify_mode == ssl.CERT_REQUIRED
    connection = tls.return_value.__enter__.return_value
    connection.login.assert_called_once()
    message = connection.send_message.call_args.args[0]
    assert message["To"] == "receiver@example.test"
    assert "reset" in message["Subject"]
    assert "five minutes" in message.get_body(("plain",)).get_content()
