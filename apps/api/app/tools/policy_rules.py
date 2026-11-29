"""Business rules enforced in code — the source of truth for what the agent may *do*.

Mirrors data/policies/refund-policy.md, escalation-policy.md, support-sla.md and
account-security.md. The LLM reads the docs to *explain* policy; these functions
decide whether an action is actually allowed. If they disagree, code wins.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.agent.schemas import TicketCategory, TicketPriority
from app.rag.models import Tier


@dataclass(frozen=True)
class RefundLimits:
    window_days: int
    agent_max_usd: Decimal  # above this → approval ticket


REFUND_LIMITS: dict[Tier, RefundLimits] = {
    "free": RefundLimits(window_days=7, agent_max_usd=Decimal("29.00")),  # add-ons only
    "pro": RefundLimits(window_days=30, agent_max_usd=Decimal("100.00")),
    "enterprise": RefundLimits(window_days=45, agent_max_usd=Decimal("500.00")),
}


@dataclass(frozen=True)
class InvoiceView:
    id: str
    amount_usd: Decimal
    refunded_usd: Decimal
    status: str
    description: str
    issued_on: date


@dataclass(frozen=True)
class RefundDecision:
    allowed: bool
    code: str
    message: str
    escalate_to: TicketCategory | None = None
    limit_usd: Decimal | None = None


def evaluate_refund(
    *,
    tier: Tier,
    contract_status: str,
    billing_cycle: str,
    invoice: InvoiceView,
    amount: Decimal,
    today: date,
) -> RefundDecision:
    limits = REFUND_LIMITS[tier]
    age_days = (today - invoice.issued_on).days
    remaining = invoice.amount_usd - invoice.refunded_usd

    if amount <= 0:
        return RefundDecision(False, "invalid_amount", "Refund amount must be positive.")
    if contract_status == "past_due":
        return RefundDecision(
            False,
            "account_past_due",
            "Refunds cannot be issued while the account is past due; Billing must reconcile "
            "the balance first.",
            escalate_to="billing",
        )
    if invoice.status == "open":
        return RefundDecision(
            False,
            "invoice_unpaid",
            "This invoice is unpaid, so it cannot be refunded — only voided by Billing.",
            escalate_to="billing",
        )
    if invoice.refunded_usd > 0 or invoice.status in ("refunded", "partially_refunded"):
        return RefundDecision(
            False,
            "already_refunded",
            "A refund was already issued on this invoice; a second refund needs Billing review.",
            escalate_to="refund_approval",
        )
    if tier == "enterprise" and invoice.description.lower().startswith("enterprise annual"):
        return RefundDecision(
            False,
            "msa_governed",
            "Enterprise annual contract fees are governed by the MSA and can only be handled "
            "by the account manager.",
            escalate_to="contract",
        )
    if contract_status == "cancelled" and billing_cycle == "monthly":
        return RefundDecision(
            False,
            "cancelled_monthly",
            "Monthly plans are not refunded after cancellation.",
        )
    if age_days > limits.window_days:
        return RefundDecision(
            False,
            "outside_window",
            f"The invoice is {age_days} days old; the {tier.title()} refund window is "
            f"{limits.window_days} days.",
            escalate_to=None if tier == "free" else "refund_approval",
            limit_usd=limits.agent_max_usd,
        )
    if amount > remaining:
        return RefundDecision(
            False,
            "exceeds_invoice",
            f"The requested ${amount} exceeds the refundable amount on this invoice "
            f"(${remaining}).",
            limit_usd=remaining,
        )
    if amount > limits.agent_max_usd:
        return RefundDecision(
            False,
            "exceeds_agent_limit",
            f"${amount} is above the ${limits.agent_max_usd} support limit for the "
            f"{tier.title()} tier, so it needs manager approval.",
            escalate_to="refund_approval",
            limit_usd=limits.agent_max_usd,
        )
    return RefundDecision(
        True,
        "within_policy",
        f"Within policy: {tier.title()} tier, {age_days} days since invoice "
        f"(window {limits.window_days}), limit ${limits.agent_max_usd}.",
        limit_usd=limits.agent_max_usd,
    )


# ───────────────────────── Escalation routing & SLA ─────────────────────────

ROUTING: dict[TicketCategory, str] = {
    "billing": "Billing team",
    "refund_approval": "Billing team",
    "contract": "Account management",
    "security": "Trust & Safety",
    "privacy": "Privacy team",
    "technical": "Tier-2 Support Engineering",
    "other": "Customer Support",
}

FIRST_RESPONSE: dict[Tier, dict[TicketPriority, str]] = {
    "free": {
        p: "best effort, typically within 5 business days"
        for p in ("low", "normal", "high", "urgent")
    },
    "pro": {
        "urgent": "4 business hours",
        "high": "8 business hours",
        "normal": "1 business day",
        "low": "3 business days",
    },
    "enterprise": {
        "urgent": "1 hour, 24/7",
        "high": "4 hours",
        "normal": "1 business day",
        "low": "2 business days",
    },
}


def route_ticket(category: TicketCategory, tier: Tier | None, has_account_manager: bool) -> str:
    if category == "contract":
        return "Named account manager" if has_account_manager else "Sales"
    return ROUTING[category]


def first_response_target(tier: Tier | None, priority: TicketPriority) -> str:
    return FIRST_RESPONSE[tier or "free"][priority]


# ───────────────────────── Account updates ─────────────────────────

UPDATABLE_FIELDS: dict[str, str] = {
    # field name exposed to the agent → DB column
    "notification_preference": "notification_preference",
    "billing_contact_email": "billing_contact_email",
    "display_name": "full_name",
}
NOTIFICATION_VALUES = {"email", "sms", "none"}
MAX_VERIFICATION_FAILURES = 3
