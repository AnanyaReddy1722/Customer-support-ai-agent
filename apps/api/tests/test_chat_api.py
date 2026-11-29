"""HTTP-level tests for the SSE chat endpoint: framing, session restore, rate limit, turn lock.

Uses the real FastAPI app, real Redis (docker compose, port 6380) and the real graph with
a scripted LLM injected into the runtime factory. Skips if Postgres/Redis aren't running.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from redis.exceptions import RedisError

import app.agent.factory as factory
from app.core.config import get_settings
from app.core.redis import get_redis
from app.main import app
from tests.conftest import make_runtime
from tests.scripted_llm import ScriptedLLM, call, intent, say, verdict

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.usefixtures("fresh_data")]


@pytest_asyncio.fixture(loop_scope="session")
async def client() -> AsyncIterator[httpx.AsyncClient]:
    try:
        await get_redis().ping()
    except (RedisError, OSError) as exc:
        pytest.skip(f"Redis not reachable: {exc!r}")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    factory._runtime = None


def install(pool: Any, llm: ScriptedLLM) -> None:
    factory._runtime = make_runtime(pool, llm)


async def sse_events(resp: httpx.Response) -> list[dict[str, Any]]:
    events, ids = [], []
    async for frame in _frames(resp):
        for line in frame.splitlines():
            if line.startswith("id:"):
                ids.append(int(line[3:]))
            if line.startswith("data:"):
                events.append(json.loads(line[5:]))
    assert ids == list(range(1, len(ids) + 1)), "SSE ids must be sequential"
    return events


async def _frames(resp: httpx.Response) -> AsyncIterator[str]:
    buffer = ""
    async for chunk in resp.aiter_text():
        buffer += chunk
        while "\n\n" in buffer:
            frame, buffer = buffer.split("\n\n", 1)
            yield frame


async def test_stream_turn_and_restore_session(client: httpx.AsyncClient, pool: Any) -> None:
    install(
        pool,
        ScriptedLLM(
            classify=[intent("billing")],
            agent=[
                call("verify_customer", email="alice@demo.test", pin="4821"),
                say("You're verified, Alice — you're on the Pro plan."),
            ],
            judge=[verdict(1.0)],
        ),
    )
    sid = uuid.uuid4().hex
    async with client.stream(
        "POST", "/api/chat/stream", json={"session_id": sid, "message": "alice@demo.test 4821"}
    ) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = await sse_events(resp)

    types = [e["type"] for e in events]
    assert types[0] == "step_start" and types[-1] == "done"
    assert "token" in types and "final" in types

    view = (await client.get(f"/api/sessions/{sid}")).json()
    assert [m["role"] for m in view["messages"]] == ["user", "assistant"]
    assert view["customer"]["full_name"] == "Alice Moreno"
    assert view["pending_action"] is None and view["can_retry"] is False


async def test_pending_confirmation_survives_reload(client: httpx.AsyncClient, pool: Any) -> None:
    install(
        pool,
        ScriptedLLM(
            classify=[intent("refund")],
            agent=[
                call("verify_customer", email="alice@demo.test", pin="4821"),
                call("issue_refund", invoice_id="inv_a_1003", amount_usd=40, reason="unused"),
            ],
        ),
    )
    sid = uuid.uuid4().hex
    async with client.stream(
        "POST", "/api/chat/stream", json={"session_id": sid, "message": "refund please"}
    ) as resp:
        events = await sse_events(resp)
    assert any(e["type"] == "awaiting_confirmation" for e in events)
    view = (await client.get(f"/api/sessions/{sid}")).json()
    assert view["pending_action"]["tool"] == "issue_refund"


async def test_turn_lock_rejects_concurrent_turn(client: httpx.AsyncClient) -> None:
    sid = uuid.uuid4().hex
    await get_redis().set(f"turn:{sid}", "1", ex=30)
    resp = await client.post("/api/chat/stream", json={"session_id": sid, "message": "hi"})
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "turn_in_progress"
    await get_redis().delete(f"turn:{sid}")


async def test_rate_limit_returns_429_with_retry_after(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "rate_limit_messages_per_min", 1)
    await get_redis().delete("rl:ip:127.0.0.1")
    lock_sid = uuid.uuid4().hex
    await get_redis().set(f"turn:{lock_sid}", "1", ex=30)  # first request stops at the lock
    first = await client.post("/api/chat/stream", json={"session_id": lock_sid, "message": "a"})
    second = await client.post("/api/chat/stream", json={"session_id": lock_sid, "message": "b"})
    assert first.status_code == 409
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) >= 1
    await get_redis().delete("rl:ip:127.0.0.1", f"turn:{lock_sid}")


async def test_daily_budget_stops_new_turns(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.core.ratelimit as ratelimit

    async def spent_today() -> float:
        return 12.5

    monkeypatch.setattr(get_settings(), "daily_cost_budget_usd", 10.0)
    monkeypatch.setattr(ratelimit, "global_cost_today", spent_today)
    resp = await client.post(
        "/api/chat/stream", json={"session_id": uuid.uuid4().hex, "message": "hi"}
    )
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "daily_budget_exceeded"

    monkeypatch.setattr(get_settings(), "daily_cost_budget_usd", 0.0)  # 0 = cap disabled
    assert not await ratelimit.daily_budget_exhausted()


async def test_validation_rejects_bad_session_id(client: httpx.AsyncClient) -> None:
    resp = await client.post("/api/chat/stream", json={"session_id": "../etc", "message": "x"})
    assert resp.status_code == 422
