"""The three-field contract grants fan actions, never ownership of the address."""

import asyncio
import pytest

pytestmark = pytest.mark.asyncio
signup = "/api/auth/signup"
login = "/api/auth/login"
demo = "/api/matches/demo"
guest = dict(email="shared@example.test", name="Owner", password="provisional-only")


async def test_provisional_isolation(client, mailbox):
    responses = await asyncio.gather(*(client.post(signup, json=guest) for _ in range(2)))
    assert sorted(r.status_code for r in responses) == [200, 409]
    fan = next(r.json() for r in responses if r.status_code == 200)
    user = fan["user"]
    assert not mailbox and not user["email_verified"] and user["provisional"]
    assert user["name"].startswith("Guest ") and user["name"] != guest["name"]
    assert "email" not in user and user["role"] == "fan"
    headers = {"Authorization": "Bearer " + fan["token"]}
    credentials = {k: guest[k] for k in ("email", "password")}
    session = await client.post(login, json=credentials)
    cookie = session.cookies["session"]
    assert session.json()["user"] == user
    assert (await client.post(demo + "/simulate", headers=headers)).status_code == 403
    assert (await client.post("/api/auth/username", json={"username":"Other"}, headers=headers)).status_code == 403
    assert (await client.post("/api/alerts", json={"endpoint":"https://fcm.googleapis.com/a"}, headers=headers)).status_code == 403
    assert (await client.post("/api/auth/reset", json={"email": guest["email"]})).status_code == 200
    assert not mailbox
    post = await client.post(demo + "/chat", json={"text":"Good shot!"}, headers=headers)
    assert post.json()["name"] == user["name"]

    owner = dict(guest, username="RealOwner", password="owner-credential")
    pending = (await client.post(signup, json=owner)).json()
    assert "token" not in pending
    claim = await client.post(signup + "/verify", json={
        "attempt":pending["attempt"], "code":mailbox[owner["email"]]
    })
    verified = claim.json()["user"]
    assert verified["email_verified"] and not verified["provisional"]
    assert verified["id"] != user["id"]
    assert (await client.get(demo + "/predictions", headers=headers)).status_code == 401
    restored = await client.post("/api/auth/session", headers={"cookie":"session="+cookie})
    assert restored.json() is None
    for identifier in (guest["email"], user["username"]):
        assert (await client.post(login, json=dict(credentials, email=identifier))).status_code == 401
    assert (await client.post(signup, json=guest)).status_code == 409
    for identifier in (guest["email"], owner["username"]):
        assert (await client.post(login, json={"email":identifier,"password":owner["password"]})).json()["user"] == verified
    messages = (await client.get(demo + "/chat")).json()["messages"]
    assert any(m["uid"] == user["id"] and m["name"] == user["name"] for m in messages)

