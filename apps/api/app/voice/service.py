"""Voice mode: OpenAI Realtime over WebRTC, sharing tools, guardrails and memory with chat.

    Browser ──WebRTC audio──► OpenAI Realtime  (short-lived token minted here)
       │  data channel: function calls / transcripts / usage
       └──HTTP──► /api/voice/tool        → same ToolRegistry, gates and verified state as chat
                  /api/voice/transcript  → appended to the same LangGraph thread (shared memory)
                  /api/voice/usage       → session cost budget + observability

Differences from chat, and why:
- Money-moving actions use a two-phase confirm. The first call only prechecks policy and
  stores the exact action server-side; the model must read it back and the customer must
  agree, and only `confirm_pending_action` executes the *stored* action, so the model
  cannot change the arguments after the customer said yes.
- Grounding is enforced *before* speaking (retrieval gate + strict instructions) rather
  than by a post-hoc judge: spoken audio can't be retracted, and a judge round-trip
  would add a second of latency to every turn.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import structlog
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel
from redis.exceptions import RedisError

from app.agent import prompts
from app.agent.events import ActionProposed, AgentEvent, EscalationEvent
from app.agent.graph import AgentDeps
from app.agent.runtime import AgentRuntime
from app.agent.schemas import CustomerContext, ProposedAction, Ticket
from app.core.config import get_settings
from app.core.redis import get_redis
from app.llm.pricing import cost_usd
from app.tools.base import ToolContext, ToolError
from app.tools.policy_rules import MAX_VERIFICATION_FAILURES

log = structlog.get_logger()

PENDING_TTL_S = 300
LOW_RETRIEVAL_CONFIDENCE = 0.35
RECAP_MESSAGES = 12

CONFIRM_TOOL: dict[str, Any] = {
    "type": "function",
    "name": "confirm_pending_action",
    "description": (
        "Execute or cancel the action that is awaiting the customer's confirmation. Call with "
        "approved=true ONLY after the customer has clearly said yes to the exact summary you "
        "read back; call with approved=false if they decline or change their mind."
    ),
    "parameters": {
        "type": "object",
        "properties": {"approved": {"type": "boolean"}},
        "required": ["approved"],
    },
}

VOICE_RULES = """
# Voice-specific rules
- Actions (refunds, account changes) are two-step: calling the action tool returns a summary \
awaiting confirmation. Read that summary back in one sentence and ask "Shall I go ahead?". \
Then call confirm_pending_action — approved=true only on a clear yes.
- If a search_policies result contains a "guardrail" field, follow it exactly: do not answer \
from memory; offer to connect the customer with a human and create an escalation ticket.
- Ask for the email and 4-digit PIN to verify. Read emails back letter by letter only if unsure.
- If you are interrupted, stop and listen; do not repeat what you already said unless asked.
- Never read out chunk ids or [ref:...] markers.
"""


def _config(session_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": session_id}}


def realtime_tools(deps: AgentDeps) -> list[dict[str, Any]]:
    tools = []
    for schema in deps.registry.openai_schemas():
        fn = schema["function"]
        tools.append(
            {
                "type": "function",
                "name": fn["name"],
                "description": fn["description"],
                "parameters": fn["parameters"],
            }
        )
    return [*tools, CONFIRM_TOOL]


def _recap(messages: list[dict[str, Any]]) -> str:
    lines = [
        f"{m['role']}: {m['content']}"
        for m in messages
        if m["role"] in ("user", "assistant") and m.get("content") and not m.get("tool_calls")
    ][-RECAP_MESSAGES:]
    if not lines:
        return "This is the start of the conversation. Greet the customer briefly."
    return (
        "The customer is continuing an existing conversation (possibly from text chat). "
        "Recent transcript:\n" + "\n".join(lines) + "\n\nWelcome them back in one short "
        "sentence and continue naturally — do not re-ask for anything already provided."
    )


async def build_session_config(
    runtime: AgentRuntime, deps: AgentDeps, session_id: str
) -> dict[str, Any]:
    s = get_settings()
    values = (await runtime.graph.aget_state(_config(session_id))).values or {}
    customer = (
        CustomerContext.model_validate(values["customer"]) if values.get("customer") else None
    )
    instructions = (
        prompts.agent_system_prompt(customer, values.get("verification_failures", 0), "voice")
        + VOICE_RULES
        + "\n# Conversation so far\n"
        + _recap(values.get("messages", []))
    )
    return {
        "type": "realtime",
        "model": s.realtime_model,
        "instructions": instructions,
        "output_modalities": ["audio"],
        "audio": {
            "input": {
                "transcription": {"model": s.realtime_transcription_model},
                "noise_reduction": {"type": "near_field"},
                # Semantic VAD waits for the user to finish a thought; interrupt_response
                # lets the user barge in over the assistant.
                "turn_detection": {
                    "type": "semantic_vad",
                    "eagerness": "medium",
                    "create_response": True,
                    "interrupt_response": True,
                },
            },
            "output": {"voice": s.realtime_voice},
        },
        "tools": realtime_tools(deps),
        "tool_choice": "auto",
        "parallel_tool_calls": False,
        "max_output_tokens": 600,
    }


# ───────────────────────── per-session write lock ─────────────────────────


@contextlib.asynccontextmanager
async def session_write_lock(session_id: str, timeout_s: float = 5.0) -> AsyncIterator[None]:
    """Serialise state writes for one session across API workers (tool + transcript races)."""
    key, deadline = f"voicew:{session_id}", time.monotonic() + timeout_s
    acquired = False
    try:
        while time.monotonic() < deadline:
            try:
                acquired = bool(await get_redis().set(key, "1", nx=True, ex=10))
            except RedisError:
                acquired = True  # fail open: worst case is one lost transcript line
                break
            if acquired:
                break
            await asyncio.sleep(0.05)
        yield
    finally:
        if acquired:
            with contextlib.suppress(RedisError):
                await get_redis().delete(key)


async def _write_state(runtime: AgentRuntime, session_id: str, values: dict[str, Any]) -> None:
    async with session_write_lock(session_id):
        # as_node="finalize" → the thread stays idle; chat's next turn starts cleanly.
        await runtime.graph.aupdate_state(_config(session_id), values, as_node="finalize")


# ───────────────────────── tool relay ─────────────────────────


class VoiceToolResult(BaseModel):
    output: str  # JSON string handed back to the Realtime model
    events: list[AgentEvent]  # same event types as chat, rendered by the same UI reducer


async def run_voice_tool(
    runtime: AgentRuntime, deps: AgentDeps, session_id: str, name: str, arguments: str
) -> VoiceToolResult:
    values = (await runtime.graph.aget_state(_config(session_id))).values or {}
    events: list[Any] = []
    ctx = ToolContext(
        session_id=session_id,
        pool=deps.pool,
        retriever=deps.retriever,
        customer=CustomerContext.model_validate(values["customer"])
        if values.get("customer")
        else None,
        emit=events.append,
        modality="voice",
    )
    try:
        raw = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}

    def done(payload: dict[str, Any]) -> VoiceToolResult:
        return VoiceToolResult(output=json.dumps(payload, default=str), events=events)

    # ── phase 2 of a confirmed action ──
    if name == "confirm_pending_action":
        stored = await get_redis().getdel(f"voice_pending:{session_id}")
        if not stored:
            return done(
                {
                    "ok": False,
                    "error": "nothing_pending",
                    "message": "There is no action awaiting confirmation.",
                }
            )
        action = ProposedAction.model_validate_json(stored)
        if not raw.get("approved"):
            return done(
                {
                    "ok": False,
                    "error": "declined_by_customer",
                    "message": "Cancelled. Do not retry unless the customer asks again.",
                }
            )
        outcome = await deps.registry.execute(action.tool, action.args, ctx)
        return done(outcome.payload)

    tool = deps.registry.get(name)
    if tool is None:
        return done({"ok": False, "error": "unknown_tool", "message": f"No tool {name!r}."})

    # ── phase 1: precheck + store, never execute ──
    if tool.requires_confirmation:
        try:
            summary, note = await deps.registry.precheck(name, raw, ctx)
        except ToolError as err:
            return done(err.to_payload())
        action = ProposedAction(
            tool_call_id=f"voice_{int(time.time() * 1000)}",
            tool=name,
            args=raw,
            summary=summary,
            policy_note=note,
        )
        await get_redis().set(
            f"voice_pending:{session_id}", action.model_dump_json(), ex=PENDING_TTL_S
        )
        events.append(ActionProposed(action=action))
        return done(
            {
                "ok": True,
                "status": "awaiting_customer_confirmation",
                "summary": summary,
                "policy_note": note,
                "instruction": "Read the summary to the customer and ask them to confirm. Then "
                "call confirm_pending_action.",
            }
        )

    failures = int(values.get("verification_failures", 0))
    locked_out = failures >= MAX_VERIFICATION_FAILURES and ctx.customer is None
    if name == "verify_customer" and locked_out:
        return done(
            {
                "ok": False,
                "error": "too_many_attempts",
                "requires_escalation": "security",
                "message": "Verification failed 3 times. Stop, and create a security "
                "escalation ticket with high priority.",
            }
        )

    outcome = await deps.registry.execute(name, raw, ctx)
    payload = dict(outcome.payload)
    updates: dict[str, Any] = {}

    if name == "verify_customer":
        if outcome.ok:
            updates["customer"] = outcome.state_update["customer"]
            updates["verification_failures"] = 0
        else:
            updates["verification_failures"] = failures + 1
    if "escalation" in outcome.state_update:
        updates["escalation"] = outcome.state_update["escalation"]
        events.append(
            EscalationEvent(
                ticket=Ticket.model_validate(outcome.state_update["escalation"]),
                reason="Escalated during voice call",
            )
        )
    if name == "search_policies" and outcome.ok:
        rc = float(outcome.state_update.get("retrieval_confidence", 0.0))
        if rc < LOW_RETRIEVAL_CONFIDENCE or not payload.get("results"):
            payload["guardrail"] = (
                "LOW_CONFIDENCE: the documentation does not clearly cover this. Do not answer "
                "from memory. Tell the customer you'll connect them with a specialist and call "
                "create_escalation_ticket."
            )
    if updates:
        await _write_state(runtime, session_id, updates)
    return done(payload)


# ───────────────────────── transcripts & usage ─────────────────────────


async def append_transcript(
    runtime: AgentRuntime, session_id: str, role: str, text: str, interrupted: bool
) -> None:
    content = text.strip()
    if not content:
        return
    if interrupted and role == "assistant":
        content += " [interrupted by the customer]"
    await _write_state(
        runtime, session_id, {"messages": [{"role": role, "content": content, "modality": "voice"}]}
    )


def realtime_cost(model: str, usage: dict[str, Any]) -> float:
    inp = usage.get("input_token_details") or {}
    out = usage.get("output_token_details") or {}
    return cost_usd(
        model,
        input_tokens=int(usage.get("input_tokens", 0)),
        output_tokens=int(usage.get("output_tokens", 0)),
        cached_input_tokens=int(inp.get("cached_tokens", 0)),
        audio_input_tokens=int(inp.get("audio_tokens", 0)),
        audio_output_tokens=int(out.get("audio_tokens", 0)),
    )
