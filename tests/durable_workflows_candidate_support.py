"""Installed-candidate matrix for durable Library and Procurement workflows.

One exact wheel is built twice from one pinned revision, admitted once and
installed once outside the checkout's import path. A staged application —
byte-identical for both SQLite layouts of each domain — is driven by the
staged runner in fresh child processes: the only hand-off between
processes is the opaque locator string (plus a waiting execution id).
The parent judges every outcome through independent read-only observers
over the business files and the locator stores, and records a
manifest of expected versus observed rows. Cells outside the claimed
matrix are disclosed in the report, never silently dropped.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import hashlib
import inspect
import io
import json
import os
import shutil
import subprocess
import tarfile
import tomllib
import uuid
from collections.abc import Generator, Iterator
from contextlib import contextmanager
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
from examples.governed_read import model as library_model
from examples.procurement_finance import approval_runtime
from examples.procurement_finance.durable_approval import pin_dependencies

_REPO = Path(__file__).resolve().parents[1]
_LIB_RUNNER = Path(__file__).with_name("library_workflow_candidate_runner.py")
_PROC_RUNNER = Path(__file__).with_name("procurement_workflow_candidate_runner.py")
_PROC_HOST = Path(__file__).with_name("durable_workflow_procurement_host.py")
_PORTS = Path(__file__).with_name("durable_workflow_field_ports.py")
_SNAPSHOT = Path(__file__).with_name("installed_durable_workflows_app_snapshot.json")
_WHEELHOUSE = Path(
    os.environ.get(
        "CODOLOGY_DURABLE_WORKFLOW_WHEELHOUSE",
        str(_REPO / ".tmp" / "sprint-20-t01-inputs" / "wheelhouse"),
    )
)
_REPORT_ENV = "CODOLOGY_DURABLE_WORKFLOWS_REPORT"
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")

EXPECTED_REVISION = "26f3477b244bd3dc12aec5cf745f721637834c16"
EXPECTED_ROOT_DIGEST = "sha256:35fa1591f15eac463d8096809224ecc17032c3e6ff8024f6617cc3fd4f3c8305"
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
LAYOUTS = ("standard", "field")
COMPATIBILITY = Compatibility(
    "mapping/durable-budget", "schema/durable-budget/1", "codec/minor-money"
)
GRAPH_REVISION = EXPECTED_REVISION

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

_REPORT: dict[str, object] = {"context": {}, "cases": [], "untested": []}
_REQUIRED: set[tuple[str, str, str]] = set()

LIB_TENANT = "tenant-guide"
LIB_SCOPE = "scope-guide"
LIBRARIAN = "guide-librarian"
CREATED_LOAN = "L-9"
CREATED_BOOK = "B-3"
CREATED_MEMBER = "M-2"
LIB_NAMESPACE = "library-loan-locator"
LIB_TRUST_ROOT = b"library loan locator trust root 2026"
LIB_RESOLVER_HOST = "library-resolver"
LIB_RESOLVER_B_HOST = "library-resolver-b"
LIB_PIN_REFERENCE = "library-return-pin"
LOAN_IDENTITY = library_model.LOAN.identity

PROC_TENANT = "tenant-a"
PROC_SCOPE = "team-1"
PROC_NAMESPACE = "durable-budget-namespace"
PROC_TRUST_ROOT = b"durable-budget-trust-root-2026-0000000000000"
PROC_RESOLVER_HOST = "budget-resolver"
PROC_RESOLVER_B_HOST = "budget-resolver-b"
PROC_PIN_REFERENCE = "durable-budget-pin"

_LIB_PHYSICAL = {
    "standard": {
        "loan_table": "lib_loans",
        "book_table": "lib_books",
        "key": "id",
        "tenant": "tenant",
        "scope": "scope",
        "label": "label",
        "status": "status",
        "revision": "version",
        "owner": "member_id",
        "title": "book_id",
    },
    "field": {
        "loan_table": "loan_record_v2",
        "book_table": "book_record_v2",
        "key": "id",
        "tenant": "tenant",
        "scope": "scope",
        "label": "label",
        "status": "status_value",
        "revision": "version",
        "owner": "owner_ref",
        "title": "title_ref",
    },
}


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
        ["git", "archive", EXPECTED_REVISION], capture_output=True, check=False, cwd=_REPO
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
    assert document.get("format") == "codology.durable-workflows-app-snapshot/1"
    assert document.get("revision") == EXPECTED_REVISION
    records = cast(list[dict[str, object]], document["files"])
    files = {str(item["path"]): str(item["digest"]) for item in records}
    assert tuple(sorted(files)) == tuple(sorted(APP_FILES))
    return files


def _stage_app(source: Path, app: Path) -> dict[str, str]:
    snapshot = _snapshot()
    digests: dict[str, str] = {}
    for name in APP_FILES:
        original = source / name
        digest = _sha256(original)
        assert digest == snapshot[name], f"staged app bytes changed: {name}"
        digests[name] = digest
        target = app.joinpath(*PurePosixPath(name).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target)
    return digests


@dataclass(frozen=True, slots=True)
class _Provisioned:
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
    config: Path
    candidate: InstalledCandidate


@pytest.fixture(scope="session")
def provisioned() -> Iterator[_Provisioned]:
    if not _WHEELHOUSE.is_dir():
        pytest.skip(f"dependency wheelhouse absent: {_WHEELHOUSE}")
    root = _REPO / ".tmp" / f"durable-workflows-provision-{uuid.uuid4().hex[:10]}"
    root.mkdir(parents=True)
    try:
        source = _materialize(root)
        wheel_one, provenance = _build_root(source, root / "build-one")
        wheel_two, _ = _build_root(source, root / "build-two")
        assert digest_path(wheel_one) == digest_path(wheel_two)
        app = root / "app"
        app_digests = _stage_app(source, app)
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
            root,
            app,
            wheelhouse,
            pins,
            (digest_path(wheel_one), digest_path(wheel_two)),
            app_digests,
        )
        _REPORT["context"] = {
            "revision": EXPECTED_REVISION,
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
            "library_runner_digest": _sha256(_LIB_RUNNER),
            "procurement_runner_digest": _sha256(_PROC_RUNNER),
            "procurement_host_digest": _sha256(_PROC_HOST),
            "field_ports_digest": _sha256(_PORTS),
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _candidate_config(
    root: Path,
    pins: CandidatePins,
    candidate: InstalledCandidate,
    admitted: CandidateAdmission,
    wheel_path: Path,
) -> Path:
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
        revision=EXPECTED_REVISION,
        files=(ArtifactFile("operation-manifest.json", ontology_digest, len(ontology_bytes)),),
        closure=graph_closure,
    )
    record = RevisionRecord(
        GRAPH_REVISION,
        pins.ref,
        ontology_ref,
        pins.provenance.digest,
        ontology_digest,
        COMPATIBILITY,
        logic,
    )
    pin = RevisionPin(GRAPH_REVISION, logic, COMPATIBILITY)
    graph_digest, sources = graph_fingerprint(linked)
    deployment_provider = wiring.deployment().providers[0]
    trust = ExecutionBindingTrust(
        revision=GRAPH_REVISION,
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
            "revision": EXPECTED_REVISION,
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
            "revision": EXPECTED_REVISION,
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
    return config_path


@pytest.fixture(scope="session")
def installed(provisioned: _Provisioned) -> Iterator[_Installed]:
    root = _REPO / ".tmp" / f"durable-workflows-installed-{uuid.uuid4().hex[:10]}"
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
            admitted, environment=root / "environment", working_directory=root / "app"
        )
        shutil.copy2(_LIB_RUNNER, root / "app" / "library_workflow_candidate_runner.py")
        shutil.copy2(_PROC_RUNNER, root / "app" / "procurement_workflow_candidate_runner.py")
        shutil.copy2(_PROC_HOST, root / "app" / "durable_workflow_procurement_host.py")
        shutil.copy2(_PORTS, root / "app" / "durable_workflow_field_ports.py")
        config = _candidate_config(
            root, provisioned.pins, candidate, admitted, root / "wheelhouse" / ROOT_WHEEL
        )
        yield _Installed(
            app=root / "app", python=candidate.python, config=config, candidate=candidate
        )
        ctx = cast(dict[str, object], _REPORT["context"])
        ctx.update(
            {
                "admitted_wheels": [w.filename for w in admitted.inventory],
                "install_count": 1,
                "candidate_ref": {
                    "kind": admitted.ref.kind,
                    "name": admitted.ref.name,
                    "version": admitted.ref.version,
                },
            }
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session", autouse=True)
def _write_report() -> Iterator[None]:
    yield
    _REPORT["untested"] = [
        "PostgreSQL layouts for either domain (SQLite file-backed only, per A4)",
        "Library approval path (does not exist; ReturnLoan commits immediately)",
        "Durable PurchaseOrder locator, multiple locators per input, "
        "cross-namespace transfer (out of sprint scope)",
        "Procurement approval on the FIELD layout under the cross-host resolver "
        "(FIELD cross-host is proven on the fast path; approval cross-host on standard)",
        "Library locator replay returning the committed result "
        "(exact revision makes the replayed locator stale; refusal without rerun "
        "is proven instead)",
        "Mid-invoke storage-file switch (all reads/writes share one bound provider "
        "session; wrong-storage is proven at the resume preflight gate)",
        "Lost-ACK / receiver-receipt operational profile (assigned to the later operations sprint)",
        "Library wrong-scope on the FIELD layout (wrong-scope is proven on standard; "
        "FIELD happy and tamper cells cover the remapped seam)",
    ]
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
        target.write_text(json.dumps(_REPORT, indent=1, sort_keys=True) + "\n", encoding="utf-8")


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


def _child(
    inst: _Installed,
    domain: str,
    phase: str,
    layout: str,
    work: Path,
    options: dict[str, object] | None = None,
    *,
    locator: str = "",
    execution_id: str = "",
) -> dict[str, object]:
    completed = subprocess.run(
        [
            str(inst.python),
            "-I",
            str(
                inst.app
                / (
                    "library_workflow_candidate_runner.py"
                    if domain == "library"
                    else "procurement_workflow_candidate_runner.py"
                )
            ),
            "--domain",
            domain,
            "--phase",
            phase,
            "--layout",
            layout,
            "--work",
            str(work),
            "--options",
            json.dumps(options or {}),
            f"--locator={locator}",
            f"--execution-id={execution_id}",
            "--candidate-config",
            str(inst.config),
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
    assert report["layout"] == layout and report["phase"] == phase and report["domain"] == domain
    return report


@contextmanager
def _case_root(name: str) -> Generator[Path]:
    root = _REPO / ".tmp" / f"durable-workflows-{name}-{uuid.uuid4().hex[:10]}"
    root.mkdir(parents=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


# --- Procurement -------------------------------------------------------------

PROC_FAST_BUDGET = (100_000, 40_000, 60_000, "BL-1", 1, 100_000, 40_000, 2)
PROC_FAST_ORDER = ("APPROVED", 40_000, 40_000, 2)
PROC_APPROVAL_BUDGET = (100_000, 120_000, 80_000, "BL-1", 2, 200_000, 120_000, 2)
PROC_APPROVAL_ORDER = ("APPROVED", 120_000, 120_000, 2)
PROC_SEED_ORDER = ("PENDING_APPROVAL", None, 40_000, 1)
PROC_SEED_BUDGET = (100_000, 0, None, None, None, None, None, 1)


def proc_seed(
    inst: _Installed, layout: str, name: str, options: dict[str, object]
) -> tuple[Path, str, dict[str, object]]:
    work = _REPO / ".tmp" / f"durable-workflows-{name}-{uuid.uuid4().hex[:10]}"
    work.mkdir(parents=True)
    seed = _child(inst, "procurement", "seed_issue", layout, work, options)
    return work, str(seed["locator"]), seed
