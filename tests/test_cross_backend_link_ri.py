"""Physical Link RI on both backends inside the cross-backend host harness.

The same authority source, verifier-bound session and live policy are built for
each backend; the shipped link declarations and bindings are preflighted, and
the physical FK/unique constraints are exercised with synthetic rows and read
back on an independent observer. Link traversal itself stays an S9 non-goal and
is not claimed here.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import LiteralString, cast

import psycopg
import pytest
from cross_backend_support import POSTGRES, SUBJECT, TENANT_A, Case, build_case
from psycopg import sql

from conformance.links import (
    LINK_BINDINGS,
    ONE_TO_ONE_BINDINGS,
    build_link_database,
    build_one_to_one_database,
    one_to_one_links,
    procurement_links,
    validate_link_bindings,
)
from conformance.postgres import load_config
from conformance.postgres_links import build_fixture, independent_state, insert_row

BACKENDS = ("sqlite-field", POSTGRES)


def _pg(
    config: object, case: Path, statement: str, params: tuple[object, ...] = ()
) -> tuple[object, ...]:
    raw = psycopg.connect(config.writer_dsn)  # type: ignore[attr-defined]
    with closing(raw) as connection:
        connection.execute(
            sql.SQL("SET search_path TO {}").format(
                sql.Identifier(independent_schema(config, case))
            )
        )
        return tuple(connection.execute(sql.SQL(cast(LiteralString, statement)), params).fetchall())


def independent_schema(config: object, case: Path) -> str:
    from conformance.postgres import schema_for

    return schema_for(case, cast(object, config))  # type: ignore[arg-type]


def _assert_fk_rejected(action: Callable[[], object]) -> None:
    with pytest.raises((sqlite3.IntegrityError, psycopg.errors.ForeignKeyViolation)):
        action()


def _assert_unique_rejected(action: Callable[[], object]) -> None:
    with pytest.raises((sqlite3.IntegrityError, psycopg.errors.UniqueViolation)):
        action()


@pytest.mark.parametrize("backend", BACKENDS)
def test_many_to_one_fk_and_cross_tenant(tmp_path: Path, backend: str) -> None:
    host = build_case(backend, tmp_path / backend)
    assert host.authority.membership(SUBJECT, TENANT_A) is not None
    assert host.grants is not None
    if backend == "sqlite-field":
        database = build_link_database(tmp_path / "many.sqlite3")
        validate_link_bindings(procurement_links(), LINK_BINDINGS, database)
        with closing(sqlite3.connect(database)) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            statement = (
                "INSERT INTO purchase_orders (id, tenant, scope, status, "
                "approved_amount, created_at, version, budget_id) "
                "VALUES (?, ?, ?, ?, NULL, ?, ?, ?)"
            )
            connection.execute(statement, ("PO-3", "tenant-a", "team-1", "PENDING", 4, 1, "B-1"))
            connection.commit()

            def dangling() -> None:
                connection.execute(
                    statement, ("PO-4", "tenant-a", "team-1", "PENDING", 5, 1, "B-999")
                )
                connection.commit()

            def cross_tenant() -> None:
                connection.execute(
                    statement, ("PO-5", "tenant-a", "team-1", "PENDING", 6, 1, "B-9")
                )
                connection.commit()

            _assert_fk_rejected(dangling)
            _assert_fk_rejected(cross_tenant)
            rows = connection.execute(
                "SELECT id, budget_id FROM purchase_orders WHERE tenant='tenant-a' ORDER BY id"
            ).fetchall()
        assert [tuple(row) for row in rows] == [("PO-1", None), ("PO-2", None), ("PO-3", "B-1")]
    else:
        config = load_config()
        case = Path("t14-links-" + backend)
        info = build_fixture(config, case)
        constraints = _pg(
            config,
            case,
            "SELECT conname FROM pg_constraint WHERE connamespace = "
            "(SELECT oid FROM pg_namespace WHERE nspname = %s) AND contype = 'f'",
            (info["schema"],),
        )
        assert constraints
        insert_row(
            config,
            case,
            "purchase_orders",
            ("PO-3", "tenant-a", "team-1", "PENDING", None, 4, 1, "B-1"),
        )
        _assert_fk_rejected(
            lambda: insert_row(
                config,
                case,
                "purchase_orders",
                ("PO-4", "tenant-a", "team-1", "PENDING", None, 5, 1, "B-999"),
            )
        )
        _assert_fk_rejected(
            lambda: insert_row(
                config,
                case,
                "purchase_orders",
                ("PO-5", "tenant-a", "team-1", "PENDING", None, 6, 1, "B-9"),
            )
        )
        rows = cast(
            tuple[tuple[str, object | None, object | None], ...],
            independent_state(config, case, "purchase_orders"),
        )
        assert ("PO-3", "B-1", None) in rows
        assert not any(row[0] in ("PO-4", "PO-5") for row in rows)


@pytest.mark.parametrize("backend", BACKENDS)
def test_one_to_one_target_uniqueness(tmp_path: Path, backend: str) -> None:
    host: Case = build_case(backend, tmp_path / backend)
    assert host.ticket is not None
    if backend == "sqlite-field":
        database = build_one_to_one_database(tmp_path / "one.sqlite3")
        validate_link_bindings(one_to_one_links(), ONE_TO_ONE_BINDINGS, database)
        with closing(sqlite3.connect(database)) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(
                "INSERT INTO ledger_accounts (id, tenant, scope, status, profile_id, version) "
                "VALUES ('AC-3','tenant-a','team-1','OPEN','BP-1',1)"
            )
            connection.commit()

            def contender() -> None:
                connection.execute(
                    "INSERT INTO ledger_accounts (id, tenant, scope, status, profile_id, version) "
                    "VALUES ('AC-4','tenant-a','team-1','OPEN','BP-1',1)"
                )
                connection.commit()

            _assert_unique_rejected(contender)
            rows = connection.execute(
                "SELECT id, profile_id FROM ledger_accounts WHERE tenant='tenant-a' ORDER BY id"
            ).fetchall()
        assert [tuple(row) for row in rows][-1] == ("AC-3", "BP-1")
    else:
        config = load_config()
        case = Path("t14-one-" + backend)
        info = build_fixture(config, case, one_to_one=True)
        constraints = _pg(
            config,
            case,
            "SELECT conname FROM pg_constraint WHERE connamespace = "
            "(SELECT oid FROM pg_namespace WHERE nspname = %s) AND contype = 'u'",
            (info["schema"],),
        )
        assert constraints
        insert_row(
            config, case, "ledger_accounts", ("AC-3", "tenant-a", "team-1", "OPEN", "BP-1", 1)
        )
        _assert_unique_rejected(
            lambda: insert_row(
                config, case, "ledger_accounts", ("AC-4", "tenant-a", "team-1", "OPEN", "BP-1", 1)
            )
        )
        rows = cast(
            tuple[tuple[str, object | None, object | None], ...],
            independent_state(config, case, "ledger_accounts"),
        )
        assert ("AC-3", None, "BP-1") in rows
        assert not any(row[0] == "AC-4" for row in rows)
