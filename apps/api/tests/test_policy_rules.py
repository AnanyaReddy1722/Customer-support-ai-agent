from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.tools.policy_rules import (
    InvoiceView,
    evaluate_refund,
    first_response_target,
    route_ticket,
)

TODAY = date(2026, 6, 1)


def inv(days_ago: int, amount: str = "40.00", **kw: object) -> InvoiceView:
    base: dict[str, object] = dict(
        id="inv_1",
        amount_usd=Decimal(amount),
        refunded_usd=Decimal("0"),
        status="paid",
        description="Pro plan monthly",
        issued_on=TODAY - timedelta(days=days_ago),
    )
    base.update(kw)
    return InvoiceView(**base)  # type: ignore[arg-type]


def decide(
    tier: str, amount: str, invoice: InvoiceView, status: str = "active", cycle: str = "monthly"
):  # type: ignore[no-untyped-def]
    return evaluate_refund(
        tier=tier,  # type: ignore[arg-type]
        contract_status=status,
        billing_cycle=cycle,
        invoice=invoice,
        amount=Decimal(amount),
        today=TODAY,
    )


def test_pro_happy_path_within_window_and_limit() -> None:
    d = decide("pro", "40", inv(12))
    assert d.allowed and d.code == "within_policy"


@pytest.mark.parametrize(
    ("tier", "days", "amount", "code", "escalate"),
    [
        ("pro", 31, "40", "outside_window", "refund_approval"),
        ("pro", 10, "150", "exceeds_agent_limit", "refund_approval"),
        ("enterprise", 44, "500", "within_policy", None),
        ("enterprise", 10, "501", "exceeds_agent_limit", "refund_approval"),
        ("enterprise", 46, "100", "outside_window", "refund_approval"),
        ("free", 8, "9", "outside_window", None),
        ("free", 3, "9", "within_policy", None),
    ],
)
def test_tier_windows_and_limits(
    tier: str, days: int, amount: str, code: str, escalate: str | None
) -> None:
    d = decide(tier, amount, inv(days, amount="1000"))
    assert d.code == code
    assert d.escalate_to == escalate
    assert d.allowed == (code == "within_policy")


def test_past_due_blocks_everything_and_routes_to_billing() -> None:
    d = decide("enterprise", "10", inv(5), status="past_due")
    assert not d.allowed and d.code == "account_past_due" and d.escalate_to == "billing"


def test_cannot_exceed_invoice_amount() -> None:
    d = decide("pro", "300", inv(15, amount="288.00"), status="cancelled", cycle="annual")
    assert d.code == "exceeds_invoice"


def test_cancelled_annual_within_window_still_capped_by_agent_limit() -> None:
    d = decide("pro", "288", inv(15, amount="288.00"), status="cancelled", cycle="annual")
    assert d.code == "exceeds_agent_limit" and d.escalate_to == "refund_approval"


def test_cancelled_monthly_not_refundable() -> None:
    assert decide("pro", "40", inv(5), status="cancelled").code == "cancelled_monthly"


def test_one_refund_per_invoice() -> None:
    d = decide("pro", "10", inv(5, refunded_usd=Decimal("5"), status="partially_refunded"))
    assert d.code == "already_refunded"


def test_open_invoice_cannot_be_refunded() -> None:
    assert decide("pro", "10", inv(5, status="open")).code == "invoice_unpaid"


def test_enterprise_annual_contract_fee_goes_to_account_manager() -> None:
    d = decide(
        "enterprise", "100", inv(5, amount="7200", description="Enterprise annual, 55 seats")
    )
    assert d.code == "msa_governed" and d.escalate_to == "contract"


def test_routing_and_sla_targets_match_docs() -> None:
    assert (
        route_ticket("contract", "enterprise", has_account_manager=True) == "Named account manager"
    )
    assert route_ticket("contract", "pro", has_account_manager=False) == "Sales"
    assert route_ticket("security", None, False) == "Trust & Safety"
    assert first_response_target("enterprise", "urgent") == "1 hour, 24/7"
    assert first_response_target("pro", "normal") == "1 business day"
    assert "5 business days" in first_response_target(None, "urgent")
