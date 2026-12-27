import time

import jwt
import pytest
from app.auth import secret
from app.db import engine, query


@pytest.mark.asyncio
async def test_accounts(client, mailbox):
    user = dict(
        email="Fan@example.test",
        name="Fan",
        username="Fan_42",
        password="test-only-pass",
    )
    signup = "/api/auth/signup"
    simulate = "/api/matches/demo/simulate"
    assert (await client.post(signup, json=dict(user, role="admin"))).status_code == 422
    sent = await client.post(signup, json=user)
    res = await client.post(
        signup + "/verify",
        json=dict(attempt=sent.json()["attempt"], code=mailbox[user["email"].lower()]),
    )
    assert res.status_code == 200, res.text
    assert res.json()["user"]["role"] == "fan"
    assert (
        await client.post(signup, json=dict(user, email=user["email"].lower()))
    ).status_code == 409
    user.pop("username")
    user.pop("name")
    assert (
        await client.post("/api/auth/login", json=dict(user, password="wrongpass"))
    ).status_code == 401
    h = {
        "Authorization": "Bearer "
        + (await client.post("/api/auth/login", json=user)).json()["token"]
    }
    assert (await client.post(simulate)).status_code == 401
    assert (await client.post(simulate, headers=h)).status_code == 403
    bad = jwt.encode(
        dict(sub="1", v=0, exp=int(time.time()) - 1, kind="access"),
        secret,
        algorithm="HS256",
    )
    assert (
        await client.post(simulate, headers={"Authorization": "Bearer " + bad})
    ).status_code == 401
    async with engine.begin() as conn:
        await query(
            conn, "UPDATE users SET role='admin' WHERE email='fan@example.test'"
        )
    assert (await client.post(simulate, headers=h)).status_code == 200
    assert (await client.post("/api/auth/logout", headers=h)).status_code == 200
    assert (await client.post(simulate, headers=h)).status_code == 401
