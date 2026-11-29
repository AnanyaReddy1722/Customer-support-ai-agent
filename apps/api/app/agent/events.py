"""Typed events streamed to the UI (SSE in chat, data-channel mirror in voice).

One discriminated union is the contract between backend and frontend; TypeScript
types are generated from the OpenAPI schema so both sides stay in lockstep.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.schemas import ConfidenceReport, ProposedAction, Ticket


class _Event(BaseModel):
    # Fields with defaults (e.g. the `type` discriminator) are always serialised, so the
    # generated TypeScript must treat them as required.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    ts: float = Field(default_factory=time.time)


class StepStart(_Event):
    type: Literal["step_start"] = "step_start"
    step_id: str
    kind: Literal["node", "tool", "llm"]
    name: str
    label: str  # "Verifying account tier…"


class StepEnd(_Event):
    type: Literal["step_end"] = "step_end"
    step_id: str
    status: Literal["ok", "error", "retrying", "skipped"]
    duration_ms: float
    summary: str = ""
    attempt: int = 1


class Token(_Event):
    type: Literal["token"] = "token"
    delta: str


class LLMUsage(_Event):
    type: Literal["llm_usage"] = "llm_usage"
    purpose: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: float
    ttft_ms: float | None = None
    fallback: bool = False


class Citation(_Event):
    type: Literal["citation"] = "citation"
    chunk_id: str
    doc_title: str
    section_path: str
    similarity: float


class ConfidenceEvent(_Event):
    type: Literal["confidence"] = "confidence"
    report: ConfidenceReport


class ActionProposed(_Event):
    type: Literal["action_proposed"] = "action_proposed"
    action: ProposedAction


class EscalationEvent(_Event):
    type: Literal["escalation"] = "escalation"
    ticket: Ticket
    reason: str


class FinalMessage(_Event):
    type: Literal["final"] = "final"
    content: str
    replaced_draft: bool  # True when the streamed draft was withheld by a guardrail


class AwaitingConfirmation(_Event):
    type: Literal["awaiting_confirmation"] = "awaiting_confirmation"
    action: ProposedAction


class TraceSaved(_Event):
    """End-of-turn summary; the observability drawer fetches full spans by id."""

    type: Literal["trace"] = "trace"
    trace_id: str
    duration_ms: float
    ttft_ms: float | None
    cost_usd: float
    llm_calls: int
    tool_calls: int
    outcome: str | None


class Done(_Event):
    type: Literal["done"] = "done"


class ErrorEvent(_Event):
    type: Literal["error"] = "error"
    code: str
    message: str
    retryable: bool


AgentEvent = Annotated[
    StepStart
    | StepEnd
    | Token
    | LLMUsage
    | Citation
    | ConfidenceEvent
    | ActionProposed
    | EscalationEvent
    | FinalMessage
    | AwaitingConfirmation
    | TraceSaved
    | Done
    | ErrorEvent,
    Field(discriminator="type"),
]

Emitter = Callable[[BaseModel], None]


def null_emitter(_: BaseModel) -> None:
    return None


def to_wire(event: BaseModel) -> dict[str, Any]:
    return event.model_dump(mode="json")
