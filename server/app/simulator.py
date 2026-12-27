import asyncio
import json
import logging
import os
import random
import time

from app.db import cycle_id, match, new_cycle, query, simulation_engine
from app import ai
from datetime import timedelta
from app.domain.squads import toss
from app.domain.cricket import advance, draw, start, recap
from app.domain import intelligence
from app.domain.facts import delivery, highlights
from app.realtime import hub

log = logging.getLogger("uvicorn.error")
try:
    period = float(os.getenv("DELIVERY_INTERVAL_SECONDS", "2.5"))
except ValueError:
    raise ValueError("Invalid DELIVERY_INTERVAL_SECONDS") from None
if not 0 < period < 3:
    raise ValueError("DELIVERY_INTERVAL_SECONDS must be positive and below 3")
# Competition timing includes both boundaries. Extended playback is for local review.
timing = os.getenv("BROADCAST_TIMING", "competition")
if timing not in {"competition", "extended"}:
    raise ValueError("Unknown BROADCAST_TIMING")
extended = timing == "extended" and os.getenv("APP_ENV") != "production"
TOSS_SECONDS, BREAK_SECONDS, RESULT_SECONDS = 17, 11, 11.5
opening_period = TOSS_SECONDS if extended else period


def schedule(row, ended, result):
    if extended and ended:
        seconds = RESULT_SECONDS + TOSS_SECONDS if result else BREAK_SECONDS
        return row.stamp + timedelta(seconds=seconds)
    return max(row.due, row.stamp - timedelta(milliseconds=100)) + timedelta(seconds=period)


metrics = {"gaps": 0, "lag": 0, "delay": 0, "commit": 0, "publish": 0}


def record_commit(seq, when):
    # A different simulator may own intervening deliveries. Its commits
    # cannot be timed using this process's monotonic clock or Redis arrival.
    if metrics.get("seq") == seq - 1:
        gap = when - metrics["last_commit"]
        if gap > 3:
            metrics["gaps"] += 1
            log.warning("Delivery gap %.3fs", gap)
    metrics.update(seq=seq, last_commit=when)


def variants(kind, event, cards, recent):
    try:
        if kind == "commentary":
            return intelligence.commentary(event, recent)
        return intelligence.summary(
            cards, event["result"] if kind == "match_summary" else None
        )
    except Exception as exc:
        # A failure of the optional narrative logic must not pause play.
        log.warning("Narrative fallback: %s", type(exc).__name__)
        if kind == "commentary":
            return [delivery(event) + "."]
        return [". ".join(highlights(cards[-1])) + ". " + (event["result"] or "")]


async def tick():
    async with simulation_engine.begin() as conn:
        row = await match(conn, True)
        if row.due > row.stamp:
            return (row.due - row.stamp).total_seconds()
        # The final real ball and the next toss share a row lock and one commit.
        # No extra timer, synthetic delivery or separate RNG on reconnect.
        state = row.state
        if state["result"]:
            info = state.get("upcoming") or toss(
                state["cycle"] + 1, row.stamp, row.stamp, random
            )
            state = start(info, recap(state))
            cid = await new_cycle(conn, state["cycle"], info["first"])
        else:
            cid = await cycle_id(conn, state["cycle"])
        state, event = advance(state, draw(state, random))
        due = schedule(row, event["ended"], state["result"])
        if extended and event["ended"] and not state["result"]:
            event["resumeAt"] = due.isoformat()
        if state["result"]:
            begins = due - timedelta(seconds=TOSS_SECONDS) if extended else row.stamp
            state["upcoming"] = event["upcoming"] = toss(
                state["cycle"] + 1, begins, due, random
            )
            event["recap"] = recap(state)
        seq = row.seq + 1
        event.update(
            seq=seq,
            committedAt=row.stamp.isoformat(),
            eventId=f"demo:{seq}",
            sourceVersion=seq,
        )
        if event["innings"] == 2:
            event["target"] = state["cards"][0]["runs"] + 1
        # Commentary looks back at most two deliveries, for a run of dots.
        recent = await query(
            conn,
            """SELECT jsonb_build_object(
                'cycle',event->'cycle','innings',event->'innings',
                'wicket',event->'wicket','batterRuns',event->'batterRuns',
                'outcome',event->'outcome') AS event
            FROM deliveries WHERE cycle=:cid AND innings=:i
            ORDER BY seq DESC LIMIT 2""",
            cid=cid,
            i=event["innings"],
        )
        options = variants(
            "commentary", event, state["cards"], [r.event for r in recent][::-1]
        )
        await query(
            conn,
            """INSERT INTO deliveries VALUES ('demo',:seq,:cid,:i,:event,:ts)""",
            seq=seq,
            cid=cid,
            i=event["innings"],
            event=json.dumps(event),
            ts=row.stamp,
        )
        event["commentStatus"] = await ai.enqueue(conn, event, "commentary", options)
        event["comment"] = options[0]
        if event["wicket"]:
            from app import push

            if push.enabled:
                await query(
                    conn,
                    "INSERT INTO alerts SELECT id,'demo',:s FROM subscriptions",
                    s=seq,
                )
        if event["complete"] or event["ended"]:
            from app.picks import settle

            await settle(conn, cid, event)
        if event["ended"]:
            await query(
                conn,
                "UPDATE innings SET final=:card WHERE cycle=:cid AND num=:i",
                cid=cid,
                i=event["innings"],
                card=json.dumps(state["cards"][-1]),
            )
            await ai.enqueue(
                conn,
                event,
                "summary",
                variants("summary", event, state["cards"][-1:], []),
            )
        if state["result"]:
            await ai.enqueue(
                conn,
                event,
                "match_summary",
                variants("match_summary", event, state["cards"], []),
            )
            await query(
                conn,
                "UPDATE cycles SET result=:r WHERE id=:cid",
                cid=cid,
                r=state["result"],
            )
        await query(
            conn,
            """UPDATE matches SET state=:s,seq=:seq,
            due=:due
            WHERE id='demo'""",
            s=json.dumps(state),
            seq=seq,
            due=due,
        )
        before_commit = time.monotonic()
    before_publish = time.monotonic()
    metrics["commit"] = before_publish - before_commit
    hub.publish(event)
    if ai.local or ai.direct:
        ai.wake.set()
    metrics["publish"] = time.monotonic() - before_publish
    if event["complete"] or event["ended"]:
        hub.publish({"type": "rankings", "cycle": event["cycle"]})
    record_commit(seq, before_publish)
    metrics["delay"] = time.time() - row.stamp.timestamp()
    return max(0.01, (due - row.stamp).total_seconds())


async def simulate():
    deadline = time.monotonic()
    while True:
        start = time.monotonic()
        metrics["lag"] = start - deadline
        try:
            wait = await tick()
        except Exception as exc:
            log.error("Simulator retry: %s", type(exc).__name__)
            wait = 0.25
        deadline = start + wait
        await asyncio.sleep(max(0.01, deadline - time.monotonic()))
