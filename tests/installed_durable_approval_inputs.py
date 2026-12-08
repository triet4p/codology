"""Load a pinned installed candidate and stage its isolated case inputs.

Each case stages the locked approval graph beside a non-editable environment
installed from wheels admitted against separately held pins. The candidate
source and wheel digest are fixed to the reviewed checkpoint; a child never
supplies its own provenance.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from approval_candidate_inputs import CONFIG_NAME, ApprovalCandidateInputs, load
from host_durable_approval_inputs import _stage_inputs, _stage_lab

from codology.artifacts.build import (
    ONTOLOGY,
    PROVENANCE_FORMAT,
    WHEEL,
    ArtifactFile,
    ArtifactProvenance,
    PinnedComponent,
    digest_path,
)
from codology.artifacts.candidate import (
    PACKAGE,
    CandidatePins,
    WheelPin,
    admit_candidate,
)
from codology.artifacts.candidate_install import InstalledCandidate, install_candidate
from codology.artifacts.channel import ArtifactRef, PulledArtifact
from codology.artifacts.revision_resolution import (
    LogicComponent,
    ResolvedRevision,
    RevisionPin,
    RevisionRecord,
)
from codology.host.exact_binding import graph_fingerprint
from codology.host.execution_binding_records import (
    BindingPin,
    ExecutionBindingTrust,
    GraphPin,
    ProviderPin,
    RuntimePin,
    SourcePin,
)
from codology.host.read.operation_pin import TrustedOperationPin
from examples.atomic_approval import wiring

ROOT = Path(__file__).resolve().parents[1]
CASE_NAME = "case.json"
EXTRAS: tuple[str, ...] = ("host",)
ROOTS: tuple[str, ...] = ("argon2-cffi",)
EXPECTED_SOURCE_REVISION = "c18446dad92779cca4fcb204c00c68f26ce77227"
EXPECTED_ROOT_WHEEL_DIGEST = (
    "sha256:f68ab51bcf86c963b712cafd8277168e0fbcb63bde17861269e879fd2cd20b4e"
)
GRAPH_REVISION = "installed-approval-graph"
ONTOLOGY_NAME = "approval-graph"


_CHILD_FILES = (
    "approval_candidate_inputs.py",
    "host_durable_approval_inputs.py",
    "host_durable_approval_pins.py",
    "host_durable_approval_support.py",
    "installed_durable_approval_inputs.py",
    "installed_durable_approval_support.py",
    "run_installed_durable_approval_worker.py",
)
_CHILD_EXAMPLES = {
    "conditional_approval": (
        "__init__.py",
        "database.py",
        "declarations.py",
        "durable_budget.py",
        "wiring.py",
    ),
}


def _stage_child_files(app: Path) -> None:
    for name in _CHILD_FILES:
        shutil.copy2(ROOT / "tests" / name, app / name)
    for package, names in _CHILD_EXAMPLES.items():
        target = app / "examples" / package
        target.mkdir(parents=True, exist_ok=True)
        for name in names:
            shutil.copy2(ROOT / "examples" / package / name, target / name)


def _load_graph(app: Path) -> Any:
    sys.path.insert(0, str(app))
    try:
        source = app / "examples" / "evolution_pending" / "lab.py"
        spec = importlib.util.spec_from_file_location("approval_dispatch_lab", source)
        if spec is None or spec.loader is None:
            raise InputProvisionError("the staged approval graph cannot be loaded")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(app))


class InputProvisionError(RuntimeError):
    """A real candidate input could not be established from trusted bytes."""


@dataclass(frozen=True, slots=True)
class CandidateInput:
    """The independently pinned wheel set built from one source revision."""

    root: Path
    wheelhouse: Path
    wheel: Path
    trust_path: Path
    revision: str
    root_digest: str
    pins: CandidatePins

    @property
    def dependency_digests(self) -> tuple[str, ...]:
        return tuple(item.digest for item in self.pins.provenance.closure if item.kind != PACKAGE)


@dataclass(frozen=True, slots=True)
class Case:
    """One isolated case over a real installed candidate."""

    root: Path
    app: Path
    inputs: ApprovalCandidateInputs
    trusted_pin: TrustedOperationPin
    trust: ExecutionBindingTrust
    resolved: ResolvedRevision
    installed: InstalledCandidate
    database: Path
    store_path: Path
    closure_root: Path
    config_path: Path


def load_trust(path: Path, *, wheelhouse: Path | None = None) -> CandidateInput:
    """Read the separately held pin record and cross-check its real bytes."""
    record = json.loads(path.read_text(encoding="utf-8"))
    if record.get("format") != "codology.installed-candidate-trust/1":
        raise InputProvisionError("unsupported candidate trust format")
    revision = str(record["revision"])
    if revision != record.get("source_revision") or len(revision) != 40:
        raise InputProvisionError("the candidate revision is not independently bound")
    try:
        pins = CandidatePins(
            ref=ArtifactRef(**cast(dict[str, str], record["ref"])),
            revision=revision,
            provenance=ArtifactProvenance.from_dict(record["provenance"]),
            wheels=tuple(WheelPin(**cast(dict[str, str], item)) for item in record["wheels"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise InputProvisionError("the candidate pin record is malformed") from exc
    wheelhouse = (wheelhouse or path.parent / "wheelhouse").resolve()
    for item in pins.wheels:
        wheel = wheelhouse / item.filename
        if not wheel.is_file() or digest_path(wheel) != item.digest:
            raise InputProvisionError("a trusted wheel is missing or changed")
    root = next(item for item in pins.wheels if item.kind == PACKAGE)
    return CandidateInput(
        root=path.parent,
        wheelhouse=wheelhouse,
        wheel=wheelhouse / root.filename,
        trust_path=path,
        revision=revision,
        root_digest=root.digest,
        pins=pins,
    )


def trusted_pin_from_inputs(inputs: ApprovalCandidateInputs) -> TrustedOperationPin:
    record = cast(
        Mapping[str, object],
        json.loads((inputs.root / CONFIG_NAME).read_text(encoding="utf-8"))["operation_source"],
    )
    graph = inputs.root / "graph"
    manifest = (inputs.root / "operation-manifest.json").read_bytes()
    dependencies = tuple(inputs.verified_pin.dependencies)
    files = cast(Sequence[Mapping[str, str]], record["dependencies"])
    by_name = {str(item["identity"]): str(item["file"]) for item in files}
    artifacts = tuple(
        (
            item.identity,
            item.version,
            (graph / Path(by_name[item.identity]).name).read_bytes(),
        )
        for item in dependencies
    )
    return TrustedOperationPin(
        operation=inputs.operation,
        manifest_bytes=manifest,
        manifest_digest=digest_path(inputs.root / "operation-manifest.json"),
        artifact_bytes=(graph / "approve.py").read_bytes(),
        artifact_digest=inputs.verified_pin.artifact_digest,
        dependencies=dependencies,
        dependency_artifacts=artifacts,
    )


def _grant_tables(database: Path) -> None:
    import sqlite3

    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS approval_decisions (
                callback_key TEXT PRIMARY KEY,
                execution_id TEXT NOT NULL,
                approval_id TEXT NOT NULL,
                decision TEXT NOT NULL,
                intent_fingerprint TEXT NOT NULL,
                reason TEXT NOT NULL,
                principal TEXT NOT NULL,
                approval TEXT NOT NULL,
                authority_revision TEXT,
                recorded_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS approval_audit (
                attempt_id TEXT PRIMARY KEY,
                callback_key TEXT NOT NULL,
                execution_id TEXT NOT NULL,
                principal TEXT NOT NULL,
                code TEXT NOT NULL,
                detail TEXT,
                decision TEXT,
                intent_fingerprint TEXT,
                recorded_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS approval_resume_outcomes (
                callback_key TEXT PRIMARY KEY,
                execution_id TEXT NOT NULL,
                outcome TEXT NOT NULL,
                detail TEXT,
                recorded_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS approval_outbox (
                id TEXT PRIMARY KEY, dedup_id TEXT NOT NULL,
                payload TEXT NOT NULL, status TEXT NOT NULL
            );
            """
        )
        connection.commit()


