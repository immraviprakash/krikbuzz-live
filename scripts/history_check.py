"""Exercise a long, synthetic archive on localhost. No external services or AI."""

import argparse
import asyncio
import json
import os
import random
import secrets
import socket
import subprocess
import sys
import uuid
from collections import Counter
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from time import perf_counter, time
from urllib.parse import urlsplit

import asyncpg
import httpx
from dotenv import dotenv_values
from websockets.asyncio.client import connect

from stress import rss, stats

ROOT = Path(__file__).resolve().parents[1]
BASE = "/api/matches/demo/"


async def populate(conn, size):
    """Repeat one seeded, complete simulation with unique cycles and timestamps."""
    from app.db import seed, engine
    from app.domain.cricket import advance, draw, initial
    from app.domain.intelligence import commentary

    await seed()
    await engine.dispose()
    rng = random.Random(24)
    state, states, events, template = initial(), [], [], []
    while not state["result"]:
        state, e = advance(state, draw(state, rng))
        if e["innings"] == 2:
            e["target"] = state["cards"][0]["runs"] + 1
        states.append(state)
        text = commentary(e, events[-12:])[0]
        events.append(e)
        template.append((len(events) - 1, e["innings"], json.dumps(e), text))
    length = len(events)
    cycles = (size - 1) // length + 1
    current = dict(states[(size - 1) % length], cycle=cycles)
    await conn.execute("""
        CREATE TEMP TABLE sample(pos int PRIMARY KEY,innings smallint,event jsonb,line text)
    """)
    await conn.copy_records_to_table("sample", records=template)
    await conn.execute("ANALYZE sample")
    await conn.execute(
        """
        INSERT INTO cycles(match,number) SELECT 'demo',n FROM generate_series(2,$1::int) n
    """,
        cycles,
    )
    await conn.execute("""
        INSERT INTO innings(cycle,num,team)
        SELECT id,i,i FROM cycles CROSS JOIN generate_series(1,2) i WHERE number>1
    """)
    await conn.execute(
        """
        UPDATE cycles SET result=$1 WHERE number<=$2
    """,
        state["result"],
        size // length,
    )
    for card in state["cards"]:
        await conn.execute(
            """
            UPDATE innings SET final=$1 FROM cycles c WHERE c.id=cycle AND num=$2 AND c.number<=$3
        """,
            json.dumps(card),
            card["number"],
            size // length,
        )
    # Commit in chunks to bound deferred foreign-key trigger memory.
    stamp = await conn.fetchval("SELECT now()")
    for i in range(0, size, 20000):
        end = min(size, i + 20000)
        await conn.execute(
            """
            INSERT INTO deliveries(match,seq,cycle,innings,event,created)
            SELECT 'demo',n,c.id,s.innings,s.event||jsonb_build_object(
                'cycle',c.number,'seq',n,'eventId','demo:'||n,'sourceVersion',n,'committedAt',ts),ts
            FROM (SELECT n,$4::timestamptz-($5::int-n)*interval '2.5 seconds' AS ts
                  FROM generate_series($1::int,$2::int) n) d
            JOIN sample s ON (n-1)%$3::int=s.pos
            JOIN cycles c ON c.number=(n-1)/$3::int+1
            ORDER BY n
        """,
            i + 1,
            end,
            length,
            stamp,
            size,
        )
        await conn.execute(
            """
            INSERT INTO jobs(match,seq,kind,status,due,fallback,finished)
            SELECT 'demo',n,'commentary',CASE WHEN n%8=0 THEN 'failed' ELSE 'deterministic' END,
                ts,s.line,CASE WHEN n%8=0 THEN ts END
            FROM (SELECT n,$4::timestamptz-($5::int-n)*interval '2.5 seconds' AS ts
                  FROM generate_series($1::int,$2::int) n) d
            JOIN sample s ON (n-1)%$3::int=s.pos ORDER BY n
        """,
            i + 1,
            end,
            length,
            stamp,
            size,
        )
        if end % 200000 == 0 or end == size:
            print("Synthetic rows", end, flush=True)
    await conn.execute(
        "UPDATE matches SET seq=$1,state=$2,due=now()", size, json.dumps(current)
    )
    await conn.execute(
        "ANALYZE deliveries; ANALYZE jobs; ANALYZE cycles; ANALYZE innings"
    )
    return dict(
        rows=size,
        cycles=cycles,
        cycle_length=length,
        archive_bytes=await conn.fetchval(
            "SELECT pg_total_relation_size('deliveries')+pg_total_relation_size('jobs')"
        ),
    )


