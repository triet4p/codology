"""Installed-candidate evidence for live authority at governed Link continuations.

Before any child runs the parent freezes the logical grant tuples, target seed
and physical observer map. One non-editable candidate child per domain/layout
runs every revocation vector in an isolated fixture; a fresh read-only observer
checks the committed state, canaries and actual grant removal independently.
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
from traversal_authority_runner import VECTORS
from traversal_candidate_inputs import load

from codology.artifacts.candidate import PACKAGE, admit_candidate
from codology.artifacts.candidate_install import install_candidate

_REPO = Path(__file__).resolve().parents[1]
_INPUTS = Path(
    os.environ.get(
        "CODOLOGY_TRAVERSAL_INPUTS",
        str(_REPO / ".tmp" / "sprint-23-t01-inputs"),
    )
)
_AUTHORITY_RUNNER = Path(__file__).with_name("traversal_authority_runner.py")
_RESULT_RUNNER = Path(__file__).with_name("traversal_result_runner.py")
_REPORT_ENV = "CODOLOGY_TRAVERSAL_AUTHORITY_REPORT"
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
_EXPECTED_WHEEL = "sha256:f68ab51bcf86c963b712cafd8277168e0fbcb63bde17861269e879fd2cd20b4e"
_TENANT = "tenant-guide"
_SCOPE = "scope-guide"
_REFUSAL = "the requested read is not available."
_COMBINATIONS = tuple(
    (domain, layout)
    for domain in ("library", "procurement-finance")
    for layout in ("primary", "remapped")
)
_CANARY_LABELS = ("canary-hidden", "hidden-canary")
_CANARY_ORDINAL = 9999
_MODES = ("explicit", "discovered")

# Frozen logical identities and grant tuples, never read from the child reply.
_LOGICAL: dict[str, dict[str, object]] = {
    "library": {
        "source": "guide.library_member",
        "middle": "guide.library_loan",
        "target": "guide.library_book",
        "links": ("loans", "book"),
        "order": "rank",
        "optional": "label",
    },
    "procurement-finance": {
        "source": "procurement.purchase_order",
        "middle": "finance.budget",
        "target": "finance.budget_pool",
        "links": ("budget", "pool"),
        "order": "capacity",
        "optional": "label",
    },
}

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
        {"key": "POOL-2", "fields": {"label": "secondary-fund", "capacity": 1100}, "revision": 1},
        {"key": "POOL-1", "fields": {"label": "central-fund", "capacity": 1200}, "revision": 1},
    ],
    ("procurement-finance", "remapped"): [
        {"key": "POOL-2", "fields": {"label": "secondary-fund", "capacity": 1100}, "revision": 1},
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
class AuthorityReport:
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
            "group": "traversal_authority",
            "criterion": "live authority at governed Link continuations",
            "verdict": verdict,
            "matrix_complete": complete and not failures and bool(self.results),
            "combos_evaluated": sorted(self.combos),
            "combos_not_evaluated": sorted(all_combos - self.combos),
            "context": self.context,
            "cases": self.results,
        }


def _grant_for(vector: str, domain: str) -> tuple[str, str, str] | None:
    logical = _LOGICAL[domain]
    source = cast(str, logical["source"])
    middle = cast(str, logical["middle"])
    target = cast(str, logical["target"])
    links = cast(tuple[str, ...], logical["links"])
    optional = cast(str, logical["optional"])
    grants: dict[str, tuple[str, str, str]] = {
        "source_read": ("query", source, "read"),
        "middle_read": ("query", middle, "read"),
        "target_read": ("query", target, "read"),
        "edge_source": ("edge", source, links[0]),
        "edge_middle": ("edge", middle, links[1]),
        "order_field": ("order", target, cast(str, logical["order"])),
        "cursor": ("cursor", target, "cursor"),
        "optional_field": ("projection", target, optional),
        "handle_edge": ("edge", middle, links[1]),
        "handle_middle": ("query", middle, "read"),
        "handle_optional_field": ("projection", target, optional),
    }
    return grants.get(vector)


def _digest(document: object) -> str:
    payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _business_state(database: Path) -> str:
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
    return {"derived": derived, "canary_rows": canary_rows, "digest": _business_state(database)}


def _grants_remaining(authority: Path, grant: tuple[str, str, str]) -> int:
    """Count live grant rows through a fresh read-only authority observer."""
    operation, definition, action = grant
    with closing(sqlite3.connect(f"{authority.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        return int(
            connection.execute(
                "SELECT COUNT(*) FROM permission_grant AS p "
                "JOIN membership AS m ON m.membership_id = p.membership_id "
                "WHERE m.account_id = ? AND m.tenant_id = ? "
                "AND p.operation = ? AND p.definition = ? AND p.action = ? AND p.scope = ?",
                ("guide-reader", _TENANT, operation, definition, action, _SCOPE),
            ).fetchone()[0]
        )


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
    report = root.with_suffix(".json")
    completed = subprocess.run(
        [
            str(python),
            "-I",
            "authority_runner.py",
            "--domain",
            combo[0],
            "--layout",
            combo[1],
            "--vector",
            "all",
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


@pytest.fixture(scope="session")
def provisioned() -> Iterator[Path]:
    root = _REPO / ".tmp" / f"traversal-authority-inputs-{uuid.uuid4().hex[:10]}"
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
    shutil.copy2(_RESULT_RUNNER, inputs.app / "traversal_result_runner.py")
    shutil.copy2(_AUTHORITY_RUNNER, inputs.app / "authority_runner.py")
    yield inputs.app, environment.python


@pytest.fixture(scope="session")
def authority_report(provisioned: Path, installed: tuple[Path, Path]) -> Iterator[AuthorityReport]:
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
        "sync": "synchronous host-side revocation and observer checks; no sleep or timer",
        "limits": (
            "One pinned non-editable candidate, byte-pinned staged application and synthetic "
            "lab SQLite files only; no index, sdist, ambient service or credential."
        ),
    }
    report = AuthorityReport(run_id=uuid.uuid4().hex[:12], context=context)
    yield report
    destination = os.environ.get(_REPORT_ENV)
    if destination:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def _mode_observations(observation: Mapping[str, object], mode: str) -> list[dict[str, object]]:
    modes = cast(Mapping[str, object], observation["modes"])
    return [dict(cast(Mapping[str, object], item)) for item in cast(Sequence[object], modes[mode])]


@pytest.fixture
def authority_root() -> Iterator[Path]:
    root = _REPO / ".tmp" / f"traversal-authority-{uuid.uuid4().hex[:12]}"
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)
        root.with_suffix(".json").unlink(missing_ok=True)


@pytest.mark.parametrize("layout", ("primary", "remapped"))
@pytest.mark.parametrize("domain", ("library", "procurement-finance"))
def test_installed_traversal_authority(
    installed: tuple[Path, Path],
    authority_report: AuthorityReport,
    authority_root: Path,
    domain: str,
    layout: str,
) -> None:
    """Compare every revocation vector with the frozen oracle and ro observer."""
    combo = (domain, layout)
    expected_rows = _EXPECTED_ROWS[combo]
    expected_first = expected_rows[0]
    optional = cast(str, _LOGICAL[domain]["optional"])
    root = authority_root
    failures: list[str] = []

    def record(case: str, ok: bool, expected: object, observed: object, detail: str) -> None:
        authority_report.add(
            domain, layout, case, "PASS" if ok else "FAIL", expected, observed, detail
        )
        if not ok:
            failures.append(f"{domain}/{layout}/{case}: {detail}")

    try:
        observation = _run_child(installed, combo, root)
        reference = root / f"explicit-{VECTORS[0]}" / f"{domain}-{layout}.sqlite3"
        state = _observe(reference, combo)
    except Exception as exc:
        record(
            "child_execution",
            False,
            "one installed child plus a read-only observer",
            f"{type(exc).__name__}: {exc}",
            "no substitute result was accepted",
        )
        raise

    origin = cast(Mapping[str, object], observation["origin"])
    record(
        "installed_origin",
        origin["package_from_site_packages"] is True and origin["app_from_stage"] is True,
        {"package_from_site_packages": True, "app_from_stage": True},
        dict(origin),
        "child loaded the wheel from site-packages and the app from the staged tree",
    )
    record(
        "observer_seed_parity",
        cast(list[dict[str, object]], state["derived"]) == expected_rows,
        expected_rows,
        state["derived"],
        "observer derived both authorized target rows from physical rows and frozen FK joins",
    )
    record(
        "observer_canaries_present",
        cast(int, state["canary_rows"]) > 0,
        "at least one same-key row at another tenant or scope",
        state["canary_rows"],
        "lab canary rows were visible to the observer outside the authorized tenant/scope",
    )

    by_mode: dict[str, dict[str, dict[str, object]]] = {}
    for mode in _MODES:
        by_mode[mode] = {}
        for item in _mode_observations(observation, mode):
            vector = str(item["vector"])
            by_mode[mode][vector] = item
            database = root / str(item["fixture"]) / f"{domain}-{layout}.sqlite3"
            vector_state = _observe(database, combo)
            grant = _grant_for(vector, domain)
            if grant is not None:
                authority = root / str(item["fixture"]) / f"{domain}-{layout}-authority.sqlite3"
                record(
                    f"{mode}_{vector}_grant_revoked",
                    item["grant_present_before"] is True
                    and item["grant_absent_after"] is True
                    and _grants_remaining(authority, grant) == 0,
                    {"present_before": True, "live_rows_after": 0},
                    {
                        "present_before": item["grant_present_before"],
                        "child_absent_after": item["grant_absent_after"],
                        "observer_rows_after": (
                            _grants_remaining(authority, grant) if grant else None
                        ),
                    },
                    "host revocation was confirmed through a fresh read-only authority observer",
                )
            baseline = cast(Mapping[str, object], item["baseline"])
            record(
                f"{mode}_{vector}_baseline_page",
                list(cast(Sequence[str], baseline["keys"])) == [str(expected_first["key"])]
                and cast(list[dict[str, object]], baseline["fields"])
                == [dict(cast(Mapping[str, object], expected_first["fields"]))]
                and baseline["count"] == len(expected_rows)
                and baseline["has_cursor"] is True
                and baseline["has_handle"] is True,
                {
                    "keys": [str(expected_first["key"])],
                    "fields": [dict(cast(Mapping[str, object], expected_first["fields"]))],
                    "count": len(expected_rows),
                    "has_cursor": True,
                    "has_handle": True,
                },
                {
                    "keys": baseline["keys"],
                    "fields": baseline["fields"],
                    "count": baseline["count"],
                    "has_cursor": baseline["has_cursor"],
                    "has_handle": baseline["has_handle"],
                },
                "the same reader issued a cursor and handle before any grant changed",
            )
            observed = cast(Mapping[str, object], item["observed"])
            if vector == "handle_optional_field":
                expected_fields = {
                    name: value
                    for name, value in cast(Mapping[str, object], expected_first["fields"]).items()
                    if name != optional
                }
                record(
                    f"{mode}_{vector}_field_not_leaked",
                    observed["refused"] is False
                    and observed["key"] == expected_first["key"]
                    and cast(Mapping[str, object], observed["fields"]) == expected_fields,
                    {"key": expected_first["key"], "fields": expected_fields},
                    {"key": observed.get("key"), "fields": observed.get("fields")},
                    "the revoked optional field stayed out of a same-session resolve",
                )
                continue
            record(
                f"{mode}_{vector}_refusal_contract",
                observed["refused"] is True
                and observed["refusal"] == _REFUSAL
                and observed["rows"] is None
                and observed["count"] is None
                and observed["has_cursor"] is None,
                {"refused": True, "refusal": _REFUSAL, "rows": None, "count": None, "cursor": None},
                dict(observed),
                "the consumer saw only the value-free refusal, with no page, count or cursor",
            )
            record(
                f"{mode}_{vector}_no_business_fetch",
                cast(int, item["business_fetches"]) == 0,
                0,
                item["business_fetches"],
                "the denial happened before any SELECT on a mapped business table",
            )
            record(
                f"{mode}_{vector}_state_stable",
                item["state_before"] == item["state_after"] == vector_state["digest"],
                vector_state["digest"],
                {
                    "child_before": item["state_before"],
                    "child_after": item["state_after"],
                    "observer": vector_state["digest"],
                },
                "the refused call changed no committed business row or revision",
            )

    for vector in VECTORS:
        explicit = cast(Mapping[str, object], by_mode["explicit"][vector]["observed"])
        discovered = cast(Mapping[str, object], by_mode["discovered"][vector]["observed"])
        comparable = (
            explicit.get("fields"),
            discovered.get("fields"),
        )
        record(
            f"{vector}_mode_parity",
            explicit["refused"] == discovered["refused"] and comparable[0] == comparable[1],
            explicit,
            discovered,
            "explicit links and source/target discovery met the same live authority gate",
        )

    text = json.dumps(observation, ensure_ascii=False)
    forbidden = [
        "hlcur_",
        "hlref_",
        "tenant-canary",
        "scope-canary",
        *_CANARY_LABELS,
        str(_CANARY_ORDINAL),
        *(table for route in _ROUTES.values() for table in route.tables),
    ]
    leaks = [token for token in forbidden if token in text]
    record(
        "public_report_redaction",
        not leaks,
        "no cursor, handle, canary value, physical table or protected row in the public report",
        leaks,
        "the redaction contract was checked over the whole child reply",
    )
    assert not failures, "; ".join(failures)
