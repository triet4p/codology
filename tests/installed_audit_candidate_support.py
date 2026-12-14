"""Installed-candidate provisioning for host audit evidence.

One exact wheel is built twice from the pinned revision, admitted once
and installed once outside the checkout's import path. The staged
application (``examples/`` and ``conformance/`` from the checkout working
tree, digests recorded in the manifest) is driven by the staged runner
in fresh child processes; the parent judges every outcome through
independent read-only observers and records a manifest of expected
versus observed rows. Cells outside the claimed matrix are disclosed in
the report, never silently dropped.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import tomllib
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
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
_RUNNERS = (
    "installed_audit_runner_common.py",
    "installed_audit_library_runner.py",
    "installed_audit_procurement_runner.py",
    "library_workflow_candidate_runner.py",
)
_WHEELHOUSE = Path(
    os.environ.get(
        "CODOLOGY_AUDIT_WORKFLOW_WHEELHOUSE",
        str(_REPO / ".tmp" / "sprint-20-t01-inputs" / "wheelhouse"),
    )
)
_REPORT_ENV = "CODOLOGY_AUDIT_CANDIDATE_REPORT"
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")

EXPECTED_REVISION = "845b537790caaf502561e57fd4011f9d9d0aad79"
EXPECTED_ROOT_DIGEST = "sha256:006235e14a534c52bc8e6c31f5ca815d71e36d7a1b84352cffba7fa7d8670fc7"
ROOT_WHEEL = "codology-0.1.0-py3-none-any.whl"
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
ROOTS: tuple[str, ...] = ("argon2-cffi",)
EXTRAS: tuple[str, ...] = ("host",)
STAGED_TREES: tuple[str, ...] = ("examples", "conformance")

_REPORT: dict[str, object] = {"context": {}, "cases": [], "untested": []}
_REQUIRED: set[tuple[str, str, str]] = set()

UNTESTED = [
    "PostgreSQL layouts for either domain (SQLite file-backed only, per A4)",
    "Procurement approval/resume on the FIELD layout (FIELD fast lane proven; "
    "the conditional approval graph has no FIELD mapping and the durable "
    "FIELD approval lane carries no audit recorder derivation)",
    "Library durable-locator resolver/pin pre-dispatch refusals (direct "
    "ReturnLoan gate vectors proven instead; resolver refusals record no fact)",
    "Audit export as filesystem bytes (export is one atomic ToolReply "
    "document; a refused export emits no bytes at all)",
    "Numeric timing behaviour (A2 sets no timing SLA; no timing claim made)",
]


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _run(command: list[str], cwd: Path) -> str:
    completed = subprocess.run(command, capture_output=True, text=True, check=False, cwd=cwd)
    if completed.returncode != 0:
        raise RuntimeError(
            "command failed: " + " ".join(command) + " | " + completed.stderr.strip()[-2000:]
        )
    return completed.stdout


def _snapshot_revision() -> str:
    """Exact source snapshot: working-tree commit (or HEAD when clean)."""
    created = subprocess.run(
        ["git", "stash", "create"], capture_output=True, text=True, check=False, cwd=_REPO
    )
    snapshot = created.stdout.strip()
    if snapshot:
        return snapshot
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False, cwd=_REPO
    )
    return head.stdout.strip()


def _materialize(root: Path, revision: str) -> Path:
    archive = subprocess.run(
        ["git", "archive", revision], capture_output=True, check=False, cwd=_REPO
    )
    if archive.returncode != 0:
        raise RuntimeError("git archive of the pinned revision failed: " + archive.stderr.decode())
    source = root / "source"
    source.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:") as bundle:
        bundle.extractall(source, filter="data")
    return source


def _build_root(source: Path, output: Path, revision: str) -> tuple[Path, ArtifactProvenance]:
    output.mkdir(parents=True)
    _run(["uv", "build", "--wheel", "--offline", "--out-dir", str(output), str(source)], _REPO)
    wheels = sorted(output.glob("*.whl"))
    assert len(wheels) == 1
    wheel = wheels[0]
    provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=WHEEL,
        name="codology",
        version=artifact_version(wheel, WHEEL),
        digest=digest_path(wheel),
        revision=revision,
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


def _stage_app(app: Path) -> dict[str, str]:
    """Stage examples/conformance from the checkout working tree."""
    digests: dict[str, str] = {}
    for tree in STAGED_TREES:
        for original in sorted((_REPO / tree).rglob("*.py")):
            relative = original.relative_to(_REPO)
            target = app / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, target)
            digests[relative.as_posix()] = _sha256(original)
    return digests


@dataclass(frozen=True, slots=True)
class _Provisioned:
    snapshot: str
    root: Path
    app: Path
    wheelhouse: Path
    pins: CandidatePins
    build_digests: tuple[str, str]
    app_digests: dict[str, str]


@dataclass(frozen=True, slots=True)
class _Installed:
    app: Path
    python: Path
    candidate: InstalledCandidate


@pytest.fixture(scope="session")
def audit_provisioned() -> Iterator[_Provisioned]:
    if not _WHEELHOUSE.is_dir():
        pytest.skip(f"dependency wheelhouse absent: {_WHEELHOUSE}")
    root = _REPO / ".tmp" / f"audit-candidate-provision-{uuid.uuid4().hex[:10]}"
    root.mkdir(parents=True)
    try:
        snapshot = _snapshot_revision()
        source = _materialize(root, snapshot)
        wheel_one, provenance = _build_root(source, root / "build-one", snapshot)
        wheel_two, _ = _build_root(source, root / "build-two", snapshot)
        assert digest_path(wheel_one) == digest_path(wheel_two)
        assert digest_path(wheel_one) == EXPECTED_ROOT_DIGEST, digest_path(wheel_one)
        app = root / "app"
        app_digests = _stage_app(app)
        shutil.copy2(source / "uv.lock", root / "uv.lock")
        lock_digest = _sha256(root / "uv.lock")
        wheelhouse = root / "wheelhouse"
        dependency_pins = _dependency_pins(source, _WHEELHOUSE, wheelhouse)
        pins = CandidatePins(
            ref=ArtifactRef(WHEEL, "codology", provenance.version),
            revision=snapshot,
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
            snapshot,
            root,
            app,
            wheelhouse,
            pins,
            (digest_path(wheel_one), digest_path(wheel_two)),
            app_digests,
        )
        _REPORT["context"] = {
            "base_revision": EXPECTED_REVISION,
            "source_snapshot": snapshot,
            "root_wheel": wheel_one.name,
            "root_digest": provenance.digest,
            "build_digests": list((digest_path(wheel_one), digest_path(wheel_two))),
            "lock_digest": lock_digest,
            "closure": [
                {"name": i.name, "version": i.version, "kind": i.kind, "digest": i.digest}
                for i in provenance.closure
            ],
            "inventory": [list(i) for i in EXPECTED_INVENTORY],
            "app_files": app_digests,
            "runner_digests": {name: _sha256(Path(__file__).with_name(name)) for name in _RUNNERS},
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session")
def audit_installed(audit_provisioned: _Provisioned) -> Iterator[_Installed]:
    root = _REPO / ".tmp" / f"audit-candidate-installed-{uuid.uuid4().hex[:10]}"
    shutil.copytree(audit_provisioned.root, root)
    try:
        admitted = admit_candidate(
            audit_provisioned.pins,
            wheelhouse=root / "wheelhouse",
            destination=root / "admitted",
            lock_path=root / "uv.lock",
            roots=list(ROOTS),
            extras=list(EXTRAS),
        )
        candidate = install_candidate(
            admitted, environment=root / "environment", working_directory=root / "app"
        )
        for _name in _RUNNERS:
            shutil.copy2(Path(__file__).with_name(_name), root / "app" / _name)
        shutil.copy2(
            Path(__file__).with_name("key_lifecycle_support.py"),
            root / "app" / "key_lifecycle_support.py",
        )
        yield _Installed(app=root / "app", python=candidate.python, candidate=candidate)
        provenance = audit_provisioned.pins.provenance
        _REPORT["context"] = {
            "base_revision": EXPECTED_REVISION,
            "source_snapshot": audit_provisioned.snapshot,
            "root_wheel": ROOT_WHEEL,
            "root_digest": provenance.digest,
            "build_digests": list(audit_provisioned.build_digests),
            "lock_digest": _sha256(root / "uv.lock"),
            "closure": [
                {"name": i.name, "version": i.version, "kind": i.kind, "digest": i.digest}
                for i in provenance.closure
            ],
            "inventory": [list(i) for i in EXPECTED_INVENTORY],
            "app_files": audit_provisioned.app_digests,
            "runner_digests": {name: _sha256(Path(__file__).with_name(name)) for name in _RUNNERS},
            "admitted_wheels": [w.filename for w in admitted.inventory],
            "install_count": 1,
            "candidate_ref": {
                "kind": admitted.ref.kind,
                "name": admitted.ref.name,
                "version": admitted.ref.version,
            },
            "module_origin": str(candidate.module_origin),
            "environment": str(candidate.environment),
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)
        _REPORT["untested"] = UNTESTED
        required = sorted(_REQUIRED)
        cases = cast(list[dict[str, object]], _REPORT["cases"])
        seen = {(str(c["domain"]), str(c["layout"]), str(c["vector"])) for c in cases}
        _REPORT["verdict"] = "PASS" if seen >= set(required) else "PARTIAL"
        _REPORT["missing"] = sorted(set(required) - seen)
        destination = os.environ.get(_REPORT_ENV)
        if destination:
            target = Path(destination)
            if not target.is_absolute():
                target = _REPO / target
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(_REPORT, indent=1, sort_keys=True) + "\n", encoding="utf-8"
            )


def record_case(domain: str, layout: str, vector: str, expected: object, observed: object) -> None:
    _REQUIRED.add((domain, layout, vector))
    cast(list[dict[str, object]], _REPORT["cases"]).append(
        {
            "domain": domain,
            "layout": layout,
            "vector": vector,
            "expected": expected,
            "observed": observed,
        }
    )


def _clean_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in _CLEAN_ENV_KEYS:
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["UV_NO_INDEX"] = "1"
    return environment


def audit_child(
    inst: _Installed,
    domain: str,
    vector: str,
    layout: str,
    work: Path,
    options: dict[str, object] | None = None,
) -> dict[str, object]:
    completed = subprocess.run(
        [
            str(inst.python),
            "-I",
            str(
                inst.app
                / (
                    "installed_audit_library_runner.py"
                    if domain == "library"
                    else "installed_audit_procurement_runner.py"
                )
            ),
            "--domain",
            domain,
            "--vector",
            vector,
            "--layout",
            layout,
            "--work",
            str(work),
            "--options",
            json.dumps(options or {}),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=inst.app,
        env=_clean_environment(),
    )
    assert completed.returncode == 0, completed.stderr[-3000:]
    report = cast(dict[str, object], json.loads(completed.stdout.strip().splitlines()[-1]))
    assert report["origin_in_site_packages"] is True, report
    inventory = tuple(
        tuple(str(p) for p in cast(list[object], i))
        for i in cast(list[object], report["inventory"])
    )
    assert inventory == EXPECTED_INVENTORY, inventory
    assert report["layout"] == layout and report["vector"] == vector and report["domain"] == domain
    return report


class _CaseRoot:
    """Re-enterable case directory: first entry creates, exit removes."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._path: Path | None = None

    def __enter__(self) -> Path:
        if self._path is None:
            self._path = _REPO / ".tmp" / f"audit-candidate-{self._name}-{uuid.uuid4().hex[:10]}"
            self._path.mkdir(parents=True)
        return self._path

    def __exit__(self, *exc: object) -> None:
        if self._path is not None:
            shutil.rmtree(self._path, ignore_errors=True)
            self._path = None


def audit_case_root(name: str) -> _CaseRoot:
    return _CaseRoot(name)
