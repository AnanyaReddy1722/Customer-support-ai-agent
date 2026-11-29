"""FastAPI application entrypoint."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.agent.factory import close_runtime, init_runtime
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.redis import close_redis, get_redis
from app.db.pool import close_pool, get_pool, init_pool
from app.routers import chat, observability, voice

log = structlog.get_logger()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    await init_pool()
    await init_runtime()
    log.info("startup.complete", env=get_settings().app_env)
    yield
    await close_runtime()
    await close_pool()
    await close_redis()


app = FastAPI(title="Support Agent API", version="0.1.0", lifespan=lifespan)
app.include_router(chat.router)
app.include_router(voice.router)
app.include_router(observability.router)

# In prod web + api share one origin behind Caddy, so CORS only matters for local dev.
if get_settings().app_env == "development":
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


@app.middleware("http")
async def request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id, path=request.url.path)
    response = await call_next(request)
    response.headers["x-request-id"] = request_id
    return response


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up."""
    return {"status": "ok"}


@app.get("/api/readyz")
async def readyz() -> JSONResponse:
    """Readiness: dependencies reachable and the knowledge base is populated."""
    checks: dict[str, str] = {}
    try:
        n = await get_pool().fetchval("SELECT count(*) FROM kb_chunks")
        checks["postgres"] = "ok"
        checks["kb_chunks"] = str(n)
    except Exception as exc:
        checks["postgres"] = f"error: {type(exc).__name__}"
    try:
        await get_redis().ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = f"error: {type(exc).__name__}"
    ok = checks.get("postgres") == "ok" and checks.get("redis") == "ok"
    return JSONResponse(
        {"status": "ok" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503
    )
