"""Competition load test. Real local sockets, disposable schema, synthetic AI only."""

import argparse
import asyncio
from collections import Counter, defaultdict
import ctypes
from datetime import datetime
import json
import math
import os
from pathlib import Path
import random
import secrets
import socket
import statistics
import subprocess
import sys
from time import perf_counter as clock, process_time, time
from urllib.parse import urlparse
import uuid
import zlib

import asyncpg
from dotenv import dotenv_values
import httpx
import jwt
from websockets.asyncio.client import connect

ROOT = Path(__file__).resolve().parents[1]
BASE = "/api/matches/demo/"


def stats(values):
    x = sorted(values)
    if not x:
        return {}
    return {
        k: round(v, 3)
        for k, v in dict(
            median=statistics.median(x),
            p95=x[math.ceil(0.95 * len(x)) - 1],
            p99=x[math.ceil(0.99 * len(x)) - 1],
            max=x[-1],
            mean=statistics.mean(x),
        ).items()
    }


def host_used_mib():
    if os.name == "nt":
        # MEMORYSTATUSEX starts with length/load and total/available physical RAM.
        data = (ctypes.c_uint64 * 8)()
        data[0] = ctypes.sizeof(data)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(data)):
            raise ctypes.WinError()
        return (data[1] - data[2]) / 2**20
    info = dict(
        row.split(":", 1) for row in Path("/proc/meminfo").read_text().splitlines()
    )
    return (
        int(info["MemTotal"].split()[0]) - int(info["MemAvailable"].split()[0])
    ) / 1024


