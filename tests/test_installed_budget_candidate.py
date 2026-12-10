"""Installed exact-Budget candidate lane: one wheel, two SQLite layouts.

The parent builds the root wheel twice, offline, from a ``git archive`` of
the pinned candidate revision, pinning every wheel against the lock closure
at that revision, admits and installs that one wheel set non-editable into
a fresh environment, and stages a byte-pinned application outside the
checkout's import path. A child interpreter from that environment drives
the real consumer/engine/host surfaces for an immediate commit, a
commit-time source-change race and the approval/resume phases; this parent
reads the SQLite files back through independent read-only connections and
compares every row against hand-computed manifest expectations taken from
the seed rows. No product compute function supplies an expected value. The
FIELD layout uses genuinely renamed physical tables and columns for the
source, derived and provenance fields.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import tarfile
import tomllib
import uuid
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import cast
from urllib.parse import urlparse

import pytest

from codology.artifacts.build import (
    PROVENANCE_FORMAT,
    WHEEL,
    ArtifactProvenance,
    archive_files,
    artifact_version,
    digest_path,
    load_lock_closure,
)
from codology.artifacts.candidate import (
    DEPENDENCY,
    PACKAGE,
    TRANSITIVE,
    CandidatePins,
    WheelPin,
    admit_candidate,
)
from codology.artifacts.candidate_install import InstalledCandidate, install_candidate
from codology.artifacts.channel import ArtifactRef
from codology.artifacts.wheels import wheel_matches_platform

_REPO = Path(__file__).resolve().parents[1]
_RUNNER = Path(__file__).with_name("budget_candidate_runner.py")
_FRESHNESS_RUNNER = Path(__file__).with_name("budget_freshness_runner.py")
_SNAPSHOT = Path(__file__).with_name("installed_budget_app_snapshot.json")
_WHEELHOUSE = Path(
    os.environ.get(
        "CODOLOGY_BUDGET_DEPENDENCY_WHEELHOUSE",
        str(_REPO / ".tmp" / "sprint-20-t01-inputs" / "wheelhouse"),
    )
)
_REPORT_ENV = "CODOLOGY_BUDGET_REPORT"
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")

EXPECTED_REVISION = "24d48c9d0a656d93abf4d66ac31586e7f55797ae"
EXPECTED_ROOT_DIGEST = "sha256:1423c2ca2cb9823f039da14c1e824faac194da345ac514ca48a204f98b16bf49"
ROOT_WHEEL = "codology-0.1.0-py3-none-any.whl"
EXTRAS: tuple[str, ...] = ("host",)
ROOTS: tuple[str, ...] = ("argon2-cffi",)
EXPECTED_INVENTORY = (
    ("argon2-cffi", "25.1.0"),
    ("argon2-cffi-bindings", "26.2.0"),
    ("cffi", "2.1.1"),
    ("codology", "0.1.0"),
    ("pycparser", "3.12"),
)
EXPECTED_CLOSURE = (
    ("argon2-cffi", "25.1.0", "dependency"),
    ("argon2-cffi-bindings", "26.2.0", "transitive"),
    ("cffi", "2.1.1", "transitive"),
    ("pycparser", "3.12", "transitive"),
)

APP_FILES: tuple[str, ...] = (
    "conformance/backends.py",
    "conformance/field_fixture.py",
    "conformance/fieldmap.py",
    "conformance/fixtures.py",
    "conformance/observer.py",
    "conformance/topology.py",
    "examples/__init__.py",
    "examples/atomic_approval/__init__.py",
    "examples/atomic_approval/consumer.py",
    "examples/atomic_approval/database.py",
    "examples/atomic_approval/wiring.py",
    "examples/procurement_finance/__init__.py",
    "examples/procurement_finance/common.py",
    "examples/procurement_finance/finance.py",
    "examples/procurement_finance/model.py",
    "examples/procurement_finance/procurement.py",
    "examples/procurement_finance/runtime.py",
    "tests/host_workflow_support.py",
)

IMMEDIATE_KEY = "tenant-a:alice:approve:PO-1:installed-immediate"
RACE_APPROVE_KEY = "tenant-a:alice:approve:PO-1:installed-race"
RACE_SET_LIMIT_KEY = "tenant-a:frank:set-limit:installed-race"
RESUME_REQUEST_KEY = "procurement-approval-1"
RESUME_SET_LIMIT_KEY = "tenant-a:frank:set-limit:installed-resume"
INSUFFICIENT_SET_LIMIT_KEY = "tenant-a:frank:set-limit:installed-resume-insufficient"
NOSERVE_KEY = "tenant-a:alice:approve:PO-1:installed-noserve"
UNGUARDED_KEY = "tenant-a:alice:approve:PO-1:installed-unguarded"

_REPORT: dict[str, object] = {"context": {}, "cases": []}


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _run(command: list[str], cwd: Path) -> str:
    completed = subprocess.run(command, capture_output=True, text=True, check=False, cwd=cwd)
    if completed.returncode != 0:
        raise RuntimeError(
            "command failed: " + " ".join(command) + " | " + completed.stderr.strip()[-2000:]
        )
    return completed.stdout


def _materialize(root: Path) -> Path:
    archive = subprocess.run(
        ["git", "archive", EXPECTED_REVISION],
        capture_output=True,
        check=False,
        cwd=_REPO,
    )
    if archive.returncode != 0:
        raise RuntimeError("git archive of the pinned revision failed: " + archive.stderr.decode())
    source = root / "source"
    source.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:") as bundle:
        bundle.extractall(source, filter="data")
    return source


def _build_root(source: Path, output: Path) -> tuple[Path, ArtifactProvenance]:
    output.mkdir(parents=True)
    _run(
        ["uv", "build", "--wheel", "--offline", "--out-dir", str(output), str(source)],
        _REPO,
    )
    wheels = sorted(output.glob("*.whl"))
    assert len(wheels) == 1
    wheel = wheels[0]
    provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=WHEEL,
        name="codology",
        version=artifact_version(wheel, WHEEL),
        digest=digest_path(wheel),
        revision=EXPECTED_REVISION,
        files=archive_files(wheel, WHEEL),
        closure=load_lock_closure(source / "uv.lock", list(ROOTS), extras=list(EXTRAS)),
    )
    return wheel, provenance


def _dependency_pins(
    source: Path, wheelhouse: Path, output_wheelhouse: Path
) -> tuple[WheelPin, ...]:
    lock_path = source / "uv.lock"
    lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    records = {str(item["name"]): item for item in lock["package"]}
    closure = load_lock_closure(lock_path, list(ROOTS), extras=list(EXTRAS))
    observed = tuple((item.name, item.version, item.kind) for item in closure)
    assert observed == EXPECTED_CLOSURE
    pins: list[WheelPin] = []
    output_wheelhouse.mkdir(parents=True)
    for component in closure:
        record = cast(dict[str, object], records[component.name])
        compatible: list[Path] = []
        for wheel in cast(list[object], record.get("wheels", [])):
            entry = cast(dict[str, object], wheel)
            filename = Path(urlparse(str(entry["url"])).path).name
            candidate = wheelhouse / filename
            if (
                candidate.is_file()
                and wheel_matches_platform(filename)
                and _sha256(candidate) == str(entry["hash"]) == component.digest
            ):
                compatible.append(candidate)
        assert len(compatible) == 1, f"expected one locked wheel for {component.name}"
        destination = output_wheelhouse / compatible[0].name
        shutil.copy2(compatible[0], destination)
        kind = DEPENDENCY if component.kind == DEPENDENCY else TRANSITIVE
        pins.append(
            WheelPin(component.name, component.version, kind, destination.name, component.digest)
        )
    return tuple(pins)


def _snapshot() -> dict[str, str]:
    document = json.loads(_SNAPSHOT.read_text(encoding="utf-8"))
    assert document.get("format") == "codology.budget-app-snapshot/1"
    assert document.get("revision") == EXPECTED_REVISION
    records = cast(list[dict[str, object]], document["files"])
    files = {str(item["path"]): str(item["digest"]) for item in records}
    assert tuple(sorted(files)) == APP_FILES
    return files


def _stage_app(source: Path, app: Path) -> None:
    snapshot = _snapshot()
    for name in APP_FILES:
        original = source / name
        assert _sha256(original) == snapshot[name], f"staged app bytes changed: {name}"
        target = app.joinpath(*PurePosixPath(name).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target)


@dataclass(frozen=True, slots=True)
class _Provisioned:
    root: Path
    app: Path
    wheelhouse: Path
    pins: CandidatePins
    build_digests: tuple[str, str]


@dataclass(frozen=True, slots=True)
class _Installed:
    app: Path
    python: Path
    candidate: InstalledCandidate


@pytest.fixture(scope="session")
def provisioned() -> Iterator[_Provisioned]:
    if not _WHEELHOUSE.is_dir():
        pytest.skip(f"dependency wheelhouse absent: {_WHEELHOUSE}")
    root = _REPO / ".tmp" / f"budget-candidate-{uuid.uuid4().hex[:10]}"
    root.mkdir(parents=True)
    try:
        source = _materialize(root)
        wheel_one, provenance = _build_root(source, root / "build-one")
        wheel_two, _ = _build_root(source, root / "build-two")
        assert digest_path(wheel_one) == digest_path(wheel_two)
        app = root / "app"
        _stage_app(source, app)
        shutil.copy2(source / "uv.lock", root / "uv.lock")
        lock_digest = _sha256(root / "uv.lock")
        wheelhouse = root / "wheelhouse"
        dependency_pins = _dependency_pins(source, _WHEELHOUSE, wheelhouse)
        pins = CandidatePins(
            ref=ArtifactRef(WHEEL, "codology", provenance.version),
            revision=EXPECTED_REVISION,
            provenance=provenance,
            wheels=(
                WheelPin(
                    "codology", provenance.version, PACKAGE, wheel_one.name, provenance.digest
                ),
                *dependency_pins,
            ),
        )
        shutil.copy2(wheel_one, wheelhouse / wheel_one.name)
        yield _Provisioned(
            root=root,
            app=app,
            wheelhouse=wheelhouse,
            pins=pins,
            build_digests=(digest_path(wheel_one), digest_path(wheel_two)),
        )
        _REPORT["context"] = {
            "revision": EXPECTED_REVISION,
            "root_wheel": wheel_one.name,
            "root_digest": provenance.digest,
            "build_digests": [provenance.digest, provenance.digest],
            "lock_digest": lock_digest,
            "closure": [
                {
                    "name": item.name,
                    "version": item.version,
                    "kind": item.kind,
                    "digest": item.digest,
                }
                for item in provenance.closure
            ],
            "inventory": [list(item) for item in EXPECTED_INVENTORY],
            "runner_digest": _sha256(_RUNNER),
            "freshness_runner_digest": _sha256(_FRESHNESS_RUNNER),
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session")
def installed(provisioned: _Provisioned) -> Iterator[_Installed]:
    root = _REPO / ".tmp" / f"budget-candidate-installed-{uuid.uuid4().hex[:10]}"
    shutil.copytree(provisioned.root, root)
    try:
        admitted = admit_candidate(
            provisioned.pins,
            wheelhouse=root / "wheelhouse",
            destination=root / "admitted",
            lock_path=root / "uv.lock",
            roots=list(ROOTS),
            extras=list(EXTRAS),
        )
        candidate = install_candidate(
            admitted,
            environment=root / "environment",
            working_directory=root / "app",
        )
        shutil.copy2(_RUNNER, root / "app" / "budget_runner.py")
        shutil.copy2(_FRESHNESS_RUNNER, root / "app" / "budget_freshness_runner.py")
        yield _Installed(app=root / "app", python=candidate.python, candidate=candidate)
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session", autouse=True)
def _write_report() -> Iterator[None]:
    yield
    report_path = os.environ.get(_REPORT_ENV)
    if report_path:
        target = Path(report_path)
        if not target.is_absolute():
            target = _REPO / target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(_REPORT, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _clean_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in _CLEAN_ENV_KEYS:
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["UV_NO_INDEX"] = "1"
    return environment


def _child(
    installed_env: _Installed,
    layout: str,
    scenario: str,
    work: Path,
    *,
    runner: str = "budget_runner.py",
) -> dict[str, object]:
    completed = subprocess.run(
        [
            str(installed_env.python),
            "-I",
            str(installed_env.app / runner),
            "--layout",
            layout,
            "--scenario",
            scenario,
            "--work",
            str(work),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=installed_env.app,
        env=_clean_environment(),
    )
    assert completed.returncode == 0, completed.stderr[-3000:]
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    report = json.loads(lines[-1])
    origin = cast(dict[str, object], report["origin"])
    assert origin["origin_in_site_packages"] is True
    inventory = tuple(
        tuple(str(part) for part in cast(list[object], item))
        for item in cast(list[object], origin["inventory"])
    )
    assert inventory == EXPECTED_INVENTORY
    assert report["layout"] == layout and report["scenario"] == scenario
    return report


def _row(
    database: Path, statement: str, parameters: tuple[object, ...] = ()
) -> tuple[object, ...] | None:
    with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as connection:
        return connection.execute(statement, parameters).fetchone()


def _ledger(database: Path, table: str, request_key: str) -> tuple[object, ...]:
    row = _row(database, f"SELECT status FROM {table} WHERE request_key = ?", (request_key,))
    return (None, 0) if row is None else (row[0], 1)


def _observe(database: Path, layout: str) -> dict[str, object]:
    if layout == "standard":
        budget = _row(
            database,
            "SELECT ceiling, reserved, available_after_reservation, available_source_key, "
            "available_source_revision, available_source_ceiling_minor, "
            "available_reserved_after_minor, version FROM budgets WHERE id = 'B-1'",
        )
        order = _row(
            database,
            "SELECT status, approved_amount, version FROM purchase_orders WHERE id = 'PO-1'",
        )
        limit = _row(
            database,
            "SELECT ceiling, version FROM budget_limits WHERE id = 'BL-1' AND tenant = 'tenant-a'",
        )
        ledger_table = "request_ledger"
    else:
        budget = _row(
            database,
            "SELECT ceiling_minor, reserved_minor, avail_after_minor, avail_src_key, "
            "avail_src_rev, avail_ceiling_minor, avail_reserved_minor, rev "
            "FROM budget_doc WHERE budget_key = 'B-1'",
        )
        order = _row(
            database,
            "SELECT po_status, approved_amt, rev FROM po_doc WHERE po_key = 'PO-1'",
        )
        limit = _row(
            database,
            "SELECT ceiling_minor, rev FROM limit_doc "
            "WHERE limit_row_key = 'BL-1' AND tenant_id = 'tenant-a'",
        )
        ledger_table = "ledger_entry"
    assert budget is not None and order is not None and limit is not None
    outbox = _row(
        database, "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'outbox'"
    )
    outbox_count = (
        0
        if outbox is None or int(cast(int, outbox[0])) == 0
        else _row(database, "SELECT COUNT(*) FROM outbox")
    )
    return {
        "budget": budget,
        "order": order,
        "limit": limit,
        "ledger": {
            key: _ledger(database, ledger_table, key)
            for key in (
                IMMEDIATE_KEY,
                RACE_APPROVE_KEY,
                RACE_SET_LIMIT_KEY,
                RESUME_REQUEST_KEY,
                RESUME_SET_LIMIT_KEY,
                INSUFFICIENT_SET_LIMIT_KEY,
                NOSERVE_KEY,
                UNGUARDED_KEY,
            )
        },
        "outbox_count": 0
        if outbox_count == 0
        else int(cast(int, cast(tuple[object, ...], outbox_count)[0])),
    }


_SEED_BUDGET = (100_000, 0, None, None, None, None, None, 1)
_SEED_ORDER = ("PENDING_APPROVAL", None, 1)

_EXPECTED_IMMEDIATE: dict[str, object] = {
    "budget": (100_000, 25_000, 75_000, "BL-1", 1, 100_000, 25_000, 2),
    "order": ("APPROVED", 25_000, 2),
    "limit": (100_000, 1),
    "ledger": {IMMEDIATE_KEY: ("COMMITTED", 1)},
    "outbox_count": 0,
}
_EXPECTED_RACE: dict[str, object] = {
    "budget": _SEED_BUDGET,
    "order": _SEED_ORDER,
    "limit": (80_000, 2),
    "ledger": {RACE_APPROVE_KEY: (None, 0), RACE_SET_LIMIT_KEY: ("COMMITTED", 1)},
    "outbox_count": 0,
}
_EXPECTED_RESUME_WAITING: dict[str, object] = {
    "budget": _SEED_BUDGET,
    "order": _SEED_ORDER,
    "limit": (90_000, 2),
    "ledger": {
        RESUME_REQUEST_KEY: ("AWAITING_APPROVAL", 1),
        RESUME_SET_LIMIT_KEY: ("COMMITTED", 1),
    },
    "outbox_count": 0,
}
_EXPECTED_RESUME_COMMITTED: dict[str, object] = {
    "budget": (100_000, 40_000, 50_000, "BL-1", 2, 90_000, 40_000, 2),
    "order": ("APPROVED", 40_000, 2),
    "limit": (90_000, 2),
    "ledger": {RESUME_REQUEST_KEY: ("COMMITTED", 1), RESUME_SET_LIMIT_KEY: ("COMMITTED", 1)},
    "outbox_count": 0,
}


def _assert_observed(observed: dict[str, object], expected: dict[str, object]) -> None:
    for key, value in expected.items():
        if key == "ledger":
            for request_key, ledger_value in cast(dict[str, object], value).items():
                assert observed["ledger"][request_key] == ledger_value, request_key  # type: ignore[index]
        else:
            assert observed[key] == value, key


def _record(scenario: str, layout: str, expected: object, observed: object) -> None:
    cast(list[dict[str, object]], _REPORT["cases"]).append(
        {"scenario": scenario, "layout": layout, "expected": expected, "observed": observed}
    )


def test_two_builds_match_the_pinned_root_digest(provisioned: _Provisioned) -> None:
    assert provisioned.build_digests == (EXPECTED_ROOT_DIGEST, EXPECTED_ROOT_DIGEST)
    assert provisioned.pins.provenance.digest == EXPECTED_ROOT_DIGEST
    assert provisioned.pins.wheels[0].filename == ROOT_WHEEL


def test_installed_candidate_origin_and_inventory(installed: _Installed) -> None:
    origin = installed.candidate.module_origin
    environment = installed.candidate.environment
    assert any(str(part) == "site-packages" for part in origin.parts)
    assert origin.is_relative_to(environment)
    assert installed.candidate.inventory == EXPECTED_INVENTORY


def test_staged_app_matches_checked_in_snapshot(installed: _Installed) -> None:
    snapshot = _snapshot()
    for name, digest in snapshot.items():
        staged = installed.app.joinpath(*PurePosixPath(name).parts)
        assert _sha256(staged) == digest, name


@pytest.mark.parametrize("layout", ["standard", "field"])
def test_immediate_commit_on_installed_candidate(
    installed: _Installed, layout: str, tmp_path: Path
) -> None:
    report = _child(installed, layout, "immediate", tmp_path)
    assert cast(dict[str, object], report["outcome"])["code"] == "COMMITTED"
    observed = _observe(tmp_path / "business.sqlite3", layout)
    _assert_observed(observed, _EXPECTED_IMMEDIATE)
    _record("immediate", layout, _EXPECTED_IMMEDIATE, observed)


@pytest.mark.parametrize("layout", ["standard", "field"])
def test_source_change_race_refuses_without_partial_commit(
    installed: _Installed, layout: str, tmp_path: Path
) -> None:
    report = _child(installed, layout, "race", tmp_path)
    outcome = cast(dict[str, object], report["outcome"])
    assert outcome["fired"] == [True]
    assert outcome["update_codes"] == ["COMMITTED"]
    assert outcome["code"] == "StalePlan"
    # The budget revision the decision pinned is untouched (still 1) while
    # the independent Finance source advanced to revision 2.
    observed = _observe(tmp_path / "business.sqlite3", layout)
    _assert_observed(observed, _EXPECTED_RACE)
    _record("race", layout, _EXPECTED_RACE, observed)


@pytest.mark.parametrize("layout", ["standard", "field"])
def test_resume_with_changed_source_on_installed_candidate(
    installed: _Installed, layout: str, tmp_path: Path
) -> None:
    prepare = _child(installed, layout, "resume-prepare", tmp_path)
    prepare_outcome = cast(dict[str, object], prepare["outcome"])
    assert prepare_outcome["invoke_status"] == "AWAITING_APPROVAL"
    assert prepare_outcome["update_code"] == "COMMITTED"
    waiting = _observe(tmp_path / "business.sqlite3", layout)
    _assert_observed(waiting, _EXPECTED_RESUME_WAITING)
    _record("resume-prepare", layout, _EXPECTED_RESUME_WAITING, waiting)

    reapprove = _child(installed, layout, "resume-reapprove", tmp_path)
    reapprove_outcome = cast(dict[str, object], reapprove["outcome"])
    assert reapprove_outcome["resume_status"] == "AWAITING_APPROVAL"
    still_waiting = _observe(tmp_path / "business.sqlite3", layout)
    _assert_observed(still_waiting, _EXPECTED_RESUME_WAITING)
    _record("resume-reapprove", layout, _EXPECTED_RESUME_WAITING, still_waiting)

    commit = _child(installed, layout, "resume-commit", tmp_path)
    commit_outcome = cast(dict[str, object], commit["outcome"])
    assert commit_outcome["resume_status"] == "COMMITTED"
    committed = _observe(tmp_path / "business.sqlite3", layout)
    _assert_observed(committed, _EXPECTED_RESUME_COMMITTED)
    _record("resume-commit", layout, _EXPECTED_RESUME_COMMITTED, committed)


_EXPECTED_INSUFFICIENT: dict[str, object] = {
    "budget": _SEED_BUDGET,
    "order": _SEED_ORDER,
    "limit": (30_000, 2),
    "ledger": {
        RESUME_REQUEST_KEY: ("REJECTED", 1),
        INSUFFICIENT_SET_LIMIT_KEY: ("COMMITTED", 1),
    },
    "outbox_count": 0,
}
_EXPECTED_REVOKE_RESUME: dict[str, object] = {
    "budget": _SEED_BUDGET,
    "order": _SEED_ORDER,
    "limit": (100_000, 1),
    "ledger": {RESUME_REQUEST_KEY: ("AWAITING_APPROVAL", 1)},
    "outbox_count": 0,
}
_EXPECTED_INVOKE_REVOKED: dict[str, object] = {
    "budget": _SEED_BUDGET,
    "order": _SEED_ORDER,
    "limit": (100_000, 1),
    "ledger": {RESUME_REQUEST_KEY: (None, 0)},
    "outbox_count": 0,
}
_EXPECTED_UNGUARDED: dict[str, object] = {
    "budget": _SEED_BUDGET,
    "order": _SEED_ORDER,
    "limit": (100_000, 1),
    "ledger": {UNGUARDED_KEY: (None, 0)},
    "outbox_count": 0,
}
_EXPECTED_NOSERVE: dict[str, object] = {
    "budget": (100_000, 40_000, 60_000, "BL-1", 1, 100_000, 40_000, 2),
    "order": ("APPROVED", 40_000, 2),
    "limit": (100_000, 1),
    "ledger": {NOSERVE_KEY: ("COMMITTED", 1)},
    "outbox_count": 0,
}
_EXPECTED_NOSERVE_CORRUPT: dict[str, dict[str, object]] = {
    "standard": {
        "budget": (100_000, 40_000, "corrupt", "corrupt-key", 1, 100_000, 40_000, 2),
        "order": ("APPROVED", 40_000, 2),
        "limit": (100_000, 1),
        "ledger": {NOSERVE_KEY: ("COMMITTED", 1)},
        "outbox_count": 0,
    },
    "field": {
        "budget": (100_000, 40_000, "corrupt", "BL-1", 1, 100_000, 40_000, 2),
        "order": ("APPROVED", 40_000, 2),
        "limit": (100_000, 1),
        "ledger": {NOSERVE_KEY: ("COMMITTED", 1)},
        "outbox_count": 0,
    },
}


@pytest.mark.parametrize("layout", ["standard", "field"])
def test_resume_insufficient_source_rejects_without_mutation_on_installed_candidate(
    installed: _Installed, layout: str, tmp_path: Path
) -> None:
    prepare = _child(installed, layout, "resume-insufficient-prepare", tmp_path)
    assert cast(dict[str, object], prepare["outcome"])["update_code"] == "COMMITTED"
    resumed = _child(installed, layout, "resume-insufficient", tmp_path)
    assert cast(dict[str, object], resumed["outcome"])["resume_status"] == "REJECTED"
    observed = _observe(tmp_path / "business.sqlite3", layout)
    _assert_observed(observed, _EXPECTED_INSUFFICIENT)
    _record("resume-insufficient", layout, _EXPECTED_INSUFFICIENT, observed)


@pytest.mark.parametrize("layout", ["standard", "field"])
def test_resume_field_grant_revoked_at_commit_rolls_back_on_installed_candidate(
    installed: _Installed, layout: str, tmp_path: Path
) -> None:
    _child(installed, layout, "resume-revoke-prepare", tmp_path)
    revoked = _child(installed, layout, "resume-field-revoke", tmp_path)
    outcome = cast(dict[str, object], revoked["outcome"])
    assert outcome["resume_status"] == "DENIED"
    assert cast(int, outcome["hook_calls"]) >= 1
    observed = _observe(tmp_path / "business.sqlite3", layout)
    _assert_observed(observed, _EXPECTED_REVOKE_RESUME)
    _record("resume-field-revoke", layout, _EXPECTED_REVOKE_RESUME, observed)


@pytest.mark.parametrize("layout", ["standard", "field"])
@pytest.mark.parametrize("scenario", ["invoke-revoke-limit-read", "invoke-revoke-delegation"])
def test_invoke_revoked_after_handles_refuses_without_write_on_installed_candidate(
    installed: _Installed, layout: str, scenario: str, tmp_path: Path
) -> None:
    report = _child(installed, layout, scenario, tmp_path)
    assert cast(dict[str, object], report["outcome"])["is_error"] is True
    observed = _observe(tmp_path / "business.sqlite3", layout)
    _assert_observed(observed, _EXPECTED_INVOKE_REVOKED)
    _record(scenario, layout, _EXPECTED_INVOKE_REVOKED, observed)


@pytest.mark.parametrize(
    ("scenario", "expected_code"),
    [("unguarded-guard", "UNKNOWN"), ("unguarded-audit", "DENIED")],
)
def test_unguarded_commit_refuses_without_mutation_on_installed_candidate(
    installed: _Installed, scenario: str, expected_code: str, tmp_path: Path
) -> None:
    report = _child(installed, "standard", scenario, tmp_path)
    outcome = cast(dict[str, object], report["outcome"])
    assert outcome["code"] == expected_code
    assert outcome["writes"] == 0
    observed = _observe(tmp_path / "business.sqlite3", "standard")
    _assert_observed(observed, _EXPECTED_UNGUARDED)
    _record(scenario, "standard", _EXPECTED_UNGUARDED, observed)


@pytest.mark.parametrize("layout", ["standard", "field"])
def test_no_serve_derived_after_commit_on_installed_candidate(
    installed: _Installed, layout: str, tmp_path: Path
) -> None:
    report = _child(installed, layout, "no-serve", tmp_path, runner="budget_freshness_runner.py")
    outcome = cast(dict[str, object], report["outcome"])
    served = cast(dict[str, object], outcome["consumer"])
    assert served["derived_present"] == []
    assert served["ceiling"] == 100_000 and served["reserved"] == 40_000
    assert served["version"] == 2
    projection = cast(dict[str, object], outcome["projection"])
    assert projection["count"] == 1
    assert projection["rows"] == [{"ceiling": 100_000, "reserved": 40_000}]
    assert outcome["projection_refusals"] == ["ProjectionRefused"] * 3
    assert outcome["fetches_after_refusals"] == 0
    function = cast(dict[str, object], outcome["function"])
    assert function["count"] == 1
    assert function["derived_present"] == []
    assert function["ceiling"] == 100_000 and function["reserved"] == 40_000
    assert function["resolved_derived_present"] == []
    assert function["refusals"] == ["FunctionReadRejected"] * 2
    observed = _observe(tmp_path / "business.sqlite3", layout)
    _assert_observed(observed, _EXPECTED_NOSERVE)
    _record("no-serve", layout, _EXPECTED_NOSERVE, {**observed, "outcome": outcome})


@pytest.mark.parametrize("layout", ["standard", "field"])
def test_corrupt_derived_never_served_on_installed_candidate(
    installed: _Installed, layout: str, tmp_path: Path
) -> None:
    report = _child(
        installed,
        layout,
        "no-serve-corrupt",
        tmp_path,
        runner="budget_freshness_runner.py",
    )
    outcome = cast(dict[str, object], report["outcome"])
    consumer_result = cast(dict[str, object], outcome["consumer"])
    projection_result = cast(dict[str, object], outcome["projection"])
    if layout == "standard":
        assert consumer_result["status"] == "ok"
        assert consumer_result["derived_present"] == []
        assert consumer_result["ceiling"] == 100_000
        assert consumer_result["reserved"] == 40_000
        assert projection_result["status"] == "ok"
        assert projection_result["rows"] == [{"ceiling": 100_000, "reserved": 40_000}]
    else:
        assert consumer_result == {"status": "error", "error": "FixtureValueMismatch"}
        assert projection_result == {"status": "error", "error": "FixtureValueMismatch"}
    observed = _observe(tmp_path / "business.sqlite3", layout)
    _assert_observed(observed, _EXPECTED_NOSERVE_CORRUPT[layout])
    _record("no-serve-corrupt", layout, _EXPECTED_NOSERVE_CORRUPT[layout], observed)


def test_typed_codec_read_hides_derived_on_installed_candidate(
    installed: _Installed, tmp_path: Path
) -> None:
    report = _child(installed, "field", "typed-read", tmp_path, runner="budget_freshness_runner.py")
    outcome = cast(dict[str, object], report["outcome"])
    assert outcome["derived_present"] == []
    commitment = {"type": "MinorMoney", "currency": "USD", "minor": 5_000_000}
    values = cast(dict[str, object], outcome["values"])
    assert values["ceiling"] == 100_000 and values["reserved"] == 40_000
    assert values["commitment_limit"] == commitment
    projection = cast(dict[str, object], outcome["projection"])
    assert projection["count"] == 1
    assert projection["rows"] == [
        {"ceiling": 100_000, "reserved": 40_000, "commitment_limit": commitment}
    ]
    assert outcome["corrupt_error"] == "FixtureValueMismatch"
    raw = _row(
        tmp_path / "business.sqlite3",
        "SELECT ceiling_minor, reserved_minor, budget_commitment_minor, avail_after_minor, "
        "avail_src_key, avail_src_rev, avail_ceiling_minor, avail_reserved_minor, rev "
        "FROM budget_doc WHERE budget_key = 'B-1'",
    )
    assert raw == (100_000, 40_000, 5_000_000, "corrupt", "BL-1", 1, 100_000, 40_000, 2)
    _record("typed-read", "field", {"raw_budget": raw}, outcome)
