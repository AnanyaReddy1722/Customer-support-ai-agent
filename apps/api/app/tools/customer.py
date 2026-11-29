"""Identity verification and billing history tools."""

from __future__ import annotations

import asyncio
import hmac
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.agent.schemas import CustomerContext
from app.tools.base import Tool, ToolContext, ToolError, ToolResult, require_customer
from app.tools.policy_rules import InvoiceView, evaluate_refund

MOCK_LATENCY_S = 0.25  # makes step indicators visible; real CRMs are slower


class VerifyCustomerArgs(BaseModel):
    email: str = Field(
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
        max_length=254,
        description="The account email address the customer states.",
    )
    pin: str = Field(pattern=r"^\d{4}$", description="The 4-digit support PIN the customer states.")


class VerifyCustomer(Tool[VerifyCustomerArgs]):
    name = "verify_customer"
    label = "Verifying identity & account tier"
    description = (
        "Verify the customer's identity using their account email AND 4-digit support PIN. "
        "Returns tier, contract status and billing cycle. Required before discussing account "
        "details or taking any action. Never guess or reuse a PIN."
    )
    args_model = VerifyCustomerArgs

    async def run(self, args: VerifyCustomerArgs, ctx: ToolContext) -> ToolResult:
        await asyncio.sleep(MOCK_LATENCY_S)
        row = await ctx.pool.fetchrow(
            "SELECT * FROM customers WHERE lower(email) = lower($1)", str(args.email)
        )
        # Constant-time compare; identical error whether the email or the PIN is wrong,
        # so the tool can't be used to discover which emails have accounts.
        expected = row["verification_pin"] if row else "0000"
        if row is None or not hmac.compare_digest(expected, args.pin):
            raise ToolError(
                "verification_failed",
                "The email and PIN combination could not be verified.",
            )
        customer = CustomerContext(
            customer_id=row["id"],
            full_name=row["full_name"],
            email=row["email"],
            company=row["company"],
            tier=row["tier"],
            contract_status=row["contract_status"],
            billing_cycle=row["billing_cycle"],
            contract_end=row["contract_end"],
            seats=row["seats"],
            account_manager=row["account_manager"],
        )
        return ToolResult(
            data={"customer": customer.model_dump(mode="json")},
            summary=(
                f"Verified {customer.full_name} · {customer.tier.title()} · "
                f"{customer.contract_status.replace('_', ' ')}"
            ),
            state_update={"customer": customer.model_dump(mode="json")},
        )


class BillingHistoryArgs(BaseModel):
    limit: int = Field(default=5, ge=1, le=12, description="Most recent invoices to return.")
    status: Literal["any", "paid", "open"] = "any"


class GetBillingHistory(Tool[BillingHistoryArgs]):
    name = "get_billing_history"
    label = "Retrieving billing history"
    description = (
        "List the verified customer's most recent invoices with amount, status, issue date, "
        "and a refund_check stating whether a self-service refund of the outstanding amount "
        "is allowed under policy (and why not, if not). Use it to identify the invoice a "
        "refund request refers to, and trust refund_check over your own reading of policy."
    )
    args_model = BillingHistoryArgs
    requires_verified = True

    async def run(self, args: BillingHistoryArgs, ctx: ToolContext) -> ToolResult:
        customer = require_customer(ctx)
        await asyncio.sleep(MOCK_LATENCY_S)
        rows = await ctx.pool.fetch(
            """
            SELECT id, amount_usd, refunded_usd, description, status, issued_on
            FROM invoices
            WHERE customer_id = $1 AND ($2 = 'any' OR status = $2)
            ORDER BY issued_on DESC LIMIT $3
            """,
            customer.customer_id,
            args.status,
            args.limit,
        )
        today = date.today()
        contract_status = await ctx.pool.fetchval(
            "SELECT contract_status FROM customers WHERE id = $1", customer.customer_id
        )
        invoices = []
        for r in rows:
            outstanding = r["amount_usd"] - r["refunded_usd"]
            view = InvoiceView(
                id=r["id"],
                amount_usd=r["amount_usd"],
                refunded_usd=r["refunded_usd"],
                status=r["status"],
                description=r["description"],
                issued_on=r["issued_on"],
            )
            # Same rules that gate issue_refund, so the agent never has to infer
            # eligibility from raw numbers (live testing showed it would get this wrong).
            check = evaluate_refund(
                tier=customer.tier,
                contract_status=contract_status,
                billing_cycle=customer.billing_cycle,
                invoice=view,
                amount=outstanding if outstanding > 0 else r["amount_usd"],
                today=today,
            )
            invoices.append(
                {
                    "invoice_id": r["id"],
                    "description": r["description"],
                    "amount_usd": float(r["amount_usd"]),
                    "already_refunded_usd": float(r["refunded_usd"]),
                    "not_yet_refunded_usd": float(outstanding),
                    "status": r["status"],
                    "issued_on": r["issued_on"].isoformat(),
                    "days_since_issue": (today - r["issued_on"]).days,
                    "refund_check": {
                        "self_service_refund_allowed": check.allowed,
                        "reason": check.message,
                        "requires_escalation": check.escalate_to,
                    },
                }
            )
        return ToolResult(data={"invoices": invoices}, summary=f"Found {len(invoices)} invoices")
