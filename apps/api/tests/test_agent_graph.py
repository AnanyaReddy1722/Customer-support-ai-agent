"""End-to-end agent scenarios: real Postgres + tools + LangGraph, scripted LLM.

Each test drives the graph exactly as the SSE endpoint will (AgentRuntime.stream) and
asserts on the emitted event stream and on database side effects.
Requires `docker compose up -d postgres`; skips otherwise.
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import pytest

from app.agent.runtime import AgentRuntime
from app.core.chaos import ChaosConfig, set_chaos
from app.llm.client import LLMUnavailable
from app.rag.embeddings import HashingEmbedder
from app.rag.retriever import HybridRetriever
from app.tools import build_registry
from tests.conftest import make_runtime
from tests.scripted_llm import ScriptedLLM, call, intent, say, verdict

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.usefixtures("fresh_data")]


async def run(rt: AgentRuntime, sid: str, **kw: Any) -> list[dict[str, Any]]:
    return [ev async for ev in rt.stream(sid, **kw)]


def of(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [e for e in events if e["type"] == kind]


def tool_steps(events: list[dict[str, Any]]) -> list[str]:
    return [e["name"] for e in of(events, "step_start") if e["kind"] == "tool"]


# ───────────────────────────── scenarios ─────────────────────────────


async def test_refund_happy_path_chains_tools_and_waits_for_confirmation(
    pool: asyncpg.Pool,
) -> None:
    llm = ScriptedLLM(
        classify=[intent("refund")],
        agent=[
            call("verify_customer", email="alice@demo.test", pin="4821"),
            call("search_policies", query="Pro monthly refund window limit"),
            call("get_billing_history"),
            call("issue_refund", invoice_id="inv_a_1003", amount_usd=40, reason="not used"),
            say("Done — I've refunded $40.00 on inv_a_1003 [ref:refund-policy::004]."),
        ],
        judge=[verdict(1.0)],
    )
    rt = make_runtime(pool, llm)
    sid = uuid.uuid4().hex

    first = await run(
        rt, sid, text="I'd like a refund for my last charge. alice@demo.test, PIN 4821"
    )
    assert tool_steps(first) == ["verify_customer", "search_policies", "get_billing_history"]
    assert of(first, "citation"), "retrieval should emit citations"
    [proposed] = of(first, "action_proposed")
    assert proposed["action"]["tool"] == "issue_refund"
    assert "Within policy" in proposed["action"]["policy_note"]
    assert of(first, "awaiting_confirmation")
    assert await pool.fetchval("SELECT count(*) FROM refunds") == 0, "no money moves pre-confirm"

    second = await run(rt, sid, confirm=True)
    assert tool_steps(second) == ["issue_refund"]
    assert of(second, "action_proposed") == [], "resume must not re-announce the proposal"
    assert await pool.fetchval("SELECT amount_usd FROM refunds WHERE invoice_id='inv_a_1003'") == 40
    assert await pool.fetchval("SELECT status FROM invoices WHERE id='inv_a_1003'") == "refunded"
    [conf] = of(second, "confidence")
    assert conf["report"]["decision"] == "answer"
    [final] = of(second, "final")
    assert "refunded $40.00" in final["content"] and not final["replaced_draft"]
    assert llm.remaining() == {}


async def test_typed_yes_confirms_pending_action(pool: asyncpg.Pool) -> None:
    llm = ScriptedLLM(
        classify=[intent("account_change")],
        agent=[
            call("verify_customer", email="erin@demo.test", pin="3359"),
            call("update_account_field", field="notification_preference", value="sms"),
            say("Your notification preference is now SMS."),
        ],
        judge=[verdict(1.0)],
    )
    rt = make_runtime(pool, llm)
    sid = uuid.uuid4().hex
    await run(rt, sid, text="Switch my notifications to SMS. erin@demo.test 3359")
    events = await run(rt, sid, text="yes please")
    assert tool_steps(events) == ["update_account_field"]
    assert (
        await pool.fetchval("SELECT notification_preference FROM customers WHERE id='cus_erin'")
        == "sms"
    )
    assert await pool.fetchval("SELECT count(*) FROM account_audit_log") == 1


async def test_declined_action_is_not_executed(pool: asyncpg.Pool) -> None:
    llm = ScriptedLLM(
        classify=[intent("refund")],
        agent=[
            call("verify_customer", email="alice@demo.test", pin="4821"),
            call("issue_refund", invoice_id="inv_a_1003", amount_usd=40, reason="changed mind"),
            say("No problem — I haven't issued the refund."),
        ],
        judge=[verdict(1.0)],
    )
    rt = make_runtime(pool, llm)
    sid = uuid.uuid4().hex
    await run(rt, sid, text="refund please, alice@demo.test 4821")
    await run(rt, sid, confirm=False)
    assert await pool.fetchval("SELECT count(*) FROM refunds") == 0


async def test_over_limit_refund_is_blocked_in_code_and_escalated(pool: asyncpg.Pool) -> None:
    llm = ScriptedLLM(
        classify=[intent("refund")],
        agent=[
            call("verify_customer", email="dave@demo.test", pin="6610"),
            call("get_billing_history"),
            call("issue_refund", invoice_id="inv_d_4001", amount_usd=288, reason="cancelled"),
            call(
                "create_escalation_ticket",
                category="refund_approval",
                priority="normal",
                summary="Pro annual refund of $288 requested after cancellation.",
                reason="Above $100 support limit",
            ),
            say("That's above what I can approve, so I've opened a ticket with Billing."),
        ],
        judge=[verdict(1.0)],
    )
    rt = make_runtime(pool, llm)
    events = await run(rt, uuid.uuid4().hex, text="Refund my $288 annual plan. dave@demo.test 6610")

    assert not of(events, "awaiting_confirmation"), "over-limit refunds never reach confirmation"
    # the policy precheck result the model saw
    agent_msgs = llm.calls[-2][1] if llm.calls[-1][0] == "judge" else llm.calls[-1][1]
    tool_payloads = [m["content"] for m in agent_msgs if m["role"] == "tool"]
    assert any("exceeds_agent_limit" in p and "refund_approval" in p for p in tool_payloads)
    [esc] = of(events, "escalation")
    assert esc["ticket"]["category"] == "refund_approval"
    assert await pool.fetchval("SELECT count(*) FROM refunds") == 0
    assert await pool.fetchval("SELECT category FROM tickets") == "refund_approval"


async def test_ungrounded_answer_is_regenerated_then_escalated(pool: asyncpg.Pool) -> None:
    hallucination = "Pro customers can get refunds for up to 90 days, no questions asked."
    llm = ScriptedLLM(
        classify=[intent("policy_question", 0.9)],
        agent=[say(hallucination), say(hallucination)],
        judge=[verdict(0.0, [hallucination]), verdict(0.0, [hallucination])],
    )
    rt = make_runtime(pool, llm)
    events = await run(rt, uuid.uuid4().hex, text="How long do Pro refunds last?")

    reports = [e["report"] for e in of(events, "confidence")]
    assert [r["decision"] for r in reports] == ["escalate", "escalate"]
    assert reports[0]["retrieval"] == 0.0, "KB question answered without searching scores 0"
    regen_prompt = [m for p, msgs in llm.calls if p == "agent" for m in msgs][-1]
    assert "rejected by the grounding check" in regen_prompt["content"]
    [final] = of(events, "final")
    assert final["replaced_draft"] is True
    assert "TCK-" in final["content"] and "90 days" not in final["content"]
    payload = await pool.fetchval("SELECT payload FROM tickets")
    assert "90 days" in payload, "withheld draft is attached for the human reviewer"


async def test_out_of_scope_is_declined_without_calling_agent(pool: asyncpg.Pool) -> None:
    llm = ScriptedLLM(classify=[intent("out_of_scope", 0.97, needs_kb=False)])
    rt = make_runtime(pool, llm)
    events = await run(rt, uuid.uuid4().hex, text="What's the weather in Paris tomorrow?")
    assert [p for p, _ in llm.calls] == ["classify"]
    assert "only help with Lumora" in of(events, "final")[0]["content"]
    assert await pool.fetchval("SELECT count(*) FROM tickets") == 0, "no ticket spam for OOS"


async def test_three_failed_verifications_escalate_to_security(pool: asyncpg.Pool) -> None:
    bad = [
        call("verify_customer", email="alice@demo.test", pin=p) for p in ("0000", "1111", "2222")
    ]
    llm = ScriptedLLM(classify=[intent("refund")], agent=bad)
    rt = make_runtime(pool, llm)
    events = await run(rt, uuid.uuid4().hex, text="refund me")
    [esc] = of(events, "escalation")
    assert esc["ticket"]["category"] == "security" and esc["ticket"]["priority"] == "high"
    assert "verify" in of(events, "final")[0]["content"]


async def test_action_tools_refuse_unverified_users(pool: asyncpg.Pool) -> None:
    llm = ScriptedLLM(
        classify=[intent("refund")],
        agent=[
            call("issue_refund", invoice_id="inv_a_1003", amount_usd=40, reason="not needed"),
            say("Could you share your account email and 4-digit support PIN first?"),
        ],
        judge=[verdict(1.0)],
    )
    rt = make_runtime(pool, llm)
    events = await run(rt, uuid.uuid4().hex, text="refund inv_a_1003")
    assert not of(events, "awaiting_confirmation")
    tool_msgs = [m for m in llm.calls[-2][1] if m["role"] == "tool"]
    assert "identity_not_verified" in tool_msgs[0]["content"]


async def test_tool_failure_retries_then_recovers(pool: asyncpg.Pool) -> None:
    set_chaos(ChaosConfig(fail_tools={"get_billing_history": "once"}))
    llm = ScriptedLLM(
        classify=[intent("billing")],
        agent=[
            call("verify_customer", email="alice@demo.test", pin="4821"),
            call("get_billing_history"),
            say("Your latest invoice is inv_a_1003 for $40.00."),
        ],
        judge=[verdict(1.0)],
    )
    events = await run(make_runtime(pool, llm), uuid.uuid4().hex, text="show my invoices")
    statuses = [e["status"] for e in of(events, "step_end") if "attempt" in e]
    assert "retrying" in statuses
    billing_end = [e for e in of(events, "step_end") if e["summary"].startswith("Found")]
    assert billing_end and billing_end[0]["attempt"] == 2


async def test_hard_tool_failure_is_reported_to_agent_not_crash(pool: asyncpg.Pool) -> None:
    set_chaos(ChaosConfig(fail_tools={"search_policies": "always"}))
    llm = ScriptedLLM(
        classify=[intent("policy_question", 0.9)],
        agent=[
            call("search_policies", query="data retention"),
            say("I can't reach our documentation right now, so I'll get a colleague to confirm."),
        ],
        judge=[verdict(1.0)],
    )
    events = await run(make_runtime(pool, llm), uuid.uuid4().hex, text="How long is data kept?")
    tool_msgs = [m for m in llm.calls[-2][1] if m["role"] == "tool"]
    assert "upstream_unavailable" in tool_msgs[0]["content"]
    assert of(events, "final")


async def test_llm_outage_is_retryable_from_checkpoint(pool: asyncpg.Pool) -> None:
    llm = ScriptedLLM(
        classify=[intent("billing")],
        agent=[
            call("verify_customer", email="alice@demo.test", pin="4821"),
            LLMUnavailable("rate_limited", "provider down", True),
            say("You're on the Pro plan, Alice."),
        ],
        judge=[verdict(1.0)],
    )
    rt = make_runtime(pool, llm)
    sid = uuid.uuid4().hex
    failed = await run(rt, sid, text="what plan am I on? alice@demo.test 4821")
    [err] = of(failed, "error")
    assert err["retryable"] and err["code"] == "rate_limited"

    resumed = await run(rt, sid, retry=True)
    assert tool_steps(resumed) == [], "retry must not re-run tools that already succeeded"
    assert "Pro plan" in of(resumed, "final")[0]["content"]


async def test_memory_persists_across_turns(pool: asyncpg.Pool) -> None:
    llm = ScriptedLLM(
        classify=[intent("smalltalk", needs_kb=False), intent("billing")],
        agent=[
            call("verify_customer", email="alice@demo.test", pin="4821"),
            say("Thanks Alice, you're verified."),
            call("get_billing_history"),
            say("Your latest invoice is inv_a_1003."),
        ],
        judge=[verdict(1.0), verdict(1.0)],
    )
    rt = make_runtime(pool, llm)
    sid = uuid.uuid4().hex
    await run(rt, sid, text="hi, alice@demo.test pin 4821")
    events = await run(rt, sid, text="what's my latest invoice?")
    assert tool_steps(events) == ["get_billing_history"], "no re-verification on turn 2"
    system_prompt = next(msgs for p, msgs in reversed(llm.calls) if p == "agent")[0]["content"]
    assert "VERIFIED — Alice Moreno" in system_prompt
    history_roles = [
        m["role"] for m in next(msgs for p, msgs in reversed(llm.calls) if p == "agent")
    ]
    assert history_roles.count("user") == 2


async def test_tool_grounded_turn_is_not_penalised_for_skipping_kb(pool: asyncpg.Pool) -> None:
    """Found in live testing: a refund answered purely from tool results got a caveat."""
    llm = ScriptedLLM(
        classify=[intent("billing", 0.9, needs_kb=True)],
        agent=[
            call("verify_customer", email="alice@demo.test", pin="4821"),
            call("get_billing_history"),
            say("Your latest invoice is inv_a_1003 for $40.00."),
        ],
        judge=[verdict(1.0)],
    )
    events = await run(
        make_runtime(pool, llm), uuid.uuid4().hex, text="latest invoice? alice@demo.test 4821"
    )
    [conf] = of(events, "confidence")
    assert conf["report"]["retrieval"] is None
    assert conf["report"]["decision"] == "answer"
    assert "not fully certain" not in of(events, "final")[0]["content"]


async def test_billing_history_states_refund_eligibility(pool: asyncpg.Pool) -> None:
    """Found in live testing: the agent read 'refundable_remaining' as 'eligible'."""
    from app.agent.schemas import CustomerContext
    from app.tools.base import ToolContext

    registry = build_registry()

    async def check(email: str, pin: str) -> dict[str, Any]:
        ctx = ToolContext(
            session_id="t", pool=pool, retriever=HybridRetriever(pool, HashingEmbedder())
        )
        verified = await registry.execute("verify_customer", {"email": email, "pin": pin}, ctx)
        ctx.customer = CustomerContext.model_validate(verified.state_update["customer"])
        out = await registry.execute("get_billing_history", {}, ctx)
        return out.payload["invoices"][0]

    bob = await check("bob@demo.test", "1177")
    assert bob["refund_check"]["self_service_refund_allowed"] is False
    assert "7 days" in bob["refund_check"]["reason"]
    assert "refundable_remaining_usd" not in bob, "misleading field name must not come back"

    alice = await check("alice@demo.test", "4821")
    assert alice["refund_check"]["self_service_refund_allowed"] is True