def rss():
    if os.name == "nt":
        # PROCESS_MEMORY_COUNTERS begins with two DWORDs and two SIZE_Ts.
        counters = (ctypes.c_size_t * 12)()
        if not ctypes.windll.psapi.GetProcessMemoryInfo(
            ctypes.c_void_p(-1), ctypes.byref(counters), ctypes.sizeof(counters)
        ):
            raise ctypes.WinError()
        return counters[8 // ctypes.sizeof(ctypes.c_size_t) + 1] / 2**20
    return (
        int(Path("/proc/self/statm").read_text().split()[1])
        * os.sysconf("SC_PAGE_SIZE")
        / 2**20
    )


def synthetic(outcome):
    return {
        "dot ball": "Y delivers a dot ball to X.",
        "wide": "Y bowls a wide to X.",
        "no-ball": "Y bowls a no-ball to X.",
        "four off a no-ball": "X hits four off a no-ball from Y.",
        "bowled": "Y bowls X.",
    }.get(outcome, f"X scores {outcome} off Y.")


async def serve(no_deflate, evaluation):
    assert (
        os.environ["TEST_SCHEMA"].startswith("stress_")
        and os.environ["AI_ENABLED"] == "0"
    )
    if evaluation:
        # Synthetic quotas, not a claim about any particular provider account.
        os.environ.update(
            AI_FREE_ONLY_CONFIRMED="1",
            AI_LIVE_VALIDATION_ENABLED="0",
            AI_COMMENTARY_PROVIDER="cloudflare",
            AI_MODERATION_PROVIDER="cloudflare",
            AI_ASK_PROVIDER="groq",
            AI_SUMMARY_PROVIDER="gemini",
            AI_PROVIDER_FALLBACK_ENABLED="0",
            AI_BACKGROUND_VIEWERS_ONLY="1",
            AI_MODEL="openai/gpt-oss-20b",
            GROQ_API_KEY="mock",
            GEMINI_API_KEY="mock",
            CLOUDFLARE_API_TOKEN="mock",
            CLOUDFLARE_ACCOUNT_ID="0" * 32,
            CLOUDFLARE_NEURONS_PER_DAY="10000",
            # The challenge includes a single burst of 100 distinct reviews.
            # Exercise the measured headroom configuration only on that fixture.
            CLOUDFLARE_CONCURRENCY="9" if evaluation == 100 else "3",
            MODERATION_CONCURRENCY="8" if evaluation == 100 else "2",
            AI_TIMEOUT="4",
            AI_RESERVE_PERCENT="20",
        )
        for name, rpm, rpd in (
            ("GROQ", 10, 100),
            ("GEMINI", 10, 100),
            ("CLOUDFLARE", 300, 50000),
        ):
            for key, cap in dict(
                RPM=rpm, RPD=rpd, INPUT_TPM=60000, OUTPUT_TPM=10000, TPD=5000000
            ).items():
                os.environ[f"{name}_{key}"] = str(cap)
        for pool in ("BACKGROUND", "ASK", "MODERATION"):
            os.environ[pool + "_PER_HOUR"] = "2000"
            os.environ[pool + "_TOKENS_PER_HOUR"] = "500000"
    import uvicorn
    from sqlalchemy import event
    from app import ai, analysis, chat, simulator, providers, db as database
    from app.main import app, engine, hub

    assert not ai.config.enabled and simulator.period == 2.5
    simulator.random = random.Random(231)
    published, samples, comments = {}, [], {}
    lag, loop_lag = [], []
    calls, peak, inflight, busy = Counter(), Counter(), Counter(), Counter()
    rng = random.Random(17)

    async def generate(kind, system, data):
        calls[kind] += 1
        inflight[kind] += 1
        peak[kind] = max(peak[kind], inflight[kind])
        start = clock()
        try:
            await asyncio.sleep(rng.choice([0.05, 0.12, 0.18, 0.35, 0.72, 1.15]))
            if kind == "commentary":
                if "items" in data:
                    return "\n".join(
                        f"{k} {synthetic(v)}" for k, v in data["items"].items()
                    )
                return synthetic(data["outcome"])
            if kind == "moderation":
                return "allow" if data["text"].startswith("Could") else "block"
            return "1"
        finally:
            busy[kind] += clock() - start
            inflight[kind] -= 1

    async def forbidden(*args, **kwargs):
        calls["outbound"] += 1
        raise AssertionError("Unexpected provider HTTP request")

    async def mock_response(client, url, headers, body, *, validation=False):
        # Keep actual dispatch, semaphores, SQL reservations, decoder and refunds.
        # Only the network is replaced. All usage figures here are fixture inputs.
        assert not validation
        if "questions" in body:
            answer = await generate("moderation", "", {"text": body["state"]})
            result = {
                "answers": {
                    "unsafe": {
                        "type": "noul",
                        "noul": 0.01 if answer == "allow" else 0.99,
                    }
                },
                "usage": {"input_tokens": 120, "output_tokens": 1},
            }
        elif "contents" in body:
            kind = (
                "match_summary"
                if "match summary" in body["systemInstruction"]["parts"][0]["text"]
                else "summary"
            )
            reply = await generate(kind, "", {})
            return {
                "candidates": [
                    {"finishReason": "STOP", "content": {"parts": [{"text": reply}]}}
                ],
                "usageMetadata": {"promptTokenCount": 199, "totalTokenCount": 200},
            }
        else:
            raw = body["messages"][1]["content"]
            if "max_completion_tokens" in body:
                await generate("ask", "", {})
                metric = json.loads(raw)["metrics"][0]
                if metric.startswith("last "):
                    reply = "The " + metric.replace(": ", " yielded ") + "."
                elif metric.startswith("pair: "):
                    reply = "The pair have added " + metric.removeprefix("pair: ") + "."
                else:
                    reply = (
                        "The required rate is "
                        + metric.split(": ")[1].replace(
                            "current rate", "the current rate"
                        )
                        + "."
                    )
                return {
                    "choices": [
                        {"finish_reason": "stop", "message": {"content": reply}}
                    ],
                    "usage": {"prompt_tokens": 180, "completion_tokens": 20},
                }
            count = body["max_tokens"] // 18
            data = (
                {"outcome": raw}
                if count == 1
                else {"items": dict(line.split(" ", 1) for line in raw.splitlines())}
            )
            reply = await generate("commentary", "", data)
            result = {
                "response": reply,
                "usage": {
                    "prompt_tokens": 58 + 6 * count,
                    "completion_tokens": 9 * count,
                },
            }
        return {"success": True, "result": result}

    httpx.AsyncClient.send = forbidden
    if evaluation:
        providers.read_response = mock_response
        providers.config.enabled = True
        assert all(ai.ready(kind) for kind in ai.config.features)
        if evaluation == 100:
            # Complete two matches at normal cadence inside a short challenge.
            normal = simulator.draw

            def transitions(state, rng):
                card = state["cards"][-1]
                if (
                    state["cycle"] == 1
                    and card["legalBalls"] < 39
                    and card["number"] == 1
                ):
                    return normal(state, rng)
                return "0" if card["freeHit"] else "W"

            simulator.draw = transitions
    else:
        ai.generate = generate
        ai.ready = lambda kind: True
    original = hub.publish

    def publish(msg, *args, **kwargs):
        now = clock()
        if msg["type"] == "ball":
            if msg["seq"] in published:
                calls["republish"] += 1
            published[msg["seq"]] = now
            lag.append(simulator.metrics["lag"] * 1000)
        if msg["type"] == "commentary":
            comments[msg["seq"]] = now
        original(msg, *args, **kwargs)
        peak["ws_queue"] = max(
            [peak["ws_queue"], *(c.queue.qsize() for c in hub.clients)]
        )

    hub.publish = publish

    from sqlalchemy.ext.asyncio import AsyncConnection

    waits, holds, transactions, tick_wait = [], [], [], []
    tick_engine = getattr(database, "simulation_engine", engine)
    engines = {engine, tick_engine}
    original_start = AsyncConnection.start

    async def timed_start(self, *args, **kwargs):
        began = clock()
        conn = await original_start(self, *args, **kwargs)
        elapsed = (clock() - began) * 1000
        waits.append(elapsed)
        if self.engine is tick_engine and tick_engine is not engine:
            tick_wait.append(elapsed)
        return conn

    AsyncConnection.start = timed_start

    def transaction_start(conn):
        conn.info["transaction_start"] = clock()

    def transaction_end(conn):
        if not conn.invalidated and (start := conn.info.pop("transaction_start", None)):
            transactions.append((clock() - start) * 1000)

    def checkin(_, record):
        if began := record.info.pop("checked_out", None):
            holds.append((clock() - began) * 1000)

    def checkout(_, record, proxy):
        record.info["checked_out"] = clock()
        peak["connections"] = max(
            peak["connections"], sum(e.pool.checkedout() for e in engines)
        )

    for e in engines:
        for name, handler in (
            ("begin", transaction_start),
            ("commit", transaction_end),
            ("rollback", transaction_end),
            ("checkin", checkin),
            ("checkout", checkout),
        ):
            event.listen(e.sync_engine, name, handler)

    server = uvicorn.Server(
        uvicorn.Config(
            app,
            log_level="warning",
            access_log=False,
            timeout_graceful_shutdown=3,
            ws_per_message_deflate=not no_deflate,
        )
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))

    async def sample():
        while not server.started:
            await asyncio.sleep(0.05)
        print(sock.getsockname()[1], flush=True)
        while not server.should_exit:
            samples.append(
                [
                    clock(),
                    process_time(),
                    rss(),
                    len(hub.clients),
                    len(getattr(analysis, "_cache", {})),
                    len(getattr(chat, "_verdicts", {})),
                    host_used_mib(),
                ]
            )
            await asyncio.sleep(0.5)

    async def stop():
        await asyncio.to_thread(sys.stdin.readline)
        server.should_exit = True

    async def probe():
        while not server.should_exit:
            target = clock() + 0.05
            await asyncio.sleep(0.05)
            if server.started:
                loop_lag.append(max(0, clock() - target) * 1000)

    await asyncio.gather(server.serve(sockets=[sock]), sample(), stop(), probe())
    print(
        json.dumps(
            dict(
                published=published,
                comments=comments,
                samples=samples,
                peak=peak,
                calls=calls,
                busy=busy,
                repairs=hub.repairs,
                ws_per_message_deflate=not no_deflate,
                simulated_review_slots=ai.config.concurrency["moderation"]
                if evaluation
                else None,
                scheduler_lag_ms=stats(lag),
                loop_lag_ms=stats(loop_lag),
                acquire_ms=stats(waits),
                simulator_acquire_ms=stats(tick_wait),
                ask_provenance={
                    path + ("_" + tag if tag else ""): n
                    for (path, tag), n in getattr(analysis, "provenance", {}).items()
                },
                moderation_provenance=getattr(chat, "provenance", {}),
                held_ms=stats(holds),
                transaction_ms=stats(transactions),
            )
        )
    )


