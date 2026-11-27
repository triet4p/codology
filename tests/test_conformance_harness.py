"""Focused checks for the shared conformance harness and its honest reporting.

These exercise the runner over real SQLite files and verify that the PostgreSQL
target is reported as missing instead of replaced with a substitute.
"""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

from conformance.backends import Backend, MissingPrecondition, probe_backend
from conformance.fixtures import BUDGETS, EXPECTED, ORDERS, build_database, seed_shape
from conformance.observer import SqliteObserver
from conformance.runner import CASES, CaseStatus, run_all, run_case
from conformance.topology import target_topologies


def test_seed_covers_two_tenants_scopes_and_valid_duplicate_keys(tmp_path: Path) -> None:
    shape = seed_shape()

    assert len(shape.tenants) >= 2
    assert len(shape.scopes) >= 2
    assert "PO-1" in shape.cross_tenant_keys
    assert "B-1" in shape.cross_tenant_keys
    assert shape.cross_type_keys == ("B-1", "PO-1")

    observer = SqliteObserver(build_database(tmp_path / "seed.sqlite3"))
    assert observer.count("purchase_orders") == len(ORDERS)
    assert observer.count("budgets") == len(BUDGETS)
    assert sum(1 for row in observer.rows("purchase_orders") if row["id"] == "PO-1") == 2
    assert sum(1 for row in observer.rows("budgets") if row["id"] == "B-1") == 2


def test_two_topologies_are_independent_and_share_one_expected_outcome() -> None:
    sqlite, postgres = target_topologies()

    assert sqlite.backend is Backend.SQLITE
    assert postgres.backend is Backend.POSTGRESQL
    assert sqlite.name != postgres.name
    assert sqlite.expected is postgres.expected
    assert sqlite.expected is EXPECTED
    assert sqlite.availability.available
    assert sqlite.provider_factory is not None
    assert not postgres.availability.available
    assert postgres.provider_factory is None
    assert postgres.seed is None
    assert postgres.observer_factory is None


def test_sqlite_baseline_cases_pass_for_both_slices(tmp_path: Path) -> None:
    sqlite, _ = target_topologies()

    for case in CASES:
        result = run_case(sqlite, case, tmp_path)

        assert result.status is CaseStatus.PASSED, result.detail


def test_postgres_target_reports_missing_precondition_without_substitute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "CODOLOGY_TEST_POSTGRES_DSN",
        "CODOLOGY_TEST_POSTGRES_READ_DSN",
        "CODOLOGY_TEST_POSTGRES_OBSERVER_DSN",
        "PGHOST",
        "PGDATABASE",
        "PGUSER",
    ):
        monkeypatch.delenv(name, raising=False)
    _, postgres = target_topologies()
    availability = probe_backend(Backend.POSTGRESQL)
    missing = " ".join(availability.missing)

    assert not availability.available
    assert "endpoint is not configured" in missing
    assert "no PostgreSQL provider is registered" in missing
    if importlib.util.find_spec("psycopg") is None:
        assert "psycopg 3 driver is not installed" in missing

    outcome = run_all(tmp_path / "run")

    assert outcome.exit_code == 2
    assert len(outcome.passed) == 2
    assert len(outcome.missing) == 2
    assert not outcome.failed
    assert "INCOMPLETE" in outcome.summary()
    assert not (tmp_path / "run" / postgres.name).exists()


def test_missing_provider_raises_instead_of_creating_a_fake(tmp_path: Path) -> None:
    _, postgres = target_topologies()

    with pytest.raises(MissingPrecondition):
        postgres.new_provider(tmp_path / "absent.sqlite3")


def test_observer_reads_each_time_from_a_fresh_connection(tmp_path: Path) -> None:
    database = build_database(tmp_path / "observer.sqlite3")
    observer = SqliteObserver(database)
    before = observer.row("purchase_orders", "PO-1")

    assert before is not None
    assert before["status"] == "PENDING_APPROVAL"

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE purchase_orders SET status = ? WHERE id = ? AND tenant = ?",
            ("APPROVED", "PO-1", "tenant-a"),
        )

    after = observer.row("purchase_orders", "PO-1")

    assert after is not None
    assert after["status"] == "APPROVED"
