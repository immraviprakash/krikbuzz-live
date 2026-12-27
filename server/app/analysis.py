"""Public match insights. Only verified public facts enter the shared phrasing cache."""

import asyncio
import time
from collections import Counter, OrderedDict

import jwt
from app import ai, auth
from app.db import ReadGroup, engine, match, query
from app.domain.commentator import display_status
from app.domain.intelligence import NoData, Refusal, answer, summary
from app.domain.ask_phrasing import INSTRUCTION, focus_for, insights, validate
from app.domain.questions import (
    needs_history,
    normalize_question,
    public_intent,
    requested_innings,
    supported_vocabulary,
    without_innings,
)
from fastapi import APIRouter, Request, Query
from pydantic import Field

router = APIRouter(prefix="/api/matches/demo")
# Only bounded labels, never fan text, identities or model output.
provenance = Counter()
_snapshot = ReadGroup()
_cache = OrderedDict()
_phrases = OrderedDict()
_pending = {}
_facts = OrderedDict()
_history = OrderedDict()
_history_lock = asyncio.Lock()


class Question(auth.Body):
    question: str = Field(min_length=1, max_length=240)
    context: str | None = Field(None, max_length=1024)


def previous(token, scope):
    if not token:
        return None
    try:
        data = jwt.decode(
            token, auth.secret, algorithms=["HS256"], options={"require": ["exp"]}
        )
        if data.get("kind") == "match-followup" and data.get("scope") == scope:
            return data.get("player")
    except jwt.InvalidTokenError:
        pass
    return None


async def _render(key, fact, focus, options):
    try:
        async with asyncio.timeout(8):
            response = await ai.generate(
                "ask",
                INSTRUCTION,
                {"focus": focus, "metrics": options},
            )
            verified = validate(response, options)
            if not verified:
                raise ai.Unavailable()
            sentence, assistance = verified
        result = fact + " " + sentence, "ai", assistance
        _cache[key] = result
        if len(_cache) > 128:
            _cache.popitem(last=False)
        if assistance == "phrasing":
            snapshot = key[0]
            for metric in options:
                if metric.completed_overs is not None and validate(sentence, (metric,)):
                    scope = snapshot[:2], focus, metric
                    _phrases[scope] = snapshot[2], sentence
                    if len(_phrases) > 128:
                        _phrases.popitem(last=False)
                    break
        return result
    except (ai.Unavailable, TimeoutError):
        return fact, "unavailable", None
    finally:
        _pending.pop(key, None)


async def render(snapshot, fact, focus, options):
    # A whole answer belongs to just one snapshot. A generated clause about
    # completed overs or the rate comparison can still be true one ball later.
    key = (snapshot, fact, focus, options)
    if key in _cache:
        return *_cache[key], "cache"
    path = "coalesced"
    if key not in _pending:
        for metric in options:
            if metric.completed_overs is None:
                continue
            prior = _phrases.get((snapshot[:2], focus, metric))
            if prior and prior[0] < snapshot[2]:
                # Recheck the exact sentence against this snapshot's metric.
                # No previous scorecard, selection or partnership is reused.
                sentence = prior[1]
                if validate(sentence, (metric,)) == (sentence, "phrasing"):
                    return fact + " " + sentence, "ai", "phrasing", "revalidated"
        if len(_pending) >= 32:
            return fact, "unavailable", None, "unavailable"
        _pending[key] = asyncio.create_task(_render(key, fact, focus, options))
        path = "fresh"
    result = await asyncio.shield(_pending[key])
    return *result, path if result[1] == "ai" else "unavailable"


async def shutdown():
    await _snapshot.close()
    tasks = list(_pending.values())
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    _pending.clear()
    _cache.clear()
    _phrases.clear()
    _facts.clear()
    _history.clear()


async def _deliveries(snapshot):
    # One small, immutable projection per scorecard version. Never wait on
    # another history reader while holding a pool connection.
    async with _history_lock:
        if snapshot not in _history:
            cycle, number, seq = snapshot
            async with engine.connect() as conn:
                rows = await query(
                    conn,
                    """SELECT jsonb_build_object(
                        'cycle',c.number,'innings',d.innings,'over',d.event->'over',
                        'ballInOver',d.event->'ballInOver','outcome',d.event->'outcome',
                        'striker',d.event->'striker','bowler',d.event->'bowler',
                        'dismissal',d.event->'dismissal','decisions',d.event->'decisions',
                        'extraRuns',d.event->'extraRuns','batterRuns',d.event->'batterRuns') AS event
                    FROM deliveries d JOIN cycles c ON c.id=d.cycle
                    WHERE d.match='demo' AND c.match='demo' AND c.number=:cycle
                    AND d.innings=:innings AND d.seq<=:seq ORDER BY d.seq""",
                    cycle=cycle,
                    innings=number,
                    seq=seq,
                )
            _history[snapshot] = tuple(r.event for r in rows)
            if len(_history) > 4:
                _history.popitem(last=False)
        return _history[snapshot]


