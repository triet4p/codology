"""Tests for the operator-only synthetic business fixture preparation path."""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from io import StringIO
from pathlib import Path
from uuid import uuid4

import pytest

from codology.host.authority.store import AuthorityStore
from codology.host.console import main
from codology.host.fixture import FixturePrepError, FixtureRequest, prepare_fixture
from conformance.field_fixture import FIELD_MAPS, FieldObserver
from conformance.fieldmap import validate_schema
from conformance.fixtures import BUDGETS, ORDERS


@pytest.fixture
def workspace() -> Iterator[Path]:
    root = Path.cwd() / ".tmp" / f"h11-fixture-{uuid4().hex}"
    root.mkdir(parents=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _read_rows(
    database: Path, table: str, key: str, tenant: str, scope: str, version: str
) -> list[tuple[str, str, str, int]]:
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        rows = connection.execute(
            f"SELECT {key}, {tenant}, {scope}, {version} FROM {table}"
        ).fetchall()
    return [(str(row[0]), str(row[1]), str(row[2]), int(row[3])) for row in rows]


def test_prepare_fixture_seeds_one_row_per_key_type_and_tenant(workspace: Path) -> None:
    receipt = prepare_fixture(FixtureRequest(".tmp/fixtures/business.sqlite3"), workspace=workspace)
    database = workspace / ".tmp/fixtures/business.sqlite3"

    assert receipt.profile == "sqlite-file/declared"
    assert receipt.target == ".tmp/fixtures/business.sqlite3"
    orders = _read_rows(database, "purchase_orders", "id", "tenant", "scope", "version")
    budgets = _read_rows(database, "budgets", "id", "tenant", "scope", "version")
    assert Counter((key, tenant) for key, tenant, _, _ in orders) == Counter(
        (row.key, row.tenant) for row in ORDERS
    )
    assert Counter((key, tenant) for key, tenant, _, _ in budgets) == Counter(
        (row.key, row.tenant) for row in BUDGETS
    )
    order_contract = {(row.key, row.tenant): (row.scope, row.version) for row in ORDERS}
    budget_contract = {(row.key, row.tenant): (row.scope, row.version) for row in BUDGETS}
    assert all(
        (scope, version) == order_contract[(key, tenant)] for key, tenant, scope, version in orders
    )
    assert all(
        (scope, version) == budget_contract[(key, tenant)]
        for key, tenant, scope, version in budgets
    )

    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM request_ledger").fetchone()[0] == 0

    payload = json.dumps(receipt.as_dict()).lower()
    assert "secret" not in payload and "password" not in payload and "dsn" not in payload
    assert len(receipt.schema_fingerprint) == 64 and len(receipt.seed_fingerprint) == 64
    assert receipt.row_counts == {
        "purchase_orders": len(ORDERS),
        "budgets": len(BUDGETS),
        "request_ledger": 0,
    }


def test_prepare_fixture_retry_and_existing_file_change_nothing(workspace: Path) -> None:
    target = workspace / ".tmp/fixtures/business.sqlite3"
    prepare_fixture(FixtureRequest(".tmp/fixtures/business.sqlite3"), workspace=workspace)
    before = target.read_bytes()

    with pytest.raises(FixturePrepError, match="already exists"):
        prepare_fixture(FixtureRequest(".tmp/fixtures/business.sqlite3"), workspace=workspace)
    assert target.read_bytes() == before

    sentinel = workspace / ".tmp/fixtures/sentinel.sqlite3"
    sentinel.write_bytes(b"keep-this-data")
    with pytest.raises(FixturePrepError, match="already exists"):
        prepare_fixture(FixtureRequest(".tmp/fixtures/sentinel.sqlite3"), workspace=workspace)
    assert sentinel.read_bytes() == b"keep-this-data"


@pytest.mark.parametrize(
    "target",
    (
        "authority.sqlite3",
        ".tmp/omp-integration/authority.sqlite3",
        "../escape.sqlite3",
        ".tmp/fixtures/../escape.sqlite3",
        ".tmp/fixtures/business.db",
        "",
    ),
)
def test_prepare_fixture_refuses_targets_outside_the_fixture_area(
    workspace: Path, target: str
) -> None:
    with pytest.raises(FixturePrepError):
        prepare_fixture(FixtureRequest(target), workspace=workspace)
    assert not (workspace / ".tmp/fixtures").exists() or not list(
        (workspace / ".tmp/fixtures").iterdir()
    )
    assert not (workspace / "escape.sqlite3").exists()


def test_prepare_fixture_refuses_an_absolute_target(workspace: Path) -> None:
    absolute = workspace / ".tmp/fixtures/absolute.sqlite3"
    with pytest.raises(FixturePrepError):
        prepare_fixture(FixtureRequest(str(absolute)), workspace=workspace)
    assert not absolute.exists()


def test_prepare_fixture_leaves_a_synthetic_authority_store_unchanged(
    workspace: Path,
) -> None:
    integration = workspace / ".tmp/omp-integration"
    integration.mkdir(parents=True)
    authority = integration / "authority.sqlite3"
    store = AuthorityStore(authority)
    store.initialize()
    store.create_account(
        "subject-probe", "probe@example.test", actor="probe", credential_hash="synthetic-marker"
    )
    store.create_tenant("tenant-a", "Probe Tenant A", actor="probe")
    store.add_membership("subject-probe", "tenant-a", actor="probe")
    before = authority.read_bytes()

    prepare_fixture(FixtureRequest(".tmp/fixtures/business.sqlite3"), workspace=workspace)
    assert authority.read_bytes() == before

    with pytest.raises(FixturePrepError, match="fixture area"):
        prepare_fixture(
            FixtureRequest(".tmp/omp-integration/authority.sqlite3"), workspace=workspace
        )
    assert authority.read_bytes() == before


def test_seed_failure_removes_only_the_file_created_by_the_attempt(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture_area = workspace / ".tmp/fixtures"
    fixture_area.mkdir(parents=True)
    sentinel = fixture_area / "keep.sqlite3"
    sentinel.write_bytes(b"keep-this-data")
    monkeypatch.setattr("conformance.fixtures.SCHEMA", "CREATE TABLE broken (")
    with pytest.raises(FixturePrepError, match="seeding failed"):
        prepare_fixture(FixtureRequest(".tmp/fixtures/failed.sqlite3"), workspace=workspace)

    assert not (fixture_area / "failed.sqlite3").exists()
    assert not list(fixture_area.glob("failed.sqlite3-*"))
    assert sentinel.read_bytes() == b"keep-this-data"


def test_field_binding_uses_the_published_mapping(workspace: Path) -> None:
    receipt = prepare_fixture(
        FixtureRequest(".tmp/fixtures/field.sqlite3", binding="field"), workspace=workspace
    )
    database = workspace / ".tmp/fixtures/field.sqlite3"

    assert receipt.profile == "sqlite-file/field"
    assert receipt.target == ".tmp/fixtures/field.sqlite3"
    validate_schema(database, FIELD_MAPS)
    observer = FieldObserver(database)
    orders = observer.rows("purchase_orders")
    budgets = observer.rows("budgets")
    assert Counter((str(row["id"]), str(row["tenant"])) for row in orders) == Counter(
        (row.key, row.tenant) for row in ORDERS
    )
    assert Counter((str(row["id"]), str(row["tenant"])) for row in budgets) == Counter(
        (row.key, row.tenant) for row in BUDGETS
    )
    order_contract = {(row.key, row.tenant): (row.scope, row.version) for row in ORDERS}
    assert all(
        (row["scope"], row["version"]) == order_contract[(str(row["id"]), str(row["tenant"]))]
        for row in orders
    )
    assert receipt.system_columns["purchase_orders"]["id"] == "po_key"
    assert observer.count("request_ledger") == 0


def test_console_command_prints_a_receipt_and_refuses_an_authority_target(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(workspace)
    output = StringIO()
    assert main(["prepare-fixture", "--target", ".tmp/fixtures/cli.sqlite3"], output=output) == 0
    payload = json.loads(output.getvalue().strip())
    assert payload["target"] == ".tmp/fixtures/cli.sqlite3"
    assert payload["profile"] == "sqlite-file/declared"
    assert (workspace / ".tmp/fixtures/cli.sqlite3").is_file()

    denied = StringIO()
    assert (
        main(
            ["prepare-fixture", "--target", ".tmp/omp-integration/authority.sqlite3"], output=denied
        )
        == 1
    )
    assert not (workspace / ".tmp/omp-integration/authority.sqlite3").exists()


def test_console_help_lists_prepare_fixture(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])
    assert exit_info.value.code == 0
    assert "prepare-fixture" in capsys.readouterr().out
