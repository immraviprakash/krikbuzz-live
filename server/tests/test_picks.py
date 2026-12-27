import asyncio

import pytest
from accounts import existing_fan
from app.db import audit, engine, match, query
from app.domain.scoring import BUCKETS, points
from app.simulator import tick


def test_points():
    assert [[points(b, n) for n in [5, 6, 10, 11]] for b in BUCKETS] == [
        [10, 3, 3, 0],
        [3, 10, 10, 3],
        [0, 3, 3, 10],
    ]


@pytest.mark.asyncio
async def test_race(client, monkeypatch):
    res = await existing_fan(client, json=dict(name="Test", email="pick@example.test", password="test-only-pick"),
    )
    h = {"Authorization": "Bearer " + res.json()["token"]}
    path = "/api/matches/demo"
    target = (await client.get("/api/matches")).json()[0]["window"]

    async def submit():
        return (
            await client.post(
                path + "/predictions", json=dict(**target, bucket="6-10"), headers=h
            )
        ).status_code

    assert sorted(await asyncio.gather(submit(), submit())) == [200, 409]

    async def ball(result):
        monkeypatch.setattr("app.simulator.draw", lambda *_: result)
        async with engine.begin() as conn:
            await query(conn, "UPDATE matches SET due=now()")
        await tick()

    async with engine.connect() as conn:
        c = (await match(conn)).state["cards"][-1]
    if c["overs"]:
        for _ in range(
            6 - c["legalBalls"] % 6
            if c["legalBalls"] % 6 or c["wd"] + c["nb"] and not c["legalBalls"]
            else 0
        ):
            await ball("0")
    await ball("wd")
    assert await submit() == 409
    for _ in range(6):
        await ball("1")
    await ball("0")
    data = (await client.get(path + "/predictions", headers=h)).json()
    assert data["picks"][0]["actual"] == 7 and data["leaderboard"][0]["points"] == 10
    await audit()
