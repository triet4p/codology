from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from examples.evolution_pending.replay_pin import (
    PinnedResumeSQLiteUnit,
    migrate,
    read_committed_pin,
)


def _legacy_database(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "CREATE TABLE request_ledger ("
            "tenant TEXT NOT NULL, principal TEXT NOT NULL, action TEXT NOT NULL, "
            "request_key TEXT NOT NULL, intent_fingerprint TEXT NOT NULL, "
            "execution_id TEXT NOT NULL, action_version TEXT NOT NULL, "
            "status TEXT NOT NULL, payload TEXT NOT NULL, "
            "PRIMARY KEY (tenant, principal, action, request_key))"
        )
        connection.execute(
            "INSERT INTO request_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("t", "p", "a", "legacy", "f", "e-legacy", "v1", "COMMITTED", "{}"),
        )
        connection.commit()


def test_pin_migration_preserves_legacy_rows_and_keeps_backup_unmodified(tmp_path: Path) -> None:
    database = tmp_path / "business.sqlite3"
    backup = tmp_path / "before-pin.sqlite3"
    _legacy_database(database)

    migrate(database, backup)

    assert read_committed_pin(database, "t", "p", "a", "legacy") == ("COMMITTED", None)
    with closing(sqlite3.connect(backup)) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(request_ledger)")}
        row = connection.execute(
            "SELECT status, payload FROM request_ledger WHERE request_key = 'legacy'"
        ).fetchone()
    assert "candidate_pin" not in columns
    assert row == ("COMMITTED", "{}")
    migrate(database, backup)


def test_committed_pin_lookup_uses_full_ledger_identity(tmp_path: Path) -> None:
    database = tmp_path / "scoped-pin.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "CREATE TABLE request_ledger (tenant TEXT NOT NULL, principal TEXT NOT NULL, "
            "action TEXT NOT NULL, request_key TEXT NOT NULL, intent_fingerprint TEXT NOT NULL, "
            "execution_id TEXT NOT NULL, action_version TEXT NOT NULL, status TEXT NOT NULL, "
            "payload TEXT NOT NULL, candidate_pin TEXT, "
            "PRIMARY KEY (tenant, principal, action, request_key))"
        )
        connection.executemany(
            "INSERT INTO request_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    "00-other",
                    "other-user",
                    "other.action",
                    "shared-key",
                    "f2",
                    "e2",
                    "v1",
                    "COMMITTED",
                    "{}",
                    '{"revision":"B2"}',
                ),
                (
                    "tenant-a",
                    "procurement-requester",
                    "procurement.approve_purchase_order",
                    "shared-key",
                    "f1",
                    "e1",
                    "v1",
                    "COMMITTED",
                    "{}",
                    '{"revision":"B1"}',
                ),
            ),
        )
        connection.commit()
        first_unscoped_pin = connection.execute(
            "SELECT candidate_pin FROM request_ledger NOT INDEXED WHERE request_key = ?",
            ("shared-key",),
        ).fetchone()[0]

    assert first_unscoped_pin == '{"revision":"B2"}'
    assert read_committed_pin(
        database,
        "tenant-a",
        "procurement-requester",
        "procurement.approve_purchase_order",
        "shared-key",
    ) == ("COMMITTED", '{"revision":"B1"}')


def test_committed_pin_and_ledger_transition_rollback_together(tmp_path: Path) -> None:
    database = tmp_path / "resume.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "CREATE TABLE request_ledger (execution_id TEXT, status TEXT, "
            "intent_fingerprint TEXT, action_version TEXT, payload TEXT, candidate_pin TEXT)"
        )
        connection.execute(
            "INSERT INTO request_ledger VALUES ('e1', 'AWAITING_APPROVAL', 'f', 'v1', "
            "'waiting', NULL)"
        )
        connection.commit()

    connection = sqlite3.connect(database, isolation_level=None)
    connection.execute("BEGIN IMMEDIATE")
    unit = PinnedResumeSQLiteUnit(
        connection,
        {},
        "request_ledger",
        "approval_decisions",
        "approval_resume_outcomes",
        "outbox",
        None,
        candidate_pin='{"revision":"B1"}',
    )
    try:
        assert unit.transition_committed("e1", "f", "v1", '{"result":1}')
        raise RuntimeError("simulated interruption before transaction commit")
    except RuntimeError:
        unit.rollback()
    finally:
        unit.close()

    with closing(sqlite3.connect(database)) as check:
        assert check.execute(
            "SELECT status, candidate_pin, payload FROM request_ledger WHERE execution_id='e1'"
        ).fetchone() == ("AWAITING_APPROVAL", None, "waiting")

    connection = sqlite3.connect(database, isolation_level=None)
    connection.execute("BEGIN IMMEDIATE")
    unit = PinnedResumeSQLiteUnit(
        connection,
        {},
        "request_ledger",
        "approval_decisions",
        "approval_resume_outcomes",
        "outbox",
        None,
        candidate_pin='{"revision":"B1"}',
    )
    assert unit.transition_committed("e1", "f", "v1", '{"result":1}')
    unit.commit()
    unit.close()
    with closing(sqlite3.connect(database)) as check:
        assert check.execute(
            "SELECT status, candidate_pin, payload FROM request_ledger WHERE execution_id='e1'"
        ).fetchone() == ("COMMITTED", '{"revision":"B1"}', '{"result":1}')
