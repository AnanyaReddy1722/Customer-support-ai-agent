"""The agent: a LangGraph state machine around an autonomous tool-calling loop.

    START → input_guard → classify ─┬─ out_of_scope ───────────────────────────┐
                                    └─ agent ⇄ tools ─(action)→ confirm ⇄ agent │
                                         │          └─(3 bad PINs / loop cap)→ escalate
                                         └─ (final draft) → grounding ─┬─ finalize → END
                                                    ▲                  ├─ regenerate (once)
                                                    └──────────────────┘─ escalate → END

- The LLM decides which tools to chain (agent ⇄ tools loop, capped at MAX_ITERATIONS).
- Policy gates live in tools (code), not in the prompt.
- Action tools pause the graph with `interrupt()` until the customer confirms.
- Every final draft passes a grounding check + combined confidence score before it is
  shown as final; unsupported drafts are regenerated once, then escalated to a human.
- State is checkpointed per session (thread_id), so a failed node can be retried from
  the last checkpoint and text/voice share one conversation memory.
"""

from __future__ import annotations

import json
import operator
import time
import uuid
from dataclasses import dataclass
from typing import Annotated, Any, Literal, TypedDict

import asyncpg
import structlog
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import BaseModel

from app.agent import prompts
from app.agent.events import (
    ActionProposed,
    ConfidenceEvent,
    EscalationEvent,
    FinalMessage,
    StepEnd,
    StepStart,
    Token,
)
from app.agent.schemas import (
    ConfidenceReport,
    CustomerContext,
    IntentResult,
    ProposedAction,
    Ticket,
    TicketCategory,
    TicketPriority,
)
from app.llm.client import LLM
from app.observability.tracer import trace_span
from app.rag.guardrails import decide
from app.rag.retriever import HybridRetriever
from app.tools.base import ToolContext, ToolError
from app.tools.policy_rules import MAX_VERIFICATION_FAILURES
from app.tools.registry import ToolRegistry
from app.tools.ticket import CreateTicketArgs, create_ticket

log = structlog.get_logger()

MAX_ITERATIONS = 8
MAX_REGENERATIONS = 1
HISTORY_MESSAGES = 24
MAX_INPUT_CHARS = 4000


class AgentState(TypedDict, total=False):
    # persistent across turns
    messages: Annotated[list[dict[str, Any]], operator.add]  # OpenAI chat format
    customer: dict[str, Any] | None
    verification_failures: int
    modality: str
    # reset every turn (see turn_input)
    intent: dict[str, Any] | None
    retrieved: list[dict[str, Any]]
    retrieval_confidence: float | None
    used_kb: bool
    tool_log: list[dict[str, Any]]
    iterations: int
    regenerations: int
    regen_note: str | None
    pending: dict[str, Any] | None
    draft: str | None
    confidence: dict[str, Any] | None
    escalation: dict[str, Any] | None
    escalation_reason: str | None
    final: str | None


def turn_input(text: str, modality: str = "text") -> AgentState:
    """Input for a new user turn: appends the message and resets per-turn fields."""
    return {
        "messages": [{"role": "user", "content": text}],
        "modality": modality,
        "intent": None,
        "retrieved": [],
        "retrieval_confidence": None,
        "used_kb": False,
        "tool_log": [],
        "iterations": 0,
        "regenerations": 0,
        "regen_note": None,
        "pending": None,
        "draft": None,
        "confidence": None,
        "escalation": None,
        "escalation_reason": None,
        "final": None,
    }


@dataclass
class AgentDeps:
    llm: LLM
    registry: ToolRegistry
    pool: asyncpg.Pool
    retriever: HybridRetriever


# ───────────────────────────── helpers ─────────────────────────────


def _emit(event: BaseModel) -> None:
    get_stream_writer()(event)


