"""Private match history and lifetime totals in an isolated 008 -> 009 schema."""

import asyncio
import os
import subprocess
import sys
import uuid

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from accounts import existing_fan
from app import auth, db, picks
from app.db import query

base = "/api/matches/demo"


@pytest.mark.asyncio
async def test_private_career(client, monkeypatch):
    schema = "test_" + uuid.uuid4().hex
    original = db.engine
    async with original.begin() as conn:
        await query(conn, "CREATE SCHEMA " + schema)
    engine = create_async_engine(
        os.environ["DATABASE_URL"],
        connect_args={"server_settings": {"search_path": schema, "timezone": "UTC"}},
    )
    for module in (auth, db, picks, sys.modules["accounts"]):
        monkeypatch.setattr(module, "engine", engine)

    async def upgrade(rev):
        await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-m", "alembic", "upgrade", rev],
            env=dict(os.environ, TEST_SCHEMA=schema),
            check=True,
        )

    async def fan(name):
        r = await existing_fan(
            client,
            json=dict(
                name=name, email=name + "@example.test", password="only-a-fixture"
            ),
        )
        return r.json()["user"]["id"], {"Authorization": "Bearer " + r.json()["token"]}

    async def get(path, headers):
        r = await client.get(base + path, headers=headers)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        return r.json()

    try:
        await upgrade("008")
        await db.seed()
        uid, first = await fan("history")
        _, second = await fan("watcher")
        async with engine.begin() as conn:
            await query(
                conn,
                """INSERT INTO picks(cycle,innings,over_num,uid,bucket,status,points,actual)
             SELECT id,1,1,:u,'0-5','settled',10,5 FROM cycles WHERE number=1""",
                u=uid,
            )
        await upgrade("009")
        async with engine.begin() as conn:
            assert (
                (await query(conn, "SELECT to_regclass('picks_by_fan') AS idx"))
                .one()
                .idx
            )
            for n in range(2, 38):
                await db.new_cycle(conn, n)
            await query(conn, "UPDATE cycles SET result='Finished' WHERE number<37")
            await query(
                conn,
                """INSERT INTO deliveries(match,seq,cycle,innings,event,created)
              SELECT 'demo',number,id,2,jsonb_build_object('result',result),
                timestamptz '2026-01-01 20:00:00+00'+number*interval '1 day'
              FROM cycles WHERE number < 37""",
            )
            await query(
                conn,
                """UPDATE matches SET state=jsonb_set(state,'{cycle}','37'),seq=36""",
            )
            await query(
                conn,
                """INSERT INTO picks(cycle,innings,over_num,uid,bucket,status,points,actual)
              SELECT id,1,1,:u,'0-5','settled',0,12 FROM cycles WHERE number BETWEEN 3 AND 31""",
                u=uid,
            )
            for n, i, o, status, points, actual in [
                (32, 1, 1, "settled", 10, 4),
                (32, 2, 1, "settled", 10, 3),
                (34, 1, 2, "void", None, None),
                (35, 1, 3, "settled", 10, 2),
                (35, 2, 1, "settled", 3, 8),
                (36, 1, 1, "settled", 10, 2),
                (36, 1, 2, "settled", 0, 11),
                (37, 1, 1, "pending", None, None),
            ]:
                await query(
                    conn,
                    """INSERT INTO picks(cycle,innings,over_num,uid,bucket,status,points,actual)
                SELECT id,:i,:o,:u,'0-5',:s,:pts,:a FROM cycles WHERE number=:n""",
                    n=n,
                    i=i,
                    o=o,
                    u=uid,
                    s=status,
                    pts=points,
                    a=actual,
                )
        for endpoint in ("/career", "/history"):
            assert (await client.get(base + endpoint)).status_code == 401
        assert await get("/career?uid=" + str(uid), second) == dict(
            matches=0, points=0, total=0, correct=0, bestStreak=0, recent=[]
        )
        assert await get("/history?uid=" + str(uid), second) == dict(
            matches=[], next=None
        )
        assert await get("/career", first) == dict(
            matches=35,
            points=53,
            correct=5,
            total=36,
            bestStreak=3,
            recent=[0, 10, 3, 10, 10],
        )
        page = await get("/history", first)
        assert [m["number"] for m in page["matches"]] == [36, 35, 34, 32, 31]
        assert page["matches"][0]["completedAt"].startswith("2026-02-06T20:00:00")
        assert page["matches"][1]["points"] == 13
        assert (
            page["matches"][2]["total"] == 0
            and page["matches"][2]["picks"][0]["status"] == "void"
        )
        assert [p["innings"] for p in page["matches"][3]["picks"]] == [1, 2]
        assert page["matches"][4]["points"] == 0 and page["matches"][4]["total"] == 1
        numbers = []
        while True:
            assert 1 <= len(page["matches"]) <= 5
            numbers.extend(m["number"] for m in page["matches"])
            if not page["next"]:
                break
            assert page["next"] == numbers[-1]
            page = await get("/history?before=" + str(page["next"]), first)
        assert numbers == [n for n in range(36, 0, -1) if n not in (2, 33)]
        async with engine.begin() as conn:
            cid = await db.cycle_id(conn, 37)
            for _ in range(2):
                await picks.settle(
                    conn,
                    cid,
                    dict(complete=True, innings=1, over=1, overRuns=5, ended=False),
                )
        assert (await get("/career", first))["points"] == 63
        assert (await get("/history", first))["matches"][0]["number"] == 36
        async with engine.begin() as conn:
            await query(conn, "UPDATE cycles SET result='Finished' WHERE number=37")
            await db.new_cycle(conn, 38)
            await query(
                conn, "UPDATE matches SET state=jsonb_set(state,'{cycle}','38')"
            )
        await engine.dispose()
        assert (await get("/predictions", first))["picks"] == []
        assert (await get("/history", first))["matches"][0]["number"] == 37
        assert (await get("/history", first))["matches"][0]["completedAt"] is None
        assert (await get("/career", first))["recent"] == [10, 0, 10, 3, 10]
        assert (await client.post("/api/auth/logout", headers=first)).status_code == 200
        assert (await client.get(base + "/history", headers=first)).status_code == 401
        login = (
            await client.post(
                "/api/auth/login",
                json={"email": "history@example.test", "password": "only-a-fixture"},
            )
        ).json()
        assert (await get("/career", {"Authorization": "Bearer " + login["token"]}))[
            "points"
        ] == 63
    finally:
        await engine.dispose()
        async with original.begin() as conn:
            await query(conn, "DROP SCHEMA " + schema + " CASCADE")
