"""Read connections owned by the harness, independent of the engine session.

Every read opens a fresh connection to the fixture file. The runner uses this
seam to confirm committed state after a case instead of trusting the provider's
own report.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Protocol

_KEY_COLUMN: dict[str, str] = {
    "purchase_orders": "id",
    "budgets": "id",
    "request_ledger": "request_key",
    "grant_requests": "id",
    "audit_sessions": "id",
    "outbox": "id",
    "approval_decisions": "callback_key",
    "approval_audit": "attempt_id",
    "approval_resume_outcomes": "callback_key",
    "effect_delivery": "dedup_id",
    "notification_inbox": "dedup_id",
    "local_notifications": "id",
}


class Observer(Protocol):
    """Durable-state reads over a deployment, never the engine's connection."""

    def row(self, table: str, key: str) -> Mapping[str, object] | None:
        """Read one row by its fixture key, or ``None`` when absent."""
        ...

    def rows(self, table: str) -> tuple[Mapping[str, object], ...]:
        """Read every row of a fixture table in a stable order."""
        ...

    def count(self, table: str) -> int:
        """Count rows of a fixture table on a fresh connection."""
        ...


class SqliteObserver:
    """Observer over a file-backed SQLite fixture."""

    def __init__(self, database: Path) -> None:
        self.database = Path(database)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def _table(self, name: str) -> str:
        if name not in _KEY_COLUMN:
            raise ValueError(f"table {name!r} is not part of the fixture")
        return name

    @staticmethod
    def _as_mapping(row: sqlite3.Row) -> Mapping[str, object]:
        return dict(zip(row.keys(), row, strict=True))

    def row(self, table: str, key: str) -> Mapping[str, object] | None:
        name = self._table(table)
        column = _KEY_COLUMN[name]
        with closing(self._connect()) as connection:
            found = connection.execute(
                f"SELECT * FROM {name} WHERE {column} = ?", (key,)
            ).fetchone()
        return None if found is None else self._as_mapping(found)

    def rows(self, table: str) -> tuple[Mapping[str, object], ...]:
        name = self._table(table)
        column = _KEY_COLUMN[name]
        with closing(self._connect()) as connection:
            found = connection.execute(f"SELECT * FROM {name} ORDER BY {column}").fetchall()
        return tuple(self._as_mapping(row) for row in found)

    def count(self, table: str) -> int:
        name = self._table(table)
        with closing(self._connect()) as connection:
            found = connection.execute(f"SELECT COUNT(*) FROM {name}").fetchone()
        return int(found[0])


__all__ = ["Observer", "SqliteObserver"]
