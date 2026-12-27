import asyncio
import hashlib
import time
from collections import Counter, OrderedDict
from contextlib import asynccontextmanager
from uuid import UUID

from app import ai
from app.auth import Body, User, check_session, limit
from app.db import cycle_id, engine, query
from app.moderation import classify, normalize
from app.providers import review_deadline
from app.realtime import hub
from fastapi import APIRouter, HTTPException, Query
from pydantic import Field

router = APIRouter(prefix="/api/matches/demo")
# Count moderation decisions, independently of durable insertions or retries.
provenance = Counter()
_verdicts = OrderedDict()
_pending = {}
_writers = asyncio.Lock()
_review_slots = asyncio.Semaphore(32)
_provider_slots = asyncio.Semaphore(ai.config.concurrency["moderation"])
_fan_locks = {}
_waiting = Counter()


@asynccontextmanager
async def _admit(uid):
    # The provider timeout includes its semaphore wait. Queue here under
    # the review deadline so a backlog doesn't consume that shorter timeout.
    slots = _provider_slots if ai.config.enabled else _review_slots
    # A caller without a rate-limited fan identity must fit the immediate
    # capacity. Only authenticated sends can wait in the queue.
    if uid is None:
        if slots.locked():
            raise ai.Unavailable()
        async with slots:
            yield
        return
    # One distinct review per fan competes for a FIFO slot at a time. Wait
    # outside the connection pool. Local decisions bypass this queue entirely.
    if len(_pending) > 250 or _waiting[uid] >= 5:
        raise ai.Unavailable()
    _waiting[uid] += 1
    lock = _fan_locks.setdefault(uid, asyncio.Lock())
    try:
        async with asyncio.timeout(9) as budget, lock, slots:
            token = review_deadline.set(budget.when())
            try:
                yield
            finally:
                review_deadline.reset(token)
    finally:
        _waiting[uid] -= 1
        if not _waiting[uid]:
            del _waiting[uid], _fan_locks[uid]


def _decision(path, allowed):
    provenance[path + ("_allow" if allowed else "_block")] += 1
    return allowed


async def _review(value, uid=None):
    # This policy judges text alone. Key only the exact normalized text sent to
    # the model and published. Never reuse lossy local abuse fingerprints.
    key = hashlib.sha256(value.encode()).digest()
    cached = _verdicts.get(key)
    if cached and cached[0] > time.monotonic():
        return _decision("cache", cached[1])
    if key in _pending:
        verdict = await asyncio.shield(_pending[key])
        if verdict is None:
            raise ai.Unavailable()
        return _decision("coalesced", verdict)
    # One request owns the call. Even if it disconnects, wake duplicate
    # waiters without publishing or caching a failed/ambiguous decision.
    waiters = _pending[key] = asyncio.get_running_loop().create_future()
    result = None
    try:
        async with _admit(uid):
            verdict = await ai.moderate(value)
        if type(verdict) is not bool:
            raise ai.Unavailable()
        result = verdict
        _verdicts[key] = (time.monotonic() + 300, result)
        _verdicts.move_to_end(key)
        if len(_verdicts) > 512:
            _verdicts.popitem(last=False)
        return _decision("fresh", result)
    finally:
        _pending.pop(key)
        waiters.set_result(result)


class Message(Body):
    text: str = Field(min_length=1, max_length=360)
    requestId: UUID | None = Field(None, strict=False)
    cycle: int | None = Field(None, ge=1, le=2**31 - 1)


async def _current(conn, expected, lock=False):
    number = (await query(
        conn, "SELECT (state->>'cycle')::int AS n FROM matches WHERE id='demo'"
        + (" FOR SHARE" if lock else ""),
    )).one().n
    if expected is not None and expected != number:
        raise HTTPException(409, "Match changed. Check the new chat before sending.")
    return number


@router.post("/chat")
async def send(body: Message, user: User):
    await limit(f"chat:demo:{user.id}")
    value = normalize(body.text)
    if not 1 <= len(value) <= 360:
        raise HTTPException(422, "Enter 1 to 360 characters")
    # Pin legacy clients at admission too. Never hold locks during review.
    async with engine.connect() as conn:
        number = await _current(conn, body.cycle)
    decision = classify(value, normalized=True)
    try:
        allowed = (
            await _review(value, user.id)
            if decision.action == "review"
            else _decision("local", decision.action == "allow")
        )
    except (ai.Unavailable, TimeoutError) as exc:
        provenance["unavailable"] += 1
        raise HTTPException(
            503, "This message needs review. Moderation temporarily unavailable."
        ) from exc
    if not allowed:
        raise HTTPException(422, "Message blocked. Keep it respectful.")
    # Serialize locally *before* checking out a connection so a chat burst
    # cannot pin the pool waiting for the cross-process advisory lock.
    async with _writers:
        return await _persist(body, user, value, number)


async def _persist(body, user, value, number):
    async with engine.begin() as conn:
        await check_session(conn, user)
        # Claim after moderation so delayed requests never block delivery or chat.
        await query(conn, "SELECT pg_advisory_xact_lock(498127)")
        await _current(conn, number, lock=True)
        cid = await cycle_id(conn, number)
        row = (
            await query(
                conn,
                """WITH prior AS (
                SELECT id,uid,body AS text,created,cycle FROM chat WHERE match='demo' AND uid=:uid
                AND (request_id=:key OR (cycle=:cid AND lower(body)=lower(:body) AND created>statement_timestamp()-interval '10 seconds'))
                ORDER BY (request_id=:key) DESC NULLS LAST, id DESC LIMIT 1
                ), added AS (
                INSERT INTO chat(match,uid,body,request_id,cycle)
                SELECT 'demo',:uid,:body,:key,:cid WHERE NOT EXISTS (SELECT FROM prior)
                RETURNING id,uid,body AS text,created,cycle)
                SELECT *,true AS fresh FROM added UNION ALL SELECT *,false FROM prior""",
                key=body.requestId,
                cid=cid,
                uid=user.id,
                body=value,
            )
        ).one()
        if row.cycle != cid or row.text.casefold() != value.casefold():
            raise HTTPException(409, "Message identifier already used")
    message = dict(row, cycle=number, name=user.name, created=row.created.isoformat())
    if message.pop("fresh"):
        hub.publish({"type": "chat", "message": message})
    return message


@router.get("/chat")
async def messages(before: int = Query(2**63 - 1, ge=1, le=2**63 - 1)):
    async with engine.connect() as conn:
        rows = await query(
            conn,
            """SELECT c.id,uid,u.name,body AS text,c.created,g.number AS cycle
            FROM matches m JOIN cycles g ON g.match=m.id AND g.number=(m.state->>'cycle')::int
            JOIN chat c ON c.cycle=g.id JOIN users u ON u.id=c.uid
            WHERE m.id='demo' AND c.id<:before ORDER BY c.id DESC LIMIT 40""",
            before=before,
        )
        return {
            "messages": list(reversed([dict(r) for r in rows])),
            "moderation": True,
            "aiModeration": ai.ready("moderation"),
        }
