"""Voice endpoints: mint Realtime sessions and relay tool calls / transcripts / usage."""

from __future__ import annotations

from typing import Any, Literal

import structlog
from fastapi import APIRouter, HTTPException, Request
from openai import AsyncOpenAI, OpenAIError
from pydantic import BaseModel, Field

from app.agent.factory import get_deps, get_runtime
from app.core.chaos import chaos, set_chaos_from_header
from app.core.config import get_settings
from app.core.ratelimit import (
    add_session_cost,
    check_bucket,
    daily_budget_exhausted,
    session_cost,
)
from app.core.redis import get_redis
from app.db.pool import get_pool
from app.observability.tracer import TurnTrace, persist_trace, start_trace
from app.routers.chat import SESSION_ID
from app.voice.service import (
    VoiceToolResult,
    append_transcript,
    build_session_config,
    realtime_cost,
    run_voice_tool,
)

log = structlog.get_logger()
router = APIRouter(prefix="/api/voice", tags=["voice"])

RTC_URL = "https://api.openai.com/v1/realtime/calls"
ACTIVE_TTL_S = 15 * 60


class VoiceSessionRequest(BaseModel):
    session_id: str = Field(pattern=SESSION_ID)


class VoiceSessionResponse(BaseModel):
    client_secret: str
    expires_at: int
    model: str
    rtc_url: str
    max_duration_s: int


class VoiceToolRequest(BaseModel):
    session_id: str = Field(pattern=SESSION_ID)
    call_id: str = Field(max_length=128)
    name: str = Field(max_length=64)
    arguments: str = Field(default="{}", max_length=8000)


class VoiceTranscriptRequest(BaseModel):
    session_id: str = Field(pattern=SESSION_ID)
    role: Literal["user", "assistant"]
    text: str = Field(max_length=8000)
    interrupted: bool = False


class VoiceUsageRequest(BaseModel):
    session_id: str = Field(pattern=SESSION_ID)
    model: str = Field(max_length=64)
    usage: dict[str, Any]
    latency_ms: float | None = Field(default=None, ge=0, le=60_000)  # speech end → audio
    interrupted: bool = False
    transcript: str | None = Field(default=None, max_length=8000)


class VoiceUsageResponse(BaseModel):
    cost_usd: float
    session_cost_usd: float


async def _require_active(session_id: str) -> None:
    """Tool/transcript relays only work for sessions that minted a voice token."""
    if not await get_redis().exists(f"voice_active:{session_id}"):
        raise HTTPException(403, {"code": "voice_not_active", "message": "Start voice first."})


