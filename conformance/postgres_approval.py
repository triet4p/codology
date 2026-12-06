"""PostgreSQL approval persistence fixture: waiting, callback and resume.

The shipped conditional-approval declarations, handlers and grant fixtures are
imported unchanged. This module owns only physical FIELD tables, host fixture
helpers, deployment binding and an independent observer over one private
server schema. Decision/resume ports live in ``postgres_approval_ports``.
Nothing here delivers an effect, prunes history, migrates a schema or provides
a real host authority.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import LiteralString, cast

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from codology.actions.binding import (
    OUTBOX_RESOURCE,
    BoundAction,
    Capability,
    DelegationGrant,
    DelegationPrincipal,
    Deployment,
    Enlistment,
    Provider,
    bind_action,
)
from codology.model.snapshot import DefinitionKey, snapshot
from codology.read.query import (
    Comparison,
    OrderBy,
    Principal,
    QueryPage,
    ReadGrant,
    VersionedRef,
    query,
)
from conformance.field_fixture import FIELD_LEDGER_TABLE
from conformance.fieldmap import FieldMap
from conformance.postgres import (
    PostgresConfig,
    PostgresReadProvider,
    schema_for,
)
from examples.conditional_approval import declarations as d
from examples.conditional_approval.database import FOREIGN_TENANT, SCOPE, TENANT
from examples.conditional_approval.wiring import (
    BUDGET_KEY,
    ORDER_KEY,
    REASON,
    RESERVE_KEY,
    ROOT_KEY,
    ROOT_NEXT_KEY,
    current_graph,
    grants,
    newer_default_graph,
    requester,
)

SESSION = "postgres:approval"
PROVIDER_NAME = "postgres-approval"
OUTBOX_TABLE = "effect_outbox"
LEDGER_TABLE = FIELD_LEDGER_TABLE
DECISION_TABLE = "approval_decision"
AUDIT_TABLE = "approval_attempt"
OUTCOME_TABLE = "approval_outcome"

BASE_DDL = """
CREATE TABLE order_doc (
    po_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    order_status TEXT NOT NULL,
    order_amount INTEGER NOT NULL,
    rev INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, po_key)
);
CREATE TABLE budget_doc (
    budget_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    limit_minor INTEGER NOT NULL,
    held_minor INTEGER NOT NULL,
    rev INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, budget_key)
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
CREATE TABLE approval_decision (
    callback_key TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    intent_fingerprint TEXT NOT NULL,
    reason TEXT NOT NULL,
    principal TEXT NOT NULL,
    approval TEXT NOT NULL,
    authority_revision TEXT,
    recorded_at TEXT NOT NULL
);
CREATE TABLE approval_attempt (
    attempt_id TEXT PRIMARY KEY,
    callback_key TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    principal TEXT NOT NULL,
    code TEXT NOT NULL,
    detail TEXT,
    decision TEXT,
    intent_fingerprint TEXT,
    recorded_at TEXT NOT NULL
);
CREATE TABLE approval_outcome (
    callback_key TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    detail TEXT,
    recorded_at TEXT NOT NULL
);
CREATE TABLE effect_outbox (
    id TEXT PRIMARY KEY,
    dedup_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,
    CONSTRAINT outbox_dedup UNIQUE (dedup_id)
);
"""

ORDER_FIELDS = FieldMap(
    identity=cast(str, d.PurchaseOrder.identity),
    definition_version=cast(str, d.PurchaseOrder.version),
    table="order_doc",
    fields={
        "id": "po_key",
        "version": "rev",
        "tenant": "tenant_id",
        "scope": "scope_id",
        "status": "order_status",
        "amount": "order_amount",
    },
    value_types={
        "id": str,
        "version": int,
        "tenant": str,
        "scope": str,
        "status": str,
        "amount": int,
    },
)

BUDGET_FIELDS = FieldMap(
    identity=cast(str, d.Budget.identity),
    definition_version=cast(str, d.Budget.version),
    table="budget_doc",
    fields={
        "id": "budget_key",
        "version": "rev",
        "tenant": "tenant_id",
        "scope": "scope_id",
        "ceiling": "limit_minor",
        "reserved": "held_minor",
    },
    value_types={
        "id": str,
        "version": int,
        "tenant": str,
        "scope": str,
        "ceiling": int,
        "reserved": int,
    },
)

MAPS = (ORDER_FIELDS, BUDGET_FIELDS)

SEED_ORDER = ("PO-1", TENANT, SCOPE, "PENDING", 120_000, 1)
SEED_FOREIGN_ORDER = ("PO-9", FOREIGN_TENANT, SCOPE, "PENDING", 150_000, 1)
SEED_BUDGET = ("B-1", TENANT, SCOPE, 1_000_000, 0, 1)
SEED_FOREIGN_BUDGET = ("B-9", FOREIGN_TENANT, SCOPE, 1_000_000, 0, 1)

_ORDER_COLUMNS = ("id", "tenant", "scope", "status", "amount", "version")
_BUDGET_COLUMNS = ("id", "tenant", "scope", "ceiling", "reserved", "version")

_TABLES: Mapping[str, tuple[str, FieldMap | None, str]] = {
    "orders": (ORDER_FIELDS.table, ORDER_FIELDS, "id"),
    "budgets": (BUDGET_FIELDS.table, BUDGET_FIELDS, "id"),
    "request_ledger": (LEDGER_TABLE, None, "request_key"),
    "approval_decisions": (DECISION_TABLE, None, "callback_key"),
    "approval_audit": (AUDIT_TABLE, None, "attempt_id"),
    "approval_resume_outcomes": (OUTCOME_TABLE, None, "callback_key"),
    "outbox": (OUTBOX_TABLE, None, "id"),
}


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    # psycopg's stub models the default tuple row factory; dict_row is a
    # runtime-supported factory whose rows are plain mappings.
    raw = psycopg.connect(dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
    return cast(psycopg.Connection[DictRow], raw)


def _seed_digest() -> str:
    rows = (SEED_ORDER, SEED_FOREIGN_ORDER, SEED_BUDGET, SEED_FOREIGN_BUDGET)
    return hashlib.sha256(repr(rows).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class ApprovalFixture:
    """Non-secret fingerprints and sizes of one seeded case schema."""

    schema: str
    ddl_sha256: str
    seed_sha256: str
    order_rows: int
    budget_rows: int


def _columns(mapping: FieldMap, names: Sequence[str]) -> sql.Composed:
    return sql.SQL(", ").join(sql.Identifier(mapping.physical(name)) for name in names)


def _insert(
    connection: psycopg.Connection[DictRow],
    mapping: FieldMap,
    names: Sequence[str],
    rows: Sequence[Sequence[object]],
) -> None:
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(mapping.table),
        _columns(mapping, names),
        sql.SQL(", ").join(sql.Placeholder() for _ in names),
    )
    with connection.cursor() as cursor:
        cursor.executemany(statement, rows)


def build_fixture(config: PostgresConfig, case: Path) -> ApprovalFixture:
    """Create and seed one private schema on the dedicated writer endpoint."""
    schema = schema_for(case, config)
    with closing(_connect(config.writer_dsn)) as connection:
        connection.autocommit = True
        connection.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
        )
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL(cast(LiteralString, BASE_DDL)))
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO {}, {}").format(
                sql.Identifier(schema),
                sql.Identifier(config.reader_role),
                sql.Identifier(config.observer_role),
            )
        )
        connection.execute(
            sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}, {}").format(
                sql.Identifier(schema),
                sql.Identifier(config.reader_role),
                sql.Identifier(config.observer_role),
            )
        )
        _insert(connection, ORDER_FIELDS, _ORDER_COLUMNS, (SEED_ORDER, SEED_FOREIGN_ORDER))
        _insert(connection, BUDGET_FIELDS, _BUDGET_COLUMNS, (SEED_BUDGET, SEED_FOREIGN_BUDGET))
    return ApprovalFixture(
        schema=schema,
        ddl_sha256=hashlib.sha256(BASE_DDL.encode()).hexdigest(),
        seed_sha256=_seed_digest(),
        order_rows=2,
        budget_rows=2,
    )


class PostgresApprovalObserver:
    """Independent reads on the observer role, outside every engine session."""

    def __init__(self, config: PostgresConfig, case: Path) -> None:
        self.schema = schema_for(case, config)
        self.dsn = config.observer_dsn

    def _spec(self, table: str) -> tuple[str, FieldMap | None, str]:
        try:
            return _TABLES[table]
        except KeyError:
            raise ValueError(f"table {table!r} is not part of the approval fixture") from None

    def _connect(self) -> psycopg.Connection[DictRow]:
        connection = _connect(self.dsn)
        connection.execute(
            sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema))
        )
        return connection

    def row(self, table: str, key: str) -> Mapping[str, object] | None:
        name, mapping, key_field = self._spec(table)
        column = key_field if mapping is None else mapping.physical(key_field)
        with closing(self._connect()) as connection:
            found = connection.execute(
                sql.SQL("SELECT * FROM {} WHERE {} = %s").format(
                    sql.Identifier(name), sql.Identifier(column)
                ),
                (key,),
            ).fetchone()
        if found is None:
            return None
        raw = cast(Mapping[str, object], found)
        return raw if mapping is None else mapping.declared_values(raw)

    def rows(self, table: str) -> tuple[Mapping[str, object], ...]:
        name, mapping, key_field = self._spec(table)
        column = key_field if mapping is None else mapping.physical(key_field)
        with closing(self._connect()) as connection:
            found = connection.execute(
                sql.SQL("SELECT * FROM {} ORDER BY {}").format(
                    sql.Identifier(name), sql.Identifier(column)
                )
            ).fetchall()
        return tuple(
            cast(Mapping[str, object], row)
            if mapping is None
            else mapping.declared_values(cast(Mapping[str, object], row))
            for row in found
        )

    def count(self, table: str) -> int:
        name, _, _ = self._spec(table)
        with closing(self._connect()) as connection:
            found = connection.execute(
                sql.SQL("SELECT COUNT(*) AS count FROM {}").format(sql.Identifier(name))
            ).fetchone()
        assert found is not None
        value = found["count"]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("the approval fixture counted a non-integer value.")
        return value


def host_update_order(
    config: PostgresConfig,
    case: Path,
    *,
    key: str = "PO-1",
    status: str | None = None,
    amount: int | None = None,
    lock_timeout: str = "2s",
) -> None:
    """Change world state through the host fixture, outside the engine gate."""
    assignments: list[sql.Composed] = []
    parameters: list[object] = []
    if status is not None:
        assignments.append(
            sql.SQL("{} = %s").format(sql.Identifier(ORDER_FIELDS.physical("status")))
        )
        parameters.append(status)
    if amount is not None:
        assignments.append(
            sql.SQL("{} = %s").format(sql.Identifier(ORDER_FIELDS.physical("amount")))
        )
        parameters.append(amount)
    if not assignments:
        raise ValueError("a host update needs at least one changed column.")
    with closing(_connect(config.writer_dsn)) as connection:
        connection.autocommit = False
        connection.execute(
            sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema_for(case, config)))
        )
        connection.execute(sql.SQL("SET LOCAL lock_timeout = {}").format(sql.Literal(lock_timeout)))
        connection.execute(
            sql.SQL("UPDATE {} SET {} WHERE {} = %s").format(
                sql.Identifier(ORDER_FIELDS.table),
                sql.SQL(", ").join(assignments),
                sql.Identifier(ORDER_FIELDS.physical("id")),
            ),
            (*parameters, key),
        )
        connection.commit()


def deployment(
    *,
    capabilities: frozenset[Capability] = frozenset(
        {Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}
    ),
    session: str = SESSION,
    effect_dedup: str | None = SESSION,
) -> Deployment:
    """One session hosts the order and budget writes, the ledger and the outbox."""
    return Deployment(
        providers=(Provider(PROVIDER_NAME, "postgresql", capabilities, effect_dedup=effect_dedup),),
        enlistments=(
            Enlistment(ORDER_KEY.identity, PROVIDER_NAME, session),
            Enlistment(BUDGET_KEY.identity, PROVIDER_NAME, session),
            Enlistment(OUTBOX_RESOURCE, PROVIDER_NAME, session),
        ),
        delegations=(
            DelegationGrant(
                ROOT_KEY.identity,
                RESERVE_KEY.identity,
                d.RESERVE_PERMISSION,
                DelegationPrincipal.REQUESTER,
            ),
        ),
    )


def bound_root() -> BoundAction:
    """Bind the shipped root revision to the PostgreSQL deployment."""
    return bind_action(snapshot(current_graph()), deployment(), ROOT_KEY)


def bound_next() -> BoundAction:
    """Bind the later default root; a pinned replay still resolves the old one."""
    return bind_action(snapshot(newer_default_graph()), deployment(), ROOT_NEXT_KEY)


def _ref(
    reader: PostgresReadProvider,
    definition: DefinitionKey,
    target: type[object],
    key: str,
) -> VersionedRef[object]:
    """Take one typed ref from a row the requester is authorized to read."""
    page: QueryPage[object] = query(
        provider=reader,
        principal=requester(),
        grant=grants()[definition],
        from_=definition,
        target=target,
        order=OrderBy("id"),
        predicate=Comparison("id", "==", key),
        limit=1,
        count_requested=True,
    )
    if not page.rows:
        raise LookupError(f"{definition.identity}:{key} is not visible to the requester.")
    return page.rows[0].as_ref()


def request_parameters(reader: PostgresReadProvider) -> dict[str, object]:
    """The shipped action's parameters, built only from authorized query rows."""
    return {
        "order": _ref(reader, ORDER_KEY, d.PurchaseOrder, "PO-1"),
        "budget": _ref(reader, BUDGET_KEY, d.Budget, "B-1"),
        "reason": REASON,
    }


