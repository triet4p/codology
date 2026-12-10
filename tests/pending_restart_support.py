"""Installed candidate pair and child-process launcher for restart checks.

One root wheel is built twice from one pinned revision and installed twice,
once per candidate, outside the checkout import path. Each installation
gets its own staged application (byte-identical approval sources plus that
candidate's queue bundle file) and its own candidate config whose revision
and ontology bytes differ per candidate. Every phase runs as a fresh child
process under that installation's interpreter; the parent records each
child PID, asserts the installed origin and inventory, and judges outcomes
through the independent read-only observer. The only hand-offs between
processes are the opaque locator and the waiting execution id.
"""

from __future__ import annotations

import hashlib
import inspect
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
    ONTOLOGY,
    PROVENANCE_FORMAT,
    WHEEL,
    ArtifactFile,
    ArtifactProvenance,
    PinnedComponent,
    archive_files,
    artifact_version,
    digest_path,
    load_lock_closure,
)
from codology.artifacts.candidate import (
    DEPENDENCY,
    PACKAGE,
    TRANSITIVE,
    CandidateAdmission,
    CandidatePins,
    WheelPin,
    admit_candidate,
)
from codology.artifacts.candidate_install import InstalledCandidate, install_candidate
from codology.artifacts.channel import ArtifactRef
from codology.artifacts.revision_resolution import (
    Compatibility,
    LogicComponent,
    RevisionPin,
    RevisionRecord,
)
from codology.artifacts.wheels import wheel_matches_platform
from codology.host.exact_binding import graph_fingerprint
from codology.host.execution_binding_records import (
    BindingPin,
    ExecutionBindingTrust,
    GraphPin,
    ProviderPin,
    RuntimePin,
    SourcePin,
)
from examples.atomic_approval import wiring
from examples.procurement_finance import approval_runtime
from examples.procurement_finance.durable_approval import pin_dependencies

_REPO = Path(__file__).resolve().parents[1]
_RUNNER = Path(__file__).with_name("procurement_workflow_candidate_runner.py")
_PROC_HOST = Path(__file__).with_name("durable_workflow_procurement_host.py")
_PORTS = Path(__file__).with_name("durable_workflow_field_ports.py")
_WHEELHOUSE = _REPO / ".tmp" / "sprint-20-t01-inputs" / "wheelhouse"

PINNED_REVISION = "21928dad0f9f1c00a639aa4ff1a64335750e24d6"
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
COMPATIBILITY = Compatibility(
    "mapping/durable-budget", "schema/durable-budget/1", "codec/minor-money"
)
CANDIDATES = ("baseline", "extended")
REVISIONS = {
    "baseline": "queue-candidate-baseline",
    "extended": "queue-candidate-extended",
}
BUNDLE_FILES = {
    "baseline": "examples/inbox_contract/baseline.py",
    "extended": "examples/inbox_contract/extended.py",
}

APP_FILES: tuple[str, ...] = (
    "conformance/backends.py",
    "conformance/field_fixture.py",
    "conformance/fieldmap.py",
    "conformance/fixtures.py",
    "conformance/links.py",
    "conformance/observer.py",
    "conformance/topology.py",
    "examples/__init__.py",
    "examples/atomic_approval/__init__.py",
    "examples/atomic_approval/consumer.py",
    "examples/atomic_approval/database.py",
    "examples/atomic_approval/wiring.py",
    "examples/governed_read/__init__.py",
    "examples/governed_read/book_creation.py",
    "examples/governed_read/book_creation_admission.py",
    "examples/governed_read/book_creation_write.py",
    "examples/governed_read/book_mapping.py",
    "examples/governed_read/consumer.py",
    "examples/governed_read/loan_creation.py",
    "examples/governed_read/loan_creation_admission.py",
    "examples/governed_read/loan_creation_write.py",
    "examples/governed_read/loan_durable_return.py",
    "examples/governed_read/loan_lending.py",
    "examples/governed_read/loan_link_mapping.py",
    "examples/governed_read/loan_mapping.py",
    "examples/governed_read/loan_returning.py",
    "examples/governed_read/mapping.py",
    "examples/governed_read/model.py",
    "examples/governed_read/wiring.py",
    "examples/procurement_finance/__init__.py",
    "examples/procurement_finance/approval_runtime.py",
    "examples/procurement_finance/common.py",
    "examples/procurement_finance/durable_approval.py",
    "examples/procurement_finance/finance.py",
    "examples/procurement_finance/model.py",
    "examples/procurement_finance/procurement.py",
    "examples/procurement_finance/runtime.py",
)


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
        ["git", "archive", PINNED_REVISION], capture_output=True, check=False, cwd=_REPO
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
        revision=PINNED_REVISION,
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