async def plans(conn, size):
    from app.db import HISTORY_SQL

    original = """SELECT d.event,j.result,j.fallback,j.status,j.deadline>now() AS eligible FROM deliveries d
        LEFT JOIN jobs j ON j.match=d.match AND j.seq=d.seq AND j.kind='commentary'
        WHERE d.match='demo' AND d.seq>:lo AND d.seq<=:hi ORDER BY d.seq {order} LIMIT :n"""
    result = {}
    for kind, sql in [("original", original), ("bounded", HISTORY_SQL)]:
        for label, lo, order, count in [
            ("snapshot", 0, "DESC", 36),
            ("middle", size // 2, "ASC", 256),
            ("near_end", max(0, size - 10000), "ASC", 256),
        ]:
            statement = (
                sql.format(order=order)
                .replace(":lo", "$1")
                .replace(":hi", "$2")
                .replace(":n", "$3")
            )
            plan = json.loads(
                await conn.fetchval(
                    "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement,
                    lo,
                    size,
                    count,
                )
            )[0]
            result[f"{kind}_{label}"] = plan
            print(
                kind,
                label,
                plan["Execution Time"],
                "ms",
                plan["Plan"]["Shared Hit Blocks"],
                "hits",
                flush=True,
            )
    return result


async def serve():
    import uvicorn
    from sqlalchemy import event
    from app.main import app, engine, simulation_engine
    from app import ai

    assert os.environ["TEST_SCHEMA"].startswith("history_") and not ai.config.enabled
    path = ContextVar("label", default="background")
    counts, elapsed = Counter(), Counter()
    peak = {"rss_mib": rss(), "connections": 0}

    async def instrument(scope, receive, send):
        path.set(scope.get("path", "background"))
        await app(scope, receive, send)

    @event.listens_for(simulation_engine.sync_engine, "before_cursor_execute")
    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def before(conn, cursor, statement, params, ctx, many):
        ctx.started = perf_counter()
        peak["connections"] = max(
            peak["connections"],
            engine.pool.checkedout() + simulation_engine.pool.checkedout(),
        )

    @event.listens_for(simulation_engine.sync_engine, "after_cursor_execute")
    @event.listens_for(engine.sync_engine, "after_cursor_execute")
    def after(conn, cursor, statement, params, ctx, many):
        counts[path.get()] += 1
        elapsed[path.get()] += 1000 * (perf_counter() - ctx.started)

    server = uvicorn.Server(
        uvicorn.Config(
            instrument,
            log_level="warning",
            access_log=False,
            timeout_graceful_shutdown=3,
        )
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))

    async def sample():
        while not server.started:
            await asyncio.sleep(0.02)
        print(sock.getsockname()[1], flush=True)
        while not server.should_exit:
            peak["rss_mib"] = max(peak["rss_mib"], rss())
            await asyncio.sleep(0.05)

    async def stop():
        await asyncio.to_thread(sys.stdin.readline)
        server.should_exit = True

    await asyncio.gather(server.serve(sockets=[sock]), sample(), stop())
    print(json.dumps(dict(peak=peak, queries=counts, query_ms=elapsed)))


async def read_archive(client, report):
    # Validate each complete object without loading the response into memory.
    decoder = json.JSONDecoder()
    carry = ""
    last = total = 0
    start = perf_counter()
    async with client.stream("GET", BASE + "balls?since=0") as response:
        response.raise_for_status()
        async for data in response.aiter_bytes(chunk_size=128 * 1024):
            total += len(data)
            carry += data.decode("utf-8")
            pos = 0
            if not last:
                assert carry.startswith('{"balls":[')
                pos = len('{"balls":[')
            while pos < len(carry):
                try:
                    e, end = decoder.raw_decode(carry, pos + int(carry[pos] == ","))
                except json.JSONDecodeError:
                    break
                assert e["seq"] == last + 1 and e["type"] == "ball" and e["comment"]
                last += 1
                pos = end
            carry = carry[pos:]
            assert len(carry) < 65536
    assert carry == "]}" and last >= report["snapshot_seq"]
    duration = perf_counter() - start
    report.update(
        http_rows=last, bytes=total, seconds=duration, rows_per_second=last / duration
    )


