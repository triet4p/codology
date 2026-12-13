"""Installed reference adapter package decides like the in-tree fixture.

The reference adapter distribution is built as its own wheel, installed
non-editable into a fresh environment outside this checkout together
with a built core wheel, and exercised by a host runner that owns the
unchanged replenishment declarations. Business outcomes are compared
three ways that share no code with the adapter: the built-in fixture
decision, a raw-SQL observer over the adapter's own physical layout,
and the runner's report.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from examples.replenishment.decision import decide_database
from examples.replenishment.fixture import create_fixture_database

_REPO = Path(__file__).resolve().parents[1]
_PACKAGE = _REPO / "adapter_packages" / "replenishment_reference_adapter"
_RUNNER = Path(__file__).with_name("external_adapter_runner.py")
_TENANT = "north"
_SCOPE = "eu-west"
_TABLES = (
    "dim_warehouse_v3",
    "dim_supplier_v3",
    "fact_product_v3",
    "po_register",
    "request_ledger_ext",
    "outbox_intent_ext",
)


@dataclass(frozen=True, slots=True)
class _Installed:
    root: Path
    venv: Path
    python: Path
    report: Mapping[str, object]
    counts_before: Mapping[str, int]
    counts_after: Mapping[str, int]


def _run(command: Sequence[str], *, cwd: Path, env: Mapping[str, str] | None = None) -> None:
    result = subprocess.run(
        list(command),
        cwd=cwd,
        env=dict(env) if env is not None else None,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"{command[0]} failed:\n{result.stdout}\n{result.stderr}"


def _create_external_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE dim_warehouse_v3 (
                wh_pk TEXT NOT NULL, tenant_ref TEXT NOT NULL, scope_ref TEXT NOT NULL,
                wh_label TEXT NOT NULL, rev INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (tenant_ref, wh_pk));
            CREATE TABLE dim_supplier_v3 (
                sup_pk TEXT NOT NULL, tenant_ref TEXT NOT NULL, scope_ref TEXT NOT NULL,
                sup_label TEXT NOT NULL, rev INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (tenant_ref, sup_pk));
            CREATE TABLE fact_product_v3 (
                prod_pk TEXT NOT NULL, tenant_ref TEXT NOT NULL, scope_ref TEXT NOT NULL,
                prod_label TEXT NOT NULL, wh_ref TEXT NOT NULL, sup_ref TEXT NOT NULL,
                qty_available INTEGER NOT NULL, qty_reserved INTEGER NOT NULL,
                qty_target INTEGER NOT NULL, rev INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (tenant_ref, prod_pk));
            CREATE TABLE po_register (
                po_pk TEXT PRIMARY KEY, tenant_ref TEXT NOT NULL,
                scope_ref TEXT NOT NULL, req_key TEXT NOT NULL UNIQUE);
            CREATE TABLE request_ledger_ext (
                tenant_ref TEXT NOT NULL, principal TEXT NOT NULL, action_name TEXT NOT NULL,
                req_key TEXT NOT NULL,
                PRIMARY KEY (tenant_ref, principal, action_name, req_key));
            CREATE TABLE outbox_intent_ext (
                intent_id TEXT PRIMARY KEY, dedup_ref TEXT NOT NULL,
                payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING');
            """
        )
        connection.executemany(
            "INSERT INTO dim_warehouse_v3 VALUES (?, ?, ?, ?, ?)",
            [
                ("WH-100", _TENANT, _SCOPE, "Central Warehouse", 1),
                ("WH-100", "south", _SCOPE, "Wrong Tenant Warehouse", 1),
            ],
        )
        connection.executemany(
            "INSERT INTO dim_supplier_v3 VALUES (?, ?, ?, ?, ?)",
            [
                ("SUP-200", _TENANT, _SCOPE, "Acme Supply Co.", 1),
                ("SUP-200", "south", _SCOPE, "Wrong Tenant Supplier", 1),
            ],
        )
        connection.executemany(
            "INSERT INTO fact_product_v3 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("PRD-9001", _TENANT, _SCOPE, "Sample Widget", "WH-100", "SUP-200", 3, 0, 10, 1),
                ("PRD-9002", _TENANT, _SCOPE, "Sample Gadget", "WH-100", "SUP-200", 12, 0, 10, 1),
                ("PRD-9003", "south", _SCOPE, "Sample Widget", "WH-100", "SUP-200", 99, 0, 10, 1),
                ("PRD-9004", _TENANT, "apac", "Sample Gadget", "WH-100", "SUP-200", 1, 0, 50, 1),
            ],
        )
        connection.commit()
    finally:
        connection.close()


