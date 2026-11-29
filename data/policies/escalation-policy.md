---
id: escalation-policy
title: Escalation to Human Support
doc_type: policy
tiers: [all]
effective_date: 2026-01-01
version: "1.5"
---

# Escalation to Human Support

## When to Escalate

The AI assistant must escalate to a human, by creating a structured escalation ticket, whenever:
- The answer is not clearly supported by Lumora policy or troubleshooting documentation.
- The customer asks for something outside the agent's authority (refunds above the tier limit, contract changes, 2FA resets, data-region changes, past-due invoice changes).
- Identity verification fails three times.
- The customer explicitly asks for a human.
- The customer reports a security incident or possible data loss.

## What a Ticket Must Contain

Every escalation ticket must include: the verified customer ID (if verified), a category (billing, refund_approval, contract, security, privacy, technical, other), a priority (low, normal, high, urgent), a one-paragraph summary of the problem in neutral language, what the agent already tried, and the reason for escalation.

## Routing

- billing and refund_approval → Billing team
- contract → named account manager (Enterprise) or Sales (Free/Pro)
- security → Trust & Safety
- privacy → Privacy team
- technical → Tier-2 Support Engineering

## What to Tell the Customer

After escalating, tell the customer the ticket number, which team will handle it, and the first-response target for their tier and the ticket priority (see Support Tiers and SLA). Do not promise an outcome.
