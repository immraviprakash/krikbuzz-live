from typing import Literal

from app.auth import Body, User, check_session
from app.db import cycle_id, engine, match, query
from app.domain.cricket import window
from app.domain.scoring import points
from fastapi import APIRouter, HTTPException, Query
from pydantic import Field

router = APIRouter(prefix="/api/matches/demo")


class Pick(Body):
    innings: int = Field(ge=1, le=2)
    over: int = Field(ge=1, le=20)
    bucket: Literal["0-5", "6-10", "11+"]
    cycle: int | None = Field(default=None, ge=1, le=2**31 - 1)


@router.post("/predictions")
async def predict(body: Pick, user: User):
    async with engine.begin() as conn:
        await check_session(conn, user)
        # Fans can submit in parallel, but the simulator's FOR UPDATE
        # cannot start the over until these transactions have committed.
        m = (
            await query(conn, "SELECT state FROM matches WHERE id='demo' FOR SHARE")
        ).one()
        number = m.state["cycle"]
        if (body.cycle is not None and body.cycle != number) or window(m.state) != dict(
            innings=body.innings, over=body.over
        ):
            raise HTTPException(409, "Prediction window closed")
        row = (
            await query(
                conn,
                """INSERT INTO picks(cycle,innings,over_num,uid,bucket)
            SELECT id,:i,:o,:u,:b FROM cycles WHERE match='demo' AND number=:c
            ON CONFLICT DO NOTHING RETURNING bucket""",
                c=number,
                i=body.innings,
                o=body.over,
                u=user.id,
                b=body.bucket,
            )
        ).first()
        if not row:
            raise HTTPException(409, "Prediction already saved")
    return dict(body.model_dump(), cycle=number, status="accepted")


async def settle(conn, cid, event):
    if event["complete"]:
        actual = event["overRuns"]
        await query(
            conn,
            """UPDATE picks SET actual=:a, points=CASE bucket
                WHEN '0-5' THEN CAST(:low AS smallint) WHEN '6-10' THEN :mid ELSE :high END,status='settled'
            WHERE cycle=:c AND innings=:i AND over_num=:o AND status='pending'""",
            a=actual,
            c=cid,
            i=event["innings"],
            o=event["over"],
            low=points("0-5", actual),
            mid=points("6-10", actual),
            high=points("11+", actual),
        )
    if event["ended"]:
        await query(
            conn,
            """UPDATE picks SET status='void' WHERE cycle=:c AND innings=:i
                     AND status='pending'""",
            c=cid,
            i=event["innings"],
        )


async def results(uid=None):
    async with engine.connect() as conn:
        await query(conn, "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        m = await match(conn)
        number = m.state["cycle"]
        cid = await cycle_id(conn, number)
        rows = await query(
            conn,
            """WITH stats AS (
            SELECT uid, sum(points) AS points,count(*) FILTER(WHERE points=10) AS correct,
                   count(*) AS total FROM picks WHERE cycle=:c AND status='settled' GROUP BY uid)
            SELECT row_number() OVER(ORDER BY points DESC,correct DESC,uid) AS rank,
                   uid AS id,name,points,correct,total FROM stats JOIN users ON users.id=uid ORDER BY rank""",
            c=cid,
        )
        data = dict(cycle=number, leaderboard=[dict(r) for r in rows])
        if uid:
            saved = await query(
                conn,
                """SELECT innings,over_num AS "over",bucket,actual,points,status
                FROM picks WHERE cycle=:c AND uid=:u ORDER BY innings DESC,over_num DESC""",
                c=cid,
                u=uid,
            )
            data["picks"] = [dict(r) for r in saved]
        return data


@router.get("/leaderboard")
async def board():
    return await results()


@router.get("/predictions")
async def mine(user: User):
    return await results(user.id)


# A cycle is one match. Chronology is determined by the fixture and over,
# not submission time, settlement retries or order of arrival at the client.
@router.get("/career")
async def career(user: User):
    async with engine.connect() as conn:
        row = (
            await query(
                conn,
                """
            WITH mine AS (
                SELECT c.number, p.innings, p.over_num, p.status, p.points
                FROM picks p JOIN cycles c ON c.id=p.cycle
                WHERE p.uid=:uid AND c.match='demo'
            ), eligible AS (
                SELECT number, innings, over_num, points,
                       count(*) FILTER (WHERE points<>10) OVER (
                         ORDER BY number, innings, over_num
                       ) AS run_group
                FROM mine WHERE status='settled'
            )
            SELECT (SELECT count(DISTINCT number) FROM mine) AS matches,
                   coalesce(sum(points),0) AS points,
                   count(*) FILTER (WHERE points=10) AS correct, count(*) AS total,
                   coalesce((SELECT max(length) FROM (
                       SELECT count(*) AS length FROM eligible
                       WHERE points=10 GROUP BY run_group
                   ) AS runs),0) AS "bestStreak",
                   ARRAY(SELECT points FROM eligible
                         ORDER BY number DESC, innings DESC, over_num DESC LIMIT 5) AS recent
            FROM eligible
        """,
                uid=user.id,
            )
        ).one()
        return dict(row)


@router.get("/history")
async def personal_history(user: User, before: int = Query(2**31, ge=1, le=2**31)):
    # Fetch one extra key for the cursor. Each match holds at most 40 picks.
    # The last delivery and cycle result are committed together by tick().
    async with engine.connect() as conn:
        rows = await query(
            conn,
            """
            WITH participated AS (
                SELECT c.number,c.id FROM cycles c
                WHERE c.match='demo' AND c.result IS NOT NULL
                  AND c.number < CAST(:before AS bigint)
                  AND EXISTS (SELECT 1 FROM picks WHERE cycle=c.id AND uid=:uid)
                ORDER BY c.number DESC LIMIT 6
            ), page AS (
                SELECT id,number FROM participated ORDER BY number DESC LIMIT 5
            )
            SELECT c.number, (SELECT count(*)>5 FROM participated) AS more,
                   (SELECT CASE WHEN event->>'result' IS NOT NULL THEN created END
                    FROM deliveries WHERE cycle=c.id
                    ORDER BY innings DESC,seq DESC LIMIT 1) AS "completedAt",
                   t1.name AS first,t2.name AS second,
                   coalesce(sum(p.points) FILTER (WHERE p.status='settled'),0) AS points,
                   count(*) FILTER (WHERE p.status='settled' AND p.points=10) AS correct,
                   count(*) FILTER (WHERE p.status='settled') AS total,
                   json_agg(json_build_object(
                     'innings',p.innings,'over',p.over_num,'bucket',p.bucket,
                     'actual',p.actual,'status',p.status,'points',p.points
                   ) ORDER BY p.innings,p.over_num) AS picks
            FROM page c JOIN picks p ON p.cycle=c.id AND p.uid=:uid
            JOIN innings i1 ON i1.cycle=c.id AND i1.num=1
            JOIN innings i2 ON i2.cycle=c.id AND i2.num=2
            JOIN teams t1 ON t1.id=i1.team JOIN teams t2 ON t2.id=i2.team
            GROUP BY c.number,c.id,t1.name,t2.name ORDER BY c.number DESC
        """,
            uid=user.id,
            before=before,
        )
        matches = [dict(row) for row in rows]
    cursor = matches[-1]["number"] if matches and matches[-1]["more"] else None
    for item in matches:
        del item["more"]
    return {"matches": matches, "next": cursor}
