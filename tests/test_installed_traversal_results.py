"""Installed-candidate evidence that governed Link traversal returns correct results.

Before any child runs the parent freezes an independent oracle from literal
seed expectations. One non-editable candidate child per domain/layout drives the
byte-pinned staged consumer through both read modes; a fresh read-only SQLite
observer derives the target set from physical rows and compares dedupe, order,
distinct count, pagination, projections, revisions and canary exclusion.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest
from traversal_candidate_inputs import load
from traversal_result_runner import VECTORS

from codology.artifacts.candidate import PACKAGE, admit_candidate
from codology.artifacts.candidate_install import install_candidate

_REPO = Path(__file__).resolve().parents[1]
_INPUTS = Path(
    os.environ.get(
        "CODOLOGY_TRAVERSAL_INPUTS",
        str(_REPO / ".tmp" / "sprint-23-t01-inputs"),
    )
)
_RUNNER = Path(__file__).with_name("traversal_result_runner.py")
_REPORT_ENV = "CODOLOGY_TRAVERSAL_RESULT_REPORT"
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
_EXPECTED_WHEEL = "sha256:f68ab51bcf86c963b712cafd8277168e0fbcb63bde17861269e879fd2cd20b4e"
_TENANT = "tenant-guide"
_SCOPE = "scope-guide"
_COMBINATIONS = tuple(
    (domain, layout)
    for domain in ("library", "procurement-finance")
    for layout in ("primary", "remapped")
)
_MODES = ("explicit", "discovered")
_CANARY_LABELS = ("canary-hidden", "hidden-canary")
_CANARY_ORDINAL = 9999

# Frozen oracle: logical seed expectations duplicated as literals, never read
# from the staged mapping, planner, proof, adapter or either observed mode.
_EXPECTED_ROWS: dict[tuple[str, str], list[dict[str, object]]] = {
    ("library", "primary"): [
        {"key": "B-2", "fields": {"label": "manual", "rank": 1}, "revision": 1},
        {"key": "B-1", "fields": {"label": "atlas", "rank": 2}, "revision": 1},
    ],
    ("library", "remapped"): [
        {"key": "B-2", "fields": {"label": "manual-v2", "rank": 4}, "revision": 1},
        {"key": "B-1", "fields": {"label": "atlas-v2", "rank": 5}, "revision": 1},
    ],
    ("procurement-finance", "primary"): [
        {"key": "POOL-1", "fields": {"label": "central-fund", "capacity": 1200}, "revision": 1},
    ],
    ("procurement-finance", "remapped"): [
        {"key": "POOL-1", "fields": {"label": "central-fund", "capacity": 1200}, "revision": 1},
    ],
}


@dataclass(frozen=True, slots=True)
class RouteSpec:
    """The frozen physical relation graph the observer joins independently."""

    tables: tuple[str, ...]
    source: str
    middle: str
    target: str
    join1: str
    join2: str
    order_field: str
    fk_checks: tuple[tuple[str, str, str], ...]


_ROUTES: dict[tuple[str, str], RouteSpec] = {
    ("library", "primary"): RouteSpec(
        tables=("lib_members", "lib_loans", "lib_reservations", "lib_books"),
        source="lib_members",
        middle="lib_loans",
        target="lib_books",
        join1="m.member_id = s.id AND m.tenant = s.tenant AND m.scope = s.scope",
        join2="t.id = m.book_id AND t.tenant = m.tenant AND t.scope = m.scope",
        order_field="rank",
        fk_checks=(
            ("lib_loans", "member_id", "lib_members"),
            ("lib_loans", "book_id", "lib_books"),
        ),
    ),
    ("library", "remapped"): RouteSpec(
        tables=("member_record_v2", "loan_record_v2", "reservation_record_v2", "book_record_v2"),
        source="member_record_v2",
        middle="loan_record_v2",
        target="book_record_v2",
        join1="m.owner_ref = s.id AND m.tenant = s.tenant AND m.scope = s.scope",
        join2="t.id = m.title_ref AND t.tenant = m.tenant AND t.scope = m.scope",
        order_field="rank",
        fk_checks=(
            ("loan_record_v2", "owner_ref", "member_record_v2"),
            ("loan_record_v2", "title_ref", "book_record_v2"),
        ),
    ),
    ("procurement-finance", "primary"): RouteSpec(
        tables=("procurement_orders", "finance_budgets", "finance_budget_pools"),
        source="procurement_orders",
        middle="finance_budgets",
        target="finance_budget_pools",
        join1="s.budget_id = m.id AND m.tenant = s.tenant AND m.scope = s.scope",
        join2="m.pool_id = t.id AND t.tenant = m.tenant AND t.scope = m.scope",
        order_field="capacity",
        fk_checks=(
            ("procurement_orders", "budget_id", "finance_budgets"),
            ("finance_budgets", "pool_id", "finance_budget_pools"),
        ),
    ),
    ("procurement-finance", "remapped"): RouteSpec(
        tables=("purchase_order_record_v2", "budget_record_v2", "budget_pool_record_v2"),
        source="purchase_order_record_v2",
        middle="budget_record_v2",
        target="budget_pool_record_v2",
        join1="s.budget_ref = m.id AND m.tenant = s.tenant AND m.scope = s.scope",
        join2="m.pool_ref = t.id AND t.tenant = m.tenant AND t.scope = m.scope",
        order_field="capacity",
        fk_checks=(
            ("purchase_order_record_v2", "budget_ref", "budget_record_v2"),
            ("budget_record_v2", "pool_ref", "budget_pool_record_v2"),
        ),
    ),
}


@dataclass(slots=True)
class ResultReport:
    """Per-case observations whose verdict never promotes a subset to a full PASS."""

    run_id: str
    context: dict[str, object]
    results: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    combos: set[str] = field(default_factory=set[str])

    def add(
        self,
        domain: str,
        layout: str,
        case: str,
        status: str,
        expected: object,
        observed: object,
        detail: str,
    ) -> None:
        self.combos.add(f"{domain}/{layout}")
        self.results.append(
            {
                "domain": domain,
                "layout": layout,
                "case": case,
                "status": status,
                "expected": expected,
                "observed": observed,
                "detail": detail,
            }
        )

    def to_dict(self) -> dict[str, object]:
        all_combos = {f"{domain}/{layout}" for domain, layout in _COMBINATIONS}
        complete = all_combos <= self.combos
        failures = [item for item in self.results if item["status"] == "FAIL"]
        if failures:
            verdict = "FAIL — an executed case did not meet its oracle"
        elif not self.results:
            verdict = "BLOCKED — no case was evaluated; no substitute ran"
        elif complete:
            verdict = "PASS — all four domain/layout combinations evaluated"
        else:
            verdict = (
                f"PASS (subset) — {len(self.combos)} of {len(all_combos)} combinations "
                "evaluated; not a full-matrix PASS"
            )
        return {
            "run_id": self.run_id,
            "group": "traversal_result_positive",
            "criterion": "A3 traversal result parity on the four combinations",
            "verdict": verdict,
            "matrix_complete": complete and not failures and bool(self.results),
            "combos_evaluated": sorted(self.combos),
            "combos_not_evaluated": sorted(all_combos - self.combos),
            "context": self.context,
            "cases": self.results,
        }


def _digest(document: object) -> str:
    payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _business_state(database: Path) -> str:
    """The same committed-row digest the child computes, via a ro observer."""
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' AND name != 'codology_host_key_registry' "
                "ORDER BY name"
            ).fetchall()
        ]
        state: dict[str, object] = {}
        for table in tables:
            cursor = connection.execute(f'SELECT * FROM "{table}" ORDER BY 1, 2, 3')
            columns = [str(item[0]) for item in cursor.description]
            state[table] = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
    return _digest(state)


def _observe(database: Path, combo: tuple[str, str]) -> dict[str, object]:
    """Derive the target set from physical rows using only the frozen map."""
    route = _ROUTES[combo]
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        present = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        if present != set(route.tables) | {"codology_host_key_registry"}:
            raise AssertionError("observer table set differs from the frozen physical map")
        for holder, column, referenced in route.fk_checks:
            foreign_keys = {
                (str(row[3]), str(row[2]), str(row[4]))
                for row in connection.execute(f'PRAGMA foreign_key_list("{holder}")')
            }
            expected = {(column, referenced, "id"), ("tenant", referenced, "tenant")}
            if not expected <= foreign_keys:
                raise AssertionError("observer tenant foreign key differs from the frozen map")
        canary_rows = sum(
            int(
                connection.execute(
                    f'SELECT COUNT(*) FROM "{table}" WHERE tenant = ? OR scope = ?',
                    ("tenant-canary", "scope-canary"),
                ).fetchone()[0]
            )
            for table in route.tables
        )
        statement = (
            f"SELECT DISTINCT t.id, t.label, t.{route.order_field}, t.version "
            f"FROM {route.source} s "
            f"JOIN {route.middle} m ON {route.join1} "
            f"JOIN {route.target} t ON {route.join2} "
            "WHERE s.tenant = ? AND s.scope = ? "
            f"ORDER BY t.{route.order_field} ASC, t.id ASC"
        )
        derived = [
            {
                "key": str(row[0]),
                "fields": {"label": str(row[1]), route.order_field: int(row[2])},
                "revision": int(row[3]),
            }
            for row in connection.execute(statement, (_TENANT, _SCOPE)).fetchall()
        ]
    return {
        "derived": derived,
        "canary_rows": canary_rows,
        "digest": _business_state(database),
    }


def _clean_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in _CLEAN_ENV_KEYS:
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    return environment


def _run_child(
    installed: tuple[Path, Path], combo: tuple[str, str], root: Path
) -> dict[str, object]:
    app, python = installed
    domain, layout = combo
    report = root.with_suffix(".json")
    completed = subprocess.run(
        [
            str(python),
            "-I",
            str(app / "result_runner.py"),
            "--domain",
            domain,
            "--layout",
            layout,
            "--vector",
            VECTORS[0],
            "--root",
            str(root),
            "--report",
            str(report),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=app,
        env=_clean_environment(),
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"installed child failed ({completed.returncode}): {completed.stderr.strip()[-2000:]}"
        )
    return cast(dict[str, object], json.loads(report.read_text(encoding="utf-8")))


def _mode_view(observation: Mapping[str, object], mode: str) -> Mapping[str, object]:
    modes = cast(Mapping[str, object], observation["modes"])
    return cast(Mapping[str, object], modes[mode])


def _rows(page: Mapping[str, object]) -> list[dict[str, object]]:
    return [
        {
            "key": str(cast(Mapping[str, object], row)["key"]),
            "fields": dict(cast(Mapping[str, object], cast(Mapping[str, object], row)["fields"])),
            "revision": int(cast(int, cast(Mapping[str, object], row)["revision"])),
        }
        for row in cast(Sequence[object], page["rows"])
    ]


def _concatenated(mode: Mapping[str, object]) -> list[dict[str, object]]:
    sequence = cast(Mapping[str, object], mode["sequence"])
    rows: list[dict[str, object]] = []
    for page in cast(Sequence[Mapping[str, object]], sequence["pages"]):
        rows.extend(_rows(page))
    return rows


def _no_canary(rows: Sequence[Mapping[str, object]]) -> bool:
    return all(
        value not in _CANARY_LABELS and value != _CANARY_ORDINAL
        for row in rows
        for value in cast(Mapping[str, object], row["fields"]).values()
    )


@pytest.fixture(scope="session")
def provisioned() -> Iterator[Path]:
    """Copy the already admitted T01/T02 root; never rebuild from post-commit HEAD."""
    root = _REPO / ".tmp" / f"traversal-result-inputs-{uuid.uuid4().hex[:10]}"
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
    shutil.copy2(_RUNNER, inputs.app / "result_runner.py")
    yield inputs.app, environment.python


@pytest.fixture(scope="session")
def result_report(provisioned: Path, installed: tuple[Path, Path]) -> Iterator[ResultReport]:
    """Freeze the independent oracle and provenance before any child runs."""
    inputs = load(provisioned)
    package = [pin for pin in inputs.candidate.wheels if pin.kind == PACKAGE]
    assert len(package) == 1 and package[0].digest == _EXPECTED_WHEEL
    context: dict[str, object] = {
        "revision": inputs.revision,
        "root_wheel_digest": package[0].digest,
        "extras": list(inputs.extras),
        "inventory": [
            {"kind": pin.kind, "name": pin.name, "version": pin.version, "digest": pin.digest}
            for pin in inputs.candidate.wheels
        ],
        "fixture_pin": inputs.fixture_digest,
        "app_pins": dict(inputs.role_digests),
        "vectors": list(VECTORS),
        "environment": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
        "expected": {
            f"{domain}/{layout}": _EXPECTED_ROWS[(domain, layout)]
            for domain, layout in _COMBINATIONS
        },
        "limits": (
            "One pinned non-editable candidate, byte-pinned staged application and synthetic "
            "lab SQLite files only; no index, sdist, ambient service or credential."
        ),
    }
    report = ResultReport(run_id=uuid.uuid4().hex[:12], context=context)
    yield report
    destination = os.environ.get(_REPORT_ENV)
    if destination:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


@pytest.mark.parametrize("layout", ("primary", "remapped"))
@pytest.mark.parametrize("domain", ("library", "procurement-finance"))
def test_traversal_result_parity(
    installed: tuple[Path, Path],
    result_report: ResultReport,
    domain: str,
    layout: str,
) -> None:
    """Compare one installed child with the pre-pinned oracle and a ro observer."""
    combo = (domain, layout)
    expected_rows = _EXPECTED_ROWS[combo]
    expected_keys = [str(row["key"]) for row in expected_rows]
    expected_count = len(expected_rows)
    root = _REPO / ".tmp" / f"traversal-result-{uuid.uuid4().hex[:12]}"
    failures: list[str] = []

    def record(case: str, ok: bool, expected: object, observed: object, detail: str) -> None:
        result_report.add(
            domain, layout, case, "PASS" if ok else "FAIL", expected, observed, detail
        )
        if not ok:
            failures.append(f"{domain}/{layout}/{case}: {detail}")

    try:
        observation = _run_child(installed, combo, root)
        database = root / "host" / f"{domain}-{layout}.sqlite3"
        state = _observe(database, combo)
    except Exception as exc:
        record(
            "child_execution",
            False,
            "one installed child plus a read-only observer",
            f"{type(exc).__name__}: {exc}",
            "no substitute result was accepted",
        )
        raise
    finally:
        shutil.rmtree(root, ignore_errors=True)
        root.with_suffix(".json").unlink(missing_ok=True)

    origin = cast(Mapping[str, object], observation["origin"])
    record(
        "installed_origin",
        origin["package_from_site_packages"] is True and origin["app_from_stage"] is True,
        {"package_from_site_packages": True, "app_from_stage": True},
        dict(origin),
        "child loaded the wheel from site-packages and the app from the staged tree",
    )
    derived = cast(list[dict[str, object]], state["derived"])
    record(
        "observer_seed_parity",
        derived == expected_rows,
        expected_rows,
        derived,
        "observer derived the target set from physical rows and frozen FK joins",
    )
    record(
        "observer_canaries_present",
        cast(int, state["canary_rows"]) > 0,
        "at least one same-key row at another tenant or scope",
        state["canary_rows"],
        "lab canary rows were observed outside the authorized tenant/scope",
    )
    digest = cast(str, state["digest"])
    record(
        "business_state_stable",
        observation["state_before"] == observation["state_after"] == digest,
        digest,
        {
            "child_before": observation["state_before"],
            "child_after": observation["state_after"],
            "observer": digest,
        },
        "governed reads changed no committed business row or revision",
    )

    parity: dict[str, object] = {}
    for mode in _MODES:
        view = _mode_view(observation, mode)
        rows = _rows(cast(Mapping[str, object], view["first"]))
        count = cast(Mapping[str, object], view["first"])["count"]
        record(
            f"{mode}_page_count",
            rows == expected_rows[:1] and count == expected_count,
            {"rows": expected_rows[:1], "count": expected_count},
            {"rows": rows, "count": count},
            "first page and distinct whole-set count match the pre-pinned seed",
        )
        sequence = cast(Mapping[str, object], view["sequence"])
        all_rows = _concatenated(view)
        record(
            f"{mode}_continuation_end",
            sequence["end_reached"] is True
            and all_rows == expected_rows
            and all(
                page["count"] == expected_count
                for page in cast(Sequence[Mapping[str, object]], sequence["pages"])
            ),
            {"end_reached": True, "rows": expected_rows, "count_each_page": expected_count},
            {
                "end_reached": sequence["end_reached"],
                "rows": all_rows,
                "count_each_page": [
                    page["count"]
                    for page in cast(Sequence[Mapping[str, object]], sequence["pages"])
                ],
            },
            "each page followed its own cursor through the whole set with the same count",
        )
        record(
            f"{mode}_dedupe_and_order",
            len(all_rows) == expected_count
            and [str(row["key"]) for row in all_rows] == expected_keys
            and all_rows
            == sorted(
                expected_rows,
                key=lambda row: (
                    int(cast(int, cast(Mapping[str, object], row["fields"])[_order_field(combo)])),
                    str(row["key"]),
                ),
            ),
            expected_rows,
            all_rows,
            "multiple converging paths produced one row each in configured order",
        )
        record(
            f"{mode}_canary_exclusion",
            _no_canary(all_rows) and all_rows == expected_rows,
            expected_rows,
            all_rows,
            "same-key rows at other tenant/scope and hidden fields never entered a page",
        )
        unchecked = cast(Mapping[str, object], view["count_false"])
        record(
            f"{mode}_count_false",
            unchecked["count"] is None
            and list(cast(Sequence[str], unchecked["keys"])) == expected_keys,
            {"count": None, "keys": expected_keys},
            dict(unchecked),
            "count=False returned no count and still projected the full ordered set",
        )
        resolution = cast(Mapping[str, object], view["resolution"])
        record(
            f"{mode}_resolve",
            resolution == expected_rows[0],
            expected_rows[0],
            dict(resolution),
            "the handle issued by this mode's current session resolved its exact target",
        )
        parity[mode] = {
            "rows": all_rows,
            "count": count,
            "resolution": dict(resolution),
        }
    record(
        "mode_parity",
        parity["explicit"] == parity["discovered"],
        parity["explicit"],
        parity["discovered"],
        "explicit links and source/target discovery returned the same logical result",
    )
    assert not failures, "; ".join(failures)


def _order_field(combo: tuple[str, str]) -> str:
    return _ROUTES[combo].order_field
