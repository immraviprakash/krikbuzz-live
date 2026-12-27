"""No SMTP sockets. Exercise both providers through the actual mail worker."""

import asyncio
import os
import re
import smtplib
import ssl
import threading
from email import policy
from email.parser import BytesParser
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app import mail
from app.db import engine, query

pytestmark = pytest.mark.asyncio


async def test_gmail_http_flow(gmail, client, caplog, monkeypatch):
    assert os.environ["TEST_SCHEMA"].startswith("test_")
    async with engine.begin() as conn:
        await query(conn, "DELETE FROM limits WHERE scope LIKE 'mail:%'")
    monkeypatch.setenv("MAIL_DAILY_LIMIT", "3")
    smtp = gmail[1]
    path = "/api/auth/"
    body = dict(
        email="smtpflow@example.test",
        username="smtpflow",
        name="Test Fan",
        password="synthetic-fixture",
    )

    def proof(response):
        assert response.status_code == 200
        text = smtp.send_message.call_args.args[0].get_body(("plain",)).get_content()
        code = re.search(r"(?m)^[0-9]{6}$", text)[0]
        assert code not in response.json().get("destination", "")
        return dict(code=code, attempt=response.json()["attempt"])

    signup = proof(await client.post(path + "signup", json=body))
    assert (await client.post(path + "signup/verify", json=signup)).json()["user"][
        "verified"
    ]
    reset = proof(await client.post(path + "reset", json={"email": body["email"]}))
    grant = (await client.post(path + "reset/verify", json=reset)).json()
    assert (
        await client.post(
            path + "reset/complete", json=dict(grant, password="replacement-fixture")
        )
    ).status_code == 200
    smtp.login.side_effect = smtplib.SMTPAuthenticationError(535, b"secret-response")
    response = await client.post(
        path + "signup",
        json=dict(body, email="blocked@example.test", username="blockedfan"),
    )
    assert response.status_code == 200 and smtp.send_message.call_count == 2
    async with engine.connect() as conn:
        row = (
            await query(
                conn,
                "SELECT ready FROM email_challenges WHERE email='blocked@example.test'",
            )
        ).one()
        assert not row.ready
    assert (
        "secret-response" not in caplog.text and "abcdefghijklmnop" not in caplog.text
    )
    assert (
        await client.post(path + "reset", json={"email": "fourth@example.test"})
    ).status_code == 429


@pytest.fixture
def gmail(monkeypatch):
    for key, value in dict(
        MAIL_TRANSPORT="gmail",
        SMTP_HOST="smtp.gmail.com",
        SMTP_PORT="587",
        SMTP_STARTTLS="true",
        MAIL_FROM="sender@gmail.com",
        MAIL_FROM_NAME="Krikbuzz Live",
        SMTP_USERNAME="sender@gmail.com",
        SMTP_PASSWORD="abcd efgh ijkl mnop",
        SES_SMTP_USER="unused",
        SES_SMTP_PASSWORD="unused",
        MAIL_DAILY_LIMIT="150",
    ).items():
        monkeypatch.setenv(key, value)
    smtp = MagicMock()
    ses = MagicMock()
    monkeypatch.setattr(mail.smtplib, "SMTP", smtp)
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", ses)
    yield smtp, smtp.return_value.__enter__.return_value
    ses.assert_not_called()


@pytest.mark.parametrize("purpose,action", [("signup", "creating"), ("reset", "reset")])
async def test_gmail(gmail, purpose, action):
    smtp, client = gmail
    await mail.deliver("fan@example.test", purpose, "008032")
    smtp.assert_called_once_with("smtp.gmail.com", 587, timeout=8)
    assert [c[0] for c in client.method_calls] == [
        "ehlo",
        "starttls",
        "ehlo",
        "login",
        "send_message",
    ]
    tls = client.starttls.call_args.kwargs["context"]
    assert tls.verify_mode == ssl.CERT_REQUIRED and tls.check_hostname
    assert tls.minimum_version >= ssl.TLSVersion.TLSv1_2
    client.login.assert_called_once_with("sender@gmail.com", "abcdefghijklmnop")
    msg = BytesParser(policy=policy.default).parsebytes(
        client.send_message.call_args.args[0].as_bytes()
    )
    assert msg["From"] == "Krikbuzz Live <sender@gmail.com>"
    assert msg["To"] == "fan@example.test"
    assert action in msg["Subject"] and "008032" not in msg["Subject"]
    assert msg.get_content_type() == "multipart/alternative"
    assert [p.get_content_type() for p in msg.iter_parts()] == [
        "text/plain",
        "text/html",
    ]
    for part in msg.iter_parts():
        text = part.get_content()
        assert text.count("008032") == 1 and action in text and "Krikbuzz" in text
        assert "five minutes" in text and "Never share" in text
        assert not re.search(r"(?i)https?:|<img|<script|url\(", text)


@pytest.mark.parametrize(
    "key,value",
    [
        ("MAIL_TRANSPORT", "unknown"),
        ("SMTP_HOST", "other.example.test"),
        ("SMTP_PORT", "25"),
        ("SMTP_STARTTLS", "false"),
        ("SMTP_USERNAME", ""),
        ("SMTP_PASSWORD", ""),
        ("MAIL_FROM", "different@gmail.com"),
        ("MAIL_FROM_NAME", "Foo\r\nBcc: x@example.test"),
    ],
)
async def test_invalid_config(gmail, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(HTTPException) as exc:
        await mail.deliver("fan@example.test", "signup", "012345")
    assert exc.value.status_code == 503
    gmail[0].assert_not_called()


@pytest.mark.parametrize(
    "error",
    [smtplib.SMTPNotSupportedError(), ssl.SSLCertVerificationError(), TimeoutError()],
)
async def test_no_plaintext_or_fallback(gmail, error):
    client = gmail[1]
    client.starttls.side_effect = error
    with pytest.raises(type(error)):
        await mail.deliver("fan@example.test", "reset", "123456")
    client.login.assert_not_called()
    client.send_message.assert_not_called()


async def test_timeout_does_not_block_or_reuse_busy_worker(gmail, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def blocked(*args):
        entered.set()
        release.wait(3)

    gmail[1].send_message.side_effect = blocked
    monkeypatch.setattr(mail, "slots", asyncio.Semaphore(1))
    task = asyncio.create_task(mail.deliver("fan@example.test", "reset", "999991"))
    try:
        async with asyncio.timeout(2):
            while not entered.is_set():
                await asyncio.sleep(0.01)
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert mail.slots.locked()
    finally:
        release.set()
        async with asyncio.timeout(2):
            while mail.slots.locked():
                await asyncio.sleep(0.01)
    monkeypatch.setattr(mail, "DELIVERY_TIMEOUT", 0.01)
    gmail[1].send_message.side_effect = lambda *args: threading.Event().wait(0.15)
    with pytest.raises(TimeoutError):
        await mail.deliver("fan@example.test", "reset", "999992")
    async with asyncio.timeout(2):
        while mail.slots.locked():
            await asyncio.sleep(0.01)
