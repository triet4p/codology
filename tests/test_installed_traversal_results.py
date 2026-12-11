"""Installed-candidate evidence that governed Link traversal returns correct results.

Before any child runs the parent freezes an independent oracle from literal
seed expectations. One non-editable candidate child per domain/layout drives the
byte-pinned staged consumer through both read modes; a fresh read-only SQLite
observer derives the target set from physical rows and compares dedupe, order,
distinct count, pagination, projections, revisions and canary exclusion.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import sqlite3
import uuid
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest
from installed_traversal_support import (
    ROUTES as _ROUTES,
)
from installed_traversal_support import (
    InstalledTraversalReport,
    copied_inputs,
    installed_inputs,
    observe,
    run_child,
)
from traversal_candidate_inputs import load
from traversal_result_runner import VECTORS

from codology.artifacts.candidate import PACKAGE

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


class ResultReport(InstalledTraversalReport):
    """Per-case observations whose verdict never promotes a subset to a full PASS."""

    def __init__(self, *, run_id: str, context: dict[str, object]) -> None:
        super().__init__(
            run_id=run_id,
            context=context,
            group="traversal_result_positive",
            criterion="A3 traversal result parity on the four combinations",
        )


def _observe(database: Path, combo: tuple[str, str]) -> dict[str, object]:
    return observe(database, combo, _ROUTES, tenant=_TENANT, scope=_SCOPE)


def _run_child(
    installed: tuple[Path, Path], combo: tuple[str, str], root: Path
) -> dict[str, object]:
    app, _python = installed
    return run_child(
        installed, combo, root, script=str(app / "result_runner.py"), vector=VECTORS[0]
    )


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
    with copied_inputs(root, _INPUTS) as inputs_root:
        yield inputs_root


@pytest.fixture(scope="session")
def installed(provisioned: Path) -> Iterator[tuple[Path, Path]]:
    with installed_inputs(provisioned, ((_RUNNER, "result_runner.py"),)) as installed_pair:
        yield installed_pair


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
