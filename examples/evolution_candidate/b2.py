"""Procurement–Finance B2 candidate domain fixture."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from codology.declarations import Link, ObjectType
from codology.money import MinorMoney
from examples.atomic_approval.database import build_database as _build_database

VERSION = "2.0.0"
CANARY = "supplier-note-canary"


class PurchaseOrder(ObjectType):
    """B1 PurchaseOrder plus one nullable, additive field."""

    identity = "procurement.purchase_order"
    version = VERSION
    keyType = "PO"

    status: str
    active: bool
    approved_amount: int
    created_at: datetime
    effective_on: date
    settlement_window: timedelta
    settlement_amount: MinorMoney
    discount_rate: Decimal
    budget = Link["finance.budget", "one", "navigable", "optional"]
    source_reference: str | None


def build_database(path: Path) -> Path:
    """Create a B2 database and seed its new field with a visible canary."""
    target = _build_database(path)
    with closing(sqlite3.connect(target)) as connection:
        connection.execute("ALTER TABLE purchase_orders ADD COLUMN source_reference TEXT NULL")
        connection.execute(
            "UPDATE purchase_orders SET source_reference = ? WHERE id = ?",
            (CANARY, "PO-1"),
        )
        connection.commit()
    return target


def read_canary(path: Path, order_id: str = "PO-1") -> str | None:
    """Read the B2-only field from the candidate's own file-backed database."""
    with closing(sqlite3.connect(path)) as connection:
        row = connection.execute(
            "SELECT source_reference FROM purchase_orders WHERE id = ?", (order_id,)
        ).fetchone()
    return None if row is None else row[0]


__all__ = ["CANARY", "PurchaseOrder", "VERSION", "build_database", "read_canary"]