class Viewer:
    def __init__(self, url, since):
        self.url, self.seq = url, since
        self.receipts, self.messages, self.offline = {}, [], []
        self.high = since
        self.duplicates, self.reordered = Counter(), set()
        self.ready_errors = 0
        self.bytes = Counter()
        self.sample = None

    async def join(self):
        self.ws = await connect(
            f"{self.url}/ws?matchId=demo&ready=1&since={self.seq}", proxy=None
        )
        ready = asyncio.Event()

        async def listen():
            async for raw in self.ws:
                when, received = clock(), time()
                msg = json.loads(raw)
                kind = msg["type"]
                self.bytes[kind] += len(raw.encode())
                if self.sample is not None:
                    self.sample.append(raw)
                if kind == "ready":
                    if msg["lastSeq"] != self.seq or ready.is_set():
                        self.ready_errors += 1
                    ready.set()
                elif kind == "ball":
                    seq = msg["seq"]
                    if seq in self.receipts or seq <= self.seq:
                        self.duplicates[seq] += 1
                        continue
                    if seq < self.high:
                        self.reordered.add(seq)
                    self.high = max(self.high, seq)
                    self.receipts[seq] = (
                        when,
                        not ready.is_set(),
                        msg["score"],
                        msg["outcome"],
                        received,
                        msg["committedAt"],
                    )
                    # Resume from the contiguous prefix, even after a gap.
                    while self.seq + 1 in self.receipts:
                        self.seq += 1
                elif kind == "chat":
                    self.messages.append(msg["message"]["id"])

        self.task = asyncio.create_task(listen())
        await asyncio.wait_for(ready.wait(), 10)

    async def leave(self):
        await self.ws.close()
        await self.task

    async def rejoin(self):
        start = clock()
        await self.leave()
        await asyncio.sleep(2.8)
        await self.join()
        self.offline.append((start, clock()))