@router.post("/session", response_model=VoiceSessionResponse)
async def create_voice_session(body: VoiceSessionRequest, request: Request) -> VoiceSessionResponse:
    s = get_settings()
    set_chaos_from_header(request.headers.get("x-chaos"))
    ip = request.client.host if request.client else "unknown"
    per_10 = s.rate_limit_voice_sessions_per_10min
    verdict = await check_bucket(f"voice:{ip}", per_minute=per_10 / 10, burst=per_10)
    if not verdict.allowed:
        raise HTTPException(
            429,
            {
                "code": "rate_limited",
                "retry_after_s": verdict.retry_after_s,
                "message": f"Voice is limited to {per_10} calls per 10 minutes. Try again in "
                f"{verdict.retry_after_s:.0f}s or continue in chat.",
            },
        )
    if await daily_budget_exhausted():
        raise HTTPException(
            503,
            {
                "code": "daily_budget_exceeded",
                "message": "The demo reached today's usage budget. Please try again tomorrow.",
            },
        )
    if await session_cost(body.session_id) >= s.session_cost_budget_usd:
        raise HTTPException(
            429,
            {"code": "budget_exceeded", "message": "This demo session reached its cost budget."},
        )
    runtime = get_runtime()
    if await runtime.pending_action(body.session_id):
        raise HTTPException(
            409,
            {
                "code": "pending_action",
                "message": "Please confirm or cancel the pending action in "
                "chat before switching to voice.",
            },
        )
    if chaos().llm_fault != "none":
        raise HTTPException(
            503,
            {
                "code": "voice_unavailable",
                "message": "Voice is temporarily unavailable (simulated). "
                "You can continue in chat — your conversation is saved.",
            },
        )

    session = await build_session_config(runtime, get_deps(), body.session_id)
    client = AsyncOpenAI(api_key=s.openai_api_key or "missing-key", timeout=10.0, max_retries=1)
    try:
        secret = await client.realtime.client_secrets.create(
            expires_after={"anchor": "created_at", "seconds": 120},
            session=session,  # type: ignore[arg-type]
        )
    except OpenAIError as exc:
        log.warning("voice.session_failed", error=str(exc))
        raise HTTPException(
            502,
            {
                "code": "voice_unavailable",
                "message": "Couldn't start a voice session. You can continue in chat.",
            },
        ) from exc
    await get_redis().set(f"voice_active:{body.session_id}", "1", ex=ACTIVE_TTL_S)
    log.info("voice.session_started", session_id=body.session_id, model=s.realtime_model)
    return VoiceSessionResponse(
        client_secret=secret.value,
        expires_at=secret.expires_at,
        model=s.realtime_model,
        rtc_url=RTC_URL,
        max_duration_s=s.voice_max_session_s,
    )


@router.post("/tool", response_model=VoiceToolResult)
async def voice_tool(body: VoiceToolRequest, request: Request) -> VoiceToolResult:
    await _require_active(body.session_id)
    set_chaos_from_header(request.headers.get("x-chaos"))
    trace = TurnTrace(
        session_id=body.session_id, kind="voice_tool", user_message=f"(voice) {body.name}"
    )
    start_trace(trace)
    result = await run_voice_tool(
        get_runtime(), get_deps(), body.session_id, body.name, body.arguments
    )
    await persist_trace(get_pool(), trace)
    return result


@router.post("/transcript", status_code=204)
async def voice_transcript(body: VoiceTranscriptRequest) -> None:
    await _require_active(body.session_id)
    await append_transcript(get_runtime(), body.session_id, body.role, body.text, body.interrupted)


@router.post("/usage", response_model=VoiceUsageResponse)
async def voice_usage(body: VoiceUsageRequest) -> VoiceUsageResponse:
    await _require_active(body.session_id)
    cost = realtime_cost(body.model, body.usage)
    total = await add_session_cost(body.session_id, cost)
    trace = TurnTrace(
        session_id=body.session_id,
        kind="voice_response",
        user_message=body.transcript,
        outcome="interrupted" if body.interrupted else "completed",
    )
    inp = body.usage.get("input_token_details") or {}
    out = body.usage.get("output_token_details") or {}
    with trace.span(
        "llm",
        f"voice · {body.model}",
        model=body.model,
        purpose="voice",
        input_tokens=int(body.usage.get("input_tokens", 0)),
        output_tokens=int(body.usage.get("output_tokens", 0)),
        audio_input_tokens=int(inp.get("audio_tokens", 0)),
        audio_output_tokens=int(out.get("audio_tokens", 0)),
        cached_input_tokens=int(inp.get("cached_tokens", 0)),
        cost_usd=cost,
        output=body.transcript or "",
        interrupted=body.interrupted,
    ):
        pass
    trace.ttft_ms = body.latency_ms
    trace.finish()
    trace.end_ms = body.latency_ms or 0.0
    await persist_trace(get_pool(), trace)
    return VoiceUsageResponse(cost_usd=cost, session_cost_usd=round(total, 6))


@router.post("/end", status_code=204)
async def end_voice(body: VoiceSessionRequest) -> None:
    await get_redis().delete(f"voice_active:{body.session_id}", f"voice_pending:{body.session_id}")