def _table_counts(database: Path) -> dict[str, int]:
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        return {
            table: int(
                cast(int, connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            )
            for table in _TABLES
        }
    finally:
        connection.close()


def _observer_outcome(database: Path) -> tuple[tuple[str, str, str, int, int, int], ...]:
    """Expected business outcome from raw physical reads only."""
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT p.prod_label, w.wh_label, s.sup_label, p.qty_available, p.qty_target "
            "FROM fact_product_v3 p "
            "JOIN dim_warehouse_v3 w ON w.wh_pk = p.wh_ref "
            "AND w.tenant_ref = p.tenant_ref AND w.scope_ref = p.scope_ref "
            "JOIN dim_supplier_v3 s ON s.sup_pk = p.sup_ref "
            "AND s.tenant_ref = p.tenant_ref AND s.scope_ref = p.scope_ref "
            "WHERE p.tenant_ref = ? AND p.scope_ref = ? ORDER BY p.prod_label",
            (_TENANT, _SCOPE),
        ).fetchall()
    finally:
        connection.close()
    return tuple(
        (
            str(name),
            str(warehouse),
            str(supplier),
            int(on_hand),
            int(target),
            max(0, target - on_hand),
        )
        for name, warehouse, supplier, on_hand, target in rows
    )


@pytest.fixture(scope="session")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Installed]:
    uv = shutil.which("uv")
    assert uv is not None, "uv is required to build and install the wheels"
    root = tmp_path_factory.mktemp("external-reference")
    source = root / "source" / "replenishment_reference_adapter"
    shutil.copytree(
        _PACKAGE, source, ignore=shutil.ignore_patterns("__pycache__", "dist", "*.egg-info")
    )
    dist = root / "dist"
    dist.mkdir()
    for package_dir in (_REPO, source):
        _run([uv, "build", "--wheel", "--out-dir", str(dist), str(package_dir)], cwd=root)
    wheels = sorted(str(path) for path in dist.glob("*.whl"))
    assert len(wheels) == 2, wheels
    venv = root / "venv"
    _run([uv, "venv", "--python", sys.executable, str(venv)], cwd=root)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    _run([uv, "pip", "install", "--python", str(python), "--no-deps", *wheels], cwd=root)

    database = root / "external.sqlite3"
    _create_external_database(database)
    counts_before = _table_counts(database)
    app = root / "app"
    app.mkdir()
    # The host runner gets the checkout only for its own declarations;
    # codology and the adapter resolve from the installed wheels, and
    # the working directory stays outside the checkout.
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    env["PYTHONPATH"] = str(_REPO)
    report_path = root / "report.json"
    _run(
        [str(python), str(_RUNNER), "--db", str(database), "--out", str(report_path)],
        cwd=app,
        env=env,
    )
    report = cast(dict[str, object], json.loads(report_path.read_text(encoding="utf-8")))
    yield _Installed(
        root=root,
        venv=venv,
        python=python,
        report=report,
        counts_before=counts_before,
        counts_after=_table_counts(database),
    )


def _proposals(
    report: Mapping[str, object],
) -> tuple[tuple[str, str, str, int, int, int], ...]:
    raw = cast(list[Mapping[str, object]], report["proposals"])
    return tuple(
        (
            str(item["product"]),
            str(item["warehouse"]),
            str(item["supplier"]),
            int(cast(int, item["on_hand"])),
            int(cast(int, item["target_stock"])),
            int(cast(int, item["quantity"])),
        )
        for item in sorted(raw, key=lambda item: str(item["product"]))
    )


def test_external_decision_matches_builtin_fixture_and_physical_observer(
    installed: _Installed, tmp_path: Path
) -> None:
    builtin_db = create_fixture_database(tmp_path / "builtin.sqlite3")
    builtin = decide_database(builtin_db)
    expected_builtin = tuple(
        sorted(
            (
                proposal.product.name,
                proposal.warehouse.name,
                proposal.supplier.name,
                proposal.on_hand,
                proposal.target_stock,
                proposal.quantity,
            )
            for proposal in builtin
        )
    )
    observed = _observer_outcome(installed.root / "external.sqlite3")
    assert _proposals(installed.report) == expected_builtin
    assert _proposals(installed.report) == observed


