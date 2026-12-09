"""Fixture DDL, seed and the single expected outcome shared by topologies.

Declarations, handlers and consumers are imported from the shipped examples.
This module owns only physical setup: the schema, rows and observable values a
runner compares after each case.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from codology.money import MinorMoney

# The shipped example DDL uses a single-column key. The conformance fixture
# separates physical uniqueness by tenant: the same key stays valid in another
# tenant and in another object type, while a repeat inside one tenant is not.
SCHEMA = """
CREATE TABLE purchase_orders (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    approved_amount INTEGER,
    settlement_amount INTEGER,
    created_at INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE budgets (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    ceiling INTEGER NOT NULL,
    available_after_reservation INTEGER,
    available_source_key TEXT,
    available_source_revision INTEGER,
    available_source_ceiling_minor INTEGER,
    available_reserved_after_minor INTEGER,
    reserved INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE budget_limits (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    budget_key TEXT NOT NULL,
    ceiling INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE request_ledger (
    tenant TEXT NOT NULL,
    principal TEXT NOT NULL,
    action TEXT NOT NULL,
    request_key TEXT NOT NULL,
    intent_fingerprint TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    action_version TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (tenant, principal, action, request_key)
);
"""

TENANT_A = "tenant-a"
TENANT_B = "tenant-b"
SCOPE_TEAM_1 = "team-1"
SCOPE_TEAM_2 = "team-2"
PENDING = "PENDING_APPROVAL"

REQUEST_KEY = "tenant-a:alice:approve:PO-1:001"
AMOUNT = MinorMoney.from_decimal(Decimal("40000"), "USD")


@dataclass(frozen=True, slots=True)
class OrderSeed:
    """One purchase-order fixture row."""

    key: str
    tenant: str
    scope: str
    status: str
    created_at: int
    version: int = 1
    approved_amount: int | None = None
    settlement_amount: int = 40_000


@dataclass(frozen=True, slots=True)
class BudgetSeed:
    """One budget fixture row."""

    key: str
    tenant: str
    scope: str
    ceiling: int
    reserved: int
    version: int = 1


# Keys legitimately repeat across tenants and across types. Their other-tenant
# copies start at a different revision so the existing key+version guard of the
# baseline adapter sees one target row; tenant/scope write guards belong to a
# later conformance task and are not claimed here.
ORDERS: tuple[OrderSeed, ...] = (
    OrderSeed("PO-1", TENANT_A, SCOPE_TEAM_1, PENDING, 1),
    OrderSeed("PO-2", TENANT_A, SCOPE_TEAM_1, PENDING, 2),
    OrderSeed("B-1", TENANT_A, SCOPE_TEAM_2, PENDING, 3, version=7),
    OrderSeed("PO-9", TENANT_B, SCOPE_TEAM_1, PENDING, 4),
    OrderSeed("PO-1", TENANT_B, SCOPE_TEAM_2, PENDING, 5, version=7),
)

BUDGETS: tuple[BudgetSeed, ...] = (
    BudgetSeed("B-1", TENANT_A, SCOPE_TEAM_1, 100_000, 0),
    BudgetSeed("PO-1", TENANT_A, SCOPE_TEAM_2, 100_000, 0, version=7),
    BudgetSeed("B-9", TENANT_B, SCOPE_TEAM_1, 100_000, 0),
    BudgetSeed("B-1", TENANT_B, SCOPE_TEAM_2, 100_000, 0, version=7),
)

# One independently versioned Finance limit per seeded budget, plus a
# cross-tenant copy of the B-1 key that tenant-scoped reads must never serve.
LIMITS: tuple[tuple[str, str, str, str, int, int], ...] = (
    ("BL-1", TENANT_A, SCOPE_TEAM_1, "B-1", 100_000, 1),
    ("BL-9", TENANT_B, SCOPE_TEAM_1, "B-9", 100_000, 1),
    ("BL-1", TENANT_B, SCOPE_TEAM_2, "B-1", 5_000, 7),
)


@dataclass(frozen=True, slots=True)
class SeedShape:
    """Fixture properties the runner asserts before any case executes."""

    tenants: tuple[str, ...]
    scopes: tuple[str, ...]
    cross_tenant_keys: tuple[str, ...]
    cross_type_keys: tuple[str, ...]


def seed_shape() -> SeedShape:
    """Derive fixture shape facts from the seed rows themselves."""
    order_keys = Counter(row.key for row in ORDERS)
    budget_keys = Counter(row.key for row in BUDGETS)
    cross_tenant = tuple(
        sorted(
            {
                row.key
                for row in (*ORDERS, *BUDGETS)
                if sum(
                    1
                    for other in (*ORDERS, *BUDGETS)
                    if other.key == row.key and other.tenant != row.tenant
                )
                > 0
            }
        )
    )
    cross_type = tuple(sorted(set(order_keys) & set(budget_keys)))
    return SeedShape(
        tenants=tuple(sorted({row.tenant for row in (*ORDERS, *BUDGETS)})),
        scopes=tuple(sorted({row.scope for row in (*ORDERS, *BUDGETS)})),
        cross_tenant_keys=cross_tenant,
        cross_type_keys=cross_type,
    )


def build_database(path: Path) -> Path:
    """Create a fresh seeded file using the shipped approval DDL."""
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(SCHEMA)
        connection.executemany(
            "INSERT INTO purchase_orders "
            "(id, tenant, scope, status, approved_amount, settlement_amount, created_at, version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            tuple(
                (
                    row.key,
                    row.tenant,
                    row.scope,
                    row.status,
                    row.approved_amount,
                    row.settlement_amount,
                    row.created_at,
                    row.version,
                )
                for row in ORDERS
            ),
        )
        connection.executemany(
            "INSERT INTO budgets (id, tenant, scope, ceiling, reserved, version) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            tuple(
                (row.key, row.tenant, row.scope, row.ceiling, row.reserved, row.version)
                for row in BUDGETS
            ),
        )
        connection.executemany(
            "INSERT INTO budget_limits (id, tenant, scope, budget_key, ceiling, version) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            LIMITS,
        )
        connection.commit()
    return target


@dataclass(frozen=True, slots=True)
class MainExpected:
    """Observable result of the query/ref/invoke baseline."""

    pending_keys: tuple[str, ...] = ("PO-1", "PO-2")
    pending_count: int = 2
    budget_key: str = "B-1"
    budget_version: int = 1
    budget_reserved: int = 0
    order_version_after: int = 2
    approved_amount: int = 40_000
    pending_count_after: int = 1
    approved_count_after: int = 1
    commit_code: str = "COMMITTED"
    deny_code: str = "DENIED"
    write_count: int = 2
    rowcount: int = 1
    ledger_count: int = 1
    narrow_keys: tuple[str, ...] = ("B-1",)
    narrow_count: int = 1


@dataclass(frozen=True, slots=True)
class ApprovalExpected:
    """Observable result of the approval/outbox baseline."""

    request_key: str = "tenant-a:alice:grant:AGR-1:001"
    duration_minutes: int = 90
    grant_key: str = "AGR-1"
    session_key: str = "AS-1"
    awaiting_code: str = "AWAITING_APPROVAL"
    commit_code: str = "COMMITTED"
    granted_status: str = "GRANTED"
    session_status: str = "OPEN"
    version_after: int = 2
    ledger_count: int = 1
    committed_ledger_status: str = "COMMITTED"
    outbox_count: int = 1
    effect_status: str = "DELIVERED"
    notification_count: int = 1


@dataclass(frozen=True, slots=True)
class ExpectedOutcome:
    """One outcome object shared unchanged by every topology."""

    main: MainExpected = field(default_factory=MainExpected)
    approval: ApprovalExpected = field(default_factory=ApprovalExpected)


EXPECTED = ExpectedOutcome()


def as_values(row: Mapping[str, object] | None, label: str) -> Mapping[str, object]:
    """Turn an observed row into values, failing closed when it is missing."""
    if row is None:
        raise AssertionError(f"{label} is missing from the observer")
    return row


__all__ = [
    "AMOUNT",
    "BUDGETS",
    "EXPECTED",
    "ORDERS",
    "REQUEST_KEY",
    "SCHEMA",
    "ApprovalExpected",
    "BudgetSeed",
    "ExpectedOutcome",
    "MainExpected",
    "OrderSeed",
    "SeedShape",
    "as_values",
    "build_database",
    "seed_shape",
]
