"""Legacy account fixture for tests unrelated to signup. Only in disposable schemas."""

import asyncio
import os
from app import auth
from app.db import engine, query


async def existing_fan(client, *, json):
    assert os.environ["TEST_SCHEMA"].startswith("test_")
    async with auth.hash_slots:
        digest = await asyncio.to_thread(auth.hasher.hash, json["password"])
    async with engine.begin() as conn:
        await query(
            conn,
            "INSERT INTO users(name,email,digest) VALUES (:n,:e,:d)",
            n=json["name"],
            e=auth.normalize(json["email"]),
            d=digest,
        )
    return await client.post(
        "/api/auth/login", json={k: json[k] for k in ("email", "password")}
    )
