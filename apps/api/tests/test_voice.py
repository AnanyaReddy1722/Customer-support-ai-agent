"""Voice relay: shared tools/state with chat, two-phase confirmations, guardrails, endpoints."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

import app.agent.factory as factory
import app.db.pool as db_pool
import app.routers.voice as voice_router
import app.voice.service as voice
from app.core.config import get_settings
from app.core.redis import get_redis
from app.main import app
from tests.conftest import make_runtime_and_deps
from tests.scripted_llm import ScriptedLLM, intent, say, verdict

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.usefixtures("fresh_data")]


async def tool(
    rt: Any, deps: Any, sid: str, name: str, **args: Any
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    res = await voice.run_voice_tool(rt, deps, sid, name, json.dumps(args))
    return json.loads(res.output), json.loads(res.model_dump_json())["events"]


async def test_session_config_shares_tools_and_conversation(pool: Any) -> None:
    llm = ScriptedLLM(
        classify=[intent("smalltalk", needs_kb=False)],
        agent=[say("Hello! How can I help with Lumora today?")],
        judge=[],
    )
    rt, deps = make_runtime_and_deps(pool, llm)
    sid = uuid.uuid4().hex
    _ = [e async for e in rt.stream(sid, text="hi there, typing first")]

    cfg = await voice.build_session_config(rt, deps, sid)
    names = {t["name"] for t in cfg["tools"]}
    assert {"verify_customer", "search_policies", "issue_refund", "confirm_pending_action"} <= names
    assert all(t["type"] == "function" and "parameters" in t for t in cfg["tools"])
    assert cfg["audio"]["input"]["turn_detection"]["interrupt_response"] is True
    assert "hi there, typing first" in cfg["instructions"], "voice must know the chat history"
    assert "spoken aloud" in cfg["instructions"]


async def test_two_phase_refund_executes_only_the_stored_action(pool: Any) -> None:
    rt, deps = make_runtime_and_deps(pool, ScriptedLLM())
    sid = uuid.uuid4().hex

    out, events = await tool(rt, deps, sid, "verify_customer", email="alice@demo.test", pin="4821")
    assert out["ok"]
    state = (await rt.graph.aget_state({"configurable": {"thread_id": sid}})).values
    assert state["customer"]["full_name"] == "Alice Moreno", "voice verification persists"

    out, events = await tool(
        rt, deps, sid, "issue_refund", invoice_id="inv_a_1003", amount_usd=40, reason="unused seats"
    )
    assert out["status"] == "awaiting_customer_confirmation"
    assert [e["type"] for e in events] == ["action_proposed"]
    assert await pool.fetchval("SELECT count(*) FROM refunds") == 0

    # Model tries to sneak in a bigger amount at confirmation time — ignored.
    out, _ = await tool(rt, deps, sid, "confirm_pending_action", approved=True, amount_usd=999)
    assert out["ok"] and out["amount_usd"] == 40.0
    assert await pool.fetchval("SELECT amount_usd FROM refunds") == 40

    out, _ = await tool(rt, deps, sid, "confirm_pending_action", approved=True)
    assert out["error"] == "nothing_pending", "a confirmation can only be used once"


async def test_policy_violations_never_reach_confirmation(pool: Any) -> None:
    rt, deps = make_runtime_and_deps(pool, ScriptedLLM())
    sid = uuid.uuid4().hex
    await tool(rt, deps, sid, "verify_customer", email="dave@demo.test", pin="6610")
    out, events = await tool(
        rt, deps, sid, "issue_refund", invoice_id="inv_d_4001", amount_usd=288, reason="cancelled"
    )
    assert out["error"] == "exceeds_agent_limit" and out["requires_escalation"] == "refund_approval"
    assert events == []
    assert await get_redis().get(f"voice_pending:{sid}") is None


async def test_declined_confirmation_does_nothing(pool: Any) -> None:
    rt, deps = make_runtime_and_deps(pool, ScriptedLLM())
    sid = uuid.uuid4().hex
    await tool(rt, deps, sid, "verify_customer", email="erin@demo.test", pin="3359")
    await tool(rt, deps, sid, "update_account_field", field="notification_preference", value="sms")
    out, _ = await tool(rt, deps, sid, "confirm_pending_action", approved=False)
    assert out["error"] == "declined_by_customer"
    assert (
        await pool.fetchval("SELECT notification_preference FROM customers WHERE id='cus_erin'")
        == "email"
    )


async def test_low_confidence_retrieval_adds_guardrail(
    pool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt, deps = make_runtime_and_deps(pool, ScriptedLLM())
    monkeypatch.setattr(voice, "LOW_RETRIEVAL_CONFIDENCE", 1.01)  # force "low"
    out, _ = await tool(
        rt, deps, uuid.uuid4().hex, "search_policies", query="lifetime student deal"
    )
    assert out["guardrail"].startswith("LOW_CONFIDENCE")


async def test_verification_lockout_in_voice(pool: Any) -> None:
    rt, deps = make_runtime_and_deps(pool, ScriptedLLM())
    sid = uuid.uuid4().hex
    for pin in ("0000", "1111", "2222"):
        out, _ = await tool(rt, deps, sid, "verify_customer", email="alice@demo.test", pin=pin)
        assert out["error"] == "verification_failed"
    out, _ = await tool(rt, deps, sid, "verify_customer", email="alice@demo.test", pin="4821")
    assert out["error"] == "too_many_attempts", "correct PIN after 3 failures is still refused"


async def test_voice_transcripts_become_chat_memory(pool: Any) -> None:
    llm = ScriptedLLM(
        classify=[intent("billing")],
        agent=[say("As we discussed on the call…")],
        judge=[verdict(1.0)],
    )
    rt, _deps = make_runtime_and_deps(pool, llm)
    sid = uuid.uuid4().hex
    await voice.append_transcript(rt, sid, "user", "My invoice looks wrong", False)
    await voice.append_transcript(rt, sid, "assistant", "Let me check that for", True)

    _ = [e async for e in rt.stream(sid, text="following up in text now")]
    agent_msgs = next(m for p, m in llm.calls if p == "agent")
    contents = [m.get("content") for m in agent_msgs]
    assert "My invoice looks wrong" in contents
    assert "Let me check that for [interrupted by the customer]" in contents
    assert all("modality" not in m for m in agent_msgs), "metadata must not reach the API"


# ───────────────────────── HTTP endpoints ─────────────────────────


class _FakeSecrets:
    def __init__(self) -> None:
        self.sessions: list[dict[str, Any]] = []

    async def create(self, **kw: Any) -> Any:
        self.sessions.append(kw["session"])
        return SimpleNamespace(value="ek_test_123", expires_at=1_900_000_000)


async def test_voice_endpoints(pool: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    rt, deps = make_runtime_and_deps(pool, ScriptedLLM())
    monkeypatch.setattr(factory, "_runtime", rt)
    monkeypatch.setattr(factory, "_deps", deps)
    monkeypatch.setattr(db_pool, "_pool", pool)
    # The x-chaos header below is honoured only when chaos is enabled; don't depend on .env.
    monkeypatch.setattr(get_settings(), "chaos_enabled", True)
    secrets = _FakeSecrets()
    monkeypatch.setattr(
        voice_router,
        "AsyncOpenAI",
        lambda **_: SimpleNamespace(realtime=SimpleNamespace(client_secrets=secrets)),
    )
    await get_redis().delete("rl:voice:127.0.0.1")
    sid = uuid.uuid4().hex

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(
            "/api/voice/tool",
            json={"session_id": sid, "call_id": "c1", "name": "verify_customer", "arguments": "{}"},
        )
        assert r.status_code == 403, "relay refuses sessions that never started voice"

        r = await c.post("/api/voice/session", json={"session_id": sid})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["client_secret"] == "ek_test_123"
        assert body["rtc_url"].endswith("/v1/realtime/calls")
        assert secrets.sessions[0]["type"] == "realtime"

        r = await c.post(
            "/api/voice/tool",
            json={
                "session_id": sid,
                "call_id": "c2",
                "name": "verify_customer",
                "arguments": json.dumps({"email": "alice@demo.test", "pin": "4821"}),
            },
        )
        assert r.status_code == 200
        assert [e["type"] for e in r.json()["events"]] == ["step_start", "step_end"]

        r = await c.post(
            "/api/voice/usage",
            json={
                "session_id": sid,
                "model": "gpt-realtime",
                "usage": {
                    "input_tokens": 1000,
                    "output_tokens": 500,
                    "input_token_details": {"audio_tokens": 800, "cached_tokens": 0},
                    "output_token_details": {"audio_tokens": 400},
                },
            },
        )
        cost = r.json()["cost_usd"]
        assert cost == pytest.approx((200 * 4 + 800 * 32 + 100 * 16 + 400 * 64) / 1e6)

        r = await c.post(
            "/api/voice/session",
            json={"session_id": sid},
            headers={"x-chaos": json.dumps({"llm_fault": "timeout"})},
        )
        assert r.status_code == 503 and r.json()["detail"]["code"] == "voice_unavailable"

        await c.post("/api/voice/end", json={"session_id": sid})
        assert not await get_redis().exists(f"voice_active:{sid}")
