"""Domain models shared by the agent graph, tools and API layer."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.rag.models import Tier

ContractStatus = Literal["active", "past_due", "cancelled"]
Intent = Literal[
    "refund",
    "billing",
    "account_change",
    "troubleshooting",
    "policy_question",
    "human_request",
    "smalltalk",
    "out_of_scope",
]
TicketCategory = Literal[
    "billing", "refund_approval", "contract", "security", "privacy", "technical", "other"
]
TicketPriority = Literal["low", "normal", "high", "urgent"]
Decision = Literal["answer", "answer_with_caveat", "escalate", "out_of_scope"]


class _Model(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class CustomerContext(_Model):
    """Verified identity. Only ever set by the verify_customer tool — never by the LLM."""

    customer_id: str
    full_name: str
    email: str
    company: str | None
    tier: Tier
    contract_status: ContractStatus
    billing_cycle: Literal["monthly", "annual", "none"]
    contract_end: date | None
    seats: int
    account_manager: str | None


class IntentResult(_Model):
    intent: Intent
    confidence: float = Field(ge=0, le=1)
    needs_knowledge_base: bool
    reason: str = ""


class ConfidenceReport(_Model):
    retrieval: float | None  # None when the turn needed no KB lookup
    grounding: float
    intent: float
    combined: float
    decision: Decision
    unsupported_claims: list[str] = Field(default_factory=list)
    explanation: str


class ProposedAction(_Model):
    """An action tool call that passed policy pre-checks and awaits user confirmation."""

    tool_call_id: str
    tool: str
    args: dict[str, Any]
    summary: str  # human-readable, shown on the confirmation card
    policy_note: str


class Ticket(_Model):
    id: str
    category: TicketCategory
    priority: TicketPriority
    team: str
    first_response_target: str
    summary: str
