"""Allow-listed account field updates with an audit trail."""

from __future__ import annotations

import asyncio
from typing import Literal

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolContext, ToolError, ToolResult, require_customer
from app.tools.policy_rules import NOTIFICATION_VALUES, UPDATABLE_FIELDS


class UpdateAccountArgs(BaseModel):
    field: Literal["notification_preference", "billing_contact_email", "display_name"]
    value: str = Field(min_length=1, max_length=200)


def _validate(field: str, value: str) -> str:
    v = value.strip()
    if field == "notification_preference":
        v = v.lower()
        if v not in NOTIFICATION_VALUES:
            raise ToolError("invalid_value", "Notification preference must be email, sms or none.")
    elif field == "billing_contact_email" and ("@" not in v or "." not in v.split("@")[-1]):
        raise ToolError("invalid_value", f"{v!r} is not a valid email address.")
    return v


class UpdateAccountField(Tool[UpdateAccountArgs]):
    name = "update_account_field"
    label = "Updating account"
    description = (
        "Update one allow-listed field on the verified customer's account: "
        "notification_preference (email|sms|none), billing_contact_email, or display_name. "
        "Any other change (owner, primary email, SSO, data region) requires an escalation "
        "ticket. The customer is asked to confirm first."
    )
    args_model = UpdateAccountArgs
    read_only = False
    requires_verified = True
    requires_confirmation = True

    async def precheck(self, args: UpdateAccountArgs, ctx: ToolContext) -> tuple[str, str]:
        require_customer(ctx)
        value = _validate(args.field, args.value)
        return (
            f"Change {args.field.replace('_', ' ')} to {value!r}",
            "Allowed for verified account owners per the Account Security policy.",
        )

    async def run(self, args: UpdateAccountArgs, ctx: ToolContext) -> ToolResult:
        customer = require_customer(ctx)
        value = _validate(args.field, args.value)
        column = UPDATABLE_FIELDS[args.field]  # allow-list → never interpolate user input
        await asyncio.sleep(0.25)
        async with ctx.pool.acquire() as conn, conn.transaction():
            old = await conn.fetchval(
                f"SELECT {column} FROM customers WHERE id = $1 FOR UPDATE",
                customer.customer_id,
            )
            await conn.execute(
                f"UPDATE customers SET {column} = $2, updated_at = now() WHERE id = $1",
                customer.customer_id,
                value,
            )
            await conn.execute(
                "INSERT INTO account_audit_log (customer_id, field, old_value, new_value, "
                "session_id) VALUES ($1,$2,$3,$4,$5)",
                customer.customer_id,
                args.field,
                old,
                value,
                ctx.session_id,
            )
        return ToolResult(
            data={"field": args.field, "old_value": old, "new_value": value},
            summary=f"Updated {args.field.replace('_', ' ')}",
        )