def _stage_app(source: Path, app: Path, bundle_file: str) -> dict[str, str]:
    digests: dict[str, str] = {}
    for name in (*APP_FILES, bundle_file):
        original = source / name
        digest = _sha256(original)
        digests[name] = digest
        target = app.joinpath(*PurePosixPath(name).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target)
    return digests


@dataclass(frozen=True, slots=True)
class CandidatePair:
    """One installed candidate: own env, staged app and candidate config."""

    name: str
    revision: str
    app: Path
    python: Path
    config: Path
    candidate: InstalledCandidate
    wheel_digest: str
    ontology_digest: str
    bundle_digest: str
    app_digests: dict[str, str]


@dataclass(frozen=True, slots=True)
class Provisioned:
    root: Path
    wheel_digest: str
    build_digests: tuple[str, str]
    pairs: dict[str, CandidatePair]


def _candidate_config(
    root: Path,
    name: str,
    pins: CandidatePins,
    candidate: InstalledCandidate,
    admitted: CandidateAdmission,
    wheel_path: Path,
) -> tuple[Path, str]:
    revision = REVISIONS[name]
    linked = approval_runtime.linked_graph()
    bound = approval_runtime.bound_approval()
    approve_digest = (
        "sha256:"
        + hashlib.sha256(
            inspect.getsource(approval_runtime.ApprovePurchaseOrder).encode("utf-8")
        ).hexdigest()
    )
    logic = (
        LogicComponent(
            approval_runtime.APPROVE_KEY.identity,
            approval_runtime.APPROVE_KEY.version,
            "root",
            approve_digest,
        ),
        *tuple(
            LogicComponent(k.identity, k.version, "child", d) for k, d in pin_dependencies(linked)
        ),
    )
    graph_closure = tuple(PinnedComponent(i.name, i.version, i.role, i.digest) for i in logic)
    ontology_bytes = json.dumps(
        {
            "candidate": name,
            "operation": approval_runtime.APPROVE_KEY.identity,
            "version": approval_runtime.APPROVE_KEY.version,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    ontology_path = root / "operation-manifest.json"
    ontology_path.write_bytes(ontology_bytes)
    ontology_digest = "sha256:" + hashlib.sha256(ontology_bytes).hexdigest()
    ontology_ref = ArtifactRef(ONTOLOGY, "approval-graph", approval_runtime.APPROVE_KEY.version)
    ontology_provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=ONTOLOGY,
        name=ontology_ref.name,
        version=ontology_ref.version,
        digest=ontology_digest,
        revision=revision,
        files=(ArtifactFile("operation-manifest.json", ontology_digest, len(ontology_bytes)),),
        closure=graph_closure,
    )
    record = RevisionRecord(
        revision,
        pins.ref,
        ontology_ref,
        pins.provenance.digest,
        ontology_digest,
        COMPATIBILITY,
        logic,
    )
    pin = RevisionPin(revision, logic, COMPATIBILITY)
    graph_digest, sources = graph_fingerprint(linked)
    deployment_provider = wiring.deployment().providers[0]
    trust = ExecutionBindingTrust(
        revision=revision,
        record=record,
        operation=approval_runtime.APPROVE_KEY,
        graph=GraphPin(graph_digest, tuple(SourcePin(i.module, i.digest) for i in sources)),
        binding=BindingPin.from_bound(bound),
        provider=ProviderPin(
            deployment_provider.name,
            deployment_provider.kind,
            tuple(sorted(c.value for c in deployment_provider.capabilities)),
            wiring.SESSION,
        ),
        runtime=RuntimePin(pins.provenance.digest, candidate.inventory),
    )
    adm = admitted
    config = {
        "trust": trust.to_document(),
        "resolved_pin": pin.document(),
        "wheel": {
            "ref": {"kind": WHEEL, "name": "codology", "version": pins.ref.version},
            "revision": PINNED_REVISION,
            "path": str(wheel_path),
            "digest": pins.provenance.digest,
            "provenance": pins.provenance.to_dict(),
            "closure": [
                {
                    "name": c.name,
                    "version": c.version,
                    "kind": c.kind,
                    "role": c.kind,
                    "digest": c.digest,
                }
                for c in pins.provenance.closure
            ],
        },
        "ontology": {
            "ref": {"kind": ONTOLOGY, "name": ontology_ref.name, "version": ontology_ref.version},
            "revision": revision,
            "path": str(ontology_path),
            "digest": ontology_digest,
            "provenance": ontology_provenance.to_dict(),
            "closure": [
                {
                    "name": c.name,
                    "version": c.version,
                    "kind": c.kind,
                    "role": c.kind,
                    "digest": c.digest,
                }
                for c in graph_closure
            ],
        },
        "admission": {
            "ref": {"kind": adm.ref.kind, "name": adm.ref.name, "version": adm.ref.version},
            "revision": adm.revision,
            "provenance": adm.provenance.to_dict(),
            "inventory": [
                {
                    "name": w.name,
                    "version": w.version,
                    "kind": w.kind,
                    "filename": w.filename,
                    "digest": w.digest,
                    "path": str(w.path),
                }
                for w in adm.inventory
            ],
            "directory": str(adm.directory),
            "requirements_path": str(adm.requirements_path),
        },
        "environment": str(candidate.environment),
        "python": str(candidate.python),
        "module_origin": str(candidate.module_origin),
        "inventory": [list(i) for i in candidate.inventory],
    }
    config_path = root / "candidate-config.json"
    config_path.write_text(json.dumps(config, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    return config_path, ontology_digest


@pytest.fixture(scope="session")
def provisioned_pair() -> Iterator[Provisioned]:
    if not _WHEELHOUSE.is_dir():
        pytest.skip(f"dependency wheelhouse absent: {_WHEELHOUSE.name}")
    root = _REPO / ".tmp" / f"pending-restart-provision-{uuid.uuid4().hex[:10]}"
    root.mkdir(parents=True)
    try:
        source = _materialize(root)
        wheel_one, provenance = _build_root(source, root / "build-one")
        wheel_two, _ = _build_root(source, root / "build-two")
        assert digest_path(wheel_one) == digest_path(wheel_two)
        shutil.copy2(source / "uv.lock", root / "uv.lock")
        wheelhouse = root / "wheelhouse"
        dependency_pins = _dependency_pins(source, _WHEELHOUSE, wheelhouse)
        pins = CandidatePins(
            ref=ArtifactRef(WHEEL, "codology", provenance.version),
            revision=PINNED_REVISION,
            provenance=provenance,
            wheels=(
                WheelPin(
                    "codology", provenance.version, PACKAGE, wheel_one.name, provenance.digest
                ),
                *dependency_pins,
            ),
        )
        shutil.copy2(wheel_one, wheelhouse / wheel_one.name)
        pairs: dict[str, CandidatePair] = {}
        for name in CANDIDATES:
            pair_root = root / f"candidate-{name}"
            pair_root.mkdir(parents=True)
            app = pair_root / "app"
            bundle_file = BUNDLE_FILES[name]
            app_digests = _stage_app(source, app, bundle_file)
            admitted = admit_candidate(
                pins,
                wheelhouse=wheelhouse,
                destination=pair_root / "admitted",
                lock_path=root / "uv.lock",
                roots=list(ROOTS),
                extras=list(EXTRAS),
            )
            candidate = install_candidate(
                admitted, environment=pair_root / "environment", working_directory=app
            )
            shutil.copy2(_RUNNER, app / "procurement_workflow_candidate_runner.py")
            shutil.copy2(_PROC_HOST, app / "durable_workflow_procurement_host.py")
            shutil.copy2(_PORTS, app / "durable_workflow_field_ports.py")
            config, ontology_digest = _candidate_config(
                pair_root, name, pins, candidate, admitted, wheelhouse / wheel_one.name
            )
            pairs[name] = CandidatePair(
                name=name,
                revision=REVISIONS[name],
                app=app,
                python=candidate.python,
                config=config,
                candidate=candidate,
                wheel_digest=provenance.digest,
                ontology_digest=ontology_digest,
                bundle_digest=app_digests[bundle_file],
                app_digests=app_digests,
            )
        yield Provisioned(
            root=root,
            wheel_digest=provenance.digest,
            build_digests=(digest_path(wheel_one), digest_path(wheel_two)),
            pairs=pairs,
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _clean_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV"):
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["UV_NO_INDEX"] = "1"
    return environment


def spawn_child(
    pair: CandidatePair,
    phase: str,
    work: Path,
    options: dict[str, object] | None = None,
    *,
    locator: str = "",
    execution_id: str = "",
) -> subprocess.Popen[str]:
    """Start one phase in a fresh child process without waiting for it."""
    return subprocess.Popen(
        [
            str(pair.python),
            "-I",
            str(pair.app / "procurement_workflow_candidate_runner.py"),
            "--domain",
            "procurement",
            "--phase",
            phase,
            "--layout",
            "field",
            "--work",
            str(work),
            "--options",
            json.dumps(options or {}),
            f"--locator={locator}",
            f"--execution-id={execution_id}",
            "--candidate-config",
            str(pair.config),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=pair.app,
        env=_clean_environment(),
    )


def finish_child(process: subprocess.Popen[str], phase: str) -> tuple[int, dict[str, object]]:
    """Collect one spawned child and judge its origin/inventory isolation."""
    pid = process.pid
    stdout, stderr = process.communicate()
    assert process.returncode == 0, stderr[-3000:]
    report = cast(dict[str, object], json.loads(stdout.strip().splitlines()[-1]))
    assert report["origin_in_site_packages"] is True, report
    inventory = tuple(
        tuple(str(p) for p in cast(list[object], i))
        for i in cast(list[object], report["inventory"])
    )
    assert inventory == EXPECTED_INVENTORY, inventory
    assert report["layout"] == "field" and report["phase"] == phase
    return pid, report


def run_child(
    pair: CandidatePair,
    phase: str,
    work: Path,
    options: dict[str, object] | None = None,
    *,
    locator: str = "",
    execution_id: str = "",
) -> tuple[int, dict[str, object]]:
    """Run one phase in a fresh child process; return (pid, parsed report)."""
    process = spawn_child(pair, phase, work, options, locator=locator, execution_id=execution_id)
    return finish_child(process, phase)


def sealed_revision(work: Path) -> str:
    """The revision retained in the sealed closure of the waiting execution."""
    database = work / "business.sqlite3"
    with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as connection:
        row = connection.execute(
            "SELECT payload FROM ledger_entry WHERE status = 'AWAITING_APPROVAL' LIMIT 1"
        ).fetchone()
        if row is None:
            row = connection.execute("SELECT payload FROM ledger_entry LIMIT 1").fetchone()
    assert row is not None
    payload = json.loads(str(row[0]))
    closure = json.loads(str(payload["closure"]))
    return str(closure["revision"])


def pair_facts(pair: CandidatePair) -> dict[str, object]:
    """Report-safe facts for one installed candidate (no absolute paths)."""
    return {
        "candidate": pair.name,
        "revision": pair.revision,
        "wheel_digest": pair.wheel_digest,
        "ontology_digest": pair.ontology_digest,
        "bundle_digest": pair.bundle_digest,
        "runner_digest": _sha256(_RUNNER),
        "host_digest": _sha256(_PROC_HOST),
        "ports_digest": _sha256(_PORTS),
    }
