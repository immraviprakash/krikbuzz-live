import asyncio
import json
import os
from pathlib import Path

from app.domain.cricket import advance, initial, start, recap
from app.domain.squads import PLAYERS, TEAMS, toss
from datetime import timedelta
from random import SystemRandom
from app.domain.facts import delivery
from app.domain.commentator import display_status
from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

load_dotenv(Path(__file__).resolve().parents[2] / ".env")


def _pool(size):
    return create_async_engine(
        os.environ["DATABASE_URL"],
        pool_size=size,
        max_overflow=0,
        pool_pre_ping=True,
        pool_timeout=5,
        hide_parameters=True,
        connect_args={
            "timeout": 5,
            "server_settings": {
                "timezone": "UTC",
                "search_path": os.getenv("TEST_SCHEMA", "public"),
            },
        },
    )


# Keep the existing ten reusable slots. A burst of fan requests must not
# put the next delivery at the back of the checkout queue or repeatedly
# create and discard overflow connections.
engine = _pool(9)
simulation_engine = _pool(1)


class ReadGroup:
    """Share one public read among callers waiting for a connection."""

    def __init__(self):
        self._waiting = None
        self._tasks = set()

    async def run(self, reader, *, connect=engine.connect):
        if self._waiting is None:
            task = asyncio.create_task(self._read(connect, reader))
            self._tasks.add(task)
            task.add_done_callback(self._done)
            self._waiting = task
        return await asyncio.shield(self._waiting)

    async def _read(self, connect, reader):
        async with connect() as conn:
            # A later caller may have observed a newer commit. Close this
            # group *before* dispatching SQL, never cache a completed value.
            self._waiting = None
            return await reader(conn)

    def _done(self, task):
        if self._waiting is task:
            self._waiting = None
        self._tasks.discard(task)
        if not task.cancelled():
            # All callers may have disconnected while the read was running.
            task.exception()

    async def close(self):
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def query(conn, sql, **values):
    return (await conn.execute(text(sql), values)).mappings()


async def match(conn, lock=False):
    row = (
        await query(
            conn,
            "SELECT *,clock_timestamp() AS stamp FROM matches WHERE id='demo'"
            + (" FOR UPDATE" if lock else ""),
        )
    ).one()
    return row


async def cycle_id(conn, number):
    return (
        await query(
            conn, "SELECT id FROM cycles WHERE match='demo' AND number=:n", n=number
        )
    ).one()["id"]


async def new_cycle(conn, number, first=1):
    await query(
        conn,
        "INSERT INTO cycles(match,number) VALUES ('demo',:n) ON CONFLICT DO NOTHING",
        n=number,
    )
    cid = await cycle_id(conn, number)
    await query(
        conn,
        """INSERT INTO innings(cycle,num,team) VALUES (:id,1,:first),(:id,2,:second)
                        ON CONFLICT DO NOTHING""",
        id=cid,
        first=first,
        second=3 - first,
    )
    return cid


async def seed(interval=None):
    async with engine.begin() as conn:
        for i, team in enumerate(TEAMS, 1):
            await query(
                conn,
                "INSERT INTO teams VALUES (:i,:team) ON CONFLICT DO NOTHING",
                i=i,
                team=team,
            )
            for j, name in enumerate(PLAYERS[i - 1], 1):
                await query(
                    conn,
                    "INSERT INTO players VALUES (:i,:j,:name) ON CONFLICT DO NOTHING",
                    i=i,
                    j=j,
                    name=name,
                )
        await query(
            conn,
            "UPDATE teams SET name=:name WHERE id=2 AND name='Bengaluru Bolts'",
            name=TEAMS[1],
        )
        if (await query(conn, "SELECT 1 FROM matches WHERE id='demo'")).first():
            return
        stamp = (await query(conn, "SELECT clock_timestamp() AS stamp")).one().stamp
        due = stamp + timedelta(seconds=interval or 0)
        info = toss(1, stamp, due, SystemRandom()) if interval else None
        saved = await query(
            conn,
            """INSERT INTO matches(id,state,due) VALUES ('demo',:s,:due)
                            ON CONFLICT DO NOTHING RETURNING id""",
            s=json.dumps(start(info) if info else initial()),
            due=due,
        )
        if saved.first():
            await new_cycle(conn, 1, info["first"] if info else 1)


# Seek the requested page before looking up commentary. A merge join over
# both full tables can otherwise walk through jobs from the start for each
# successive cursor. Keep recent(before) valid even for a future boundary.
HISTORY_SQL = """
    SELECT d.seq,d.event,j.result,j.fallback,j.status,j.deadline>now() AS eligible
    FROM (
        SELECT match,seq,event FROM deliveries
        WHERE match='demo' AND seq>:lo AND seq<=:hi ORDER BY seq {order} LIMIT :n
    ) d
    LEFT JOIN LATERAL (
        SELECT result,fallback,status,deadline FROM jobs
        WHERE match=d.match AND seq=d.seq AND kind='commentary' LIMIT 1
    ) j ON true
    ORDER BY d.seq {order}
"""


async def history(since, high, limit=256, recent=False):
    order = "DESC" if recent else "ASC"
    async with engine.connect() as conn:
        rows = await query(
            conn,
            HISTORY_SQL.format(order=order),
            lo=since,
            hi=high,
            n=limit,
        )
    # Results are buffered. Release the connection before assembling a page.
    batch = []
    for r in rows:
        expected = (
            (batch[-1]["seq"] - 1 if batch else r.seq)
            if recent
            else since + len(batch) + 1
        )
        if r.seq != expected or r.event.get("seq") != r.seq:
            raise RuntimeError("Non-contiguous history")
        batch.append(
            dict(
                r.event,
                comment=r.result or r.fallback or delivery(r.event) + ".",
                commentStatus=display_status(r.status)
                if r.result
                else "pending"
                if r.eligible and r.status in ("pending", "running")
                else "unavailable"
                if r.status == "failed"
                else "deterministic",
            )
        )
    if not recent and len(batch) < min(limit, high - since):
        raise RuntimeError("Missing durable sequence")
    return batch


async def audit():
    async with engine.connect() as conn:
        row = await match(conn)
    state, cursor = initial(), 0
    while cursor < row.seq:
        batch = await history(cursor, row.seq)
        assert batch
        for ball in batch:
            cursor += 1
            if ball.get("toss"):
                if state.get("upcoming"):
                    assert state["upcoming"] == ball["toss"]
                state = start(ball["toss"], recap(state) if state["result"] else None)
            elif state["result"] and state.get("toss") and not state.get("upcoming"):
                # A compatibility rollback may resume legacy cycles only once
                # every already committed toss has been played to completion.
                state = initial(state["cycle"] + 1)
            state, expected = advance(state, ball["outcome"])
            if ball.get("upcoming"):
                state["upcoming"] = ball["upcoming"]
            assert ball["seq"] == cursor and all(
                ball[k] == v for k, v in expected.items()
            )
    if cursor or not row.state.get("toss"):
        assert state == row.state
    print("Verified through", cursor)


if __name__ == "__main__":
    import sys

    asyncio.run(audit() if "audit" in sys.argv else seed())
