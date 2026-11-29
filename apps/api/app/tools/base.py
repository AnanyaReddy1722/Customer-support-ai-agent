"""Tool contract.

Design rules enforced here rather than in the prompt:
- Identity comes from verified session state (ToolContext.customer), never from LLM
  arguments, so the model cannot act on another customer's account.
- Tier comes from verified state, so the model cannot "upgrade" a Free user to Pro
  to get a better refund policy.
- Action tools must pass a policy `precheck` before the user is asked to confirm,
  and `run` re-validates (state may have changed between confirm and execute).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

import asyncpg
from pydantic import BaseModel

from app.agent.events import Emitter, null_emitter
from app.agent.schemas import CustomerContext

if TYPE_CHECKING:
    from app.rag.retriever import HybridRetriever


class ToolError(Exception):
    """Expected, user-explainable failure. `code` is machine-readable for the agent."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        escalate_to: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.escalate_to = escalate_to  # suggested ticket category when out of authority

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"ok": False, "error": self.code, "message": self.message}
        if self.escalate_to:
            payload["requires_escalation"] = self.escalate_to
        return payload


@dataclass
class ToolContext:
    session_id: str
    pool: asyncpg.Pool
    retriever: HybridRetriever
    customer: CustomerContext | None = None
    emit: Emitter = null_emitter
    modality: str = "text"


@dataclass
class ToolResult:
    data: dict[str, Any]
    summary: str  # short line for the UI step indicator ("Verified Alice · Pro · active")
    state_update: dict[str, Any] = field(default_factory=dict)  # merged into agent state


class Tool[ArgsT: BaseModel]:
    name: ClassVar[str]
    description: ClassVar[str]
    label: ClassVar[str]  # present-progressive UI label: "Searching knowledge base"
    args_model: ClassVar[type[BaseModel]]
    read_only: ClassVar[bool] = True
    requires_verified: ClassVar[bool] = False
    requires_confirmation: ClassVar[bool] = False
    timeout_s: ClassVar[float] = 8.0

    async def run(self, args: ArgsT, ctx: ToolContext) -> ToolResult:
        raise NotImplementedError

    async def precheck(self, args: ArgsT, ctx: ToolContext) -> tuple[str, str]:
        """For confirmation tools: validate policy and return (summary, policy_note)."""
        raise NotImplementedError

    @classmethod
    def openai_schema(cls) -> dict[str, Any]:
        schema = cls.args_model.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        return {
            "type": "function",
            "function": {"name": cls.name, "description": cls.description, "parameters": schema},
        }


def require_customer(ctx: ToolContext) -> CustomerContext:
    if ctx.customer is None:
        raise ToolError(
            "identity_not_verified",
            "The customer's identity must be verified with verify_customer first.",
        )
    return ctx.customer
