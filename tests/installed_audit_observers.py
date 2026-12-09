"""Independent read-only observers for the installed audit matrix.

Parent-side only: fresh SQLite connections over the business database
files — audit rows and business rows — never through gate code.
"""

# pyright: reportUnusedFunction=false

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

_FACT_COLUMNS = (
    "event_id, occurred_at, actor_ref, tenant_id, scopes_json, operation_kind, "
    "definition_identity, definition_version, decision_class, outcome_class, "
    "policy_revision, correlation_id, changes_json, supersedes_event_id"
)
_FACT_KEYS = {
    "event_id",
    "occurred_at",
    "actor_ref",
    "tenant_id",
    "scopes",
    "operation_kind",
    "definition_identity",
    "definition_version",
    "decision_class",
    "outcome_class",
    "policy_revision",
    "correlation_id",
    "changes",
    "supersedes_event_id",
}


def _rows(
    database: Path, statement: str, values: tuple[object, ...] = ()
) -> list[tuple[object, ...]]:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        return list(connection.execute(statement, values).fetchall())


def _facts(database: Path) -> list[tuple[object, ...]]:
    return _rows(database, f"SELECT {_FACT_COLUMNS} FROM business_audit ORDER BY rowid")
