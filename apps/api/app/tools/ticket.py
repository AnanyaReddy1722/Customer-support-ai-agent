"""Structured escalation ticket tool (also used directly by the guardrail escalate node)."""

from __future__ import annotations

import asyncio
import json
import secrets

from pydantic import BaseModel, Field

from app.agent.schemas import Ticket, TicketCategory, TicketPriority
from app.tools.base import Tool, ToolContext, ToolResult
from app.tools.policy_rules import first_response_target, route_ticket


class CreateTicketArgs(BaseModel):
    category: TicketCategory
    priority: TicketPriority
    summary: str = Field(
        min_length=10, max_length=1000, description="Neutral one-paragraph problem summary."
    )
    attempted: str = Field(default="", max_length=1000, description="What support already tried.")
    reason: str = Field(min_length=3, max_length=300, description="Why a human is needed.")


class CreateEscalationTicket(Tool[CreateTicketArgs]):
    name = "create_escalation_ticket"
    label = "Creating escalation ticket"
    description = (
        "Escalate to a human team with a structured ticket. Use when the request is outside "
        "support's authority (refund above limit, contract changes, 2FA resets, past-due "
        "invoices), documentation does not cover the question, verification failed 3 times, "
        "or the customer asks for a human. Returns ticket id, owning team and first-response "
        "target to tell the customer."
    )
    args_model = CreateTicketArgs
    read_only = False  # creates a record → never auto-retried (avoids duplicate tickets)

    async def run(self, args: CreateTicketArgs, ctx: ToolContext) -> ToolResult:
        ticket = await create_ticket(args, ctx)
        return ToolResult(
            data=ticket.model_dump(),
            summary=f"{ticket.id} → {ticket.team} ({ticket.priority})",
            state_update={"escalation": ticket.model_dump()},
        )


async def create_ticket(
    args: CreateTicketArgs, ctx: ToolContext, extra: dict[str, object] | None = None
) -> Ticket:
    customer = ctx.customer
    tier = customer.tier if customer else None
    team = route_ticket(args.category, tier, bool(customer and customer.account_manager))
    ticket = Ticket(
        id=f"TCK-{secrets.token_hex(3).upper()}",
        category=args.category,
        priority=args.priority,
        team=team
        if team != "Named account manager" or not customer
        else f"{customer.account_manager} (account manager)",
        first_response_target=first_response_target(tier, args.priority),
        summary=args.summary,
    )
    await asyncio.sleep(0.2)
    payload = {
        "attempted": args.attempted,
        "reason": args.reason,
        "modality": ctx.modality,
        **(extra or {}),
    }
    await ctx.pool.execute(
        "INSERT INTO tickets (id, customer_id, session_id, category, priority, summary, payload) "
        "VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb)",
        ticket.id,
        customer.customer_id if customer else None,
        ctx.session_id,
        ticket.category,
        ticket.priority,
        ticket.summary,
        json.dumps(payload, default=str),
    )
    return ticket
