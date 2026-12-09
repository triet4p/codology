"""Guarded-write conformance fixture: authorized tenant/scope in the UPDATE.

Only physical setup, a write-statement log and an independent observer live
here. Declarations, handlers and the consumer path stay in the shipped
examples, so a passing case proves the write predicate rather than a rewritten
business layer. The same approval action runs on native column names and on the
renamed FIELD columns of the existing FIELD schema.

The seed repeats ``PO-1`` and ``B-1`` at the same revision in two tenants with
the same business values, so only the tenant/scope part of the predicate can
single out the intended row.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.read.mapping import ResourceBinding
from conformance.field_fixture import (
    BUDGET_FIELDS,
    FIELD_LEDGER_TABLE,
    FIELD_SCHEMA,
    LIMIT_FIELDS,
    ORDER_FIELDS,
)
from conformance.fieldmap import FieldMap, FieldMappedProvider
from conformance.fixtures import SCOPE_TEAM_1, SCOPE_TEAM_2, TENANT_A, TENANT_B
from examples.atomic_approval.wiring import BUDGET_KEY, LIMIT_KEY, ORDER_KEY, SESSION

PENDING = "PENDING_APPROVAL"

# One file-backed session hosts both business tables and the request ledger.
GUARD_SCHEMA = """
CREATE TABLE purchase_orders (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    approved_amount INTEGER,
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

NATIVE_ORDER_FIELDS = FieldMap(
    identity=ORDER_KEY.identity,
    definition_version=ORDER_KEY.version,
    table="purchase_orders",
    fields={
        "id": "id",
        "version": "version",
        "tenant": "tenant",
        "scope": "scope",
        "status": "status",
        "approved_amount": "approved_amount",
        "created_at": "created_at",
    },
    value_types={
        "id": str,
        "version": int,
        "tenant": str,
        "scope": str,
        "status": str,
        "approved_amount": int,
        "created_at": int,
    },
    nullable=frozenset({"approved_amount"}),
)
NATIVE_BUDGET_FIELDS = FieldMap(
    identity=BUDGET_KEY.identity,
    definition_version=BUDGET_KEY.version,
    table="budgets",
    fields={
        "id": "id",
        "version": "version",
        "tenant": "tenant",
        "scope": "scope",
        "ceiling": "ceiling",
        "reserved": "reserved",
        "available_after_reservation": "available_after_reservation",
        "available_source_key": "available_source_key",
        "available_source_revision": "available_source_revision",
        "available_source_ceiling_minor": "available_source_ceiling_minor",
        "available_reserved_after_minor": "available_reserved_after_minor",
    },
    value_types={
        "id": str,
        "version": int,
        "tenant": str,
        "scope": str,
        "ceiling": int,
        "reserved": int,
        "available_after_reservation": int,
        "available_source_key": str,
        "available_source_revision": int,
        "available_source_ceiling_minor": int,
        "available_reserved_after_minor": int,
    },
    nullable=frozenset(
        {
            "available_after_reservation",
            "available_source_key",
            "available_source_revision",
            "available_source_ceiling_minor",
            "available_reserved_after_minor",
        }
    ),
    currency="USD",
)

NATIVE_LIMIT_FIELDS = FieldMap(
    identity=LIMIT_KEY.identity,
    definition_version=LIMIT_KEY.version,
    table="budget_limits",
    fields={
        "id": "id",
        "version": "version",
        "tenant": "tenant",
        "scope": "scope",
        "budget_key": "budget_key",
        "ceiling": "ceiling",
    },
    value_types={
        "id": str,
        "version": int,
        "tenant": str,
        "scope": str,
        "budget_key": str,
        "ceiling": int,
    },
    currency="USD",
)

GUARD_LIMITS: tuple[tuple[str, str, str, str, int, int], ...] = (
    ("BL-1", TENANT_A, SCOPE_TEAM_1, "B-1", 100_000, 1),
    ("BL-1", TENANT_B, SCOPE_TEAM_2, "B-1", 100_000, 1),
)

GUARD_ORDERS: tuple[tuple[str, str, str, str, int | None, int, int], ...] = (
    ("PO-1", TENANT_A, SCOPE_TEAM_1, PENDING, None, 1, 1),
    ("PO-1", TENANT_B, SCOPE_TEAM_2, PENDING, None, 2, 1),
)

GUARD_BUDGETS: tuple[tuple[str, str, str, int, int, int], ...] = (
    ("B-1", TENANT_A, SCOPE_TEAM_1, 100_000, 0, 1),
    ("B-1", TENANT_B, SCOPE_TEAM_2, 100_000, 0, 1),
)

GUARD_BINDINGS: tuple[ResourceBinding, ...] = (
    ResourceBinding(
        ORDER_KEY.identity,
        ORDER_KEY.version,
        "purchase_orders",
        ("status", "approved_amount"),
        tenant_column="tenant",
        scope_column="scope",
    ),
    ResourceBinding(
        BUDGET_KEY.identity,
        BUDGET_KEY.version,
        "budgets",
        (
            "ceiling",
            "reserved",
            "available_after_reservation",
            "available_source_key",
            "available_source_revision",
            "available_source_ceiling_minor",
            "available_reserved_after_minor",
        ),
        tenant_column="tenant",
        scope_column="scope",
        currency="USD",
    ),
    ResourceBinding(
        LIMIT_KEY.identity,
        LIMIT_KEY.version,
        "budget_limits",
        ("budget_key", "ceiling"),
        tenant_column="tenant",
        scope_column="scope",
        currency="USD",
    ),
)


def build_guarded_database(
    path: Path,
    *,
    schema: str = GUARD_SCHEMA,
    order_fields: FieldMap = NATIVE_ORDER_FIELDS,
    budget_fields: FieldMap = NATIVE_BUDGET_FIELDS,
    orders: tuple[tuple[str, str, str, str, int | None, int, int], ...] = GUARD_ORDERS,
    limit_fields: FieldMap = NATIVE_LIMIT_FIELDS,
    limits: tuple[tuple[str, str, str, str, int, int], ...] = GUARD_LIMITS,
    budgets: tuple[tuple[str, str, str, int, int, int], ...] = GUARD_BUDGETS,
) -> Path:
    """Create a fresh seeded file; callers may pass a broken DDL variant."""
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(schema)
        connection.executemany(
            f"INSERT INTO {order_fields.table} "
            f"({order_fields.physical('id')}, {order_fields.physical('tenant')}, "
            f"{order_fields.physical('scope')}, {order_fields.physical('status')}, "
            f"{order_fields.physical('approved_amount')}, "
            f"{order_fields.physical('created_at')}, {order_fields.physical('version')}) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            orders,
        )
        connection.executemany(
            f"INSERT INTO {budget_fields.table} "
            f"({budget_fields.physical('id')}, {budget_fields.physical('tenant')}, "
            f"{budget_fields.physical('scope')}, {budget_fields.physical('ceiling')}, "
            f"{budget_fields.physical('reserved')}, {budget_fields.physical('version')}) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            budgets,
        )
        connection.executemany(
            f"INSERT INTO {limit_fields.table} "
            f"({limit_fields.physical('id')}, {limit_fields.physical('tenant')}, "
            f"{limit_fields.physical('scope')}, {limit_fields.physical('budget_key')}, "
            f"{limit_fields.physical('ceiling')}, {limit_fields.physical('version')}) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            limits,
        )
        connection.commit()
    return target


def build_field_guarded_database(path: Path) -> Path:
    """Seed the existing FIELD schema with the same key/revision pairs."""
    return build_guarded_database(
        path,
        schema=FIELD_SCHEMA,
        order_fields=ORDER_FIELDS,
        budget_fields=BUDGET_FIELDS,
        limit_fields=LIMIT_FIELDS,
    )


class WriteStatementLog:
    """Every guarded ``UPDATE`` the driver was about to run, in order."""

    def __init__(self) -> None:
        self.statements: list[WriteStatement] = []

    def record(self, statement: WriteStatement) -> None:
        self.statements.append(statement)

    def clear(self) -> None:
        self.statements.clear()

    @property
    def updates(self) -> tuple[WriteStatement, ...]:
        return tuple(self.statements)


def guarded_provider(database: Path, *, log: WriteStatementLog | None = None) -> SQLiteProvider:
    """Open the native fixture through the real adapter, never a stand-in."""
    return SQLiteProvider(
        database,
        SESSION,
        GUARD_BINDINGS,
        write_observer=None if log is None else log.record,
    )


def field_guarded_provider(
    database: Path, *, log: WriteStatementLog | None = None
) -> FieldMappedProvider:
    """Open the FIELD fixture through the real adapter behind the field map."""
    return FieldMappedProvider(
        database=database,
        maps=(ORDER_FIELDS, BUDGET_FIELDS, LIMIT_FIELDS),
        session=SESSION,
        ledger_table=FIELD_LEDGER_TABLE,
        write_observer=None if log is None else log.record,
    )


@dataclass(frozen=True, slots=True)
class GuardObserver:
    """Independent reads keyed by tenant and declared key; a fresh connection each time."""

    database: Path
    orders: FieldMap = NATIVE_ORDER_FIELDS
    budgets: FieldMap = NATIVE_BUDGET_FIELDS

    def _rows(self, mapping: FieldMap, tenant: str) -> tuple[Mapping[str, object], ...]:
        statement = (
            f"SELECT * FROM {mapping.table} WHERE {mapping.tenant_column} = ? "
            f"ORDER BY {mapping.key_column}"
        )
        with closing(sqlite3.connect(self.database, timeout=5)) as connection:
            connection.row_factory = sqlite3.Row
            found = connection.execute(statement, (tenant,)).fetchall()
        return tuple(
            mapping.declared_values(dict(zip(row.keys(), row, strict=True))) for row in found
        )

    def row(self, mapping: FieldMap, tenant: str, key: str) -> Mapping[str, object] | None:
        """Read one row under its tenant and declared key, or ``None``."""
        statement = (
            f"SELECT * FROM {mapping.table} WHERE {mapping.tenant_column} = ? "
            f"AND {mapping.key_column} = ?"
        )
        with closing(sqlite3.connect(self.database, timeout=5)) as connection:
            connection.row_factory = sqlite3.Row
            found = connection.execute(statement, (tenant, key)).fetchone()
        if found is None:
            return None
        return mapping.declared_values(dict(zip(found.keys(), found, strict=True)))

    def order(self, tenant: str, key: str = "PO-1") -> Mapping[str, object] | None:
        return self.row(self.orders, tenant, key)

    def budget(self, tenant: str, key: str = "B-1") -> Mapping[str, object] | None:
        return self.row(self.budgets, tenant, key)

    def all_orders(self, tenant: str) -> tuple[Mapping[str, object], ...]:
        return self._rows(self.orders, tenant)

    def all_budgets(self, tenant: str) -> tuple[Mapping[str, object], ...]:
        return self._rows(self.budgets, tenant)


__all__ = [
    "GUARD_BINDINGS",
    "GUARD_BUDGETS",
    "GUARD_ORDERS",
    "GUARD_SCHEMA",
    "NATIVE_BUDGET_FIELDS",
    "GUARD_LIMITS",
    "NATIVE_LIMIT_FIELDS",
    "NATIVE_ORDER_FIELDS",
    "PENDING",
    "GuardObserver",
    "WriteStatementLog",
    "build_field_guarded_database",
    "build_guarded_database",
    "field_guarded_provider",
    "guarded_provider",
]
