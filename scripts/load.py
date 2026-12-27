"""Use on an owned endpoint only. Server and client clocks must be synchronized."""

import argparse
import asyncio
import json
import math
import time
from datetime import datetime

import httpx
from websockets.asyncio.client import connect


def stamp(ball):
    return datetime.fromisoformat(ball["committedAt"]).timestamp()


async def run(url, count, n):
    path = url + "/api/matches/demo"
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:

        async def cursor():
            return (
                (await client.get(url + "/api/matches"))
                .raise_for_status()
                .json()[0]["lastSeq"]
            )

        first = await cursor()

        def join(seq):
            return connect(
                url.replace("http", "ws", 1) + "/ws?matchId=demo&since=" + str(seq),
                proxy=None,
            )

        sockets = await asyncio.gather(*(join(first) for _ in range(count)))
        start = await cursor()

        async def collect(ws, lo, hi):
            result = []
            expected = lo + 1
            while expected <= hi:
                raw = await ws.recv()
                now = time.time()
                ball = json.loads(raw)
                if ball["type"] != "ball":
                    continue
                assert ball["seq"] == expected, (ball["seq"], expected)
                if expected > start:
                    result.append((expected, now, ball))
                expected += 1
            return result

        try:
            data = await asyncio.gather(
                *(collect(s, first, start + n + 1) for s in sockets)
            )
        finally:
            await asyncio.gather(*(s.close() for s in sockets))
        history = (
            (await client.get(path + "/balls", params={"since": start}))
            .raise_for_status()
            .json()["balls"][:n]
        )
        assert len(history) == n
        ids = [b["seq"] for b in history]
        latency = []
        for i, rows in enumerate(data):
            assert [s for s, _, _ in rows[:n]] == ids
            for (_, _, event), saved in zip(rows, history):
                for key in (
                    "cycle",
                    "innings",
                    "seq",
                    "over",
                    "outcome",
                    "score",
                    "patch",
                    "comment",
                ):
                    assert event.get(key) == saved.get(key), (event["seq"], key)
            latency.extend(
                (round(1000 * (t - stamp(b)), 2), i, s)
                for (s, t, _), b in zip(rows, history)
            )
        latency.sort()
        gaps = [stamp(b) - stamp(a) for a, b in zip(history, history[1:])]
        failures = sum(ms < 0 or ms >= 1000 for ms, _, _ in latency)
        p95 = latency[math.ceil(0.95 * len(latency)) - 1][0]
        print(
            dict(
                clients=count,
                balls=n,
                receipts=len(latency),
                start=ids[0],
                end=ids[-1],
                p50_ms=latency[len(latency) // 2][0],
                p95_ms=p95,
                worst_ms_client_seq=latency[-1],
                max_gap=round(max(gaps), 4),
                median_gap=sorted(gaps)[len(gaps) // 2],
                failures=failures,
                phases=list(dict.fromkeys((b["cycle"], b["innings"]) for b in history)),
                bytes_per_ball=sum(
                    len(json.dumps(b, separators=(",", ":"))) for b in history
                )
                // n,
            )
        )
        async with join(ids[-1]) as ws:
            await collect(ws, ids[-1], ids[-1] + 1)
        await asyncio.sleep(5.2)
        end = await cursor()
        started = time.perf_counter()
        async with join(ids[-1] + 1) as ws:
            replay = await collect(ws, ids[-1] + 1, end)
        print(
            "replayed",
            len(replay),
            "in ms",
            round((time.perf_counter() - started) * 1000, 2),
        )
        assert replay and not failures and p95 < 500 and max(gaps) <= 3


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--clients", type=int, default=50)
    parser.add_argument("--balls", type=int, default=20)
    args = parser.parse_args()
    asyncio.run(
        asyncio.wait_for(run(args.url, args.clients, args.balls), args.balls * 3 + 35)
    )