SNAPSHOT_PATH = Path(__file__).resolve().parent / "installed_approval_graph_snapshot.json"


def verify_graph_snapshot(
    inputs: ApprovalCandidateInputs,
    trusted_pin: TrustedOperationPin,
    graph: Any,
    bound: Any,
) -> None:
    """Refuse to stage when the live graph differs from the reviewed snapshot.

    The per-case trust below is a deterministic copy of these fixed expected
    pins, never an expectation derived from the candidate under test.
    """
    try:
        expected = cast(dict[str, Any], json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise InputProvisionError("the reviewed graph snapshot is missing") from exc
    if expected.get("format") != "codology.installed-approval-graph-snapshot/1":
        raise InputProvisionError("the reviewed graph snapshot has an unknown format")
    manifest_bytes = (inputs.root / "operation-manifest.json").read_bytes()
    manifest = cast(dict[str, Any], expected["manifest"])
    if _digest(manifest_bytes) != str(manifest["sha256"]):
        raise InputProvisionError("the staged operation manifest differs from review")
    if json.loads(manifest_bytes.decode("utf-8")) != manifest["document"]:
        raise InputProvisionError("the staged operation manifest differs from review")
    staged_files = sorted(
        (
            {"file": path.name, "sha256": _digest(path.read_bytes())}
            for path in (inputs.root / "graph").glob("*.py")
        ),
        key=lambda item: item["file"],
    )
    if staged_files != sorted(
        cast(list[dict[str, str]], expected["graph_files"]),
        key=lambda item: item["file"],
    ):
        raise InputProvisionError("the staged graph files differ from review")
    staged_pin = {
        "artifact_digest": trusted_pin.artifact_digest,
        "dependencies": [
            {"identity": item.identity, "version": item.version, "digest": item.digest}
            for item in trusted_pin.dependencies
        ],
    }
    if staged_pin != expected["trusted_pin"]:
        raise InputProvisionError("the staged operation pin differs from review")
    graph_digest, sources = graph_fingerprint(graph.linked())
    if {"digest": graph_digest, "sources": [item.to_document() for item in sources]} != expected[
        "graph"
    ]:
        raise InputProvisionError("the staged graph digest differs from review")
    if BindingPin.from_bound(bound).to_document() != expected["binding"]:
        raise InputProvisionError("the staged binding differs from review")
    deployment = graph.deployment_provider()
    staged_provider = {
        "name": deployment.name,
        "kind": deployment.kind,
        "capabilities": sorted(item.value for item in deployment.capabilities),
        "session": str(wiring.SESSION),
    }
    if staged_provider != expected["provider"]:
        raise InputProvisionError("the staged provider differs from review")
    operation = cast(dict[str, str], expected["operation"])
    if (graph.APPROVE_KEY.identity, graph.APPROVE_KEY.version) != (
        operation["identity"],
        operation["version"],
    ):
        raise InputProvisionError("the staged operation differs from review")


def _facts(
    root: Path,
    inputs: ApprovalCandidateInputs,
    candidate: CandidateInput,
    installed: InstalledCandidate,
    trusted_pin: TrustedOperationPin,
) -> tuple[ExecutionBindingTrust, ResolvedRevision]:
    pins: CandidatePins = inputs.candidate
    graph = _load_graph(root / "app")
    logic = (
        LogicComponent(
            inputs.operation.identity,
            inputs.operation.version,
            "root",
            trusted_pin.artifact_digest,
        ),
        *tuple(
            LogicComponent(item.identity, item.version, "child", item.digest)
            for item in trusted_pin.dependencies
        ),
    )
    graph_closure = tuple(
        PinnedComponent(item.name, item.version, item.role, item.digest) for item in logic
    )
    ontology_bytes = (inputs.root / "operation-manifest.json").read_bytes()
    ontology_path = root / "operation-manifest.json"
    shutil.copy2(inputs.root / "operation-manifest.json", ontology_path)
    ontology_ref = ArtifactRef(ONTOLOGY, "approval-graph", inputs.operation.version)
    ontology = PulledArtifact(
        ref=ontology_ref,
        revision=candidate.revision,
        path=ontology_path,
        provenance=ArtifactProvenance(
            format=PROVENANCE_FORMAT,
            kind=ONTOLOGY,
            name=ontology_ref.name,
            version=ontology_ref.version,
            digest=_digest(ontology_bytes),
            revision=candidate.revision,
            files=(
                ArtifactFile(
                    "operation-manifest.json", _digest(ontology_bytes), len(ontology_bytes)
                ),
            ),
            closure=graph_closure,
        ),
        digest=_digest(ontology_bytes),
        closure=graph_closure,
    )
    record = RevisionRecord(
        revision=GRAPH_REVISION,
        wheel=pins.ref,
        ontology=ontology_ref,
        wheel_digest=candidate.root_digest,
        ontology_digest=ontology.digest,
        compatibility=graph.compatibility(),
        logic=logic,
    )
    pin = RevisionPin(GRAPH_REVISION, logic, graph.compatibility())
    wheel = PulledArtifact(
        ref=pins.ref,
        revision=candidate.revision,
        path=candidate.wheel,
        provenance=pins.provenance,
        digest=candidate.root_digest,
        closure=pins.provenance.closure,
    )
    resolved = ResolvedRevision(pin, record, wheel, ontology, logic)
    graph_digest, sources = graph_fingerprint(graph.linked())
    bound = graph.bound()
    verify_graph_snapshot(inputs, trusted_pin, graph, bound)
    deployment = graph.deployment_provider()
    trust = ExecutionBindingTrust(
        revision=GRAPH_REVISION,
        record=record,
        operation=graph.APPROVE_KEY,
        graph=GraphPin(
            graph_digest, tuple(SourcePin(item.module, item.digest) for item in sources)
        ),
        binding=BindingPin.from_bound(bound),
        provider=ProviderPin(
            deployment.name,
            deployment.kind,
            tuple(sorted(str(item.value) for item in deployment.capabilities)),
            str(wiring.SESSION),
        ),
        runtime=RuntimePin(candidate.root_digest, installed.inventory),
    )
    return trust, resolved


def _digest(content: bytes) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(content).hexdigest()


def stage_inputs(
    root: Path, candidate: CandidateInput, *, child_files: bool = True
) -> tuple[Any, ApprovalCandidateInputs, TrustedOperationPin, Path]:
    """Stage and validate the exact graph and candidate config for one case."""
    root = root.resolve()
    root.mkdir(parents=True)
    module = _stage_lab(root)
    app = root / "app"
    if child_files:
        _stage_child_files(app)
    inputs_root = root / "inputs"
    _, trusted_pin = _stage_inputs(root, module)
    config_path = inputs_root / CONFIG_NAME
    config = cast(dict[str, object], json.loads(config_path.read_text(encoding="utf-8")))
    config["extras"] = list(EXTRAS)
    config["candidate"] = {
        "ref": {"kind": WHEEL, "name": "codology", "version": "0.1.0"},
        "revision": candidate.revision,
        "provenance": candidate.pins.provenance.to_dict(),
        "wheels": [
            {
                "name": item.name,
                "version": item.version,
                "kind": item.kind,
                "filename": item.filename,
                "digest": item.digest,
            }
            for item in candidate.pins.wheels
        ],
        "wheelhouse": "wheelhouse",
        "roots": list(ROOTS),
    }
    config_path.write_text(json.dumps(config, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    shutil.copy2(candidate.root / "source" / "uv.lock", inputs_root / "uv.lock")
    staged_wheelhouse = inputs_root / "wheelhouse"
    shutil.rmtree(staged_wheelhouse)
    shutil.copytree(candidate.wheelhouse, staged_wheelhouse)
    return module, load(inputs_root), trusted_pin, app


def stage_case(root: Path, candidate: CandidateInput, *, label: str) -> Case:
    """Admit and install one candidate, then stage its exact graph and DB."""
    if root.exists():
        raise InputProvisionError("a case root must be new")
    module, inputs, trusted_pin, app = stage_inputs(root, candidate)
    inputs_root = inputs.root
    admitted = admit_candidate(
        inputs.candidate,
        wheelhouse=inputs.wheelhouse,
        destination=root / "admitted",
        lock_path=inputs.root / "uv.lock",
        roots=list(inputs.roots),
        extras=list(inputs.extras),
    )
    installed = install_candidate(
        admitted,
        environment=root / "environment",
        working_directory=app,
    )
    trust, resolved = _facts(root, inputs, candidate, installed, trusted_pin)
    database = root / "business.sqlite3"
    module.build_database(database)
    _grant_tables(database)
    closure_root = root / "closure"
    closure_root.mkdir()
    store_path = root / "durable-locators.sqlite3"
    case_config = {
        "format": "codology.installed-approval-case/1",
        "label": label,
        "app": str(app),
        "inputs": str(inputs_root),
        "database": str(database),
        "store": str(store_path),
        "closure": str(closure_root),
        "revision": candidate.revision,
        "root_digest": candidate.root_digest,
        "environment": str(installed.environment),
        "python": str(installed.python),
        "module_origin": str(installed.module_origin),
        "inventory": [list(item) for item in installed.inventory],
        "admission": {
            "ref": {
                "kind": admitted.ref.kind,
                "name": admitted.ref.name,
                "version": admitted.ref.version,
            },
            "revision": admitted.revision,
            "provenance": admitted.provenance.to_dict(),
            "directory": str(admitted.directory),
            "requirements": str(admitted.requirements_path),
            "wheels": [
                {
                    "name": item.name,
                    "version": item.version,
                    "kind": item.kind,
                    "filename": item.filename,
                    "digest": item.digest,
                    "path": str(item.path),
                }
                for item in admitted.inventory
            ],
        },
        "trust": trust.to_document(),
        "resolved": {
            "pin": resolved.pin.document(),
            "wheel": {
                "ref": {
                    "kind": resolved.wheel.ref.kind,
                    "name": resolved.wheel.ref.name,
                    "version": resolved.wheel.ref.version,
                },
                "revision": resolved.wheel.revision,
                "path": str(resolved.wheel.path),
                "provenance": resolved.wheel.provenance.to_dict(),
                "digest": resolved.wheel.digest,
                "closure": [
                    {
                        "name": item.name,
                        "version": item.version,
                        "kind": item.kind,
                        "digest": item.digest,
                    }
                    for item in resolved.wheel.closure
                ],
            },
            "ontology": {
                "ref": {
                    "kind": resolved.ontology.ref.kind,
                    "name": resolved.ontology.ref.name,
                    "version": resolved.ontology.ref.version,
                },
                "revision": resolved.ontology.revision,
                "path": str(resolved.ontology.path),
                "provenance": resolved.ontology.provenance.to_dict(),
                "digest": resolved.ontology.digest,
                "closure": [
                    {
                        "name": item.name,
                        "version": item.version,
                        "kind": item.kind,
                        "digest": item.digest,
                    }
                    for item in resolved.ontology.closure
                ],
            },
        },
    }
    config_file = root / CASE_NAME
    config_file.write_text(
        json.dumps(case_config, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    return Case(
        root=root,
        app=app,
        inputs=inputs,
        trusted_pin=trusted_pin,
        trust=trust,
        resolved=resolved,
        installed=installed,
        database=database,
        store_path=store_path,
        closure_root=closure_root,
        config_path=config_file,
    )
