"""Canonical-key conformance fixture: provenance survives a key-column rename.

Only physical setup lives here. Declarations, handlers, wiring and consumers are
imported unchanged from the shipped examples. The host owns key values and
prevents reuse; this fixture never generates keys or tombstones.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from conformance.field_fixture import BUDGET_FIELDS, LIMIT_FIELDS, ORDER_FIELDS
from conformance.fieldmap import FieldMap, FieldMappedProvider
from conformance.fixtures import (
    BUDGETS,
    ORDERS,
    PENDING,
    SCOPE_TEAM_1,
    SCOPE_TEAM_2,
    TENANT_A,
    TENANT_B,
    OrderSeed,
)
from examples.atomic_approval.wiring import SESSION

# The key columns differ from both the shipped fixture and the FIELD fixture.
# Uniqueness is scoped by type (one table) and tenant, never by scope.
CANONICAL_SCHEMA = """
CREATE TABLE po_record (
    canonical_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    po_status TEXT NOT NULL,
    approved_amt INTEGER,
    created_epoch INTEGER NOT NULL,
    rev INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, canonical_key)
);
CREATE TABLE budget_record (
    record_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    ceiling_minor INTEGER NOT NULL,
    reserved_minor INTEGER NOT NULL,
    avail_after_minor INTEGER,
    avail_src_key TEXT,
    avail_src_rev INTEGER,
    avail_ceiling_minor INTEGER,
    avail_reserved_minor INTEGER,
    rev INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, record_key)
);
CREATE TABLE limit_record (
    record_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    budget_ref TEXT NOT NULL,
    ceiling_minor INTEGER NOT NULL,
    rev INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, record_key)
);
CREATE TABLE ledger_entry (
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

# Same type and tenant, different scope: the database does not stop the second
# row, so the read boundary must refuse it rather than pick one.
DUPLICATE_SCHEMA = CANONICAL_SCHEMA.replace(",\n    PRIMARY KEY (tenant_id, canonical_key)", "")
DUPLICATE_ORDERS: tuple[OrderSeed, ...] = ORDERS + (
    OrderSeed("PO-1", TENANT_A, SCOPE_TEAM_2, PENDING, 6),
)

CANONICAL_ORDER_FIELDS = replace(
    ORDER_FIELDS,
    table="po_record",
    fields={**ORDER_FIELDS.fields, "id": "canonical_key"},
)
CANONICAL_BUDGET_FIELDS = replace(
    BUDGET_FIELDS,
    table="budget_record",
    fields={**BUDGET_FIELDS.fields, "id": "record_key"},
)
CANONICAL_LIMIT_FIELDS = replace(
    LIMIT_FIELDS,
    table="limit_record",
    fields={**LIMIT_FIELDS.fields, "id": "record_key"},
)
CANONICAL_MAPS = (CANONICAL_ORDER_FIELDS, CANONICAL_BUDGET_FIELDS, CANONICAL_LIMIT_FIELDS)
_RESOURCES: Mapping[str, FieldMap] = {
    "order": CANONICAL_ORDER_FIELDS,
    "budget": CANONICAL_BUDGET_FIELDS,
    "limit": CANONICAL_LIMIT_FIELDS,
}

_ORDER_SEED_FIELDS = (
    "id",
    "tenant",
    "scope",
    "status",
    "approved_amount",
    "created_at",
    "version",
)
_LIMIT_SEED_FIELDS = ("id", "tenant", "scope", "budget_key", "ceiling", "version")
_LIMITS: tuple[tuple[str, str, str, str, int, int], ...] = (
    ("BL-1", TENANT_A, SCOPE_TEAM_1, "B-1", 100_000, 1),
    ("BL-9", TENANT_B, SCOPE_TEAM_1, "B-9", 100_000, 1),
    ("BL-1", TENANT_B, SCOPE_TEAM_2, "B-1", 100_000, 7),
)
_BUDGET_SEED_FIELDS = ("id", "tenant", "scope", "ceiling", "reserved", "version")


def _insert_columns(mapping: FieldMap, names: Sequence[str]) -> str:
    return ", ".join(mapping.physical(name) for name in names)


def build_canonical_database(
    path: Path,
    *,
    schema: str = CANONICAL_SCHEMA,
    orders: Sequence[OrderSeed] = ORDERS,
) -> Path:
    """Create a fresh seeded file; callers choose a normal or duplicate DDL."""
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(schema)
        connection.executemany(
            f"INSERT INTO {CANONICAL_ORDER_FIELDS.table} "
            f"({_insert_columns(CANONICAL_ORDER_FIELDS, _ORDER_SEED_FIELDS)}) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            tuple(
                (
                    row.key,
                    row.tenant,
                    row.scope,
                    row.status,
                    row.approved_amount,
                    row.created_at,
                    row.version,
                )
                for row in orders
            ),
        )
        connection.executemany(
            f"INSERT INTO {CANONICAL_BUDGET_FIELDS.table} "
            f"({_insert_columns(CANONICAL_BUDGET_FIELDS, _BUDGET_SEED_FIELDS)}) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            tuple(
                (row.key, row.tenant, row.scope, row.ceiling, row.reserved, row.version)
                for row in BUDGETS
            ),
        )
        connection.executemany(
            f"INSERT INTO {CANONICAL_LIMIT_FIELDS.table} "
            f"({_insert_columns(CANONICAL_LIMIT_FIELDS, _LIMIT_SEED_FIELDS)}) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            _LIMITS,
        )
        connection.commit()
    return target


def canonical_provider(database: Path) -> FieldMappedProvider:
    """Open the canonical-key session through the real adapter and field map."""
    return FieldMappedProvider(
        database=Path(database),
        session=SESSION,
        maps=CANONICAL_MAPS,
        ledger_table="ledger_entry",
    )


@dataclass(frozen=True, slots=True)
class CanonicalObserver:
    """Reads committed state through a fresh connection, independent of the engine."""

    database: Path

    def rows(self, resource: str, tenant: str, key: str) -> tuple[Mapping[str, object], ...]:
        mapping = _RESOURCES[resource]
        with closing(sqlite3.connect(self.database)) as connection:
            connection.row_factory = sqlite3.Row
            found = connection.execute(
                f"SELECT * FROM {mapping.table} "
                f"WHERE {mapping.physical('tenant')} = ? "
                f"AND {mapping.physical('id')} = ?",
                (tenant, key),
            ).fetchall()
        return tuple(
            {
                mapping.declared(column): value
                for column, value in dict(zip(row.keys(), row, strict=True)).items()
            }
            for row in found
        )

    def count(self, resource: str) -> int:
        mapping = _RESOURCES[resource]
        with closing(sqlite3.connect(self.database)) as connection:
            found = connection.execute(f"SELECT COUNT(*) FROM {mapping.table}").fetchone()
        assert found is not None
        return int(found[0])


__all__ = [
    "CANONICAL_BUDGET_FIELDS",
    "CANONICAL_MAPS",
    "CANONICAL_LIMIT_FIELDS",
    "CANONICAL_ORDER_FIELDS",
    "CANONICAL_SCHEMA",
    "DUPLICATE_ORDERS",
    "DUPLICATE_SCHEMA",
    "CanonicalObserver",
    "build_canonical_database",
    "canonical_provider",
]
