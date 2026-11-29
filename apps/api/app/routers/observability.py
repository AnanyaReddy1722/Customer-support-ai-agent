"""Observability API backing the UI drawer: traces (with spans) and aggregate metrics."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.db.pool import get_pool
from app.routers.chat import SESSION_ID

router = APIRouter(prefix="/api", tags=["observability"])


class TraceSummary(BaseModel):
    id: str
    kind: Literal["chat_turn", "voice_response", "voice_tool"]
    started_at: datetime
    duration_ms: float
    ttft_ms: float | None
    llm_calls: int
    tool_calls: int
    tool_errors: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    fallback_used: bool
    outcome: str | None
    user_message: str | None


class SpanView(BaseModel):
    id: str
    parent_id: str | None
    kind: Literal["node", "llm", "tool"]
    name: str
    start_ms: float
    duration_ms: float
    status: Literal["ok", "error"]
    attrs: dict[str, Any]


class TraceDetail(TraceSummary):
    session_id: str
    spans: list[SpanView]


class ModelUsage(BaseModel):
    model: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


class Metrics(BaseModel):
    scope: str
    turns: int
    voice_responses: int
    latency_p50_ms: float | None
    latency_p95_ms: float | None
    ttft_p50_ms: float | None
    ttft_p95_ms: float | None
    voice_latency_p50_ms: float | None
    input_tokens: int
    output_tokens: int
    cost_usd: float
    llm_calls: int
    tool_calls: int
    tool_errors: int
    fallback_turns: int
    outcomes: dict[str, int]
    by_model: list[ModelUsage]


_SUMMARY_COLS = (
    "id, kind, started_at, duration_ms, ttft_ms, llm_calls, tool_calls, tool_errors, "
    "input_tokens, output_tokens, cost_usd, fallback_used, outcome, user_message"
)


def _check_sid(session_id: str) -> None:
    if not re.fullmatch(SESSION_ID, session_id):
        raise HTTPException(422, "Invalid session id")


@router.get("/sessions/{session_id}/traces", response_model=list[TraceSummary])
async def list_traces(session_id: str, limit: int = Query(50, ge=1, le=200)) -> list[TraceSummary]:
    _check_sid(session_id)
    rows = await get_pool().fetch(
        f"SELECT {_SUMMARY_COLS} FROM traces WHERE session_id = $1 "
        "ORDER BY started_at DESC LIMIT $2",
        session_id,
        limit,
    )
    return [TraceSummary.model_validate(dict(r)) for r in rows]


@router.get("/traces/{trace_id}", response_model=TraceDetail)
async def get_trace(trace_id: str) -> TraceDetail:
    if not re.fullmatch(r"^tr_[0-9a-f]{16}$", trace_id):
        raise HTTPException(422, "Invalid trace id")
    row = await get_pool().fetchrow(
        f"SELECT {_SUMMARY_COLS}, session_id, spans FROM traces WHERE id = $1", trace_id
    )
    if row is None:
        raise HTTPException(404, "Trace not found")
    data = dict(row)
    data["spans"] = json.loads(data["spans"]) if isinstance(data["spans"], str) else data["spans"]
    return TraceDetail.model_validate(data)


async def compute_metrics(session_id: str | None, window_hours: int) -> Metrics:
    where = "started_at > now() - make_interval(hours => $1)"
    args: list[Any] = [window_hours]
    if session_id:
        where += " AND session_id = $2"
        args.append(session_id)
    pool = get_pool()
    agg = await pool.fetchrow(
        f"""
        SELECT
          count(*) FILTER (WHERE kind = 'chat_turn')                        AS turns,
          count(*) FILTER (WHERE kind = 'voice_response')                   AS voice_responses,
          percentile_cont(0.5)  WITHIN GROUP (ORDER BY duration_ms)
              FILTER (WHERE kind = 'chat_turn')                             AS latency_p50,
          percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms)
              FILTER (WHERE kind = 'chat_turn')                             AS latency_p95,
          percentile_cont(0.5)  WITHIN GROUP (ORDER BY ttft_ms)
              FILTER (WHERE kind = 'chat_turn' AND ttft_ms IS NOT NULL)     AS ttft_p50,
          percentile_cont(0.95) WITHIN GROUP (ORDER BY ttft_ms)
              FILTER (WHERE kind = 'chat_turn' AND ttft_ms IS NOT NULL)     AS ttft_p95,
          percentile_cont(0.5)  WITHIN GROUP (ORDER BY ttft_ms)
              FILTER (WHERE kind = 'voice_response' AND ttft_ms IS NOT NULL) AS voice_p50,
          coalesce(sum(input_tokens), 0)   AS input_tokens,
          coalesce(sum(output_tokens), 0)  AS output_tokens,
          coalesce(sum(cost_usd), 0)       AS cost_usd,
          coalesce(sum(llm_calls), 0)      AS llm_calls,
          coalesce(sum(tool_calls), 0)     AS tool_calls,
          coalesce(sum(tool_errors), 0)    AS tool_errors,
          count(*) FILTER (WHERE fallback_used) AS fallback_turns
        FROM traces WHERE {where}
        """,
        *args,
    )
    outcomes = await pool.fetch(
        f"SELECT coalesce(outcome, 'n/a') AS outcome, count(*) AS n FROM traces "
        f"WHERE {where} AND kind = 'chat_turn' GROUP BY 1",
        *args,
    )
    models = await pool.fetch(
        f"""
        SELECT s->'attrs'->>'model' AS model, count(*) AS calls,
               coalesce(sum((s->'attrs'->>'input_tokens')::int), 0)  AS input_tokens,
               coalesce(sum((s->'attrs'->>'output_tokens')::int), 0) AS output_tokens,
               coalesce(sum((s->'attrs'->>'cost_usd')::float), 0)    AS cost_usd
        FROM traces, jsonb_array_elements(spans) AS s
        WHERE {where} AND s->>'kind' = 'llm' AND s->>'status' = 'ok'
        GROUP BY 1 ORDER BY cost_usd DESC
        """,
        *args,
    )
    assert agg is not None

    def r(v: Any) -> float | None:
        return None if v is None else round(float(v), 1)

    return Metrics(
        scope=f"session {session_id}" if session_id else f"all sessions, last {window_hours}h",
        turns=agg["turns"],
        voice_responses=agg["voice_responses"],
        latency_p50_ms=r(agg["latency_p50"]),
        latency_p95_ms=r(agg["latency_p95"]),
        ttft_p50_ms=r(agg["ttft_p50"]),
        ttft_p95_ms=r(agg["ttft_p95"]),
        voice_latency_p50_ms=r(agg["voice_p50"]),
        input_tokens=agg["input_tokens"],
        output_tokens=agg["output_tokens"],
        cost_usd=round(float(agg["cost_usd"]), 6),
        llm_calls=agg["llm_calls"],
        tool_calls=agg["tool_calls"],
        tool_errors=agg["tool_errors"],
        fallback_turns=agg["fallback_turns"],
        outcomes={row["outcome"]: row["n"] for row in outcomes},
        by_model=[
            ModelUsage(
                model=m["model"] or "unknown",
                calls=m["calls"],
                input_tokens=m["input_tokens"],
                output_tokens=m["output_tokens"],
                cost_usd=round(float(m["cost_usd"]), 6),
            )
            for m in models
        ],
    )


@router.get("/sessions/{session_id}/metrics", response_model=Metrics)
async def session_metrics(session_id: str) -> Metrics:
    _check_sid(session_id)
    return await compute_metrics(session_id, window_hours=24 * 30)


@router.get("/metrics", response_model=Metrics)
async def global_metrics(window_hours: int = Query(24, ge=1, le=24 * 30)) -> Metrics:
    """Aggregates only — no transcripts or prompts — across all sessions."""
    return await compute_metrics(None, window_hours)
