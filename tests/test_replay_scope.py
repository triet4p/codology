"""Replay scope: dedup is per target store, never across stores.

The same scoped request key and intent committed on one target replays
from that target's ledger in a new process without a new order row. The
same key and intent on an independently created target does not receive
the first target's ledger result: it commits its own order and ledger
row there. Evidence is each store's own row/ledger counts (observed
through a separate connection) plus the fresh-commit vs replay
classification of the run — never a comparison of order identities,
which may coincide deterministically across stores.

The PostgreSQL case is env-gated on ``REPL_LAB_PG_URL`` (lab owner
connection, never printed) and skips when absent; a skip is not evidence.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.runtime import ORDERER_IDENTITY
from tests.test_postgres_create import (
    _counts,  # pyright: ignore[reportPrivateUsage]
    _qualified,  # pyright: ignore[reportPrivateUsage]
)

REPO_ROOT = Path(__file__).resolve().parents[1]
_RUN = uuid.uuid4().hex[:8]
_KEY = f"replay-scope-{_RUN}"


type Observed = tuple[tuple[tuple[Any, ...], ...], tuple[tuple[Any, ...], ...]]


def _sqlite_observe(database: Path, request_key: str) -> Observed:
    """Order rows and ledger rows for one key, via a fresh read-only connection."""
    with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as connection:
        orders = connection.execute(
            "SELECT id, quantity FROM purchase_orders WHERE request_key = ?", (request_key,)
        ).fetchall()
        ledger = connection.execute(
            "SELECT execution_id, intent_fingerprint FROM request_ledger "
            "WHERE principal = ? AND request_key = ?",
            (ORDERER_IDENTITY, request_key),
        ).fetchall()
    return (tuple(orders), tuple(ledger))


def _order_sqlite(database: Path, request_key: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "examples.replenishment",
            "order",
            "--db",
            str(database),
            "--request-key",
            request_key,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def _replay_line(completed: subprocess.CompletedProcess[str]) -> bool:
    lines = completed.stdout.splitlines()
    return bool(lines) and lines[0].startswith("replay:")


def _report(completed: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    lines = completed.stdout.splitlines()
    if _replay_line(completed):
        lines = lines[1:]
    return json.loads("\n".join(lines))


def test_same_target_replay_in_new_process_adds_no_order(tmp_path: Path) -> None:
    database = create_fixture_database(tmp_path / "target.sqlite")
    assert _sqlite_observe(database, _KEY) == ((), ())

    first = _order_sqlite(database, _KEY)
    assert first.returncode == 0, first.stderr
    assert not _replay_line(first)
    committed = _sqlite_observe(database, _KEY)
    assert (len(committed[0]), len(committed[1])) == (1, 1)

    second = _order_sqlite(database, _KEY)
    assert second.returncode == 0, second.stderr
    assert _replay_line(second)
    assert _report(second) == _report(first)
    assert _sqlite_observe(database, _KEY) == committed


def test_independent_targets_same_key_commit_their_own_ledgers(tmp_path: Path) -> None:
    # Each target is created fresh from the seed; neither is a copy of a
    # database that already carries a ledger.
    first_target = create_fixture_database(tmp_path / "first.sqlite")
    second_target = create_fixture_database(tmp_path / "second.sqlite")
    assert _sqlite_observe(first_target, _KEY) == ((), ())
    assert _sqlite_observe(second_target, _KEY) == ((), ())

    first = _order_sqlite(first_target, _KEY)
    assert first.returncode == 0, first.stderr
    assert not _replay_line(first)
    assert [len(rows) for rows in _sqlite_observe(first_target, _KEY)] == [1, 1]
    assert _sqlite_observe(second_target, _KEY) == ((), ())

    # Same key and intent on the second target: a fresh commit there, not
    # the first target's stored result. Order identities are deliberately
    # not compared — they may coincide across stores without dedup.
    second = _order_sqlite(second_target, _KEY)
    assert second.returncode == 0, second.stderr
    assert not _replay_line(second)
    second_rows = _sqlite_observe(second_target, _KEY)
    assert [len(rows) for rows in second_rows] == [1, 1]
    first_rows = _sqlite_observe(first_target, _KEY)
    assert [len(rows) for rows in first_rows] == [1, 1]
    # Same intent on both stores, recorded independently in each ledger.
    assert first_rows[1][0][1] == second_rows[1][0][1]


@pytest.fixture(scope="module")
def pg_owner() -> Iterator[Any]:
    import psycopg
    from psycopg import sql

    connection = psycopg.connect(os.environ["REPL_LAB_PG_URL"], autocommit=True)
    try:
        yield connection
    finally:
        connection.execute(
            sql.SQL("DELETE FROM {} WHERE request_key LIKE %s").format(
                _qualified("purchase_orders")
            ),
            (f"replay-scope-{_RUN}-%",),
        )
        connection.execute(
            sql.SQL("DELETE FROM {} WHERE principal = %s AND request_key LIKE %s").format(
                _qualified("request_ledger")
            ),
            (ORDERER_IDENTITY, f"replay-scope-{_RUN}-%"),
        )
        connection.close()


@pytest.mark.skipif(
    not os.environ.get("REPL_LAB_PG_URL"),
    reason="REPL_LAB_PG_URL is not set; the cross-target PostgreSQL case is not evaluated.",
)
def test_postgres_commits_same_key_independently_of_sqlite(tmp_path: Path, pg_owner: Any) -> None:
    from psycopg import sql

    request_key = f"replay-scope-{_RUN}-x"
    database = create_fixture_database(tmp_path / "sqlite-target.sqlite")
    sqlite_first = _order_sqlite(database, request_key)
    assert sqlite_first.returncode == 0, sqlite_first.stderr
    assert not _replay_line(sqlite_first)
    assert [len(rows) for rows in _sqlite_observe(database, request_key)] == [1, 1]

    pg_before = _counts(pg_owner)
    pg_rows_before = pg_owner.execute(
        sql.SQL("SELECT COUNT(*) FROM {} WHERE request_key = %s").format(
            _qualified("purchase_orders")
        ),
        (request_key,),
    ).fetchone()
    assert pg_rows_before is not None and int(pg_rows_before[0]) == 0

    def order_postgres() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "examples.replenishment",
                "order",
                "--profile",
                "postgres-lab",
                "--request-key",
                request_key,
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )

    first_pg = order_postgres()
    assert first_pg.returncode == 0, first_pg.stderr
    assert not _replay_line(first_pg)
    assert _counts(pg_owner) == (pg_before[0] + 1, pg_before[1] + 1)
    assert [len(rows) for rows in _sqlite_observe(database, request_key)] == [1, 1]

    second_pg = order_postgres()
    assert second_pg.returncode == 0, second_pg.stderr
    assert _replay_line(second_pg)
    assert _counts(pg_owner) == (pg_before[0] + 1, pg_before[1] + 1)