@router.post("/ask")
async def ask(body: Question, request: Request):
    user = (
        await auth.identity(request) if request.headers.get("authorization") else None
    )
    await auth.limit(
        "ask:user:" + str(user.id) if user else "ask:ip:" + request.client.host,
        ai.config.ask_per_minute,
        60,
    )
    q = normalize_question(body.question)
    m = await _snapshot.run(match, connect=engine.connect)
    cycle = m.state["cycle"]
    cards = m.state["cards"]
    current = cards[-1]["number"]
    number = requested_innings(q, current)
    card = cards[number - 1] if 1 <= number <= current else cards[-1]
    snapshot = cycle, number, m.seq
    owner = f"{user.id}/{user.version}" if user else "guest"
    scope = f"demo/{cycle}/{card['number']}/{owner}"
    intent = public_intent(q) if number == card["number"] else None
    # A finished match summary differs from an explicit second-innings summary.
    key = snapshot, intent, "innings" in q
    balls = ()
    if (
        key not in _facts
        and number == card["number"]
        and needs_history(q)
        and supported_vocabulary(without_innings(q), card)
    ):
        balls = await _deliveries(snapshot)
    # Recheck after the shared history read. Its first waiter may already
    # have computed the answer, e.g. the number of dot balls.
    if intent and key in _facts:
        fact, player, enrich = _facts[key]
        path = "local_cache"
    else:
        path = "local"
        fact, player, enrich = answer(
            m.state,
            body.question,
            balls,
            None if intent else previous(body.context, scope),
        )
        if intent:
            _facts[key] = fact, player, enrich
            if len(_facts) > 128:
                _facts.popitem(last=False)
    token = (
        jwt.encode(
            dict(
                kind="match-followup",
                scope=scope,
                player=player,
                exp=int(time.time()) + 600,
            ),
            auth.secret,
            algorithm="HS256",
        )
        if player
        else None
    )
    line, mode = fact, "deterministic"
    assistance = None
    if isinstance(fact, Refusal):
        path = "refusal"
    elif isinstance(fact, NoData):
        path = "no_data"
    elif enrich and ai.ready("ask"):
        focus = focus_for(q)
        options = insights(card, cards[0]["runs"] + 1, focus)
        if options:
            line, mode, assistance, path = await render(snapshot, fact, focus, options)
    provenance[path, assistance] += 1
    legal = card["legalBalls"]
    return dict(
        answer=line,
        context=token,
        mode=mode,
        assistance=assistance,
        source=dict(
            matchId="demo",
            cycle=cycle,
            innings=card["number"],
            seq=m.seq,
            overs=f"{legal // 6}.{legal % 6}",
            stamp=m.stamp,
        ),
    )


@router.get("/summaries")
async def summaries():
    async with engine.connect() as conn:
        m = await match(conn)
        cycle = m.state["cycle"]
        rows = await query(
            conn,
            """
            SELECT c.number,d.innings,d.seq,j.kind,j.result,j.fallback,j.status
            FROM cycles c JOIN deliveries d ON d.cycle=c.id
            JOIN jobs j ON j.match=d.match AND j.seq=d.seq
            WHERE c.match='demo' AND c.number BETWEEN :previous AND :cycle
            AND d.seq<=:seq AND j.kind IN ('summary','match_summary')
        """,
            previous=cycle - 1,
            cycle=cycle,
            seq=m.seq,
        )
        records = {(r.number, r.kind, r.innings): r for r in rows}
        finals = []
        if cycle > 1 and (cycle - 1, "match_summary", 2) not in records:
            finals = list(
                await query(
                    conn,
                    """
                SELECT i.final,c.result FROM cycles c JOIN innings i ON i.cycle=c.id
                WHERE c.match='demo' AND c.number=:previous AND i.final IS NOT NULL ORDER BY i.num
            """,
                    previous=cycle - 1,
                )
            )
    lines = {}
    modes = {}

    def entry(row, cards, result=None):
        if row and row.result:
            return row.result, "ai"
        mode = (
            "pending"
            if row and row.status in ("pending", "running")
            else "deterministic"
        )
        return (
            row.fallback if row and row.fallback else summary(cards, result)[0]
        ), mode

    for card in m.state["cards"]:
        if card["ended"]:
            n = card["number"]
            lines[n], modes[n] = entry(records.get((cycle, "summary", n)), [card])
    last = cycle if m.state["result"] else cycle - 1
    row = records.get((last, "match_summary", 2))
    final = None
    if last and (row or last == cycle or len(finals) == 2):
        cards = m.state["cards"] if last == cycle else [f.final for f in finals]
        result = (
            m.state["result"] if last == cycle else finals[0].result if finals else None
        )
        if cards or (row and (row.fallback or row.result)):
            text, mode = entry(row, cards, result)
            final = dict(cycle=last, text=text, mode=mode)
    return dict(cycle=cycle, summaries=lines, modes=modes, latest=final)


@router.get("/enrichments")
async def enrichments(
    cycle: int = Query(gt=0, le=2147483647), through: int = Query(ge=0, le=2**63 - 1)
):
    """Refresh finished enrichments without retransmitting the scorecard or full history."""
    async with engine.connect() as conn:
        rows = await query(
            conn,
            """
            SELECT d.seq, d.innings, j.result, j.status
            FROM deliveries d JOIN jobs j USING(match,seq)
            JOIN cycles c ON c.id=d.cycle
            WHERE d.match='demo' AND c.number=:cycle AND d.seq<=:high
            AND j.kind='commentary' AND (j.result IS NOT NULL OR j.status IN ('failed','superseded'))
            ORDER BY d.seq DESC LIMIT 512
        """,
            cycle=cycle,
            high=through,
        )
        return [
            dict(
                seq=r.seq,
                cycle=cycle,
                innings=r.innings,
                text=r.result,
                commentStatus=display_status(r.status) if r.result else "unavailable",
            )
            for r in rows
        ]
