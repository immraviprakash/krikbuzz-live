import asyncio
import json
from uuid import uuid4

import pytest
from accounts import existing_fan
from app import ai, chat
from app.db import engine, match, new_cycle, query
from app.domain.cricket import initial, innings


@pytest.mark.asyncio
async def test_match_chat_lifecycle(client, monkeypatch):
    auth = await existing_fan(client, json=dict(
        name="Test Fan", email="cycle@example.test", password="fixture-password"
    ))
    headers = {"Authorization": "Bearer " + auth.json()["token"]}
    url = "/api/matches/demo/chat"
    async with engine.begin() as conn:
        original = (await match(conn)).state
        # Use non-contiguous public numbers to catch confusion with internal IDs.
        for n in (700001, 700002):
            await new_cycle(conn, n)

    async def switch(state):
        async with engine.begin() as conn:
            await query(conn, "UPDATE matches SET state=:s WHERE id='demo'", s=json.dumps(state))

    async def post(**data):
        return await client.post(url, headers=headers, json=data)

    async def page(**params):
        return (await client.get(url, params=params)).json()["messages"]

    async def delayed(*args):
        await switch(initial(700002))
        return True

    events = []
    monkeypatch.setattr(chat.hub, "publish", events.append)
    monkeypatch.setattr(ai, "moderate", delayed)
    key = str(uuid4())
    try:
        state = initial(700001)
        await switch(state)
        first = await post(text="Nice bowling", cycle=700001, requestId=key)
        assert first.status_code == 200
        assert events[0]["message"]["cycle"] == 700001
        state["cards"].append(innings(2))
        await switch(state)
        assert await page() == [first.json()]
        assert (await post(text="This could turn quite interesting later")).status_code == 409
        assert await page() == []
        assert (await post(text="Great over", cycle=700001)).status_code == 409
        assert (await post(text="Nice bowling", cycle=700002, requestId=key)).status_code == 409
        fresh = await post(text="Nice bowling", cycle=700002)
        assert fresh.status_code == 200 and fresh.json()["id"] != first.json()["id"]
        assert await page(before=fresh.json()["id"]) == []
        assert await page() == [fresh.json()]
        assert [e["message"]["cycle"] for e in events] == [700001, 700002]
    finally:
        await switch(original)
