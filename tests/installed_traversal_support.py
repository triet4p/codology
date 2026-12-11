"""Shared installed-candidate mechanics for governed-traversal proof lanes.

Only the mechanical harness is shared: the frozen physical route map,
the read-only physical observer derivation, canonical document and
business-state digests, the clean child environment, the installed
child launcher, copying and installing the admitted traversal inputs,
and the per-case report container.

Each lane keeps its own oracle: frozen expected rows, logical grant
tuples and revocation vectors, report context and verdict inputs stay
in their lane module. The shared observer derives observed state from
physical rows only; it never supplies an expected value, so lane
expectations remain independent of the code under test and of each
other.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
from collections.abc import Generator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from candidate_provision_support import clean_environment as _shared_clean_environment
from traversal_candidate_inputs import load

from codology.artifacts.candidate import admit_candidate
from codology.artifacts.candidate_install import install_candidate

__all__ = [
    "COMBINATIONS",
    "ROUTES",
    "InstalledTraversalReport",
    "RouteSpec",
    "business_state",
    "clean_environment",
    "copied_inputs",
    "document_digest",
    "installed_inputs",
    "observe",
    "run_child",
]

CLEAN_ENVIRONMENT_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
COMBINATIONS = tuple(
    (domain, layout)
    for domain in ("library", "procurement-finance")
    for layout in ("primary", "remapped")
)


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


ROUTES: dict[tuple[str, str], RouteSpec] = {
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
class InstalledTraversalReport:
    """Per-case observations whose verdict never promotes a subset to a full PASS."""

    run_id: str
    context: dict[str, object]
    group: str
    criterion: str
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
        all_combos = {f"{domain}/{layout}" for domain, layout in COMBINATIONS}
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
            "group": self.group,
            "criterion": self.criterion,
            "verdict": verdict,
            "matrix_complete": complete and not failures and bool(self.results),
            "combos_evaluated": sorted(self.combos),
            "combos_not_evaluated": sorted(all_combos - self.combos),
            "context": self.context,
            "cases": self.results,
        }


def document_digest(document: object) -> str:
    payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def business_state(database: Path) -> str:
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
    return document_digest(state)


def observe(
    database: Path,
    combo: tuple[str, str],
    routes: Mapping[tuple[str, str], RouteSpec],
    *,
    tenant: str,
    scope: str,
) -> dict[str, object]:
    """Derive the target set from physical rows using only the frozen map."""
    route = routes[combo]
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
            for row in connection.execute(statement, (tenant, scope)).fetchall()
        ]
    return {"derived": derived, "canary_rows": canary_rows, "digest": business_state(database)}


def clean_environment() -> dict[str, str]:
    return _shared_clean_environment(CLEAN_ENVIRONMENT_KEYS)


def run_child(
    installed: tuple[Path, Path],
    combo: tuple[str, str],
    root: Path,
    *,
    script: str,
    vector: str,
) -> dict[str, object]:
    app, python = installed
    domain, layout = combo
    report = root.with_suffix(".json")
    completed = subprocess.run(
        [
            str(python),
            "-I",
            script,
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
        env=clean_environment(),
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"installed child failed ({completed.returncode}): {completed.stderr.strip()[-2000:]}"
        )
    return cast(dict[str, object], json.loads(report.read_text(encoding="utf-8")))


@contextmanager
def copied_inputs(destination: Path, source: Path) -> Generator[Path]:
    shutil.copytree(source, destination)
    try:
        yield destination
    finally:
        shutil.rmtree(destination, ignore_errors=True)


@contextmanager
def installed_inputs(
    provisioned: Path, runner_copies: Sequence[tuple[Path, str]]
) -> Generator[tuple[Path, Path]]:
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
    for source, name in runner_copies:
        shutil.copy2(source, inputs.app / name)
    yield inputs.app, environment.python
