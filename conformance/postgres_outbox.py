"""PostgreSQL transactional-outbox conformance on the break-glass declarations.

One private server schema holds physically renamed grant and audit-session
tables, the request ledger and an effect outbox. Declarations, handlers and the
engine commit boundary are imported unchanged; only the provider, the schema
and the independent observer belong to this fixture. Nothing here delivers an
effect or advances an outbox status.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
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
from codology.read.query import Comparison, OrderBy, QueryPage, ReadGrant, VersionedRef, query
from conformance.fieldmap import FieldMap
from conformance.postgres import PostgresConfig, PostgresReadProvider, schema_for
from conformance.postgres_unit import PostgresWriteProvider
from examples.break_glass_access import model
from examples.break_glass_access.access_control import GrantRequest
from examples.break_glass_access.database import SCOPE, TENANT
from examples.break_glass_access.security_audit import AuditSession
from examples.break_glass_access.wiring import (
    AUDIT_KEY,
    CHILD_KEY,
    GRANT_KEY,
    REASON,
    ROOT_KEY,
    SESSION_PERMISSION,
    grants,
    requester,
)

SESSION = "postgres:break_glass"
PROVIDER_NAME = "postgres-break-glass"
OUTBOX_TABLE = "outbox_entry"
LEDGER_TABLE = "ledger_entry"

BASE_DDL = """
CREATE TABLE grant_doc (
    grant_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    grant_status TEXT NOT NULL,
    duration_mins INTEGER NOT NULL,
    sensitivity_level TEXT NOT NULL,
    rev INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, grant_key)
);
CREATE TABLE session_doc (
    session_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    session_status TEXT NOT NULL,
    rev INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, session_key)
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

OUTBOX_DDL = """
CREATE TABLE outbox_entry (
    id TEXT PRIMARY KEY,
    dedup_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,
    CONSTRAINT outbox_dedup UNIQUE (dedup_id)
);
"""

FAULT_OUTBOX_DDL = """
CREATE TABLE outbox_entry (
    id TEXT PRIMARY KEY,
    dedup_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status = 'DELIVERED'),
    CONSTRAINT outbox_dedup UNIQUE (dedup_id)
);
"""

GRANT_FIELDS = FieldMap(
    identity=cast(str, GrantRequest.identity),
    definition_version=cast(str, GrantRequest.version),
    table="grant_doc",
    fields={
        "id": "grant_key",
        "version": "rev",
        "tenant": "tenant_id",
        "scope": "scope_id",
        "status": "grant_status",
        "duration_minutes": "duration_mins",
        "sensitivity": "sensitivity_level",
    },
    value_types={
        "id": str,
        "version": int,
        "tenant": str,
        "scope": str,
        "status": str,
        "duration_minutes": int,
        "sensitivity": str,
    },
)

SESSION_FIELDS = FieldMap(
    identity=cast(str, AuditSession.identity),
    definition_version=cast(str, AuditSession.version),
    table="session_doc",
    fields={
        "id": "session_key",
        "version": "rev",
        "tenant": "tenant_id",
        "scope": "scope_id",
        "status": "session_status",
    },
    value_types={
        "id": str,
        "version": int,
        "tenant": str,
        "scope": str,
        "status": str,
    },
)

MAPS = (GRANT_FIELDS, SESSION_FIELDS)

SEED_GRANT = ("AGR-1", TENANT, SCOPE, "PENDING", 30, "ROUTINE", 1)
SEED_SESSION = ("AS-1", TENANT, SCOPE, "NEW", 1)

_GRANT_COLUMNS = (
    "id",
    "tenant",
    "scope",
    "status",
    "duration_minutes",
    "sensitivity",
    "version",
)
_SESSION_COLUMNS = ("id", "tenant", "scope", "status", "version")

_TABLES: Mapping[str, tuple[str, FieldMap | None, str]] = {
    "grant_requests": (GRANT_FIELDS.table, GRANT_FIELDS, "id"),
    "audit_sessions": (SESSION_FIELDS.table, SESSION_FIELDS, "id"),
    "request_ledger": (LEDGER_TABLE, None, "request_key"),
    "outbox": (OUTBOX_TABLE, None, "id"),
}


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    # psycopg's stub models the default tuple row factory; dict_row is a
    # runtime-supported factory whose rows are plain mappings.
    raw = psycopg.connect(dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
    return cast(psycopg.Connection[DictRow], raw)


def _ddl(outbox_ddl: str | None) -> str:
    return BASE_DDL if outbox_ddl is None else BASE_DDL + outbox_ddl


def _seed_digest() -> str:
    return hashlib.sha256(repr((SEED_GRANT, SEED_SESSION)).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class OutboxFixture:
    """Non-secret fingerprints and sizes of one seeded case schema."""

    schema: str
    ddl_sha256: str
    seed_sha256: str
    grant_rows: int
    session_rows: int


def build_fixture(
    config: PostgresConfig,
    case: Path,
    *,
    outbox_ddl: str | None = OUTBOX_DDL,
) -> OutboxFixture:
    """Create and seed one private schema on the dedicated writer endpoint."""
    schema = schema_for(case, config)
    ddl = _ddl(outbox_ddl)
    with closing(_connect(config.writer_dsn)) as connection:
        connection.autocommit = True
        connection.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
        )
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL(cast(LiteralString, ddl)))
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
        connection.execute(
            sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(GRANT_FIELDS.table),
                sql.SQL(", ").join(
                    sql.Identifier(GRANT_FIELDS.physical(name)) for name in _GRANT_COLUMNS
                ),
                sql.SQL(", ").join(sql.Placeholder() for _ in _GRANT_COLUMNS),
            ),
            SEED_GRANT,
        )
        connection.execute(
            sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(SESSION_FIELDS.table),
                sql.SQL(", ").join(
                    sql.Identifier(SESSION_FIELDS.physical(name)) for name in _SESSION_COLUMNS
                ),
                sql.SQL(", ").join(sql.Placeholder() for _ in _SESSION_COLUMNS),
            ),
            SEED_SESSION,
        )
    return OutboxFixture(
        schema=schema,
        ddl_sha256=hashlib.sha256(ddl.encode()).hexdigest(),
        seed_sha256=_seed_digest(),
        grant_rows=1,
        session_rows=1,
    )