class _Step:
    """Context manager emitting step_start / step_end for graph nodes."""

    def __init__(self, name: str, label: str) -> None:
        self.id = f"node_{uuid.uuid4().hex[:8]}"
        self.name, self.label = name, label
        self.summary = ""
        self.status: Literal["ok", "error", "skipped"] = "ok"

    def __enter__(self) -> _Step:
        self.t0 = time.perf_counter()
        self._span_cm = trace_span("node", self.name, label=self.label)
        self._span = self._span_cm.__enter__()
        _emit(StepStart(step_id=self.id, kind="node", name=self.name, label=self.label))
        return self

    def __exit__(self, exc_type: object, *exc: object) -> None:
        if self._span is not None:
            self._span.attrs["summary"] = self.summary
        self._span_cm.__exit__(exc_type, *exc)  # type: ignore[arg-type]
        _emit(
            StepEnd(
                step_id=self.id,
                status="error" if exc_type else self.status,
                duration_ms=(time.perf_counter() - self.t0) * 1000,
                summary=self.summary,
            )
        )


def _customer(state: AgentState) -> CustomerContext | None:
    raw = state.get("customer")
    return CustomerContext.model_validate(raw) if raw else None


def _last_user_text(state: AgentState) -> str:
    for m in reversed(state.get("messages", [])):
        if m["role"] == "user":
            return str(m.get("content") or "")
    return ""


