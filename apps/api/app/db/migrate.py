"""Minimal forward-only SQL migrator + idempotent seed loader.

Run: python -m app.db.migrate
Applies app/db/migrations/*.sql in filename order (tracked in schema_migrations),
then upserts mock customers/invoices from data/seed/customers.json.
"""

import asyncio
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import structlog

from app.core.config import get_settings

log = structlog.get_logger()
MIGRATIONS_DIR = Path(__file__).parent / "migrations"


async def apply_migrations(conn: asyncpg.Connection) -> list[str]:
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
    )
    applied = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migrations")}
    newly: list[str] = []
    for name, sql in _read_migrations():
        if name in applied:
            continue
        async with conn.transaction():
            await conn.execute(sql)
            await conn.execute("INSERT INTO schema_migrations (name) VALUES ($1)", name)
        newly.append(name)
        log.info("migration.applied", name=name)
    return newly


def _read_migrations() -> list[tuple[str, str]]:
    return [(p.name, p.read_text(encoding="utf-8")) for p in sorted(MIGRATIONS_DIR.glob("*.sql"))]


def _read_json(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return result


def _d(value: str | int | None) -> date | None:
    """Accept ISO dates or a relative int offset in days (negative = past) to keep demos fresh."""
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return date.today() + timedelta(days=value)
    return date.fromisoformat(value)


async def seed_customers(conn: asyncpg.Connection, seed_file: Path) -> int:
    data = _read_json(seed_file)
    async with conn.transaction():
        for c in data["customers"]:
            await conn.execute(
                """
                INSERT INTO customers (id, email, full_name, company, tier, contract_status,
                    contract_start, contract_end, billing_cycle, verification_pin, region,
                    seats, notification_preference, account_manager)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)
                ON CONFLICT (id) DO UPDATE SET
                    email = EXCLUDED.email, full_name = EXCLUDED.full_name,
                    company = EXCLUDED.company, tier = EXCLUDED.tier,
                    contract_status = EXCLUDED.contract_status,
                    contract_start = EXCLUDED.contract_start, contract_end = EXCLUDED.contract_end,
                    billing_cycle = EXCLUDED.billing_cycle,
                    verification_pin = EXCLUDED.verification_pin, region = EXCLUDED.region,
                    seats = EXCLUDED.seats,
                    notification_preference = EXCLUDED.notification_preference,
                    account_manager = EXCLUDED.account_manager, updated_at = now()
                """,
                c["id"],
                c["email"],
                c["full_name"],
                c.get("company"),
                c["tier"],
                c["contract_status"],
                _d(c["contract_start"]),
                _d(c.get("contract_end")),
                c["billing_cycle"],
                c["verification_pin"],
                c["region"],
                c.get("seats", 1),
                c.get("notification_preference", "email"),
                c.get("account_manager"),
            )
            for inv in c.get("invoices", []):
                await conn.execute(
                    """
                    INSERT INTO invoices (id, customer_id, amount_usd, description, status,
                        issued_on, refunded_usd)
                    VALUES ($1,$2,$3,$4,$5,$6,$7)
                    ON CONFLICT (id) DO UPDATE SET
                        amount_usd = EXCLUDED.amount_usd, description = EXCLUDED.description,
                        status = EXCLUDED.status, issued_on = EXCLUDED.issued_on,
                        refunded_usd = EXCLUDED.refunded_usd
                    """,
                    inv["id"],
                    c["id"],
                    inv["amount_usd"],
                    inv["description"],
                    inv["status"],
                    _d(inv["issued_on"]),
                    inv.get("refunded_usd", 0),
                )
    return len(data["customers"])


async def main() -> None:
    settings = get_settings()
    conn = await asyncpg.connect(settings.database_url)
    try:
        await apply_migrations(conn)
        n = await seed_customers(conn, settings.seed_dir / "customers.json")
        log.info("seed.customers", count=n)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
