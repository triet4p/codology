"""Host-owned exact-pin persistence for committed request replay."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit
from codology.read.mapping import ResourceBinding

MIGRATION_VERSION = 1


class PinnedResumeSQLiteUnit(ResumeSQLiteUnit):
    def __init__(
        self,
        connection: sqlite3.Connection,
        resources: Mapping[str, ResourceBinding],
        ledger_table: str,
        decision_table: str,
        resume_table: str,
        outbox_table: str,
        effect_dedup: str | None,
        candidate_pin: str,
    ) -> None:
        super().__init__(
            connection,
            resources,
            ledger_table,
            decision_table,
            resume_table,
            outbox_table,
            effect_dedup,
        )
        self._candidate_pin = candidate_pin

    def transition_committed(
        self, execution_id: str, fingerprint: str, action_version: str, payload: str
    ) -> bool:
        self._require_open()
        cursor = self._connection.execute(
            "UPDATE request_ledger SET candidate_pin = ? "
            "WHERE execution_id = ? AND status = 'AWAITING_APPROVAL'",
            (self._candidate_pin, execution_id),
        )
        if cursor.rowcount != 1:
            return False
        return super().transition_committed(execution_id, fingerprint, action_version, payload)


class PinnedResumeSQLiteProvider(ResumeSQLiteProvider):
    def __init__(
        self,
        provider: SQLiteProvider,
        candidate_pin: str,
        before_resume_unit: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(provider)
        self._candidate_pin = candidate_pin
        self._before_resume_unit = before_resume_unit

    def _new_unit(self, connection: sqlite3.Connection) -> ResumeSQLiteUnit:
        unit = PinnedResumeSQLiteUnit(
            connection,
            self.resources,
            self._provider.ledger_table,
            self._provider.decision_table,
            self.resume_table,
            self._provider.outbox_table,
            self._provider.effect_dedup,
            self._candidate_pin,
        )
        if self._before_resume_unit is not None:
            self._before_resume_unit()
        return unit


def migrate(database: Path, backup: Path) -> None:
    """Add the nullable pin column with a version marker and pre-change backup."""
    database = database.resolve()
    backup = backup.resolve()
    with closing(sqlite3.connect(database)) as connection:
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(request_ledger)")}
        if not columns:
            raise RuntimeError("request_ledger is missing")
        marker_exists = (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                "AND name = 'evolution_host_migrations'"
            ).fetchone()
            is not None
        )
        if "candidate_pin" in columns:
            if not marker_exists:
                raise RuntimeError("candidate_pin exists without its migration marker")
            row = connection.execute(
                "SELECT version FROM evolution_host_migrations WHERE name = 'committed_replay_pin'"
            ).fetchone()
            if row != (MIGRATION_VERSION,):
                raise RuntimeError("committed replay pin migration version is inconsistent")
            return
        if marker_exists:
            raise RuntimeError("committed replay pin migration marker exists without its column")
        if backup.exists():
            raise FileExistsError(backup)
        backup.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(backup)) as backup_connection:
            connection.backup(backup_connection)
        with closing(sqlite3.connect(backup)) as backup_connection:
            backup_columns = {
                str(row[1])
                for row in backup_connection.execute("PRAGMA table_info(request_ledger)")
            }
        if backup_columns != columns:
            backup.unlink(missing_ok=True)
            raise RuntimeError("replay pin migration backup does not match source schema")
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("ALTER TABLE request_ledger ADD COLUMN candidate_pin TEXT")
            connection.execute(
                "CREATE TABLE evolution_host_migrations ("
                "name TEXT PRIMARY KEY, version INTEGER NOT NULL)"
            )
            connection.execute(
                "INSERT INTO evolution_host_migrations (name, version) VALUES (?, ?)",
                ("committed_replay_pin", MIGRATION_VERSION),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise


def read_committed_pin(
    database: Path,
    tenant: str,
    principal: str,
    action: str,
    request_key: str,
) -> tuple[str, str | None] | None:
    """Read status and pin by the complete request-ledger identity."""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        row = connection.execute(
            "SELECT status, candidate_pin FROM request_ledger "
            "WHERE tenant = ? AND principal = ? AND action = ? AND request_key = ?",
            (tenant, principal, action, request_key),
        ).fetchone()
    if row is None:
        return None
    return str(row[0]), None if row[1] is None else str(row[1])


__all__ = [
    "MIGRATION_VERSION",
    "PinnedResumeSQLiteProvider",
    "PinnedResumeSQLiteUnit",
    "migrate",
    "read_committed_pin",
]
