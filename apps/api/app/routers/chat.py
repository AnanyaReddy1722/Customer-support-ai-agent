"""Streaming chat endpoint (Server-Sent Events) and session restore.

POST /api/chat/stream    one agent turn, streamed as SSE `data:` frames of AgentEvent JSON
GET  /api/sessions/{id}  conversation + state, used to restore the UI after a reload

Why POST + fetch-streaming instead of EventSource: EventSource is GET-only (no body) and
auto-reconnects by replaying the request, which for an agent turn would mean running the
turn twice. A turn instead runs to completion server-side even if the client disconnects
(its result is persisted by the checkpointer and recoverable via GET /api/sessions/{id}).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from collections.abc import AsyncIterator
from typing import Any, Literal

import structlog
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.events import ErrorEvent, to_wire
from app.agent.factory import get_runtime
from app.agent.schemas import CustomerContext, ProposedAction, Ticket
from app.core.chaos import set_chaos_from_header
from app.core.config import get_settings
from app.core.ratelimit import (
    acquire_turn_lock,
    add_session_cost,
    check_bucket,
    daily_budget_exhausted,
    release_turn_lock,
    session_cost,
)

log = structlog.get_logger()
router = APIRouter(prefix="/api", tags=["chat"])

SESSION_ID = r"^[A-Za-z0-9_-]{8,64}$"
HEARTBEAT_S = 15.0


class ChatRequest(BaseModel):
    session_id: str = Field(pattern=SESSION_ID)
    message: str | None = Field(default=None, max_length=4000)
    confirm: bool | None = None  # answer to a pending confirmation card
    retry: bool = False  # resume a failed turn from its last checkpoint
    modality: Literal["text", "voice"] = "text"


class TranscriptMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class SessionView(BaseModel):
    session_id: str
    messages: list[TranscriptMessage]
    customer: CustomerContext | None
    pending_action: ProposedAction | None
    escalation: Ticket | None
    can_retry: bool
    cost_usd: float


def _sse(event: dict[str, Any], event_id: int) -> bytes:
    return f"id: {event_id}\ndata: {json.dumps(event, default=str)}\n\n".encode()


def _error(code: str, message: str, retryable: bool) -> dict[str, Any]:
    return to_wire(ErrorEvent(code=code, message=message, retryable=retryable))


@router.post("/chat/stream")
async def chat_stream(body: ChatRequest, request: Request) -> StreamingResponse:
    settings = get_settings()
    if body.message is None and body.confirm is None and not body.retry:
        raise HTTPException(422, "Provide a message, a confirmation or retry=true.")

    client_ip = request.client.host if request.client else "unknown"
    verdict = await check_bucket(f"ip:{client_ip}", settings.rate_limit_messages_per_min)
    if not verdict.allowed:
        raise HTTPException(
            429,
            {
                "code": "rate_limited",
                "retry_after_s": verdict.retry_after_s,
                "message": f"Too many messages — try again in {verdict.retry_after_s:.0f}s.",
            },
            headers={"Retry-After": str(max(1, int(verdict.retry_after_s)))},
        )
    if await session_cost(body.session_id) >= settings.session_cost_budget_usd:
        raise HTTPException(
            429,
            {
                "code": "budget_exceeded",
                "message": "This demo session reached its cost budget. Start a new conversation.",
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
    if not await acquire_turn_lock(body.session_id):
        raise HTTPException(
            409, {"code": "turn_in_progress", "message": "A reply is still being generated."}
        )

    set_chaos_from_header(request.headers.get("x-chaos"))
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    runtime = get_runtime()

    async def produce() -> None:
        try:
            async for event in runtime.stream(
                body.session_id,
                text=body.message,
                confirm=body.confirm,
                retry=body.retry,
                modality=body.modality,
            ):
                if event.get("type") == "llm_usage":
                    await add_session_cost(body.session_id, float(event.get("cost_usd", 0)))
                await queue.put(event)
        except Exception:
            log.exception("chat.turn_crashed", session_id=body.session_id)
            await queue.put(
                _error(
                    "internal",
                    "Something went wrong on our side. Your conversation is saved — please retry.",
                    True,
                )
            )
        finally:
            await release_turn_lock(body.session_id)
            await queue.put(None)

    # The turn is shielded from client disconnects: it always finishes and checkpoints.
    task = asyncio.create_task(produce())

    async def body_iter() -> AsyncIterator[bytes]:
        event_id = 0
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_S)
                except TimeoutError:
                    yield b": keep-alive\n\n"
                    continue
                if event is None:
                    break
                event_id += 1
                yield _sse(event, event_id)
        except asyncio.CancelledError:
            log.info("chat.client_disconnected", session_id=body.session_id)
            raise
        finally:
            if task.done():
                with contextlib.suppress(Exception):
                    task.result()

    return StreamingResponse(
        body_iter(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",  # disable proxy buffering (nginx-style proxies)
            "Connection": "keep-alive",
        },
    )


@router.get("/sessions/{session_id}", response_model=SessionView)
async def get_session(session_id: str) -> SessionView:
    if not re.fullmatch(SESSION_ID, session_id):
        raise HTTPException(422, "Invalid session id")
    runtime = get_runtime()
    snap = await runtime.graph.aget_state({"configurable": {"thread_id": session_id}})
    values: dict[str, Any] = snap.values or {}
    transcript = [
        TranscriptMessage(role=m["role"], content=m["content"])
        for m in values.get("messages", [])
        if m["role"] in ("user", "assistant") and m.get("content") and not m.get("tool_calls")
    ]
    pending = await runtime.pending_action(session_id)
    return SessionView(
        session_id=session_id,
        messages=transcript,
        customer=CustomerContext.model_validate(values["customer"])
        if values.get("customer")
        else None,
        pending_action=ProposedAction.model_validate(pending) if pending else None,
        escalation=Ticket.model_validate(values["escalation"])
        if values.get("escalation")
        else None,
        can_retry=bool(snap.next) and not snap.interrupts,
        cost_usd=round(await session_cost(session_id), 6),
    )
