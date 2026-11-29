"""Mock refund tool — policy limits enforced in code, idempotent, confirmation-gated."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolContext, ToolError, ToolResult, require_customer
from app.tools.policy_rules import InvoiceView, RefundDecision, evaluate_refund


class IssueRefundArgs(BaseModel):
    invoice_id: str = Field(description="Invoice to refund, from get_billing_history.")
    amount_usd: float = Field(gt=0, le=100_000, description="Refund amount in USD.")

    @property
    def amount(self) -> Decimal:
        return Decimal(f"{self.amount_usd:.2f}")

    reason: str = Field(min_length=3, max_length=300, description="Customer's stated reason.")


class IssueRefund(Tool[IssueRefundArgs]):
    name = "issue_refund"
    label = "Issuing refund"
    description = (
        "Issue a refund against one of the verified customer's paid invoices. Tier limits, "
        "refund windows, past-due and already-refunded rules are enforced by the system; if "
        "the request is outside support's authority the result says which escalation is "
        "required. The customer is asked to confirm before money moves."
    )
    args_model = IssueRefundArgs
    read_only = False
    requires_verified = True
    requires_confirmation = True

    async def _decide(
        self, args: IssueRefundArgs, ctx: ToolContext
    ) -> tuple[RefundDecision, InvoiceView]:
        customer = require_customer(ctx)
        row = await ctx.pool.fetchrow(
            "SELECT * FROM invoices WHERE id = $1 AND customer_id = $2",
            args.invoice_id,
            customer.customer_id,
        )
        if row is None:
            raise ToolError("invoice_not_found", f"No invoice {args.invoice_id} on this account.")
        invoice = InvoiceView(
            id=row["id"],
            amount_usd=row["amount_usd"],
            refunded_usd=row["refunded_usd"],
            status=row["status"],
            description=row["description"],
            issued_on=row["issued_on"],
        )
        # Contract status is re-read from the DB, not trusted from the session snapshot.
        status = await ctx.pool.fetchval(
            "SELECT contract_status FROM customers WHERE id = $1", customer.customer_id
        )
        decision = evaluate_refund(
            tier=customer.tier,
            contract_status=status,
            billing_cycle=customer.billing_cycle,
            invoice=invoice,
            amount=args.amount,
            today=date.today(),
        )
        return decision, invoice

    async def precheck(self, args: IssueRefundArgs, ctx: ToolContext) -> tuple[str, str]:
        decision, invoice = await self._decide(args, ctx)
        if not decision.allowed:
            raise ToolError(decision.code, decision.message, escalate_to=decision.escalate_to)
        return (
            f"Refund ${args.amount} on {invoice.id} ({invoice.description}) to the "
            f"original payment method",
            decision.message,
        )

    async def run(self, args: IssueRefundArgs, ctx: ToolContext) -> ToolResult:
        customer = require_customer(ctx)
        await asyncio.sleep(0.4)
        decision, invoice = await self._decide(args, ctx)  # re-validate at execution time
        if not decision.allowed:
            raise ToolError(decision.code, decision.message, escalate_to=decision.escalate_to)

        key = hashlib.sha256(
            f"{customer.customer_id}:{invoice.id}:{args.amount}".encode()
        ).hexdigest()[:32]
        refund_id = "rf_" + key[:10]
        async with ctx.pool.acquire() as conn, conn.transaction():
            inserted = await conn.fetchval(
                """
                INSERT INTO refunds (id, idempotency_key, customer_id, invoice_id, amount_usd,
                                     reason, session_id)
                VALUES ($1,$2,$3,$4,$5,$6,$7)
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING id
                """,
                refund_id,
                key,
                customer.customer_id,
                invoice.id,
                args.amount,
                args.reason,
                ctx.session_id,
            )
            if inserted:
                fully = args.amount >= invoice.amount_usd
                await conn.execute(
                    "UPDATE invoices SET refunded_usd = refunded_usd + $2, status = $3 "
                    "WHERE id = $1",
                    invoice.id,
                    args.amount,
                    "refunded" if fully else "partially_refunded",
                )
        return ToolResult(
            data={
                "refund_id": refund_id,
                "invoice_id": invoice.id,
                "amount_usd": float(args.amount),
                "duplicate_request": not inserted,
                "payout": "original payment method; cards 5-10 business days",
            },
            summary=f"Refunded ${args.amount} on {invoice.id} ({refund_id})",
        )