def request_requester() -> Principal:
    """The requester principal with the declared root and child permissions."""
    return requester(d.APPROVE_PERMISSION, d.RESERVE_PERMISSION)


def read_grants() -> Mapping[DefinitionKey, ReadGrant]:
    """Host-issued read grants for the two business resources."""
    return grants()


@dataclass(frozen=True, slots=True)
class ApprovalEnvironment:
    """Non-secret physical facts recorded for one case schema."""

    ddl_sha256: str
    seed_sha256: str
    isolation: str
    writer_read_only: str
    reader_read_only: str
    observer_read_only: str
    autocommit: str


def environment(config: PostgresConfig) -> ApprovalEnvironment:
    """Collect observable server configuration without reading endpoint values."""
    with closing(_connect(config.writer_dsn)) as connection:
        writer = connection.execute(
            "SELECT current_setting('transaction_isolation') AS isolation, "
            "current_setting('transaction_read_only') AS read_only"
        ).fetchone()
    with closing(_connect(config.reader_dsn)) as connection:
        reader = connection.execute(
            "SELECT current_setting('transaction_read_only') AS read_only"
        ).fetchone()
    with closing(_connect(config.observer_dsn)) as connection:
        observer = connection.execute(
            "SELECT current_setting('transaction_read_only') AS read_only"
        ).fetchone()
    assert writer is not None and reader is not None and observer is not None
    return ApprovalEnvironment(
        ddl_sha256=hashlib.sha256(BASE_DDL.encode()).hexdigest(),
        seed_sha256=_seed_digest(),
        isolation=str(writer["isolation"]),
        writer_read_only=str(writer["read_only"]),
        reader_read_only=str(reader["read_only"]),
        observer_read_only=str(observer["read_only"]),
        autocommit="off",
    )


__all__ = [
    "AUDIT_TABLE",
    "ApprovalEnvironment",
    "ApprovalFixture",
    "BASE_DDL",
    "BUDGET_FIELDS",
    "DECISION_TABLE",
    "LEDGER_TABLE",
    "MAPS",
    "ORDER_FIELDS",
    "OUTBOX_TABLE",
    "OUTCOME_TABLE",
    "PROVIDER_NAME",
    "PostgresApprovalObserver",
    "SESSION",
    "bound_next",
    "bound_root",
    "build_fixture",
    "deployment",
    "environment",
    "host_update_order",
    "read_grants",
    "request_parameters",
    "request_requester",
]
