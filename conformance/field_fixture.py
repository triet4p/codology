"""FIELD conformance fixture: renamed tables and columns, unchanged callers.

This fixture owns only physical setup and a field map. Declarations, handlers,
wiring and consumers are imported unchanged from the shipped examples, so the
same runner can execute the shared baseline over renamed columns.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from conformance.backends import Backend, probe_backend
from conformance.fieldmap import FieldMap, FieldMappedProvider
from conformance.fixtures import BUDGETS, EXPECTED, ORDERS, ExpectedOutcome
from conformance.topology import Topology
from examples.atomic_approval.wiring import BUDGET_KEY, LIMIT_KEY, ORDER_KEY, SESSION

# Physical names differ from the declared names everywhere: business tables,
# key/revision/tenant/scope columns and every mapped property column. The
# ledger keeps its fixed columns (adapter-owned); only its table is renamed.
FIELD_SCHEMA = """
CREATE TABLE po_doc (
    po_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    po_status TEXT NOT NULL,
    approved_amt INTEGER,
    po_settlement_minor INTEGER NOT NULL,
    created_epoch INTEGER NOT NULL,
    rev INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, po_key)
);
CREATE TABLE budget_doc (
    budget_key TEXT NOT NULL,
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
    PRIMARY KEY (tenant_id, budget_key)
);
CREATE TABLE limit_doc (
    limit_row_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    budget_ref TEXT NOT NULL,
    ceiling_minor INTEGER NOT NULL,
    rev INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, limit_row_key)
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

ORDER_FIELDS = FieldMap(
    identity=ORDER_KEY.identity,
    definition_version=ORDER_KEY.version,
    table="po_doc",
    fields={
        "id": "po_key",
        "version": "rev",
        "tenant": "tenant_id",
        "scope": "scope_id",
        "status": "po_status",
        "approved_amount": "approved_amt",
        "settlement_amount": "po_settlement_minor",
        "created_at": "created_epoch",
    },
    value_types={
        "id": str,
        "version": int,
        "tenant": str,
        "scope": str,
        "status": str,
        "approved_amount": int,
        "settlement_amount": int,
        "created_at": int,
    },
    nullable=frozenset({"approved_amount"}),
)

