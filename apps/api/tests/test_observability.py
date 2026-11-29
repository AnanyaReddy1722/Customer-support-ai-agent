"""Tracing, redaction and metrics endpoints."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

import app.db.pool as db_pool
from app.main import app
from app.observability.tracer import redact
from tests.conftest import make_runtime
from tests.scripted_llm import ScriptedLLM, call, intent, say, verdict

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.usefixtures("fresh_data")]


async def test_redaction_masks_emails_and_pins() -> None:
    text = 'alice@demo.test, PIN 4821 and {"email": "bob@x.io", "pin": "1177"}'
    out = redact(text)
    assert "4821" not in out and "1177" not in out
    assert "alice@" not in out and "a***@demo.test" in out
    assert "b***@x.io" in out


async def test_turn_trace_is_persisted_with_spans_and_served(
    pool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(db_pool, "_pool", pool)
    llm = ScriptedLLM(
        classify=[intent("billing")],
        agent=[
            call("verify_customer", email="alice@demo.test", pin="4821"),
            call("get_billing_history"),
            say("Your latest invoice is inv_a_1003 for $40.00."),
        ],
        judge=[verdict(1.0)],
    )
    rt = make_runtime(pool, llm)
    sid = uuid.uuid4().hex
    events = [e async for e in rt.stream(sid, text="latest invoice? alice@demo.test PIN 4821")]

    types = [e["type"] for e in events]
    assert types[-2:] == ["trace", "done"], "trace summary is emitted just before done"
    summary = events[-2]
    assert summary["tool_calls"] == 2 and summary["outcome"] == "answer"
    assert summary["ttft_ms"] is not None and summary["ttft_ms"] <= summary["duration_ms"]

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        traces = (await c.get(f"/api/sessions/{sid}/traces")).json()
        assert [t["id"] for t in traces] == [summary["trace_id"]]
        assert "4821" not in traces[0]["user_message"]

        detail = (await c.get(f"/api/traces/{summary['trace_id']}")).json()
        kinds = {s["kind"] for s in detail["spans"]}
        assert kinds == {"node", "llm", "tool"}
        names = [s["name"] for s in detail["spans"] if s["kind"] == "tool"]
        assert names == ["verify_customer", "get_billing_history"]
        # tool spans nest under the node that ran them? (tools run outside _Step) — llm spans
        # nest under their node span:
        nodes = {s["id"]: s["name"] for s in detail["spans"] if s["kind"] == "node"}
        llm_parents = {nodes.get(s["parent_id"]) for s in detail["spans"] if s["kind"] == "llm"}
        assert llm_parents <= {"classify", "agent", "grounding"}
        blob = str(detail)
        assert "4821" not in blob and "alice@demo.test" not in blob, "traces must be redacted"
        llm_span = next(s for s in detail["spans"] if s["kind"] == "llm")
        assert llm_span["attrs"]["messages"], "the exact prompt is kept for debugging"

        metrics = (await c.get(f"/api/sessions/{sid}/metrics")).json()
        assert metrics["turns"] == 1 and metrics["tool_calls"] == 2
        assert metrics["outcomes"] == {"answer": 1}
        assert metrics["latency_p50_ms"] is not None
        assert (await c.get("/api/metrics?window_hours=1")).status_code == 200
        assert (await c.get("/api/traces/not-an-id")).status_code == 422


async def test_failed_turn_is_traced_as_error(pool: Any) -> None:
    from app.llm.client import LLMUnavailable

    llm = ScriptedLLM(classify=[intent("billing")], agent=[LLMUnavailable("timeout", "x", True)])
    rt = make_runtime(pool, llm)
    sid = uuid.uuid4().hex
    events = [e async for e in rt.stream(sid, text="hello")]
    assert [e["type"] for e in events][-3:] == ["error", "trace", "done"]
    outcome = await pool.fetchval("SELECT outcome FROM traces WHERE session_id = $1", sid)
    assert outcome == "error"
