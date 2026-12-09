"""Installed-candidate evidence that declared Link graphs bind to exact SQLite schemas.

An independent frozen oracle checks exports, edge shape, physical mapping, DDL,
tenant foreign keys and seed rows. Each named vector runs in a child of one
non-editable candidate installed from the pinned offline input lane.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
from traversal_binding_runner import VECTORS
from traversal_candidate_inputs import EXPECTED_REVISION, load

from codology import DefinitionKey
from codology.artifacts.candidate import PACKAGE, admit_candidate
from codology.artifacts.candidate_install import install_candidate
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding

_REPO = Path(__file__).resolve().parents[1]
_INPUTS = Path(
    os.environ.get(
        "CODOLOGY_TRAVERSAL_INPUTS",
        str(_REPO / ".tmp" / "sprint-23-t01-inputs"),
    )
)
_RUNNER = Path(__file__).with_name("traversal_binding_runner.py")
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
_EXPECTED_WHEEL = "sha256:f68ab51bcf86c963b712cafd8277168e0fbcb63bde17861269e879fd2cd20b4e"
_COMBINATIONS = tuple(
    (domain, layout)
    for domain in ("library", "procurement-finance")
    for layout in ("primary", "remapped")
)

_LIBRARY_RESOURCES = [
    {
        "definition": ["guide.library_member", "1.0.0"],
        "owner": "guide.library_member_module",
        "exported": True,
        "tenant_and_scope_mapped": True,
    },
    {
        "definition": ["guide.library_loan", "1.0.0"],
        "owner": "guide.library_loan_module",
        "exported": True,
        "tenant_and_scope_mapped": True,
    },
    {
        "definition": ["guide.library_reservation", "1.0.0"],
        "owner": "guide.library_reservation_module",
        "exported": True,
        "tenant_and_scope_mapped": True,
    },
    {
        "definition": ["guide.library_book", "1.0.0"],
        "owner": "guide.library_book_module",
        "exported": True,
        "tenant_and_scope_mapped": True,
    },
]
_LIBRARY_EDGES = [
    {
        "source": ["guide.library_member", "1.0.0"],
        "name": "loans",
        "target": ["guide.library_loan", "1.0.0"],
        "cardinality": "many",
        "optionality": "optional",
        "visibility": "navigable",
        "foreign_key_side": "target",
        "unique_target": False,
    },
    {
        "source": ["guide.library_member", "1.0.0"],
        "name": "reservations",
        "target": ["guide.library_reservation", "1.0.0"],
        "cardinality": "many",
        "optionality": "optional",
        "visibility": "navigable",
        "foreign_key_side": "target",
        "unique_target": False,
    },
    {
        "source": ["guide.library_loan", "1.0.0"],
        "name": "book",
        "target": ["guide.library_book", "1.0.0"],
        "cardinality": "one",
        "optionality": "optional",
        "visibility": "navigable",
        "foreign_key_side": "source",
        "unique_target": False,
    },
    {
        "source": ["guide.library_reservation", "1.0.0"],
        "name": "book",
        "target": ["guide.library_book", "1.0.0"],
        "cardinality": "one",
        "optionality": "optional",
        "visibility": "navigable",
        "foreign_key_side": "source",
        "unique_target": False,
    },
]
_FINANCE_RESOURCES = [
    {
        "definition": ["procurement.purchase_order", "2.0.0"],
        "owner": "procurement.governed_route_module",
        "exported": True,
        "tenant_and_scope_mapped": True,
    },
    {
        "definition": ["finance.budget", "2.0.0"],
        "owner": "finance.governed_route_module",
        "exported": True,
        "tenant_and_scope_mapped": True,
    },
    {
        "definition": ["finance.budget_pool", "1.0.0"],
        "owner": "finance.governed_route_module",
        "exported": True,
        "tenant_and_scope_mapped": True,
    },
]
_FINANCE_EDGES = [
    {
        "source": ["procurement.purchase_order", "2.0.0"],
        "name": "budget",
        "target": ["finance.budget", "2.0.0"],
        "cardinality": "one",
        "optionality": "optional",
        "visibility": "navigable",
        "foreign_key_side": "source",
        "unique_target": False,
    },
    {
        "source": ["finance.budget", "2.0.0"],
        "name": "pool",
        "target": ["finance.budget_pool", "1.0.0"],
        "cardinality": "one",
        "optionality": "optional",
        "visibility": "navigable",
        "foreign_key_side": "source",
        "unique_target": False,
    },
]
_EXPECTED_GRAPH = {
    "library": {"resources": _LIBRARY_RESOURCES, "edges": _LIBRARY_EDGES},
    "procurement-finance": {"resources": _FINANCE_RESOURCES, "edges": _FINANCE_EDGES},
}
_EXPECTED_TARGET_ROWS = {
    ("library", "primary"): [
        ("B-2", {"label": "manual", "rank": 1}),
        ("B-1", {"label": "atlas", "rank": 2}),
    ],
    ("library", "remapped"): [
        ("B-2", {"label": "manual-v2", "rank": 4}),
        ("B-1", {"label": "atlas-v2", "rank": 5}),
    ],
    ("procurement-finance", "primary"): [
        ("POOL-1", {"label": "central-fund", "capacity": 1200}),
    ],
    ("procurement-finance", "remapped"): [
        ("POOL-1", {"label": "central-fund", "capacity": 1200}),
    ],
}


def _definition(identity: str, version: str) -> DefinitionKey:
    return DefinitionKey(identity, version)


def _library_expected(layout: str) -> tuple[ResourceBinding, ...]:
    tables = (
        {
            "member": "lib_members",
            "loan": "lib_loans",
            "reservation": "lib_reservations",
            "book": "lib_books",
        }
        if layout == "primary"
        else {
            "member": "member_record_v2",
            "loan": "loan_record_v2",
            "reservation": "reservation_record_v2",
            "book": "book_record_v2",
        }
    )
    owner, title = ("member_id", "book_id") if layout == "primary" else ("owner_ref", "title_ref")
    status_column = "status" if layout == "primary" else "status_value"
    loan = _definition("guide.library_loan", "1.0.0")
    reservation = _definition("guide.library_reservation", "1.0.0")
    book = _definition("guide.library_book", "1.0.0")
    return (
        ResourceBinding(
            "guide.library_member",
            "1.0.0",
            tables["member"],
            ("label",),
            tenant_column="tenant",
            scope_column="scope",
            links=(
                LinkBinding("loans", loan, "navigable", owner, foreign_key_side="target"),
                LinkBinding(
                    "reservations", reservation, "navigable", owner, foreign_key_side="target"
                ),
            ),
        ),
        ResourceBinding(
            loan.identity,
            loan.version,
            tables["loan"],
            ("label", status_column, title, owner),
            tenant_column="tenant",
            scope_column="scope",
            links=(LinkBinding("book", book, "navigable", title),),
        ),
        ResourceBinding(
            reservation.identity,
            reservation.version,
            tables["reservation"],
            ("label", title, owner),
            tenant_column="tenant",
            scope_column="scope",
            links=(LinkBinding("book", book, "navigable", title),),
        ),
        ResourceBinding(
            book.identity,
            book.version,
            tables["book"],
            ("label", "rank"),
            tenant_column="tenant",
            scope_column="scope",
        ),
    )


def _finance_expected(layout: str) -> tuple[ResourceBinding, ...]:
    tables = (
        {
            "order": "procurement_orders",
            "budget": "finance_budgets",
            "pool": "finance_budget_pools",
        }
        if layout == "primary"
        else {
            "order": "purchase_order_record_v2",
            "budget": "budget_record_v2",
            "pool": "budget_pool_record_v2",
        }
    )
    budget_fk, pool_fk = (
        ("budget_id", "pool_id") if layout == "primary" else ("budget_ref", "pool_ref")
    )
    budget = _definition("finance.budget", "2.0.0")
    pool = _definition("finance.budget_pool", "1.0.0")
    return (
        ResourceBinding(
            "procurement.purchase_order",
            "2.0.0",
            tables["order"],
            ("status", budget_fk),
            tenant_column="tenant",
            scope_column="scope",
            links=(LinkBinding("budget", budget, "navigable", budget_fk),),
        ),
        ResourceBinding(
            budget.identity,
            budget.version,
            tables["budget"],
            ("ceiling", "reserved", pool_fk),
            tenant_column="tenant",
            scope_column="scope",
            links=(LinkBinding("pool", pool, "navigable", pool_fk),),
        ),
        ResourceBinding(
            pool.identity,
            pool.version,
            tables["pool"],
            ("label", "capacity"),
            tenant_column="tenant",
            scope_column="scope",
        ),
    )


def _expected_bindings(domain: str, layout: str) -> tuple[ResourceBinding, ...]:
    if domain == "library":
        return _library_expected(layout)
    if domain == "procurement-finance":
        return _finance_expected(layout)
    raise AssertionError("unknown oracle domain")


def _mapping_document(bindings: Sequence[ResourceBinding]) -> object:
    return [
        [
            binding.identity,
            binding.version,
            binding.table,
            binding.key_column,
            binding.version_column,
            binding.tenant_column,
            binding.scope_column,
            list(binding.columns),
            [
                [
                    link.name,
                    link.target.identity,
                    link.target.version,
                    link.traversal,
                    link.foreign_key,
                    link.unique_target,
                    link.foreign_key_side,
                ]
                for link in binding.links
            ],
        ]
        for binding in sorted(bindings, key=lambda item: (item.identity, item.version))
    ]


def _digest(document: object) -> str:
    payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _ddl_digest(database: Path, tables: Sequence[str]) -> str:
    placeholders = ", ".join("?" for _ in tables)
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        found = connection.execute(
            "SELECT tbl_name, type, name, sql FROM sqlite_master "
            f"WHERE tbl_name IN ({placeholders}) ORDER BY tbl_name, type, name",
            tables,
        ).fetchall()
    return hashlib.sha256(
        json.dumps([[str(item) for item in row] for row in found], separators=(",", ":")).encode()
    ).hexdigest()


def _expected_schema(domain: str, layout: str) -> str:
    """The frozen DDL a host must have mapped, independent of the fixture module."""
    if domain == "library":
        tables = (
            {
                "member": "lib_members",
                "loan": "lib_loans",
                "reservation": "lib_reservations",
                "book": "lib_books",
            }
            if layout == "primary"
            else {
                "member": "member_record_v2",
                "loan": "loan_record_v2",
                "reservation": "reservation_record_v2",
                "book": "book_record_v2",
            }
        )
        owner, title = (
            ("member_id", "book_id") if layout == "primary" else ("owner_ref", "title_ref")
        )
        return f"""
    CREATE TABLE {tables["member"]} (
        id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
        label TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY (tenant, id));
    CREATE TABLE {tables["book"]} (
        id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
        label TEXT NOT NULL, rank INTEGER NOT NULL, version INTEGER NOT NULL,
        PRIMARY KEY (tenant, id));
    CREATE TABLE {tables["loan"]} (
        id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
        label TEXT NOT NULL, version INTEGER NOT NULL,
        {owner} TEXT NOT NULL, {title} TEXT, PRIMARY KEY (tenant, id),
        FOREIGN KEY (tenant, {owner}) REFERENCES {tables["member"]} (tenant, id),
        FOREIGN KEY (tenant, {title}) REFERENCES {tables["book"]} (tenant, id));
    CREATE TABLE {tables["reservation"]} (
        id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
        label TEXT NOT NULL, version INTEGER NOT NULL,
        {owner} TEXT NOT NULL, {title} TEXT, PRIMARY KEY (tenant, id),
        FOREIGN KEY (tenant, {owner}) REFERENCES {tables["member"]} (tenant, id),
        FOREIGN KEY (tenant, {title}) REFERENCES {tables["book"]} (tenant, id));
    """
    tables = (
        {
            "order": "procurement_orders",
            "budget": "finance_budgets",
            "pool": "finance_budget_pools",
        }
        if layout == "primary"
        else {
            "order": "purchase_order_record_v2",
            "budget": "budget_record_v2",
            "pool": "budget_pool_record_v2",
        }
    )
    budget_fk, pool_fk = (
        ("budget_id", "pool_id") if layout == "primary" else ("budget_ref", "pool_ref")
    )
    return f"""CREATE TABLE {tables["pool"]} (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, capacity INTEGER NOT NULL, version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id));
