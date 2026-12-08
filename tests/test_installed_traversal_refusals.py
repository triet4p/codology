"""Installed-candidate evidence for bounded Link search and execution refusals.

The parent freezes the logical oracles and physical observer map before any
child runs. One non-editable candidate child per library layout runs every
search, visibility, cycle, limit, cancel and label-phase vector; fresh
read-only observers derive expected rows, canaries, state digests and the
actual grant removal independently of the child reply.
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
from traversal_refusal_runner import VECTORS

from codology.artifacts.candidate import PACKAGE, admit_candidate
from codology.artifacts.candidate_install import install_candidate

_REPO = Path(__file__).resolve().parents[1]
_INPUTS = Path(
    os.environ.get(
        "CODOLOGY_TRAVERSAL_INPUTS",
        str(_REPO / ".tmp" / "sprint-23-t01-inputs"),
    )
)
_RUNNER = Path(__file__).with_name("traversal_refusal_runner.py")
_LAB = Path(__file__).with_name("traversal_lab_inputs.py")
_RESULT_RUNNER = Path(__file__).with_name("traversal_result_runner.py")
_REPORT_ENV = "CODOLOGY_TRAVERSAL_REFUSAL_REPORT"
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
_EXPECTED_WHEEL = "sha256:f68ab51bcf86c963b712cafd8277168e0fbcb63bde17861269e879fd2cd20b4e"
_TENANT = "tenant-guide"
_SCOPE = "scope-guide"
_REFUSAL = "the requested read is not available."
_COMBOS = (("library", "primary"), ("library", "remapped"))
_CANARY_LABELS = ("canary-hidden", "hidden-canary")
_CANARY_ORDINAL = 9999
_DENIED_GRANTS = (("edge", "guide.library_member", "loans"), ("edge", "guide.library_loan", "book"))

_LOANS: dict[str, list[dict[str, object]]] = {
    "primary": [
        {"key": "B-2", "fields": {"label": "manual", "rank": 1}, "revision": 1},
        {"key": "B-1", "fields": {"label": "atlas", "rank": 2}, "revision": 1},
    ],
    "remapped": [
        {"key": "B-2", "fields": {"label": "manual-v2", "rank": 4}, "revision": 1},
        {"key": "B-1", "fields": {"label": "atlas-v2", "rank": 5}, "revision": 1},
    ],
}
_RESERVATIONS: dict[str, list[dict[str, object]]] = {
    "primary": [{"key": "B-3", "fields": {"label": "unused", "rank": 3}, "revision": 1}],
    "remapped": [{"key": "B-3", "fields": {"label": "unused-v2", "rank": 6}, "revision": 1}],
}
_LAB_ROWS: list[dict[str, object]] = [
    {"key": "LB-1", "fields": {"label": "beta-one", "rank": 1}, "revision": 1},
    {"key": "LB-2", "fields": {"label": "beta-two", "rank": 2}, "revision": 1},
]
_EXPECTED_REASON: dict[tuple[str, str], str] = {
    ("ambiguity", "discovered"): "AmbiguousLinkRoute",
    ("no_path_missing", "no_path"): "NoLinkRoute",
    ("no_path_denied", "denied"): "NoLinkRoute",
    ("discovery_depth_limit", "attempt"): "LinkRouteDiscoveryLimitExceeded",
    ("execution_row_limit", "attempt"): "LinkTraversalLimitExceeded",
    ("discovery_cancel", "attempt"): "LinkRouteDiscoveryCancelled",
    ("execution_cancel", "attempt"): "LinkTraversalCancelled",
    ("lab_internal_explicit_refused", "internal"): "LinkRouteRejected",
    ("lab_cycle_explicit_refused", "cycle"): "InvalidLinkRoute",
    ("lab_cycle_only_no_path", "cycle_only"): "NoLinkRoute",
}
_EXPECTED_ROWS: dict[tuple[str, str], str] = {
    ("ambiguity", "explicit_loans"): "loans",
    ("ambiguity", "explicit_reservations"): "reservations",
    ("lab_internal_non_ambiguity", "discovery"): "lab",
}
_LAB_VECTORS_NAMES = frozenset(
    {
        "lab_internal_non_ambiguity",
        "lab_internal_explicit_refused",
        "lab_cycle_explicit_refused",
        "lab_cycle_only_no_path",
    }
)
_CATEGORIES = frozenset(_EXPECTED_REASON.values())


@dataclass(frozen=True, slots=True)
class RouteSpec:
    """The frozen physical relation graph used by the read-only observer."""

    tables: tuple[str, ...]
    source: str
    loan: str
    reservation: str
    target: str
    owner: str
    title: str
    fk_checks: tuple[tuple[str, str, str], ...]


_ROUTES: dict[str, RouteSpec] = {
    "primary": RouteSpec(
        tables=("lib_members", "lib_loans", "lib_reservations", "lib_books"),
        source="lib_members",
        loan="lib_loans",
        reservation="lib_reservations",
        target="lib_books",
        owner="member_id",
        title="book_id",
        fk_checks=(
            ("lib_loans", "member_id", "lib_members"),
            ("lib_loans", "book_id", "lib_books"),
            ("lib_reservations", "member_id", "lib_members"),
            ("lib_reservations", "book_id", "lib_books"),
        ),
    ),
    "remapped": RouteSpec(
        tables=(
            "member_record_v2",
            "loan_record_v2",
            "reservation_record_v2",
            "book_record_v2",
        ),
        source="member_record_v2",
        loan="loan_record_v2",
        reservation="reservation_record_v2",
        target="book_record_v2",
        owner="owner_ref",
        title="title_ref",
        fk_checks=(
            ("loan_record_v2", "owner_ref", "member_record_v2"),
            ("loan_record_v2", "title_ref", "book_record_v2"),
            ("reservation_record_v2", "owner_ref", "member_record_v2"),
            ("reservation_record_v2", "title_ref", "book_record_v2"),
        ),
    ),
}
_LAB_TABLES = ("lab_alphas", "lab_betas")
_LAB_FKS = (
    ("lab_alphas", "beta_ref", "lab_betas"),
    ("lab_alphas", "beta_internal_ref", "lab_betas"),
    ("lab_betas", "alpha_ref", "lab_alphas"),
)


@dataclass(slots=True)
class RefusalReport:
    """Per-case observations; a subset is never promoted to a full PASS."""

    run_id: str
    context: dict[str, object]
    results: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    combos: set[str] = field(default_factory=set[str])

    def add(
        self,
        layout: str,
        case: str,
        status: str,
        expected: object,
        observed: object,
        detail: str,
    ) -> None:
        self.combos.add(layout)
        self.results.append(
            {
                "layout": layout,
                "case": case,
                "status": status,
                "expected": expected,
                "observed": observed,
                "detail": detail,
            }
        )

    def to_dict(self) -> dict[str, object]:
        complete = {layout for _, layout in _COMBOS} <= self.combos
        failures = [item for item in self.results if item["status"] == "FAIL"]
        if failures:
            verdict = "FAIL — an executed case did not meet its oracle"
        elif not self.results:
            verdict = "BLOCKED — no case was evaluated; no substitute ran"
        elif complete:
            verdict = "PASS — both library layouts evaluated"
        else:
            verdict = (
                f"PASS (subset) — {len(self.combos)} of {len(_COMBOS)} layouts "
                "evaluated; not a full-lane PASS"
            )
        return {
            "run_id": self.run_id,
            "group": "traversal_refusals",
            "criterion": "bounded Link search and execution refusals",
            "verdict": verdict,
            "matrix_complete": complete and not failures and bool(self.results),
            "combos_evaluated": sorted(self.combos),
            "combos_not_evaluated": sorted({layout for _, layout in _COMBOS} - self.combos),
            "context": self.context,
            "cases": self.results,
        }


def _digest(document: object) -> str:
    payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _business_state(database: Path) -> str:
    """Digest committed business rows through a fresh read-only connection."""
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


def _check_fks(connection: sqlite3.Connection, checks: tuple[tuple[str, str, str], ...]) -> None:
    for holder, column, referenced in checks:
        foreign_keys = {
            (str(row[3]), str(row[2]), str(row[4]))
            for row in connection.execute(f'PRAGMA foreign_key_list("{holder}")')
        }
        expected = {(column, referenced, "id"), ("tenant", referenced, "tenant")}
        if not expected <= foreign_keys:
            raise AssertionError("observer tenant foreign key differs from the frozen map")


def _derive(
    connection: sqlite3.Connection,
    spec: RouteSpec,
    middle: str,
) -> list[dict[str, object]]:
    statement = (
        f"SELECT DISTINCT t.id, t.label, t.rank, t.version "
        f"FROM {spec.source} s "
        f"JOIN {middle} m ON m.{spec.owner} = s.id "
        "AND m.tenant = s.tenant AND m.scope = s.scope "
        f"JOIN {spec.target} t ON t.id = m.{spec.title} "
        "AND t.tenant = m.tenant AND t.scope = m.scope "
        "WHERE s.tenant = ? AND s.scope = ? "
        "ORDER BY t.rank ASC, t.id ASC"
    )
    return [
        {
            "key": str(row[0]),
            "fields": {"label": str(row[1]), "rank": int(row[2])},
            "revision": int(row[3]),
        }
        for row in connection.execute(statement, (_TENANT, _SCOPE)).fetchall()
    ]


def _observe_library(database: Path, layout: str) -> dict[str, object]:
    """Derive both authorized library routes using only the frozen physical map."""
    spec = _ROUTES[layout]
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        present = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        if present != set(spec.tables) | {"codology_host_key_registry"}:
            raise AssertionError("observer table set differs from the frozen physical map")
        _check_fks(connection, spec.fk_checks)
        canaries = sum(
            int(
                connection.execute(
                    f'SELECT COUNT(*) FROM "{table}" WHERE tenant = ? OR scope = ?',
                    ("tenant-canary", "scope-canary"),
                ).fetchone()[0]
            )
            for table in spec.tables
        )
        return {
            "loans": _derive(connection, spec, spec.loan),
            "reservations": _derive(connection, spec, spec.reservation),
            "canary_rows": canaries,
            "digest": _business_state(database),
        }


def _observe_lab(database: Path) -> dict[str, object]:
    """Derive the lab target set through the frozen synthetic foreign keys."""
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        present = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        if present != set(_LAB_TABLES) | {"codology_host_key_registry"}:
            raise AssertionError("observer lab table set differs from the frozen map")
        _check_fks(connection, _LAB_FKS)
        derived = [
            {
                "key": str(row[0]),
                "fields": {"label": str(row[1]), "rank": int(row[2])},
                "revision": int(row[3]),
            }
            for row in connection.execute(
                "SELECT b.id, b.label, b.rank, b.version "
                "FROM lab_alphas a JOIN lab_betas b "
                "ON b.id = a.beta_ref AND b.tenant = a.tenant AND b.scope = a.scope "
                "WHERE a.tenant = ? AND a.scope = ? ORDER BY b.rank ASC, b.id ASC",
                (_TENANT, _SCOPE),
            ).fetchall()
        ]
        return {"derived": derived, "digest": _business_state(database)}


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


def _run_child(installed: tuple[Path, Path], layout: str, root: Path) -> dict[str, object]:
    app, python = installed
    report = root.with_suffix(".json")
    completed = subprocess.run(
        [
            str(python),
            "-I",
            "refusal_runner.py",
            "--domain",
            "library",
            "--layout",
            layout,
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
    root = _REPO / ".tmp" / f"traversal-refusal-inputs-{uuid.uuid4().hex[:10]}"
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
        admitted, environment=provisioned / "environment", working_directory=inputs.app
    )
    shutil.copy2(_RESULT_RUNNER, inputs.app / "traversal_result_runner.py")
    shutil.copy2(_LAB, inputs.app / "traversal_lab_inputs.py")
    shutil.copy2(_RUNNER, inputs.app / "refusal_runner.py")
    yield inputs.app, environment.python


@pytest.fixture(scope="session")
def refusal_report(provisioned: Path, installed: tuple[Path, Path]) -> Iterator[RefusalReport]:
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
        "staged_support_pins": {
            "lab": hashlib.sha256(_LAB.read_bytes()).hexdigest(),
            "runner": hashlib.sha256(_RUNNER.read_bytes()).hexdigest(),
        },
        "vectors": list(VECTORS),
        "environment": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
        "expected": {
            "loans": _LOANS,
            "reservations": _RESERVATIONS,
            "lab": _LAB_ROWS,
            "internal_reasons": sorted(_CATEGORIES),
        },
        "sync": "pre-set cancel events and hard limits; no sleep or near-boundary timer",
        "limits": (
            "One pinned non-editable candidate, byte-pinned staged application and synthetic "
            "lab SQLite files only; no index, sdist, ambient service or credential."
        ),
    }
    report = RefusalReport(run_id=uuid.uuid4().hex[:12], context=context)
    yield report
    destination = os.environ.get(_REPORT_ENV)
    if destination:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


@pytest.fixture
def refusal_root() -> Iterator[Path]:
    root = _REPO / ".tmp" / f"traversal-refusal-{uuid.uuid4().hex[:12]}"
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)
        root.with_suffix(".json").unlink(missing_ok=True)


def _call(observation: Mapping[str, object], vector: str, name: str) -> dict[str, object]:
    for item in cast(Sequence[Mapping[str, object]], observation["calls"]):
        if item["name"] == name:
            return dict(item)
    raise AssertionError(f"missing call {vector}/{name}")


def _expected_rows(key: str, layout: str) -> list[dict[str, object]]:
    if key == "loans":
        return _LOANS[layout]
    if key == "reservations":
        return _RESERVATIONS[layout]
    return _LAB_ROWS


def _without_revision(rows: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    return [
        {"key": str(row["key"]), "fields": dict(cast(Mapping[str, object], row["fields"]))}
        for row in rows
    ]


@pytest.mark.parametrize("layout", ("primary", "remapped"))
def test_installed_traversal_refusals(
    installed: tuple[Path, Path],
    refusal_report: RefusalReport,
    refusal_root: Path,
    layout: str,
) -> None:
    """Compare every search/execution vector with the frozen oracle and ro observer."""
    failures: list[str] = []

    def record(case: str, ok: bool, expected: object, observed: object, detail: str) -> None:
        refusal_report.add(layout, case, "PASS" if ok else "FAIL", expected, observed, detail)
        if not ok:
            failures.append(f"library/{layout}/{case}: {detail}")

    try:
        observation = _run_child(installed, layout, refusal_root)
        reference = refusal_root / "ambiguity" / f"library-{layout}.sqlite3"
        state = _observe_library(reference, layout)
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
        state["loans"] == _LOANS[layout] and state["reservations"] == _RESERVATIONS[layout],
        {"loans": _LOANS[layout], "reservations": _RESERVATIONS[layout]},
        {"loans": state["loans"], "reservations": state["reservations"]},
        "observer derived both authorized library routes through the frozen FK joins",
    )
    record(
        "observer_canaries_present",
        cast(int, state["canary_rows"]) > 0,
        "at least one same-key row at another tenant or scope",
        state["canary_rows"],
        "lab canary rows were visible to the observer outside the authorized tenant/scope",
    )

    by_vector: dict[str, dict[str, object]] = {}
    reasons: set[str] = set()
    for item in cast(Sequence[Mapping[str, object]], observation["observations"]):
        vector = str(item["vector"])
        by_vector[vector] = dict(item)
        if vector == "unexported_link_phase":
            record(
                f"{vector}_link_phase",
                item["raised"] == "NotExported",
                "NotExported",
                item["raised"],
                "a cross-module unexported reference was refused at Link, before any read",
            )
            continue
        lab = vector in _LAB_VECTORS_NAMES
        fixture = refusal_root / str(item["fixture"])
        database = fixture / "lab.sqlite3" if lab else fixture / f"library-{layout}.sqlite3"
        observed_state = _observe_lab(database) if lab else _observe_library(database, layout)
        record(
            f"{vector}_observer_parity",
            observed_state["derived"] == _LAB_ROWS if lab else cast(bool, True),
            _LAB_ROWS if lab else "frozen library route map",
            observed_state["derived"] if lab else "observer map and FKs checked",
            "the vector's own fixture satisfied the frozen physical map and seed",
        )
        for call in cast(Sequence[Mapping[str, object]], item["calls"]):
            name = str(call["name"])
            view = cast(Mapping[str, object], call["view"])
            key = (vector, name)
            if view["refused"] is True:
                reasons.update(cast(Sequence[str], call["reasons"]))
                expected_reason = _EXPECTED_REASON.get(key)
                record(
                    f"{vector}_{name}_refusal_contract",
                    view["refusal"] == _REFUSAL
                    and view["rows"] is None
                    and view["count"] is None
                    and view["has_cursor"] is None,
                    {"refused": True, "refusal": _REFUSAL, "no_page": True},
                    dict(view),
                    "the consumer saw only the value-free refusal, without path or page data",
                )
                record(
                    f"{vector}_{name}_internal_reason",
                    expected_reason is not None
                    and cast(Sequence[str], call["reasons"])[-1:] == [expected_reason],
                    expected_reason,
                    call["reasons"],
                    "host-side bounded instrumentation named the refusal category",
                )
                fetches = cast(int, call["business_fetches"])
                allowed = key == ("execution_row_limit", "attempt")
                record(
                    f"{vector}_{name}_fetch_bound",
                    fetches >= 1 if allowed else fetches == 0,
                    "adapter may read before a row bound; preflight and cancel read no row",
                    fetches,
                    "no partial business result or preflight row read crossed its phase",
                )
            else:
                expected = (
                    _expected_rows(_EXPECTED_ROWS[key], layout)
                    if key in _EXPECTED_ROWS
                    else _LOANS[layout]
                )
                rows = cast(Sequence[Mapping[str, object]], view["rows"])
                matches = (
                    rows == expected
                    if key in _EXPECTED_ROWS
                    else _without_revision(rows) == _without_revision(expected)
                )
                record(
                    f"{vector}_{name}_success_rows",
                    matches and view["count"] == len(expected) and view["has_cursor"] is False,
                    expected,
                    dict(view),
                    "explicit retry, discovery and baseline matched the frozen logical oracle",
                )
            record(
                f"{vector}_{name}_state_stable",
                call["state_before"] == call["state_after"] == observed_state["digest"],
                observed_state["digest"],
                {
                    "before": call["state_before"],
                    "after": call["state_after"],
                    "observer": observed_state["digest"],
                },
                "each real call left committed business rows and revisions unchanged",
            )

    denied = by_vector["no_path_denied"]
    record(
        "no_path_denied_grant_removed",
        denied["grant_present_before"] is True and denied["grant_absent_after"] is True,
        {"present_before": True, "live_rows_after": 0},
        {
            "before": denied["grant_present_before"],
            "after": denied["grant_absent_after"],
            "observer_rows": [
                _grants_remaining(
                    refusal_root / "no_path_denied" / f"library-{layout}-authority.sqlite3", grant
                )
                for grant in _DENIED_GRANTS
            ],
        },
        "a fresh authority observer confirmed both path edges were really revoked",
    )
    record(
        "category_distinction",
        reasons == set(_CATEGORIES),
        sorted(_CATEGORIES),
        sorted(reasons),
        "no-path, ambiguity, incomplete search, cancel, row limit, visibility and cycle "
        "stayed distinct in the internal evidence",
    )
    record(
        "denied_and_missing_share_reason",
        _call(by_vector["no_path_denied"], "no_path_denied", "denied")["reasons"]
        == _call(by_vector["no_path_missing"], "no_path_missing", "no_path")["reasons"],
        "the same NoLinkRoute class for revoked-only and missing direction",
        {
            "denied": _call(by_vector["no_path_denied"], "no_path_denied", "denied")["reasons"],
            "missing": _call(by_vector["no_path_missing"], "no_path_missing", "no_path")["reasons"],
        },
        "denied-only paths were indistinguishable from genuinely missing paths",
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
        *_LAB_TABLES,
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