def test_typed_reads_and_link_traversal_respect_the_grant(installed: _Installed) -> None:
    report = installed.report
    products = cast(list[Mapping[str, object]], report["products"])
    assert [str(item["name"]) for item in products] == ["Sample Gadget", "Sample Widget"]
    assert report["product_count"] == 2
    assert report["filtered_count"] == 1
    assert report["resolved"] == {
        "name": "Sample Gadget",
        "on_hand": 12,
        "reserved_stock": 0,
        "target_stock": 10,
    }
    assert report["warehouse"] == {"key": "WH-100", "name": "Central Warehouse"}
    assert report["supplier"] == {"key": "SUP-200", "name": "Acme Supply Co."}
    assert report["capabilities"] == ["link", "query"]
    assert report["mapping_version"] == "reference-layout-v1"
    counters = cast(Mapping[str, object], report["counters_before_order"])
    assert int(cast(int, counters["route"])) == 2
    dumped = json.dumps(report)
    assert "Wrong Tenant" not in dumped
    assert "Sample Widget" in dumped and "PRD-9003" not in dumped


def test_order_attempt_refuses_before_handler_without_writes_or_fallback(
    installed: _Installed,
) -> None:
    report = installed.report
    assert report["order_refusal"] == "MissingCapability"
    assert report["counters_before_order"] == report["counters_after_order"]
    assert report["view_has_begin"] is False
    assert report["view_has_fetch"] is False
    assert report["bound_has_begin"] is False
    assert report["package_has_place_order"] is False
    assert installed.counts_before == installed.counts_after
    assert installed.counts_after["po_register"] == 0
    assert installed.counts_after["request_ledger_ext"] == 0
    assert installed.counts_after["outbox_intent_ext"] == 0


def test_resolve_requires_matching_grant_and_fetch_pages_by_cursor(
    installed: _Installed,
) -> None:
    report = installed.report
    assert report["cross_definition_resolve"] is None
    assert report["page1_keys"] == ["PRD-9002"]
    assert report["page1_has_cursor"] is True
    assert report["page1_count"] == 2
    assert report["page2_keys"] == ["PRD-9001"]
    assert report["page2_has_cursor"] is False
    assert report["page2_count"] == 2
    assert report["active_refusal"] == "UnsupportedSecureQuery"
    assert report["int_order_keys"] == ["PRD-9001", "PRD-9002"]
    assert report["int_order_values"] == [3, 12]
    assert report["int_order_desc_keys"] == ["PRD-9002", "PRD-9001"]
    assert report["int_page1_keys"] == ["PRD-9001"]
    assert report["int_page1_has_cursor"] is True
    assert report["int_page2_keys"] == ["PRD-9002"]


def test_installed_modules_live_outside_the_checkout(installed: _Installed) -> None:
    for key in ("adapter_file", "codology_file"):
        location = Path(str(installed.report[key]))
        assert location.is_relative_to(installed.venv)
        assert not location.is_relative_to(_REPO)


def test_adapter_imports_cleanly_without_the_checkout_on_path(installed: _Installed) -> None:
    code = (
        "import json, sys\n"
        "import codology, codology.adapter_sdk, replenishment_reference_adapter as adapter\n"
        "bad = sorted(m for m in sys.modules if m == 'examples' or m.startswith('examples.') "
        "or m.startswith(('codology.adapters.sqlite', 'codology.adapters.postgres', "
        "'codology.adapters.databricks')) or m in ('psycopg', 'databricks'))\n"
        "print(json.dumps({'adapter': adapter.__file__, 'codology': codology.__file__, "
        "'bad': bad}))\n"
    )
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    result = subprocess.run(
        [str(installed.python), "-c", code],
        cwd=installed.root / "app",
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = cast(dict[str, object], json.loads(result.stdout.strip().splitlines()[-1]))
    assert payload["bad"] == []
    assert Path(str(payload["adapter"])).is_relative_to(installed.venv)
    assert Path(str(payload["codology"])).is_relative_to(installed.venv)
