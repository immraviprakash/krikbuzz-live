import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from app import ai, auth, verification, chat, picks, push, analysis, providers, presence
from app.db import engine, history, match, seed, simulation_engine
from app.domain.cricket import recap, TEAMS, window
from app.realtime import hub, boundary
from app.simulator import simulate
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.requests import ClientDisconnect
from starlette.middleware.trustedhost import TrustedHostMiddleware

root = Path(__file__).resolve().parents[2] / "web/dist"
log = logging.getLogger("uvicorn.error")


def allowed_origins():
    mode = os.getenv("APP_ENV", "development")
    if mode not in ("production", "development"):
        raise RuntimeError("Invalid APP_ENV")
    default = (
        ""
        if mode == "production"
        else (
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000"
        )
    )
    values = {s.strip() for s in os.getenv("ORIGINS", default).split(",")}
    for value in values:
        url = urlsplit(value)
        if (
            url.scheme not in ({"https"} if mode == "production" else {"https", "http"})
            or not url.hostname
            or url.username is not None
            or "*" in value
            or value != f"{url.scheme}://{url.netloc}"
            or any(c.isspace() for c in value)
            or url.port == 0
        ):
            raise RuntimeError("Set ORIGINS to explicit application origins")
    return values


origins = allowed_origins()
production = os.getenv("APP_ENV") == "production"


def valid_origin(headers):
    supplied = headers.getlist("origin")
    # Command-line competition clients can omit Origin.
    return not supplied or (len(supplied) == 1 and supplied[0] in origins)


@asynccontextmanager
async def lifespan(app):
    from app.simulator import opening_period

    await seed(opening_period)
    async with engine.connect() as conn:
        hub.high = (await match(conn)).seq
    await ai.reconcile()
    presence.viewers.touch()
    presence.running = True
    tasks = [
        asyncio.create_task(f()) for f in (simulate, hub.monitor, verification.cleanup)
    ]
    if push.enabled:
        tasks.append(asyncio.create_task(push.worker()))
    if url := os.getenv("REDIS_URL"):
        from app import bus

        tasks.append(asyncio.create_task(bus.run(url)))
    kinds = [k for k in ("commentary", "summary", "match_summary") if ai.ready(k)]
    if ai.local or ai.direct:
        kinds = [kind for kind in kinds if kind != "commentary"]
        tasks.extend(
            asyncio.create_task(ai.worker(["commentary"], one_shot=True))
            for _ in range(2 if ai.direct else 1)
        )
    if kinds:
        tasks.extend(
            asyncio.create_task(ai.worker(kinds))
            for _ in range(ai.config.concurrency["background"])
        )
    try:
        yield
    finally:
        presence.running = False
        for task in tasks:
            task.cancel()
        await asyncio.wait(tasks, timeout=5)
        await hub.boundaries.close()
        await analysis.shutdown()
        await providers.close()
        if ai.local:
            await ai.decoder.close()
        await simulation_engine.dispose()
        await engine.dispose()


app = FastAPI(
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    redirect_slashes=False,
)


