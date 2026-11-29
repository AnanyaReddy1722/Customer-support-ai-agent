"""Lightweight per-turn tracing (no external collector required).

A TurnTrace lives in a ContextVar for the duration of one chat turn. LangGraph runs nodes
in tasks that inherit the context, so graph nodes, the LLM client and the tool registry all
attach spans to the same trace without threading it through every signature. The finished
trace is written to Postgres (`traces`) and surfaced in the UI's observability drawer.

Everything stored is redacted (emails, PINs) and truncated; the system prompt and messages
sent to each model are kept so a reviewer can see exactly why the agent did what it did.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import asyncpg
import structlog

log = structlog.get_logger()

SpanKind = Literal["node", "llm", "tool"]
MAX_TEXT = 2500
MAX_SPANS = 200

_EMAIL = re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_PIN = re.compile(r"(?i)(\bpin\b[^0-9]{0,12})(\d{4})\b")
_PIN_JSON = re.compile(r'("pin"\s*:\s*")(\d{4})(")')


def redact(text: str) -> str:
    text = _EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", text)
    text = _PIN_JSON.sub(r"\1****\3", text)
    return _PIN.sub(r"\1****", text)


def _clip(value: Any, limit: int = MAX_TEXT) -> Any:
    if isinstance(value, str):
        value = redact(value)
        return value if len(value) <= limit else value[:limit] + f"… [+{len(value) - limit} chars]"
    if isinstance(value, dict):
        return {k: ("****" if k == "pin" else _clip(v, limit)) for k, v in value.items()}
    if isinstance(value, list):
        return [_clip(v, limit) for v in value[:60]]
    return value


@dataclass
class Span:
    id: str
    parent_id: str | None
    kind: SpanKind
    name: str
    start_ms: float
    end_ms: float | None = None
    status: Literal["ok", "error"] = "ok"
    attrs: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "parent_id": self.parent_id,
            "kind": self.kind,
            "name": self.name,
            "start_ms": round(self.start_ms, 1),
            "duration_ms": round((self.end_ms or self.start_ms) - self.start_ms, 1),
            "status": self.status,
            "attrs": self.attrs,
        }


@dataclass
class TurnTrace:
    session_id: str
    kind: Literal["chat_turn", "voice_response", "voice_tool"] = "chat_turn"
    id: str = field(default_factory=lambda: "tr_" + uuid.uuid4().hex[:16])
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    t0: float = field(default_factory=time.perf_counter)
    spans: list[Span] = field(default_factory=list)
    stack: list[str] = field(default_factory=list)
    user_message: str | None = None
    outcome: str | None = None
    ttft_ms: float | None = None
    end_ms: float | None = None

    def now_ms(self) -> float:
        return (time.perf_counter() - self.t0) * 1000

    @contextmanager
    def span(self, kind: SpanKind, name: str, **attrs: Any) -> Iterator[Span]:
        sp = Span(
            id=uuid.uuid4().hex[:10],
            parent_id=self.stack[-1] if self.stack else None,
            kind=kind,
            name=name,
            start_ms=self.now_ms(),
            attrs=_clip(attrs),
        )
        if len(self.spans) < MAX_SPANS:
            self.spans.append(sp)
        self.stack.append(sp.id)
        try:
            yield sp
        except BaseException:
            sp.status = "error"
            raise
        finally:
            sp.end_ms = self.now_ms()
            if self.stack and self.stack[-1] == sp.id:
                self.stack.pop()

    def set(self, sp: Span, **attrs: Any) -> None:
        sp.attrs.update(_clip(attrs))

    def mark_first_token(self) -> None:
        if self.ttft_ms is None:
            self.ttft_ms = self.now_ms()

    # ── aggregates ──
    def totals(self) -> dict[str, Any]:
        llm = [s for s in self.spans if s.kind == "llm" and s.status == "ok"]
        tools = [s for s in self.spans if s.kind == "tool"]
        return {
            "llm_calls": len(llm),
            "tool_calls": len(tools),
            "tool_errors": sum(1 for s in tools if s.status == "error"),
            "input_tokens": sum(int(s.attrs.get("input_tokens", 0)) for s in llm),
            "output_tokens": sum(int(s.attrs.get("output_tokens", 0)) for s in llm),
            "cost_usd": round(sum(float(s.attrs.get("cost_usd", 0.0)) for s in llm), 8),
            "fallback_used": any(s.attrs.get("fallback") for s in llm),
        }

    def finish(self) -> None:
        self.end_ms = self.now_ms()


_current: ContextVar[TurnTrace | None] = ContextVar("turn_trace", default=None)


def current_trace() -> TurnTrace | None:
    return _current.get()


def start_trace(trace: TurnTrace) -> None:
    _current.set(trace)


@contextmanager
def trace_span(kind: SpanKind, name: str, **attrs: Any) -> Iterator[Span | None]:
    """Span on the current trace, or a no-op when tracing is not active (e.g. unit tests)."""
    trace = _current.get()
    if trace is None:
        yield None
        return
    with trace.span(kind, name, **attrs) as sp:
        yield sp


def annotate(sp: Span | None, **attrs: Any) -> None:
    trace = _current.get()
    if sp is not None and trace is not None:
        trace.set(sp, **attrs)


async def persist_trace(pool: asyncpg.Pool, trace: TurnTrace) -> None:
    if trace.end_ms is None:
        trace.finish()
    t = trace.totals()
    try:
        await pool.execute(
            """
            INSERT INTO traces (id, session_id, kind, started_at, duration_ms, ttft_ms,
                llm_calls, tool_calls, tool_errors, input_tokens, output_tokens, cost_usd,
                fallback_used, outcome, user_message, spans)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16::jsonb)
            ON CONFLICT (id) DO NOTHING
            """,
            trace.id,
            trace.session_id,
            trace.kind,
            trace.started_at,
            trace.end_ms,
            trace.ttft_ms,
            t["llm_calls"],
            t["tool_calls"],
            t["tool_errors"],
            t["input_tokens"],
            t["output_tokens"],
            t["cost_usd"],
            t["fallback_used"],
            trace.outcome,
            _clip(trace.user_message) if trace.user_message else None,
            json.dumps([s.to_json() for s in trace.spans], default=str),
        )
    except Exception as exc:  # observability must never break the product
        log.warning("trace.persist_failed", error=str(exc))
