import asyncio
import os
import secrets
import subprocess
import sys
import uuid
from pathlib import Path

import asyncpg
import httpx
import pytest
import pytest_asyncio
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
schema = "test_" + uuid.uuid4().hex
os.environ.update(
    TEST_SCHEMA=schema,
    MAIL_TRANSPORT="disabled",
    AI_LIVE_VALIDATION_ENABLED="0",
    JWT_SECRET=secrets.token_hex(40),
    AI_ENABLED="0",
    REDIS_URL="",
    PUSH_ENABLED="0",
)
from app.db import engine, seed, simulation_engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture
def mailbox(monkeypatch):
    from app import mail

    sent = {}

    async def capture(email, purpose, code):
        sent[email] = code

    monkeypatch.setattr(mail, "require_delivery", lambda: None)
    monkeypatch.setattr(mail, "deliver", capture)
    return sent


async def ddl(action):
    conn = await asyncpg.connect(os.environ["DATABASE_URL"].replace("+asyncpg", ""))
    try:
        await conn.execute(action)
    finally:
        await conn.close()


@pytest_asyncio.fixture(scope="session", autouse=True)
async def isolated():
    await ddl("CREATE SCHEMA " + schema)
    try:
        await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            check=True,
        )
        await seed()
        await seed()
        yield
    finally:
        await simulation_engine.dispose()
        await engine.dispose()
        await ddl("DROP SCHEMA " + schema + " CASCADE")


@pytest_asyncio.fixture
async def client():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c