class OutboxObserver:
    """Independent reads on the observer role, outside every engine session."""

    def __init__(self, config: PostgresConfig, case: Path) -> None:
        self.schema = schema_for(case, config)
        self.dsn = config.observer_dsn

    def _spec(self, table: str) -> tuple[str, FieldMap | None, str]:
        try:
            return _TABLES[table]
        except KeyError:
            raise ValueError(f"table {table!r} is not part of the outbox fixture") from None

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
            raise ValueError("the outbox fixture counted a non-integer value.")
        return value


def outbox_provider(
    config: PostgresConfig,
    case: Path,
    *,
    outbox_table: str | None = OUTBOX_TABLE,
    effect_dedup: str | None = SESSION,
) -> PostgresWriteProvider:
    """Open the break-glass session through the real PostgreSQL write adapter."""
    return PostgresWriteProvider(
        config=config,
        case=case,
        session=SESSION,
        maps=MAPS,
        outbox_table=outbox_table,
        effect_dedup=effect_dedup,
    )


def deployment(
    *,
    capabilities: frozenset[Capability] = frozenset(
        {Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}
    ),
    session: str = SESSION,
    effect_dedup: str | None = SESSION,
    enlist_outbox: bool = True,
    outbox_session: str | None = None,
) -> Deployment:
    """One session hosts both business resources, the ledger and the outbox."""
    enlistments = [
        Enlistment(GRANT_KEY.identity, PROVIDER_NAME, session),
        Enlistment(AUDIT_KEY.identity, PROVIDER_NAME, session),
    ]
    if enlist_outbox:
        enlistments.append(Enlistment(OUTBOX_RESOURCE, PROVIDER_NAME, outbox_session or session))
    return Deployment(
        providers=(Provider(PROVIDER_NAME, "postgresql", capabilities, effect_dedup=effect_dedup),),
        enlistments=tuple(enlistments),
        delegations=(
            DelegationGrant(
                ROOT_KEY.identity,
                CHILD_KEY.identity,
                SESSION_PERMISSION,
                DelegationPrincipal.REQUESTER,
            ),
        ),
    )


def bound_root() -> BoundAction:
    """Bind the shipped break-glass action to the outbox deployment."""
    return bind_action(snapshot(model.link_model()), deployment(), ROOT_KEY)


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
        "request": _ref(reader, GRANT_KEY, GrantRequest, "AGR-1"),
        "session": _ref(reader, AUDIT_KEY, AuditSession, "AS-1"),
        "reason": REASON,
    }


def read_grants() -> Mapping[DefinitionKey, ReadGrant]:
    """Host-issued read grants for the two break-glass resources."""
    return grants()


@dataclass(frozen=True, slots=True)
class OutboxEnvironment:
    """Non-secret physical facts recorded for one case schema."""

    ddl_sha256: str
    seed_sha256: str
    isolation: str
    writer_read_only: str
    reader_read_only: str
    observer_read_only: str
    autocommit: str


def environment(config: PostgresConfig) -> OutboxEnvironment:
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
    return OutboxEnvironment(
        ddl_sha256=hashlib.sha256(_ddl(OUTBOX_DDL).encode()).hexdigest(),
        seed_sha256=_seed_digest(),
        isolation=str(writer["isolation"]),
        writer_read_only=str(writer["read_only"]),
        reader_read_only=str(reader["read_only"]),
        observer_read_only=str(observer["read_only"]),
        autocommit="off",
    )


__all__ = [
    "BASE_DDL",
    "FAULT_OUTBOX_DDL",
    "GRANT_FIELDS",
    "LEDGER_TABLE",
    "MAPS",
    "OUTBOX_DDL",
    "OUTBOX_TABLE",
    "OutboxEnvironment",
    "OutboxFixture",
    "OutboxObserver",
    "PROVIDER_NAME",
    "SESSION",
    "SESSION_FIELDS",
    "bound_root",
    "build_fixture",
    "deployment",
    "environment",
    "outbox_provider",
    "read_grants",
    "request_parameters",
]