class BodyLimit:
    """Bound even chunked bodies before schema parsing. Never buffer responses."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD"):
            return await self.app(scope, receive, send)
        request = Request(scope, receive)
        if not valid_origin(request.headers):
            return await JSONResponse({"detail": "Origin denied"}, 403)(
                scope, receive, send
            )
        try:
            size = int(request.headers.get("content-length", "0"))
            if size < 0:
                raise ValueError
        except ValueError:
            return await JSONResponse({"detail": "Invalid length"}, 400)(
                scope, receive, send
            )
        data = bytearray()
        try:
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    if max(size, len(data) + len(chunk)) > 8192:
                        return await JSONResponse({"detail": "Request too large"}, 413)(
                            scope, receive, send
                        )
                    data.extend(chunk)
        except ClientDisconnect:
            return
        except TimeoutError:
            return await JSONResponse({"detail": "Request timeout"}, 408)(
                scope, receive, send
            )

        async def body():
            nonlocal data
            if data is None:
                return await receive()
            content, data = bytes(data), None
            return {"type": "http.request", "body": content}

        return await self.app(scope, body, send)


app.add_middleware(BodyLimit)
if production:
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[urlsplit(origin).hostname for origin in origins],
        www_redirect=False,
    )


@app.middleware("http")
async def guard(request: Request, call_next):
    try:
        response = await call_next(request)
    except Exception as exc:
        if not production:
            raise
        log.error("Request failed: %s", type(exc).__name__)
        response = JSONResponse({"detail": "Service temporarily unavailable"}, 503)
    if request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Permissions-Policy"] = (
        "camera=(), geolocation=(), microphone=(self)"
    )
    if production:
        sockets = " ".join(o.replace("https://", "wss://") for o in sorted(origins))
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
            "form-action 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            f"connect-src 'self' {sockets}"
        )
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "Invalid " + str(exc.errors()[0]["loc"][-1])}, 422)


@app.get("/api/health")
async def health():
    async with engine.connect() as conn:
        await match(conn)
    return {"status": "ok"}


async def snapshot():
    async with engine.connect() as conn:
        m = await match(conn)
    return dict(
        recap=recap(m.state) if m.state["result"] else None,
        serverTime=m.stamp.isoformat(),
        id="demo",
        lastSeq=m.seq,
        battingOrder=m.state.get("toss", {}).get("order", TEAMS),
        innings=len(m.state["cards"]),
        window=window(m.state),
        totals=[
            {k: c[k] for k in ("runs", "wickets", "legalBalls")}
            for c in m.state["cards"]
        ],
        **m.state,
    )


@app.get("/api/matches")
async def matches():
    return [await snapshot()]


@app.get("/api/matches/demo/snapshot")
async def current():
    data = await snapshot()
    data["balls"] = list(reversed(await history(0, data["lastSeq"], 36, True)))
    return data


@app.get("/api/matches/demo/recent")
async def recent(before: int = Query(gt=0, le=2**63 - 1)):
    return await history(0, before - 1, 36, True)


@app.get("/api/matches/demo/balls")
async def balls(since: int = Query(0, ge=0, le=2**63 - 1)):
    async with engine.connect() as conn:
        high = await boundary(conn)

    async def stream(cursor):
        yield '{"balls":['
        while cursor < high:
            batch = await history(cursor, high)
            if not batch:
                raise RuntimeError("Incomplete delivery history")
            yield ("," if cursor > since else "") + json.dumps(
                batch, separators=(",", ":")
            )[1:-1]
            cursor = batch[-1]["seq"]
        yield "]}"

    return StreamingResponse(stream(since), media_type="application/json")


@app.websocket("/ws")
async def websocket(ws: WebSocket, matchId: str, since: int = Query(0, ge=0)):
    if matchId != "demo" or not valid_origin(ws.headers):
        return await ws.close(1008)
    await hub.connect(ws, since)


app.include_router(auth.router)
app.include_router(verification.router)


app.include_router(picks.router)


app.include_router(chat.router)
app.include_router(analysis.router)


app.include_router(push.router)


@app.get("/{path:path}")
async def spa(path: str):
    if path.split("/")[0] in ("api", "ws"):
        raise HTTPException(404, "Unknown match or route")
    if (
        any(part.startswith(".") for part in path.split("/"))
        or "\\" in path
        or "\x00" in path
    ):
        raise HTTPException(404, "Unknown resource")
    file = (root / path).resolve()
    if file.is_relative_to(root) and file.is_file():
        if file.suffix not in {
            ".js",
            ".css",
            ".woff2",
            ".ttf",
            ".png",
            ".svg",
            ".webmanifest",
            ".html",
        }:
            raise HTTPException(404, "Unknown resource")
        policy = (
            "public, max-age=31536000, immutable"
            if path.startswith("assets/")
            else "no-cache"
        )
        return FileResponse(file, headers={"Cache-Control": policy})
    if path.startswith(("assets/", "fonts/")) or file.suffix:
        raise HTTPException(404, "Unknown resource")
    return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