CREATE TABLE {tables["budget"]} (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    ceiling INTEGER NOT NULL, reserved INTEGER NOT NULL,
    {pool_fk} TEXT, version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, {pool_fk})
        REFERENCES {tables["pool"]} (tenant, id));
CREATE TABLE {tables["order"]} (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    status TEXT NOT NULL, {budget_fk} TEXT, version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, {budget_fk})
        REFERENCES {tables["budget"]} (tenant, id));
"""


def _expected_ddl_digest(domain: str, layout: str) -> str:
    bindings = _expected_bindings(domain, layout)
    tables = [binding.table for binding in bindings]
    placeholders = ", ".join("?" for _ in tables)
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript(_expected_schema(domain, layout))
        found = connection.execute(
            "SELECT tbl_name, type, name, sql FROM sqlite_master "
            f"WHERE tbl_name IN ({placeholders}) ORDER BY tbl_name, type, name",
            tables,
        ).fetchall()
    return hashlib.sha256(
        json.dumps([[str(item) for item in row] for row in found], separators=(",", ":")).encode()
    ).hexdigest()


def _oracle_database(combination: tuple[str, str], database: Path) -> None:
    domain, layout = combination
    bindings = _expected_bindings(domain, layout)
    tables = [binding.table for binding in bindings]
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        present = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert present == set(tables) | {"codology_host_key_registry"}
        for binding in bindings:
            for link in binding.links:
                other = next(item for item in bindings if item.identity == link.target.identity)
                holder, referenced = (
                    (binding, other) if link.foreign_key_side == "source" else (other, binding)
                )
                foreign_keys = {
                    (str(row[3]), str(row[2]), str(row[4]))
                    for row in connection.execute(f'PRAGMA foreign_key_list("{holder.table}")')
                }
                expected = (
                    (link.foreign_key, referenced.table, "id"),
                    ("tenant", referenced.table, "tenant"),
                )
                assert set(expected) <= foreign_keys


def _observations(
    installed: tuple[Path, Path],
) -> tuple[dict[tuple[str, str, str], object], dict[tuple[str, str], dict[str, str]]]:
    app, python = installed
    environment = os.environ.copy()
    for key in _CLEAN_ENV_KEYS:
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    observed: dict[tuple[str, str, str], object] = {}
    oracle: dict[tuple[str, str], dict[str, str]] = {}
    for domain, layout in _COMBINATIONS:
        for vector in VECTORS:
            root = _REPO / ".tmp" / f"traversal-binding-{uuid.uuid4().hex[:12]}"
            report = root.with_suffix(".json")
            try:
                completed = subprocess.run(
                    [
                        str(python),
                        "-I",
                        str(app / "binding_runner.py"),
                        "--domain",
                        domain,
                        "--layout",
                        layout,
                        "--vector",
                        vector,
                        "--root",
                        str(root),
                        "--report",
                        str(report),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                    cwd=app,
                    env=environment,
                )
                if completed.returncode != 0:
                    observed[(domain, layout, vector)] = {"child_failed": True}
                    continue
                document = json.loads(report.read_text(encoding="utf-8"))
                observed[(domain, layout, vector)] = document
                if vector == "bound_page":
                    database = root / "host" / f"{domain}-{layout}.sqlite3"
                    bindings = _expected_bindings(domain, layout)
                    _oracle_database((domain, layout), database)
                    oracle[(domain, layout)] = {
                        "ddl_digest": _ddl_digest(database, [binding.table for binding in bindings])
                    }
            finally:
                shutil.rmtree(root, ignore_errors=True)
                report.unlink(missing_ok=True)
    destination = os.environ.get("CODOLOGY_TRAVERSAL_BINDING_REPORT")
    if destination:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "revision": EXPECTED_REVISION,
                    "combinations": [
                        {"domain": domain, "layout": layout} for domain, layout in _COMBINATIONS
                    ],
                    "vectors": list(VECTORS),
                    "observations": [
                        {"domain": domain, "layout": layout, "vector": vector, "report": report}
                        for (domain, layout, vector), report in sorted(observed.items())
                    ],
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
    return observed, oracle


@pytest.fixture(scope="session")
def provisioned() -> Iterator[Path]:
    """Copy the already admitted T01 root; never rebuild from the post-commit HEAD."""
    root = _REPO / ".tmp" / f"traversal-binding-inputs-{uuid.uuid4().hex[:10]}"
    shutil.copytree(_INPUTS, root)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session")
def installed(provisioned: Path) -> Iterator[tuple[Path, Path]]:
    inputs = load(provisioned)
    admitted = admit_candidate(
        inputs.candidate,
        wheelhouse=inputs.wheelhouse,
        destination=provisioned / "admitted",
        lock_path=provisioned / "uv.lock",
        roots=list(inputs.roots),
        extras=list(inputs.extras),
    )
    environment = install_candidate(
        admitted,
        environment=provisioned / "environment",
        working_directory=inputs.app,
    )
    shutil.copy2(_RUNNER, inputs.app / "binding_runner.py")
    yield inputs.app, environment.python


@pytest.fixture(scope="session")
def observations(
    installed: tuple[Path, Path],
) -> tuple[dict[tuple[str, str, str], object], dict[tuple[str, str], dict[str, str]]]:
    return _observations(installed)


def _report(
    observed: Mapping[tuple[str, str, str], object],
    domain: str,
    layout: str,
    vector: str,
) -> dict[str, object]:
    return cast(dict[str, object], observed[(domain, layout, vector)])


def test_candidate_snapshot_and_refreshed_app_pin(provisioned: Path) -> None:
    inputs = load(provisioned)
    assert inputs.revision == EXPECTED_REVISION
    assert tuple(inputs.extras) == ("host",)
    package = [pin for pin in inputs.candidate.wheels if pin.kind == PACKAGE]
    assert len(package) == 1
    assert package[0].digest == _EXPECTED_WHEEL
    fixture = dict(inputs.role_digests)["fixture"]
    assert fixture == next(
        digest for path, digest in inputs.app_files if path.endswith("mapping.py")
    )


def test_bound_graph_schema_and_page_match_frozen_oracle(
    observations: tuple[dict[tuple[str, str, str], object], dict[tuple[str, str], dict[str, str]]],
) -> None:
    reports, oracle = observations
    for domain, layout in _COMBINATIONS:
        report = _report(reports, domain, layout, "bound_page")
        combination = (domain, layout)
        expected = {
            "resources": sorted(
                _EXPECTED_GRAPH[domain]["resources"], key=lambda item: item["definition"]
            ),
            "edges": _EXPECTED_GRAPH[domain]["edges"],
        }
        assert report["graph"] == expected
        bindings = _expected_bindings(domain, layout)
        assert report["mapping_digest"] == _digest(_mapping_document(bindings))
        proof = cast(dict[str, object], report["proof"])
        assert proof["ddl_digest"] == oracle[combination]["ddl_digest"]
        assert proof["ddl_digest"] == _expected_ddl_digest(domain, layout)
        assert proof["edges_bind_file"] is True
        assert proof["edge_count"] == len(expected["edges"])
        for mode in ("explicit", "discovered"):
            page = cast(dict[str, object], report[mode])
            assert page["count"] == len(_EXPECTED_TARGET_ROWS[(domain, layout)])
            rows = [
                (str(row["key"]), row["fields"])
                for row in cast(Sequence[Mapping[str, object]], page["rows"])
            ]
            assert rows == _EXPECTED_TARGET_ROWS[(domain, layout)]
        assert report["resolved"] == {
            "key": _EXPECTED_TARGET_ROWS[(domain, layout)][0][0],
            "fields": _EXPECTED_TARGET_ROWS[(domain, layout)][0][1],
        }


def test_wrong_fk_and_schema_do_not_bind(
    observations: tuple[dict[tuple[str, str, str], object], dict[tuple[str, str], dict[str, str]]],
) -> None:
    reports, _ = observations
    for domain, layout in _COMBINATIONS:
        for vector in ("bad_fk_binding", "bad_fk_schema"):
            report = _report(reports, domain, layout, vector)
            assert report["preflight_bound"] is False
            assert report["page_returned"] is False
        assert _report(reports, domain, layout, "bad_fk_schema")["fk_drift_injected"] is True


def test_other_file_proof_and_post_bind_drift_return_no_page(
    observations: tuple[dict[tuple[str, str, str], object], dict[tuple[str, str], dict[str, str]]],
) -> None:
    reports, _ = observations
    for domain, layout in _COMBINATIONS:
        foreign = _report(reports, domain, layout, "foreign_proof")
        assert foreign["proof_from_other_file"] is True
        assert foreign["page"] is None
        drifted = _report(reports, domain, layout, "schema_drift")
        assert drifted["fk_drift_injected"] is True
        assert drifted["page"] is None


def test_wrong_endpoint_version_is_refused_without_fallback(
    observations: tuple[dict[tuple[str, str, str], object], dict[tuple[str, str], dict[str, str]]],
) -> None:
    reports, _ = observations
    for domain, layout in _COMBINATIONS:
        report = _report(reports, domain, layout, "endpoint_version")
        assert report["wrong_source_page"] is None
        assert report["wrong_target_page"] is None


def test_public_report_exposes_no_physical_names(
    observations: tuple[dict[tuple[str, str, str], object], dict[tuple[str, str], dict[str, str]]],
) -> None:
    document = json.dumps(
        {
            f"{domain}|{layout}|{vector}": report
            for (domain, layout, vector), report in observations[0].items()
        },
        sort_keys=True,
    )
    forbidden = (
        "procurement_orders",
        "finance_budgets",
        "finance_budget_pools",
        "purchase_order_record_v2",
        "budget_record_v2",
        "budget_pool_record_v2",
        "lib_members",
        "lib_loans",
        "lib_books",
        "member_record_v2",
        "loan_record_v2",
        "book_record_v2",
        "budget_id",
        "budget_ref",
        "pool_id",
        "pool_ref",
        "member_id",
        "owner_ref",
        "title_ref",
        "book_id",
    )
    assert all(name not in document for name in forbidden)
