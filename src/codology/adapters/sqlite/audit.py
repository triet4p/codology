"""SQLite storage for business audit facts in the business database.

The audit table lives beside the ledger, decision and outbox tables of the
same database file, so a provider unit enlists a mandatory fact in the very
transaction that commits the business outcome. Attempt facts use a short
independent transaction on a fresh connection. This module owns only
storage: it grants no read or export authority; auditor admission is a
separate host gate built on top of these rows.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing, suppress
from pathlib import Path
from typing import cast

from codology.actions.audit import (
    AuditChange,
    AuditFact,
    AuditRecorder,
    AuditSinkUnavailable,
    DecisionClass,
    OperationKind,
    OutcomeClass,
)

AUDIT_TABLE = "business_audit"

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_COLUMNS = (
    "event_id",
    "occurred_at",
    "actor_ref",
    "tenant_id",
    "scopes_json",
    "operation_kind",
    "definition_identity",
    "definition_version",
    "decision_class",
    "outcome_class",
    "policy_revision",
    "correlation_id",
    "changes_json",
    "supersedes_event_id",
)


def _identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.match(value):
        raise ValueError(f"{label} must be a plain SQL identifier.")
    return value


def audit_table_ddl(table: str = AUDIT_TABLE) -> tuple[str, ...]:
    """The append-only audit table and its correlation/scope indexes."""
    name = _identifier(table, "audit table")
    return (
        f"CREATE TABLE IF NOT EXISTS {name} ("
        "event_id TEXT PRIMARY KEY, occurred_at TEXT NOT NULL, actor_ref TEXT NOT NULL, "
        "tenant_id TEXT NOT NULL, scopes_json TEXT NOT NULL, operation_kind TEXT NOT NULL, "
        "definition_identity TEXT NOT NULL, definition_version TEXT NOT NULL, "
        "decision_class TEXT NOT NULL, outcome_class TEXT NOT NULL, "
        "policy_revision TEXT NOT NULL, correlation_id TEXT NOT NULL, "
        "changes_json TEXT NOT NULL, supersedes_event_id TEXT NOT NULL)",
        f"CREATE INDEX IF NOT EXISTS {name}_correlation_idx ON {name} (tenant_id, correlation_id)",
        f"CREATE INDEX IF NOT EXISTS {name}_scope_idx "
        f"ON {name} (tenant_id, definition_identity, definition_version)",
    )


def ensure_audit_table(
    database: str | Path, table: str = AUDIT_TABLE, timeout: float = 10.0
) -> None:
    """Create the audit table when the host database is provisioned.

    A database that cannot be opened or written raises
    :class:`AuditSinkUnavailable`; never a silently missing table that a
    later mandatory fact would discover only at commit time.
    """
    path = Path(database)
    try:
        with closing(sqlite3.connect(path, timeout=timeout, isolation_level=None)) as connection:
            connection.execute(f"PRAGMA busy_timeout = {round(timeout * 1000)}")
            for statement in audit_table_ddl(table):
                connection.execute(statement)
    except sqlite3.Error as exc:
        raise AuditSinkUnavailable(f"the audit table cannot be provisioned: {exc}") from exc


def insert_audit_fact(connection: sqlite3.Connection, table: str, fact: AuditFact) -> None:
    """Append one fact on an open transaction; sqlite errors propagate."""
    name = _identifier(table, "audit table")
    statement = (
        f"INSERT INTO {name} ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' for _ in _COLUMNS)})"
    )
    values = (
        fact.event_id,
        fact.occurred_at,
        fact.actor_ref,
        fact.tenant_id,
        json.dumps(list(fact.scopes), separators=(",", ":")),
        fact.operation_kind,
        fact.definition_identity,
        fact.definition_version,
        fact.decision_class,
        fact.outcome_class,
        fact.policy_revision,
        fact.correlation_id,
        json.dumps(
            [[change.resource, change.key, change.version] for change in fact.changes],
            separators=(",", ":"),
        ),
        fact.supersedes_event_id,
    )
    connection.execute(statement, values)


def decode_audit_fact(row: Mapping[str, object]) -> AuditFact:
    """Decode one stored row, failing closed on malformed content."""
    scopes = cast(Sequence[object], json.loads(str(row["scopes_json"])))
    raw_changes = cast(Sequence[object], json.loads(str(row["changes_json"])))
    changes = tuple(
        AuditChange(str(item[0]), str(item[1]), int(item[2]))  # type: ignore[index]
        for item in cast(Sequence[Sequence[object]], raw_changes)
    )
    try:
        return AuditFact(
            event_id=str(row["event_id"]),
            occurred_at=str(row["occurred_at"]),
            actor_ref=str(row["actor_ref"]),
            tenant_id=str(row["tenant_id"]),
            scopes=tuple(str(scope) for scope in scopes),
            operation_kind=cast(OperationKind, row["operation_kind"]),
            definition_identity=str(row["definition_identity"]),
            definition_version=str(row["definition_version"]),
            decision_class=cast(DecisionClass, row["decision_class"]),
            outcome_class=cast(OutcomeClass, row["outcome_class"]),
            policy_revision=str(row["policy_revision"]),
            correlation_id=str(row["correlation_id"]),
            changes=changes,
            supersedes_event_id=str(row["supersedes_event_id"]),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise AuditSinkUnavailable(f"a stored audit fact cannot be trusted: {exc}") from exc


class SqliteAuditRecorder:
    """Record and read back facts in one SQLite business database file."""

    def __init__(
        self, database: str | Path, table: str = AUDIT_TABLE, timeout: float = 10.0
    ) -> None:
        self.database = Path(database)
        self.table = _identifier(table, "audit table")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be a positive number.")
        self.timeout = float(timeout)
        ensure_audit_table(self.database, self.table, self.timeout)

    def record_attempt(self, fact: AuditFact) -> None:
        """Append one fact on a short ``BEGIN IMMEDIATE`` unit."""
        try:
            with closing(
                sqlite3.connect(self.database, timeout=self.timeout, isolation_level=None)
            ) as connection:
                connection.execute(f"PRAGMA busy_timeout = {round(self.timeout * 1000)}")
                connection.execute("BEGIN IMMEDIATE")
                try:
                    insert_audit_fact(connection, self.table, fact)
                    connection.execute("COMMIT")
                except BaseException:
                    with suppress(sqlite3.Error):
                        connection.execute("ROLLBACK")
                    raise
        except sqlite3.Error as exc:
            raise AuditSinkUnavailable(f"an audit attempt fact was not recorded: {exc}") from exc

    def find_correlation(self, correlation_id: str) -> tuple[AuditFact, ...]:
        """Read every fact under one correlation id, in append order."""
        statement = (
            f"SELECT {', '.join(_COLUMNS)} FROM {self.table} "
            "WHERE correlation_id = ? ORDER BY rowid"
        )
        try:
            with closing(
                sqlite3.connect(self.database, timeout=self.timeout, isolation_level=None)
            ) as connection:
                connection.execute("PRAGMA query_only = ON")
                rows = connection.execute(statement, (correlation_id,)).fetchall()
        except sqlite3.Error as exc:
            raise AuditSinkUnavailable(f"audit facts cannot be read back: {exc}") from exc
        return tuple(decode_audit_fact(dict(zip(_COLUMNS, row, strict=True))) for row in rows)


class _UnavailableRecorder:
    """A recorder whose sink could not be provisioned; every use fails closed."""

    def record_attempt(self, fact: AuditFact) -> None:
        raise AuditSinkUnavailable("the audit sink is unavailable.")

    def find_correlation(self, correlation_id: str) -> tuple[AuditFact, ...]:
        raise AuditSinkUnavailable("the audit sink is unavailable.")


def recorder_for_provider(provider: object) -> AuditRecorder | None:
    """Derive the recorder for a SQLite-family provider, or ``None``.

    Providers without a single business database file have no recorder
    here; callers that require mandatory recording must pass one explicitly
    and fail closed when a fact cannot be enlisted. A provider whose sink
    cannot be provisioned yields a recorder that refuses every fact, so a
    mandatory recording still fails closed inside the business unit.
    """
    database = getattr(provider, "database", None)
    table = getattr(provider, "business_audit_table", None)
    if database is None:
        for attribute in ("_inner", "inner"):
            inner = getattr(provider, attribute, None)
            if inner is not None:
                return recorder_for_provider(inner)
    if database is None or table is None:
        return None
    timeout = getattr(provider, "timeout", 10.0)
    try:
        return SqliteAuditRecorder(Path(cast(str | Path, database)), str(table), float(timeout))
    except AuditSinkUnavailable:
        return _UnavailableRecorder()


__all__ = [
    "AUDIT_TABLE",
    "SqliteAuditRecorder",
    "audit_table_ddl",
    "decode_audit_fact",
    "ensure_audit_table",
    "insert_audit_fact",
    "recorder_for_provider",
]