BUDGET_FIELDS = FieldMap(
    identity=BUDGET_KEY.identity,
    definition_version=BUDGET_KEY.version,
    table="budget_doc",
    fields={
        "id": "budget_key",
        "version": "rev",
        "tenant": "tenant_id",
        "scope": "scope_id",
        "ceiling": "ceiling_minor",
        "reserved": "reserved_minor",
        "available_after_reservation": "avail_after_minor",
        "available_source_key": "avail_src_key",
        "available_source_revision": "avail_src_rev",
        "available_source_ceiling_minor": "avail_ceiling_minor",
        "available_reserved_after_minor": "avail_reserved_minor",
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

LIMIT_FIELDS = FieldMap(
    identity=LIMIT_KEY.identity,
    definition_version=LIMIT_KEY.version,
    table="limit_doc",
    fields={
        "id": "limit_row_key",
        "version": "rev",
        "tenant": "tenant_id",
        "scope": "scope_id",
        "budget_key": "budget_ref",
        "ceiling": "ceiling_minor",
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

FIELD_MAPS = (ORDER_FIELDS, BUDGET_FIELDS, LIMIT_FIELDS)
FIELD_LEDGER_TABLE = "ledger_entry"


def _insert_columns(mapping: FieldMap, names: tuple[str, ...]) -> str:
    return ", ".join(mapping.physical(name) for name in names)


_ORDER_SEED_FIELDS = (
    "id",
    "tenant",
    "scope",
    "status",
    "approved_amount",
    "settlement_amount",
    "created_at",
    "version",
)
_BUDGET_SEED_FIELDS = ("id", "tenant", "scope", "ceiling", "reserved", "version")
_LIMIT_SEED_FIELDS = ("id", "tenant", "scope", "budget_key", "ceiling", "version")

_LIMITS = (
    ("BL-1", "tenant-a", "team-1", "B-1", 100_000, 1),
    ("BL-9", "tenant-b", "team-1", "B-9", 100_000, 1),
    ("BL-1", "tenant-b", "team-2", "B-1", 5_000, 7),
)


def build_field_database(path: Path, *, schema: str = FIELD_SCHEMA) -> Path:
    """Create a fresh seeded file with the renamed FIELD schema."""
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(schema)
        connection.executemany(
            "INSERT INTO po_doc "
            f"({_insert_columns(ORDER_FIELDS, _ORDER_SEED_FIELDS)}) "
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
            "INSERT INTO budget_doc "
            f"({_insert_columns(BUDGET_FIELDS, _BUDGET_SEED_FIELDS)}) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            tuple(
                (row.key, row.tenant, row.scope, row.ceiling, row.reserved, row.version)
                for row in BUDGETS
            ),
        )
        connection.executemany(
            "INSERT INTO limit_doc "
            f"({_insert_columns(LIMIT_FIELDS, _LIMIT_SEED_FIELDS)}) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            _LIMITS,
        )
        connection.commit()
    return target


def field_provider(database: Path) -> FieldMappedProvider:
    """Open the FIELD session through the real adapter behind the field map."""
    return FieldMappedProvider(
        database=database,
        session=SESSION,
        maps=FIELD_MAPS,
        ledger_table=FIELD_LEDGER_TABLE,
    )


@dataclass(frozen=True, slots=True)
class _ObservedTable:
    table: str
    key_field: str
    mapping: FieldMap | None

    def physical(self, field: str) -> str:
        if self.mapping is None:
            return field
        return self.mapping.physical(field)

    def declared(self, column: str) -> str:
        if self.mapping is None:
            return column
        return self.mapping.declared(column)


class FieldObserver:
    """Independent reads that translate fixture tables and columns back."""

    def __init__(self, database: Path) -> None:
        self.database = Path(database)
        self._tables: Mapping[str, _ObservedTable] = {
            "purchase_orders": _ObservedTable("po_doc", "id", ORDER_FIELDS),
            "budgets": _ObservedTable("budget_doc", "id", BUDGET_FIELDS),
            "budget_limits": _ObservedTable("limit_doc", "id", LIMIT_FIELDS),
            "request_ledger": _ObservedTable(FIELD_LEDGER_TABLE, "request_key", None),
        }

    def _table(self, name: str) -> _ObservedTable:
        try:
            return self._tables[name]
        except KeyError:
            raise ValueError(f"table {name!r} is not part of the FIELD fixture") from None

    @staticmethod
    def _as_mapping(row: sqlite3.Row) -> dict[str, object]:
        return dict(zip(row.keys(), row, strict=True))

    def _declared_row(
        self, spec: _ObservedTable, row: sqlite3.Row | None
    ) -> Mapping[str, object] | None:
        if row is None:
            return None
        return {spec.declared(name): value for name, value in self._as_mapping(row).items()}

    def row(self, table: str, key: str) -> Mapping[str, object] | None:
        spec = self._table(table)
        with closing(sqlite3.connect(self.database)) as connection:
            connection.row_factory = sqlite3.Row
            found = connection.execute(
                f"SELECT * FROM {spec.table} WHERE {spec.physical(spec.key_field)} = ?",
                (key,),
            ).fetchone()
        return self._declared_row(spec, found)

    def rows(self, table: str) -> tuple[Mapping[str, object], ...]:
        spec = self._table(table)
        with closing(sqlite3.connect(self.database)) as connection:
            connection.row_factory = sqlite3.Row
            found = connection.execute(
                f"SELECT * FROM {spec.table} ORDER BY {spec.physical(spec.key_field)}"
            ).fetchall()
        return tuple(value for row in found if (value := self._declared_row(spec, row)) is not None)

    def count(self, table: str) -> int:
        spec = self._table(table)
        with closing(sqlite3.connect(self.database)) as connection:
            found = connection.execute(f"SELECT COUNT(*) FROM {spec.table}").fetchone()
        assert found is not None
        return int(found[0])


def field_topology(expected: ExpectedOutcome = EXPECTED) -> Topology:
    """The FIELD descriptor; the shared runner consumes it like any topology."""
    return Topology(
        name="sqlite-field",
        backend=Backend.SQLITE,
        availability=probe_backend(Backend.SQLITE),
        provider_factory=field_provider,
        seed=build_field_database,
        observer_factory=FieldObserver,
        expected=expected,
    )


__all__ = [
    "BUDGET_FIELDS",
    "LIMIT_FIELDS",
    "FIELD_MAPS",
    "ORDER_FIELDS",
    "FIELD_SCHEMA",
    "FieldObserver",
    "build_field_database",
    "field_provider",
    "field_topology",
]
