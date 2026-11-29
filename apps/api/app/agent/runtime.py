"""Runs agent turns and turns graph output into a flat stream of wire events.

Used by the SSE chat endpoint (and by tests). Handles three entry points:
- a new user message,
- resuming a pending confirmation (button click, or a typed "yes"/"no"),
- retrying a turn that failed mid-way, from its last checkpoint (no repeated tool calls).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import structlog
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from pydantic import BaseModel

from app.agent.events import AwaitingConfirmation, Done, ErrorEvent, TraceSaved, to_wire
from app.agent.graph import turn_input
from app.agent.schemas import ProposedAction
from app.llm.client import LLMError
from app.observability.tracer import TurnTrace, persist_trace, start_trace

log = structlog.get_logger()

_YES = re.compile(r"^\s*(yes|yep|yeah|sure|ok(ay)?|confirm(ed)?|go ahead|do it|please do)\b", re.I)
_NO = re.compile(r"^\s*(no|nope|cancel|don'?t|stop|never ?mind)\b", re.I)


def _config(session_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": session_id}}


class AgentRuntime:
    def __init__(
        self, graph: CompiledStateGraph[Any, Any, Any, Any], pool: asyncpg.Pool | None = None
    ) -> None:
        self.graph = graph
        self.pool = pool  # where traces are persisted (None → tracing still runs, not stored)

    async def pending_action(self, session_id: str) -> dict[str, Any] | None:
        snap = await self.graph.aget_state(_config(session_id))
        for intr in snap.interrupts:
            if isinstance(intr.value, dict) and intr.value.get("type") == "confirm_action":
                return dict(intr.value["action"])
        return None

    async def stream(
        self,
        session_id: str,
        *,
        text: str | None = None,
        confirm: bool | None = None,
        retry: bool = False,
        modality: str = "text",
    ) -> AsyncIterator[dict[str, Any]]:
        config = _config(session_id)
        pending = await self.pending_action(session_id)

        if pending and text is not None and confirm is None:
            # Typed reply while a confirmation card is open.
            if _YES.match(text):
                confirm = True
            elif _NO.match(text):
                confirm = False
            else:
                async for ev in self._run(
                    Command(resume={"approved": False}), config, "(declined stale action)"
                ):
                    yield ev  # decline the stale action, then handle the new message
                pending = None

        inp: Any
        if pending and confirm is not None:
            inp = Command(resume={"approved": confirm})
        elif retry:
            snap = await self.graph.aget_state(config)
            if not snap.next:
                yield to_wire(
                    ErrorEvent(
                        code="nothing_to_retry",
                        retryable=False,
                        message="There's no interrupted reply to resume.",
                    )
                )
                yield to_wire(Done())
                return
            inp = None  # resume from the last checkpoint
        elif text is not None:
            inp = turn_input(text, modality)
        else:
            yield to_wire(
                ErrorEvent(code="bad_request", message="Nothing to run.", retryable=False)
            )
            return

        label = (
            text
            if inp is not None and not isinstance(inp, Command)
            else "(retry from checkpoint)"
            if retry
            else f"(confirmation: {'approved' if confirm else 'declined'})"
        )
        async for ev in self._run(inp, config, label):
            yield ev

    async def _run(
        self, inp: Any, config: RunnableConfig, label: str | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        trace = TurnTrace(session_id=str(config["configurable"]["thread_id"]), user_message=label)
        start_trace(trace)
        async for ev in self._run_graph(inp, config):
            kind = ev.get("type")
            if kind == "token":
                trace.mark_first_token()  # user-visible TTFT, measured where the stream leaves
            elif kind == "confidence":
                trace.outcome = ev["report"]["decision"]
            elif kind == "awaiting_confirmation":
                trace.outcome = "awaiting_confirmation"
            elif kind == "escalation" and trace.outcome is None:
                trace.outcome = "escalate"
            elif kind == "error":
                trace.outcome = "error"
            if kind == "done":
                trace.finish()
                if self.pool is not None:
                    await persist_trace(self.pool, trace)
                totals = trace.totals()
                yield to_wire(
                    TraceSaved(
                        trace_id=trace.id,
                        duration_ms=round(trace.end_ms or 0, 1),
                        ttft_ms=None if trace.ttft_ms is None else round(trace.ttft_ms, 1),
                        cost_usd=totals["cost_usd"],
                        llm_calls=totals["llm_calls"],
                        tool_calls=totals["tool_calls"],
                        outcome=trace.outcome,
                    )
                )
            yield ev

    async def _run_graph(self, inp: Any, config: RunnableConfig) -> AsyncIterator[dict[str, Any]]:
        try:
            async for mode, chunk in self.graph.astream(
                inp, config, stream_mode=["custom", "updates"]
            ):
                if mode == "custom" and isinstance(chunk, BaseModel):
                    yield to_wire(chunk)
                elif mode == "custom" and isinstance(chunk, dict):
                    yield chunk
                elif mode == "updates" and isinstance(chunk, dict) and "__interrupt__" in chunk:
                    for intr in chunk["__interrupt__"]:
                        action = ProposedAction.model_validate(intr.value["action"])
                        yield to_wire(AwaitingConfirmation(action=action))
        except LLMError as exc:
            log.warning("turn.llm_error", code=exc.code, retryable=exc.retryable)
            message = (
                "The AI service is having trouble right now. Your conversation is saved — "
                "retry and I'll pick up exactly where I left off."
                if exc.retryable
                else "The AI service is unavailable due to a configuration problem on our "
                "side. Our team has been notified — please try again later."
            )
            yield to_wire(ErrorEvent(code=exc.code, message=message, retryable=exc.retryable))
            yield to_wire(Done())
            return
        yield to_wire(Done())