async def users(db, count):
    headers = []
    for i in range(count):
        uid = await db.fetchval(
            """INSERT INTO users(email,name,digest) VALUES($1,$2,'synthetic') RETURNING id""",
            f"fan{i}@example.test",
            f"Fan {i}",
        )
        token = jwt.encode(
            dict(kind="access", sub=str(uid), v=0, exp=int(time()) + 2000),
            os.environ["JWT_SECRET"],
            algorithm="HS256",
        )
        headers.append({"Authorization": "Bearer " + token})
    return headers


async def at(t):
    await asyncio.sleep(max(0, t - clock()))


class Workload:
    def __init__(self, client, headers, seconds, evaluation=False):
        self.evaluation = evaluation
        self.client, self.headers, self.seconds = client, headers, seconds
        self.start = clock()
        self.end = self.start + seconds
        self.fans = range(len(headers))
        self.responses, self.modes = Counter(), Counter()
        self.times = defaultdict(list)
        self.answers, self.boards, self.ids, self.errors = [], [], set(), []
        self.windows = self.reused = 0

    async def post(self, i, route, body, expected=200):
        t = clock()
        r = await self.client.post(BASE + route, headers=self.headers[i], json=body)
        self.times[route].append(1000 * (clock() - t))
        self.responses[f"{route}_{r.status_code}"] += 1
        allowed = expected if isinstance(expected, tuple) else (expected,)
        if r.status_code not in allowed:
            self.errors.append((route, i, expected, r.status_code, r.text[:90]))
            return {}
        return r.json() if r.is_success else {}

    async def chat(self):
        request_ids = [str(uuid.uuid4()) for _ in self.fans]
        began, finished = {}, {}
        rounds = [6, 5, 5, 4]
        if self.evaluation:
            rounds = [5] if len(self.fans) == 50 else [5, 5]
        for j, count in enumerate(rounds):
            fraction = 0.05 + j * (0.4 if self.evaluation else 0.25)
            if fraction * self.seconds < j * 14:
                break
            await at(self.start + self.seconds * fraction)
            for k in range(count):
                if self.evaluation:
                    await at(self.start + (fraction + 0.08 * k) * self.seconds)

                async def send(i):
                    abuse = ["idiot", "हरामी", "ch.u.t.i.y.a", "f*ck"]
                    texts = [
                        "Great shot!",
                        "Could they attack this spinner?",
                        abuse[i % 4],
                        "शानदार शॉट",
                        "Great shot!",
                        "Kya shot",
                    ]
                    if j:
                        texts = [
                            "Kya shot",
                            f"Could they defend {i + 1} runs in spell {j}?",
                            "You are worthless",
                            "Killer shot!",
                            "शानदार शॉट",
                        ]
                    if self.evaluation and not j and i % 5 == 0:
                        texts[1] = f"Could they defend {i + 1} runs in this spell?"
                    body = {"text": texts[k]}
                    if j == 0 and k in (0, 4):
                        # Bursts can take longer than the ten-second text match.
                        body["requestId"] = request_ids[i]
                    if k == 0:
                        began[i] = clock()
                    code = 422 if k == 2 else 200
                    if k == 5:
                        # Once the first hit may have expired, either outcome
                        # depends on the server's precise admission timestamps.
                        code = 200 if clock() - finished[i] >= 10 else (200, 429)
                    if self.evaluation and k == 1:
                        code = (200, 503)
                    row = await self.post(i, "chat", body, code)
                    if k == 0:
                        finished[i] = clock()
                    if k == 5 and clock() - began[i] < 10:
                        assert not row  # All six completed within the same window.
                    if row:
                        assert row["text"] == texts[k] and row["uid"] == i + 1
                        if j == 0:
                            assert (row["id"] in self.ids) == (k == 4)
                        self.reused += row["id"] in self.ids
                        self.ids.add(row["id"])

                await asyncio.gather(*(send(i) for i in self.fans))

    async def ask(self):
        rounds = (3 if len(self.fans) == 50 else 5) if self.evaluation else 10
        for j in range(rounds):
            await at(self.start + (0.04 + j / rounds) * self.seconds)

            async def ask_one(i):
                label = ["summary", "score", "leader", "history", "summary"][j % 5]
                if self.evaluation:
                    label = (
                        "score",
                        "leader",
                        "summary",
                        "history",
                        "remaining",
                        "summary",
                        "refusal",
                        "score",
                        "leader",
                        "history",
                    )[(i + j) % 10]
                q = {
                    "refusal": "What will the weather be tomorrow?",
                    "remaining": "How many balls remaining?",
                    "summary": "Catch me up",
                    "score": "What is the score?",
                    "leader": [
                        "Who is the highest scorer?",
                        "Who is the top scorer?",
                        "Who has the most runs?",
                    ][i % 3],
                    "history": f"What happened at {i // 6}.{i % 6 + 1}?",
                }[label]
                row = await self.post(i, "ask", {"question": q})
                if row:
                    self.modes[row["mode"]] += 1
                    self.answers.append((label, i, row))

            await asyncio.gather(*(ask_one(i) for i in self.fans))

    async def predictions(self):
        last = None
        target = min(5, max(1, (self.seconds - 10) // 18))
        while self.windows < target and clock() < self.end - 4:
            await asyncio.sleep(0.5)
            m = (await self.client.get("/api/matches")).raise_for_status().json()[0]
            if not m["window"]:
                continue
            w = dict(m["window"], cycle=m["cycle"])
            # Enter during the preceding over, with several balls of margin.
            if w == last or m["cards"][-1]["legalBalls"] % 6 not in (1, 2, 3):
                continue
            if last:
                await self.post(0, "predictions", dict(last, bucket="0-5"), 409)
            await asyncio.gather(
                *(
                    self.post(
                        i, "predictions", dict(w, bucket=["0-5", "6-10", "11+"][i % 3])
                    )
                    for i in self.fans
                )
            )
            await self.post(0, "predictions", dict(w, bucket="0-5"), 409)
            self.windows += 1
            last = w
        assert self.windows == target
        # Sample after settlement but before the scripted challenge rolls over.
        await at(
            self.start + min(106 if self.evaluation else 125, max(0, self.seconds - 4))
        )
        self.boards = await asyncio.gather(
            *(self.client.get(BASE + "leaderboard") for _ in range(3))
        )

    async def reconnect(self, changing):
        rounds = min(15, self.seconds // 7)
        for j in range(rounds):
            await at(self.start + (j + 0.35) * self.seconds / rounds)
            await asyncio.gather(*(v.rejoin() for v in changing))


def check_insight(history, text):
    """Reconstruct the simulated phrase from the durable sequence independently."""
    last = history[-1]
    done = last["score"]["legalBalls"] // 6
    if done:
        runs = sum(x["totalRuns"] for x in history if done - 3 < x["over"] <= done)
        overs = "completed over" if done == 1 else f"{min(done, 3)} completed overs"
        suffix = f"The last {overs} yielded {runs} run{'s' if runs != 1 else ''}."
    elif last["patch"]["partnership"][1]:
        runs, balls = last["patch"]["partnership"]
        suffix = (
            f"The pair have added {runs} run{'s' if runs != 1 else ''}"
            f" from {balls} legal ball{'s' if balls != 1 else ''}."
        )
    else:
        score = last["score"]
        diff = last["target"] * score["legalBalls"] - 120 * score["runs"]
        relation = "above" if diff > 0 else "below" if diff < 0 else "equal to"
        suffix = f"The required rate is {relation} the current rate."
    return text.endswith(suffix)


def answers(archive, work):
    # Recompute public facts from the deliveries up to each answer's source.
    outcomes = {
        "0": "dot ball",
        "1": "one run",
        "2": "two runs",
        "3": "three runs",
        "4": "four",
        "6": "six",
        "nb": "no-ball",
        "wd": "wide",
        "W": "bowled",
        "nb4": "four off a no-ball",
    }
    bad = []
    for label, i, row in work.answers:
        s, text = row["source"], row["answer"]
        seq = s["seq"]
        b = archive[seq]
        assert (s["cycle"], s["innings"]) == (b["cycle"], b["innings"])
        history = [
            x
            for x in archive.values()
            if x["seq"] <= seq
            and (x["cycle"], x["innings"]) == (s["cycle"], s["innings"])
        ]
        score = b["score"]
        legal = score["legalBalls"]
        assert s["overs"] == f"{legal // 6}.{legal % 6}"
        if label == "refusal":
            ok = (
                text
                == "I can only answer questions grounded in this fictional Krikbuzz match."
            )
        elif label == "remaining":
            ok = text == (
                "Innings complete."
                if b["ended"]
                else f"{120 - legal} legal balls remaining."
            )
        elif label == "leader":
            bat = {}
            for x in history:
                bat.update(x["patch"]["bat"])
            high = max(p["r"] for p in bat.values())
            ok = f"({high} run" in text and all(
                (n in text) == (p["r"] == high) for n, p in bat.items()
            )
        elif label == "history":
            lines = [
                f"{x['bowler']} to {x['striker']}: {outcomes[x['outcome']]}"
                for x in history
                if x["over"] == i // 6 + 1 and x["ballInOver"] == i % 6 + 1
            ]
            ok = text == ". ".join(lines or ["No such recorded delivery"]) + "."
        else:
            ok = f"{score['runs']}/{score['wickets']} in {s['overs']} overs" in text
            if row["assistance"] == "phrasing":
                ok = ok and check_insight(history, text)
        if not ok:
            bad.append((label, seq, i, text))
    return bad


async def picks(db, work, archive):
    rows = await db.fetch("SELECT * FROM picks")
    totals = defaultdict(list)
    assert len(rows) == len(work.fans) * work.windows
    for p in rows:
        balls = [
            b
            for b in archive.values()
            if (b["cycle"], b["innings"], b["over"])
            == (p["cycle"], p["innings"], p["over_num"])
        ]
        if not balls or not balls[-1]["complete"]:
            assert p["status"] in ("pending", "void") and work.seconds < 110
            continue
        actual = sum(b["totalRuns"] for b in balls)
        diff = abs(
            (actual > 5) + (actual > 10) - ["0-5", "6-10", "11+"].index(p["bucket"])
        )
        points = [10, 3, 0][diff]
        assert (p["actual"], p["points"], p["status"]) == (actual, points, "settled")
        totals[p["uid"]].append(points)
    expected = [(u, sum(t), t.count(10), len(t)) for u, t in totals.items()]
    expected.sort(key=lambda row: (-row[1], -row[2], row[0]))
    for response in work.boards:
        board = response.raise_for_status().json()["leaderboard"]
        assert [r["rank"] for r in board] == list(range(1, len(board) + 1))
        assert [
            (r["id"], r["points"], r["correct"], r["total"]) for r in board
        ] == expected
    return sum(map(len, totals.values()))


async def verify(data, db, work, viewers, changing, out):
    archive = {
        r["seq"]: json.loads(r["event"])
        for r in await db.fetch("SELECT seq,event FROM deliveries ORDER BY seq")
    }
    published = {int(k): v for k, v in data.pop("published").items()}
    comments = {int(k): v for k, v in data.pop("comments").items()}
    assert archive.keys() == published.keys() and list(archive) == list(
        range(1, len(archive) + 1)
    )
    ids = [seq for seq, t in published.items() if work.start <= t < work.end]
    live, replays, steady, fanout = [], [], [], []
    missed = duplicate = out_of_order = 0
    seen = Counter()
    for v in viewers:
        seen.update(v.bytes)
        for seq in ids:
            if seq not in v.receipts:
                missed += 1
                continue
            duplicate += v.duplicates[seq]
            out_of_order += seq in v.reordered
            t, replay, score, outcome, received, stamp = v.receipts[seq]
            assert stamp == archive[seq]["committedAt"]
            assert (score, outcome) == (archive[seq]["score"], archive[seq]["outcome"])
            if replay:
                assert any(lo <= published[seq] <= hi for lo, hi in v.offline)
            latency = 1000 * (received - datetime.fromisoformat(stamp).timestamp())
            (replays if replay else live).append(latency)
            if not replay:
                fanout.append(1000 * (t - published[seq]))
            if not v.offline:
                assert not replay
                steady.append(latency)
    gaps = [published[b] - published[a] for a, b in zip(ids, ids[1:])]
    samples = data.pop("samples")

    def usage(rows):
        cpu = [100 * (b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(rows, rows[1:])]
        return dict(
            cpu_core_pct=stats(cpu),
            rss_mib=stats([r[2] for r in rows]),
            first_mib=rows[0][2],
            last_mib=rows[-1][2],
        )

    chat = [r["id"] for r in await db.fetch("SELECT id FROM chat ORDER BY id")]
    statuses = Counter(
        r["status"]
        for r in await db.fetch(
            "SELECT status FROM jobs WHERE kind='commentary' AND seq BETWEEN $1 AND $2",
            ids[0],
            ids[-1],
        )
    )
    bad = answers(archive, work)
    simulated = await db.fetch("""
        SELECT kind, outcome, count(*) AS calls,
               sum(coalesce(input_actual,input_max)) AS input,
               sum(coalesce(output_actual,output_max)) AS output,
               sum(coalesce(neuron_estimate,neuron_max))::bigint AS micro_neurons
        FROM ai_usage GROUP BY kind, outcome ORDER BY kind,outcome""")
    # Recompress a single steady viewer's stream after the timed run. This
    # estimates payload traffic with context takeover, excluding frame headers.
    encoder = zlib.compressobj(wbits=-15)
    compressed = sum(
        len(encoder.compress(raw.encode()) + encoder.flush(zlib.Z_SYNC_FLUSH)) - 4
        for raw in viewers[0].sample
    )
    report = dict(
        **data,
        seconds=work.seconds,
        clients=len(viewers),
        connect_ms=work.connect_ms,
        host_peak_mib=max(r[6] for r in samples),
        continuous=len(viewers) - changing,
        steady_receipts=len(steady),
        first=ids[0],
        last=ids[-1],
        balls=len(ids),
        phases=sorted(set((archive[i]["cycle"], archive[i]["innings"]) for i in ids)),
        reconnects=sum(len(v.offline) for v in viewers),
        live=len(live),
        replays=len(replays),
        expected=len(viewers) * len(ids),
        received=len(live) + len(replays) + duplicate,
        missed=missed,
        duplicates=duplicate,
        out_of_order=out_of_order,
        ready_errors=sum(v.ready_errors for v in viewers),
        steady_event_ms=stats(steady),
        event_ms=stats(live),
        publish_ms=stats(fanout),
        replay_age_ms=stats(replays),
        gaps_s=stats(gaps),
        violations=sum(not 0 <= x < 1000 for x in live),
        replay_over_1s=sum(x >= 1000 for x in replays),
        ws_payload_bytes=seen,
        one_viewer_payload_bytes=sum(viewers[0].bytes.values()),
        one_viewer_estimated_deflate_bytes=compressed,
        response_ms={k: stats(v) for k, v in work.times.items()},
        responses=work.responses,
        ask_modes=work.modes,
        simulated_ledger=[dict(row) for row in simulated],
        ask_no_data=sum(
            row["answer"] == "No such recorded delivery." for _, _, row in work.answers
        ),
        wrong_answers=len(bad),
        examples=bad[:3],
        errors=work.errors[:5],
        chat_saved=len(chat),
        chat_reused=work.reused,
        chat_order_errors=sum(v.messages != chat for v in viewers[:-changing]),
        commentary=statuses,
        comment_ms=stats(
            [(comments[i] - published[i]) * 1000 for i in ids if i in comments]
        ),
        idle=usage([r for r in samples if r[0] < work.start and not r[3]]),
        active=usage([r for r in samples if work.start <= r[0] < work.end]),
        connected_mib=next(r[2] for r in samples if r[3] == len(viewers)),
        cache_peak=[max(r[i] for r in samples) for i in (4, 5)],
        job_depth=max(d for d, _ in work.queue),
        oldest_s=max(s for _, s in work.queue),
        archive_bytes=await db.fetchval(
            "SELECT pg_total_relation_size('deliveries')+pg_total_relation_size('jobs')"
        ),
        archive_balls=len(archive),
        external_requests=data["calls"].get("outbound", 0),
    )
    out.write_text(json.dumps(report, indent=2))
    report["settled"] = await picks(db, work, archive)
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    assert not (missed or duplicate or out_of_order or report["ready_errors"])
    assert not report["external_requests"] and set(chat) == work.ids
    assert len(chat) + work.reused == work.responses["chat_200"]
    assert sum(data["ask_provenance"].values()) == work.responses["ask_200"]
    assert sum(data["moderation_provenance"].values()) == sum(
        work.responses[f"chat_{code}"] for code in (200, 422, 503)
    )
    if work.evaluation:
        assert sum(work.modes.values()) == (150 if len(work.fans) == 50 else 500)
        assert sum(n for k, n in work.responses.items() if k.startswith("chat_")) == (
            250 if len(work.fans) == 50 else 1000
        )
        assert sum(r["calls"] for r in simulated) == sum(data["calls"].values())
    assert not bad and not work.errors and not report["chat_order_errors"]
    assert (
        not report["violations"]
        and not data["calls"].get("republish")
        and max(gaps) < 3
    )
    assert statuses["done"] + statuses["batched"] == len(ids)


async def exercise(db, port, args):
    url = f"127.0.0.1:{port}"
    headers = await users(db, args.clients)
    async with httpx.AsyncClient(
        base_url="http://" + url, trust_env=False, timeout=15
    ) as client:
        await asyncio.sleep(5.5)
        since = (
            (await client.get("/api/matches")).raise_for_status().json()[0]["lastSeq"]
        )
        # Preserve the full continuous cohort even during disconnect tests.
        changing = max(1, args.clients // 5)
        viewers = [Viewer("ws://" + url, since) for _ in range(args.clients + changing)]
        viewers[0].sample = []
        begin = clock()
        await asyncio.gather(*(v.join() for v in viewers))
        connect_ms = round(1000 * (clock() - begin), 3)
        await asyncio.sleep(0.6)
        work = Workload(client, headers, args.seconds, args.evaluation)
        work.connect_ms = connect_ms
        print(
            f"{args.clients} steady + {changing} reconnecting, timing {args.seconds}s",
            flush=True,
        )
        tasks = [
            asyncio.create_task(f)
            for f in (
                work.chat(),
                work.ask(),
                work.predictions(),
                work.reconnect(viewers[-changing:]),
            )
        ]
        work.queue = []
        try:
            while clock() < work.end:
                row = await db.fetchrow("""SELECT count(*), coalesce(extract(epoch FROM now()-min(d.created)),0)
                    FROM jobs j JOIN deliveries d USING(match,seq) WHERE status IN ('running','pending')""")
                work.queue.append((row[0], float(row[1])))
                if len(work.queue) % 60 == 0:
                    print(
                        round(clock() - work.start),
                        "seconds, seq",
                        viewers[0].seq,
                        work.responses,
                        flush=True,
                    )
                await at(min(work.end, clock() + 1))
            await asyncio.gather(*tasks)
            await asyncio.sleep(10)
        finally:
            await asyncio.gather(*(v.leave() for v in viewers))
    return work, viewers, changing


async def main(args):
    schema = "stress_" + uuid.uuid4().hex
    out = ROOT / ".local" / (schema + ".json")
    out.parent.mkdir(exist_ok=True)
    print(out, flush=True)
    url = os.environ.get("DATABASE_URL") or dotenv_values(ROOT / ".env")["DATABASE_URL"]
    if urlparse(url).hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Local database required")
    os.environ.update(
        TEST_SCHEMA=schema,
        DATABASE_URL=url,
        APP_ENV="production",
        ORIGINS="https://competition.test",
        SECURE_COOKIE="1",
        AI_ENABLED="0",
        AI_COMMENTARY_MODE="all",
        REDIS_URL="",
        JWT_SECRET=secrets.token_hex(40),
        PUSH_ENABLED="0",
        DELIVERY_INTERVAL_SECONDS="2.5",
    )
    db = await asyncpg.connect(
        url.replace("+asyncpg", ""), server_settings={"search_path": schema}
    )
    await db.execute("CREATE SCHEMA " + schema)
    try:
        assert await db.fetchval("SELECT current_schema()") == schema
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-u",
            __file__,
            "--serve",
            *(
                ["--evaluation", "--clients", str(args.clients)]
                if args.evaluation
                else []
            ),
            *(["--no-deflate"] if args.no_deflate else []),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=2**20,
        )
        try:
            port = int(await asyncio.wait_for(proc.stdout.readline(), 30))
            work, viewers, changing = await asyncio.wait_for(
                exercise(db, port, args), args.seconds + 60
            )
        finally:
            proc.stdin.close()
            data = await proc.stdout.read()
            await proc.wait()
        assert proc.returncode == 0
        await verify(json.loads(data), db, work, viewers, changing, out)
    finally:
        await db.execute("DROP SCHEMA " + schema + " CASCADE")
        await db.close()


if __name__ == "__main__":
    os.chdir(ROOT / "server")
    sys.path.insert(0, str(Path.cwd()))
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    parser.add_argument(
        "--evaluation",
        action="store_true",
        help="Use simulated provider replies behind real quota gates and the 50/100 fan evaluation mix.",
    )
    parser.add_argument(
        "--no-deflate",
        action="store_true",
        help="Disable WebSocket compression on the disposable server only",
    )
    parser.add_argument(
        "--clients",
        type=int,
        default=50,
        help="Continuously connected viewers. An extra 20%% reconnect during the run.",
    )
    parser.add_argument("--seconds", type=int, default=900)
    args = parser.parse_args()
    if args.evaluation and args.clients not in (50, 100):
        parser.error("Evaluation supports 50 or 100 clients")
    asyncio.run(
        serve(args.no_deflate, args.clients if args.evaluation else 0)
        if args.serve
        else main(args)
    )