def _drop_dangling_tool_calls(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove assistant tool-call messages whose tool results never arrived (e.g. a turn
    abandoned mid-way). The chat API rejects such histories outright."""
    answered = {m.get("tool_call_id") for m in messages if m["role"] == "tool"}
    out: list[dict[str, Any]] = []
    for m in messages:
        calls = m.get("tool_calls") or []
        if m["role"] == "assistant" and calls and not all(c["id"] in answered for c in calls):
            continue
        out.append(m)
    kept_ids = {c["id"] for m in out for c in (m.get("tool_calls") or [])}
    return [m for m in out if m["role"] != "tool" or m.get("tool_call_id") in kept_ids]


_API_MESSAGE_KEYS = {"role", "content", "tool_calls", "tool_call_id", "name"}


def _api_message(m: dict[str, Any]) -> dict[str, Any]:
    """Strip our own metadata (e.g. `modality`) — the Chat Completions API rejects unknown keys."""
    return {k: v for k, v in m.items() if k in _API_MESSAGE_KEYS}


def _trimmed_history(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Last N messages, never starting on an orphaned tool/assistant-tool-call message."""
    messages = _drop_dangling_tool_calls(messages)
    if len(messages) <= HISTORY_MESSAGES:
        return messages
    window = messages[-HISTORY_MESSAGES:]
    for i, m in enumerate(window):
        if m["role"] == "user":
            return window[i:]
    return window


def _tool_ctx(deps: AgentDeps, state: AgentState, session_id: str) -> ToolContext:
    return ToolContext(
        session_id=session_id,
        pool=deps.pool,
        retriever=deps.retriever,
        customer=_customer(state),
        emit=_emit,
        modality=state.get("modality", "text"),
    )


def _session_id(config: RunnableConfig) -> str:
    return str(config["configurable"]["thread_id"])


INTENT_TO_CATEGORY: dict[str, TicketCategory] = {
    "refund": "refund_approval",
    "billing": "billing",
    "account_change": "other",
    "troubleshooting": "technical",
    "policy_question": "other",
    "human_request": "other",
}


# ───────────────────────────── graph ─────────────────────────────


def build_graph(
    deps: AgentDeps, checkpointer: BaseCheckpointSaver[Any] | None = None
) -> CompiledStateGraph[Any, Any, Any, Any]:
    async def input_guard(state: AgentState) -> AgentState:
        text = _last_user_text(state).strip()
        if not text:
            return {"final": "I didn't catch that — could you type or say your question again?"}
        if len(text) > MAX_INPUT_CHARS:
            return {
                "final": (
                    "That message is a bit long for me to handle reliably. Could you "
                    "summarise the issue in a few sentences?"
                )
            }
        return {}

    async def classify(state: AgentState) -> AgentState:
        with _Step("classify", "Understanding request") as step:
            # The latest message is passed separately: with a flat list the classifier
            # sometimes judged an older, unanswered message instead (seen in live testing).
            history = [
                {"role": m["role"], "content": m["content"]}
                for m in state.get("messages", [])[-7:-1]
                if m["role"] in ("user", "assistant") and m.get("content")
            ]
            payload = {
                "latest_customer_message": _last_user_text(state),
                "earlier_conversation_for_context_only": history,
            }
            try:
                res = await deps.llm.complete(
                    purpose="classify",
                    messages=[
                        {"role": "system", "content": prompts.CLASSIFY_SYSTEM},
                        {"role": "user", "content": json.dumps(payload, default=str)},
                    ],
                    json_mode=True,
                    emit=_emit,
                )
                intent = IntentResult.model_validate_json(res.content)
            except Exception as exc:
                log.warning("classify.failed", error=str(exc))
                intent = IntentResult(
                    intent="policy_question",
                    confidence=0.5,
                    needs_knowledge_base=True,
                    reason="classifier unavailable — conservative default",
                )
            step.summary = f"{intent.intent} ({intent.confidence:.2f})"
        return {"intent": intent.model_dump()}

    async def out_of_scope(state: AgentState) -> AgentState:
        report = ConfidenceReport(
            retrieval=None,
            grounding=1.0,
            intent=float((state.get("intent") or {}).get("confidence", 0.0)),
            combined=0.0,
            decision="out_of_scope",
            explanation="Out of scope for Lumora support — declined instead of guessing.",
        )
        _emit(ConfidenceEvent(report=report))
        return {
            "confidence": report.model_dump(),
            "final": (
                "I can only help with Lumora Workspace — your account, billing, plans, policies "
                "and troubleshooting — so I can't answer that one reliably. Is there anything "
                "about Lumora I can help with? If you'd like, I can also connect you with a "
                "human."
            ),
        }

    async def agent(state: AgentState, config: RunnableConfig) -> AgentState:
        iterations = state.get("iterations", 0) + 1
        if iterations > MAX_ITERATIONS:
            return {"iterations": iterations, "escalation_reason": "tool loop limit reached"}
        customer = _customer(state)
        system = prompts.agent_system_prompt(
            customer, state.get("verification_failures", 0), state.get("modality", "text")
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            *(_api_message(m) for m in _trimmed_history(state.get("messages", []))),
        ]
        if note := state.get("regen_note"):
            messages.append({"role": "system", "content": note})

        with _Step("agent", "Thinking" if iterations == 1 else "Reviewing results") as step:
            res = await deps.llm.complete(
                purpose="agent",
                messages=messages,
                tools=deps.registry.openai_schemas(),
                on_token=lambda t: _emit(Token(delta=t)),
                emit=_emit,
            )
            step.summary = (
                "→ " + ", ".join(tc.name for tc in res.tool_calls)
                if res.tool_calls
                else "drafted reply"
            )

        if res.tool_calls:
            msg = {
                "role": "assistant",
                "content": res.content or None,
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.name, "arguments": tc.arguments},
                    }
                    for tc in res.tool_calls
                ],
            }
            return {"messages": [msg], "iterations": iterations, "draft": None}
        return {"iterations": iterations, "draft": res.content, "regen_note": None}

    def after_agent(state: AgentState) -> str:
        if state.get("escalation_reason"):
            return "escalate"
        last = state["messages"][-1] if state.get("messages") else {}
        if last.get("role") == "assistant" and last.get("tool_calls") and not state.get("draft"):
            return "tools"
        return "grounding"

    async def tools(state: AgentState, config: RunnableConfig) -> AgentState:
        sid = _session_id(config)
        ctx = _tool_ctx(deps, state, sid)
        last = state["messages"][-1]
        update: AgentState = {}
        new_messages: list[dict[str, Any]] = []
        tool_log = list(state.get("tool_log", []))
        retrieved = list(state.get("retrieved", []))
        retrieval_conf = state.get("retrieval_confidence")
        failures = state.get("verification_failures", 0)
        pending: dict[str, Any] | None = None

        for call in last.get("tool_calls", []):
            name = call["function"]["name"]
            try:
                raw = json.loads(call["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                raw = {}
            tool = deps.registry.get(name)

            if tool is not None and tool.requires_confirmation:
                try:
                    summary, note = await deps.registry.precheck(name, raw, ctx)
                except ToolError as err:
                    payload = err.to_payload()
                    new_messages.append(
                        {"role": "tool", "tool_call_id": call["id"], "content": json.dumps(payload)}
                    )
                    tool_log.append({"tool": name, "args": raw, "result": payload})
                    _emit(
                        StepStart(
                            step_id=f"pre_{call['id']}",
                            kind="tool",
                            name=name,
                            label=f"Checking policy for {tool.label.lower()}",
                        )
                    )
                    _emit(
                        StepEnd(
                            step_id=f"pre_{call['id']}",
                            status="error",
                            duration_ms=0,
                            summary=err.message,
                        )
                    )
                    continue
                proposed = ProposedAction(
                    tool_call_id=call["id"],
                    tool=name,
                    args=raw,
                    summary=summary,
                    policy_note=note,
                )
                _emit(ActionProposed(action=proposed))
                pending = proposed.model_dump()
                continue

            outcome = await deps.registry.execute(name, raw, ctx)
            new_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": outcome.as_message_content(),
                }
            )
            tool_log.append({"tool": name, "args": raw, "result": outcome.payload})

            if name == "verify_customer" and not outcome.ok:
                failures += 1
            if name == "search_policies":
                update["used_kb"] = True
                if outcome.ok:
                    retrieved.extend(outcome.state_update.get("retrieved", []))
                    rc = outcome.state_update.get("retrieval_confidence", 0.0)
                    retrieval_conf = max(retrieval_conf or 0.0, rc)
                elif retrieval_conf is None:
                    retrieval_conf = 0.0
            if "customer" in outcome.state_update:
                update["customer"] = outcome.state_update["customer"]
                ctx.customer = CustomerContext.model_validate(outcome.state_update["customer"])
                failures = 0
            if "escalation" in outcome.state_update:
                update["escalation"] = outcome.state_update["escalation"]
                _emit(
                    EscalationEvent(
                        ticket=Ticket.model_validate(update["escalation"]),
                        reason="Agent escalated within policy",
                    )
                )

        update.update(
            {
                "messages": new_messages,
                "tool_log": tool_log,
                "retrieved": retrieved,
                "retrieval_confidence": retrieval_conf,
                "verification_failures": failures,
                "pending": pending,
            }
        )
        if failures >= MAX_VERIFICATION_FAILURES and _customer(state) is None:
            update["escalation_reason"] = "identity verification failed 3 times"
        return update

    def after_tools(state: AgentState) -> str:
        if state.get("escalation_reason"):
            return "escalate"
        if state.get("pending"):
            return "confirm"
        return "agent"

    async def confirm(state: AgentState, config: RunnableConfig) -> AgentState:
        action = ProposedAction.model_validate(state["pending"])
        # NB: this node re-runs from the top when resumed, so it must not emit events
        # before interrupt(); the proposal was already announced by the tools node.
        decision = interrupt({"type": "confirm_action", "action": action.model_dump()})
        approved = bool(isinstance(decision, dict) and decision.get("approved"))

        if approved:
            ctx = _tool_ctx(deps, state, _session_id(config))
            outcome = await deps.registry.execute(action.tool, action.args, ctx)
            payload = outcome.payload
        else:
            payload = {
                "ok": False,
                "error": "declined_by_customer",
                "message": "The customer declined this action. Do not retry it.",
            }
        return {
            "messages": [
                {
                    "role": "tool",
                    "tool_call_id": action.tool_call_id,
                    "content": json.dumps(payload, default=str),
                }
            ],
            "tool_log": [
                *state.get("tool_log", []),
                {"tool": action.tool, "args": action.args, "result": payload},
            ],
            "pending": None,
        }

    async def grounding(state: AgentState) -> AgentState:
        draft = state.get("draft") or ""
        intent = IntentResult.model_validate(state["intent"])
        used_tools = bool(state.get("tool_log"))
        trivial = (
            intent.intent in ("smalltalk", "human_request") and not intent.needs_knowledge_base
        )

        with _Step("grounding", "Verifying answer against policy") as step:
            if trivial and not used_tools:
                supported, score, unsupported = True, 1.0, []
                step.status, step.summary = "skipped", "no factual claims expected"
            else:
                evidence = {
                    # What the customer said is evidence too (amounts, dates they stated).
                    "customer_messages": [
                        m["content"]
                        for m in state.get("messages", [])[-12:]
                        if m["role"] == "user" and m.get("content")
                    ],
                    "documentation": [
                        {"chunk_id": r["id"], "section": r["section_path"], "text": r["content"]}
                        for r in state.get("retrieved", [])
                    ],
                    "tool_results": state.get("tool_log", []),
                    "verified_customer": state.get("customer"),
                    "assistant_operating_rules": prompts.OPERATING_RULES,
                }
                try:
                    res = await deps.llm.complete(
                        purpose="judge",
                        messages=[
                            {"role": "system", "content": prompts.JUDGE_SYSTEM},
                            {"role": "user", "content": prompts.judge_user_prompt(draft, evidence)},
                        ],
                        json_mode=True,
                        emit=_emit,
                    )
                    # The judge only *labels*; the score is computed here, over factual
                    # statements only, so offers/courtesy text can never trigger escalation.
                    claims = json.loads(res.content).get("claims", [])
                    facts = [c for c in claims if c.get("kind", "fact") == "fact"]
                    unsupported = [str(c["claim"]) for c in facts if not c.get("supported")]
                    score = 1.0 if not facts else 1 - len(unsupported) / len(facts)
                    supported = not unsupported
                except Exception as exc:
                    log.warning("judge.failed", error=str(exc))
                    supported, score, unsupported = True, 0.5, []
                step.summary = (
                    "all claims supported" if supported else f"{len(unsupported)} unsupported"
                )

        # Retrieval confidence applies when the KB was searched. A turn grounded in tool
        # results (refund executed, invoices listed) is judged on grounding alone. A
        # policy question answered with no evidence at all scores 0 — that's the
        # "answered from memory" hallucination we want to catch.
        retrieval: float | None
        if state.get("used_kb"):
            retrieval = state.get("retrieval_confidence") or 0.0
        elif used_tools:
            retrieval = None
        else:
            retrieval = 0.0 if intent.needs_knowledge_base else None
        report = decide(
            retrieval=retrieval,
            grounding=score,
            intent=intent.confidence,
            supported=supported,
            unsupported_claims=unsupported,
        )
        _emit(ConfidenceEvent(report=report))

        if report.decision == "escalate" and state.get("regenerations", 0) < MAX_REGENERATIONS:
            note = (
                "Your previous draft was rejected by the grounding check. "
                + (f"Unsupported claims: {unsupported}. " if unsupported else "")
                + "Call search_policies if you have not, use ONLY facts from tool results and "
                "passages, and cite them. If the documentation does not cover it, say so and "
                "offer to escalate."
            )
            return {
                "confidence": report.model_dump(),
                "regen_note": note,
                "regenerations": state.get("regenerations", 0) + 1,
                "draft": None,
            }
        if report.decision == "escalate":
            return {"confidence": report.model_dump(), "escalation_reason": report.explanation}
        return {"confidence": report.model_dump()}

    def after_grounding(state: AgentState) -> str:
        if state.get("escalation_reason"):
            return "escalate"
        if state.get("regen_note"):
            return "agent"
        return "finalize"

    async def escalate(state: AgentState, config: RunnableConfig) -> AgentState:
        existing = state.get("escalation")
        reason = state.get("escalation_reason") or "low confidence"
        with _Step("escalate", "Escalating to a human") as step:
            if existing:
                ticket = Ticket.model_validate(existing)
            else:
                intent = (state.get("intent") or {}).get("intent", "other")
                security = "verification" in reason
                customer = _customer(state)
                category: TicketCategory = (
                    "security" if security else INTENT_TO_CATEGORY.get(intent, "other")
                )
                priority: TicketPriority = (
                    "high" if security or (customer and customer.tier == "enterprise") else "normal"
                )
                ctx = _tool_ctx(deps, state, _session_id(config))
                ticket = await create_ticket(
                    CreateTicketArgs(
                        category=category,
                        priority=priority,
                        summary=f"Customer asked: {_last_user_text(state)[:600]}",
                        attempted="AI agent attempted to answer; guardrail blocked the reply.",
                        reason=reason,
                    ),
                    ctx,
                    extra={
                        "confidence": state.get("confidence"),
                        "withheld_draft": state.get("draft"),
                    },
                )
                _emit(EscalationEvent(ticket=ticket, reason=reason))
            step.summary = f"{ticket.id} → {ticket.team}"

        final = (
            "I want to make sure you get an accurate answer, so I've passed this to our "
            f"{ticket.team} rather than guess. Your ticket is {ticket.id}; the first-response "
            f"target is {ticket.first_response_target}. Is there anything else I can help with "
            "in the meantime?"
        )
        if "verification" in reason:
            final = (
                "I wasn't able to verify the account details, so for your security I've stopped "
                f"here and opened ticket {ticket.id} with our {ticket.team} team. They'll follow "
                f"up within {ticket.first_response_target}."
            )
        return {"escalation": ticket.model_dump(), "final": final}

    async def finalize(state: AgentState) -> AgentState:
        content = state.get("final") or state.get("draft") or ""
        conf = state.get("confidence") or {}
        replaced = bool(state.get("final")) and bool(state.get("draft"))
        if not state.get("final") and conf.get("decision") == "answer_with_caveat":
            content += (
                "\n\nI'm not fully certain this covers your situation — if you'd like, I can "
                "have a member of our team confirm it."
            )
        _emit(FinalMessage(content=content, replaced_draft=replaced))
        return {"messages": [{"role": "assistant", "content": content}], "final": content}

    def route_after_guard(state: AgentState) -> str:
        return "finalize" if state.get("final") else "classify"

    def route_after_classify(state: AgentState) -> str:
        intent = state.get("intent") or {}
        if intent.get("intent") == "out_of_scope" and intent.get("confidence", 0) >= 0.7:
            return "out_of_scope"
        return "agent"

    g: StateGraph[AgentState] = StateGraph(AgentState)
    g.add_node("input_guard", input_guard)
    g.add_node("classify", classify)
    g.add_node("out_of_scope", out_of_scope)
    g.add_node("agent", agent)
    g.add_node("tools", tools)
    g.add_node("confirm", confirm)
    g.add_node("grounding", grounding)
    g.add_node("escalate", escalate)
    g.add_node("finalize", finalize)

    g.add_edge(START, "input_guard")
    g.add_conditional_edges("input_guard", route_after_guard, ["classify", "finalize"])
    g.add_conditional_edges("classify", route_after_classify, ["out_of_scope", "agent"])
    g.add_edge("out_of_scope", "finalize")
    g.add_conditional_edges("agent", after_agent, ["tools", "grounding", "escalate"])
    g.add_conditional_edges("tools", after_tools, ["agent", "confirm", "escalate"])
    g.add_edge("confirm", "agent")
    g.add_conditional_edges("grounding", after_grounding, ["agent", "finalize", "escalate"])
    g.add_edge("escalate", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)