async def exercise(client, url, report):
    start = perf_counter()
    snapshot = (await client.get(BASE + "snapshot")).raise_for_status()
    state = snapshot.json()
    cursor = state["lastSeq"]
    assert [b["seq"] for b in state["balls"]] == list(
        range(max(1, cursor - 35), cursor + 1)
    )
    report.update(
        snapshot_bytes=len(snapshot.content),
        snapshot_ms=(perf_counter() - start) * 1000,
        snapshot_seq=cursor,
    )

    def ws(since, **kwargs):
        return connect(
            f"{url}/ws?matchId=demo&ready=1&since={since}", proxy=None, **kwargs
        )

    async with ws(cursor) as live:
        transferred = len(snapshot.content)
        while True:
            raw = await asyncio.wait_for(live.recv(), 5)
            transferred += len(raw.encode())
            event = json.loads(raw)
            if event["type"] == "ready":
                assert event["lastSeq"] == cursor
                break
            assert event["type"] == "ball" and event["seq"] == cursor + 1
            cursor += 1
        report.update(ready_ms=(perf_counter() - start) * 1000, ready_bytes=transferred)
        enrich = (
            await client.get(
                BASE + f"enrichments?cycle={state['cycle']}&through={cursor}"
            )
        ).raise_for_status()
        report.update(
            enrichment_bytes=len(enrich.content),
            sync_ms=(perf_counter() - start) * 1000,
        )
        latencies = []

        async def receive():
            nonlocal cursor
            async for raw in live:
                ball = json.loads(raw)
                if ball["type"] == "ball":
                    assert ball["seq"] == cursor + 1
                    cursor += 1
                    latencies.append(
                        1000
                        * (
                            time()
                            - datetime.fromisoformat(ball["committedAt"]).timestamp()
                        )
                    )

        reader = asyncio.create_task(receive())
        try:
            async with ws(0, max_queue=1, close_timeout=1):
                # One reader deliberately stops draining frames.
                start = perf_counter()
                seq = first = max(0, cursor - 8192)
                async with ws(first) as replay:
                    while True:
                        e = json.loads(await asyncio.wait_for(replay.recv(), 10))
                        if e["type"] == "ready":
                            assert e["lastSeq"] == seq
                            break
                        assert e["type"] == "ball" and e["seq"] == seq + 1
                        seq += 1
                report.update(ws_rows=seq - first, ws_seconds=perf_counter() - start)
                await read_archive(client, report)
                if not latencies:
                    await asyncio.sleep(3)
                report.update(live_count=len(latencies), live_ms=stats(latencies))
                assert latencies and max(latencies) < 1000
        finally:
            await live.close()
            await reader


async def benchmark(report):
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-u",
        __file__,
        "--serve",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        port = int(await asyncio.wait_for(proc.stdout.readline(), 30))
        address = f"127.0.0.1:{port}"
        async with httpx.AsyncClient(
            base_url="http://" + address, trust_env=False, timeout=15
        ) as client:
            await exercise(client, "ws://" + address, report)
    finally:
        proc.stdin.close()
        data = await proc.stdout.read()
        await proc.wait()
    assert proc.returncode == 0
    report.update(json.loads(data))


async def main(size):
    url = os.environ.get("DATABASE_URL") or dotenv_values(ROOT / ".env")["DATABASE_URL"]
    if urlsplit(url).hostname not in {"127.0.0.1", "localhost", "::1"} or size < 1:
        raise ValueError("Local database and positive fixture size required")
    schema = "history_" + uuid.uuid4().hex
    os.environ.update(
        TEST_SCHEMA=schema,
        DATABASE_URL=url,
        AI_ENABLED="0",
        REDIS_URL="",
        JWT_SECRET=secrets.token_hex(40),
        PUSH_ENABLED="0",
        DELIVERY_INTERVAL_SECONDS="2.5",
    )
    conn = await asyncpg.connect(
        url.replace("+asyncpg", ""), server_settings={"search_path": schema}
    )
    out = ROOT / ".local" / (schema + ".json")
    out.parent.mkdir(exist_ok=True)
    print(out, flush=True)
    await conn.execute("CREATE SCHEMA " + schema)
    try:
        assert await conn.fetchval("SELECT current_schema()") == schema
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
        start = perf_counter()
        report = await populate(conn, size)
        report["generation_s"] = perf_counter() - start
        report["plans"] = await plans(conn, size)
        out.write_text(json.dumps(report, indent=2))
        await benchmark(report)
        out.write_text(json.dumps(report, indent=2))
        print(json.dumps({k: v for k, v in report.items() if k != "plans"}, indent=2))
    finally:
        await conn.execute("DROP SCHEMA " + schema + " CASCADE")
        await conn.close()


if __name__ == "__main__":
    os.chdir(ROOT / "server")
    sys.path.insert(0, str(Path.cwd()))
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=1555200)
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    asyncio.run(serve() if args.serve else main(args.rows))
