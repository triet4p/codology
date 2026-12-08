"""Lab wiring for one exact Budget dispatch into the pinned approval Action.

The fixture stages one approval candidate with a single locked B1 module, joins
its source pin and candidate pins through the trusted input loader, and builds a
synthetic execution-binding trust from those separately staged facts. It is a
dispatch-gate lab, not an installed-candidate or process proof.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import shutil
import sqlite3
import sys
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import cast

from approval_candidate_inputs import CONFIG_NAME, ApprovalCandidateInputs, load, provision

from codology.actions.binding import BoundAction
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.artifacts.build import (
    ONTOLOGY,
    PROVENANCE_FORMAT,
    ArtifactFile,
    ArtifactProvenance,
    PinnedComponent,
    digest_path,
)
from codology.artifacts.candidate import (
    PACKAGE,
    AdmittedWheel,
    CandidateAdmission,
    CandidatePins,
)
from codology.artifacts.candidate_install import InstalledCandidate
from codology.artifacts.channel import ArtifactRef, PulledArtifact
from codology.artifacts.revision_resolution import (
    LogicComponent,
    ResolvedRevision,
    RevisionPin,
    RevisionRecord,
)
from codology.host.exact_binding import (
    BindingPin,
    ExecutionBindingTrust,
    GraphPin,
    ProviderPin,
    RuntimePin,
    graph_fingerprint,
    verify_execution_binding,
)
from codology.host.execution_binding_records import SourcePin
from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    TrustedOperationPin,
    VerifiedOperationPin,
)
from examples.atomic_approval import wiring
from examples.evolution_binding import lab as binding_lab
from examples.procurement_finance import runtime

CHILD = "durable-approval-child"
CHANNEL = "durable-approval-channel"
ISSUER = "budget-issuer"
RESOLVER = "budget-resolver"
NAMESPACE = "approval-dispatch-namespace"
HOST_NAMESPACE = "approval-dispatch-host"
LINEAGE = "approval-dispatch"
PIN_REFERENCE = "approval-action-pin"
ISSUER_CREDENTIAL = "issuer-credential-approval-0001"
RESOLVER_CREDENTIAL = "resolver-credential-approval-0001"
TRUST_ROOT = b"approval-dispatch-trust-root-2026-000000000000"
NOW = 2_000_000_000.0
REQUEST_KEY = "durable-approval-request-1"
AMOUNT = 40_000
TENANT = wiring.TENANT_A
SCOPE = wiring.SCOPE
SUBJECT = "procurement-requester"
REVISIONS = "approval-dispatch-revision"
REVISION = REVISIONS
BUDGET_READ = wiring.READ_BUDGET
COMPATIBILITY = binding_lab.compatibility("1.0.0")


class DispatchRefused(Exception):
    """A lab input could not be staged before a dispatch was attempted."""


@dataclass(frozen=True, slots=True)
class DispatchLab:
    root: Path
    lab: ModuleType
    inputs: ApprovalCandidateInputs
    trusted_pin: TrustedOperationPin
    trust: ExecutionBindingTrust
    pin: RevisionPin
    resolved: ResolvedRevision
    installed: InstalledCandidate
    database: Path
    store_path: Path
    closure_root: Path
    provider: SQLiteProvider
    bound: BoundAction


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _stage_lab(root: Path) -> ModuleType:
    app = root / "app"
    if app.exists():
        raise DispatchRefused("the staged app must be new")
    app.mkdir(parents=True)
    examples = app / "examples"
    packages = {
        "atomic_approval": ("__init__.py", "consumer.py", "database.py", "wiring.py"),
        "procurement_finance": (
            "__init__.py",
            "common.py",
            "finance.py",
            "model.py",
            "procurement.py",
            "runtime.py",
        ),
        "evolution_binding": ("__init__.py", "lab.py"),
        "evolution_candidate": ("__init__.py", "b1.py"),
        "evolution_pending": ("__init__.py", "lab.py", "replay_pin.py"),
    }
    source = Path(__file__).resolve().parents[1] / "examples"
    for package, names in packages.items():
        for name in names:
            target = examples / package / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / package / name, target)
    sys.path.insert(0, str(app))
    try:
        spec = importlib.util.spec_from_file_location(
            "approval_dispatch_lab", examples / "evolution_pending" / "lab.py"
        )
        if spec is None or spec.loader is None:
            raise DispatchRefused("the approval graph cannot be staged")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(app))


def _stage_inputs(
    root: Path, lab: ModuleType
) -> tuple[ApprovalCandidateInputs, TrustedOperationPin]:
    inputs_root = root / "inputs"
    provision(inputs_root)
    config_path = inputs_root / CONFIG_NAME
    config = cast(dict[str, object], json.loads(config_path.read_text(encoding="utf-8")))
    action = lab.APPROVE_KEY
    order_key = lab.order_key()
    reserve_key = wiring.RESERVE_KEY
    graph = inputs_root / "graph"
    source_bytes = {
        "approve.py": inspect.getsource(lab.WaitingApprove).encode("utf-8"),
        "order.py": inspect.getsource(lab.order_type()).encode("utf-8"),
        "reserve.py": inspect.getsource(runtime.ReserveBudget).encode("utf-8"),
        "budget.py": inspect.getsource(runtime.Budget).encode("utf-8"),
        "lab.py": Path(str(lab.__file__)).resolve().read_bytes(),
    }
    sources = {name: _digest(data) for name, data in source_bytes.items()}
    for name, data in source_bytes.items():
        (graph / name).write_bytes(data)
    dependencies = [
        {"identity": key.identity, "version": key.version, "digest": sources[name]}
        for key, name in sorted(
            (
                (order_key, "order.py"),
                (reserve_key, "reserve.py"),
                (wiring.BUDGET_KEY, "budget.py"),
            ),
            key=lambda item: (item[0].identity, item[0].version),
        )
    ]
    manifest = json.dumps(
        {
            "format": "codology.operation-pin/1",
            "operation": {
                "identity": action.identity,
                "version": action.version,
                "kind": "Action",
            },
            "artifact_digest": sources["approve.py"],
            "dependencies": dependencies,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    (inputs_root / "operation-manifest.json").write_bytes(manifest)

    def digest_file(name: str) -> str:
        return _digest((graph / name).read_bytes())

    config["graph"] = {
        "version": action.version,
        "files": [
            {"file": f"graph/{name}", "sha256": digest_file(name)} for name in sorted(sources)
        ],
    }
    config["operation_source"] = {
        "pin_reference": PIN_REFERENCE,
        "operation": {
            "identity": action.identity,
            "version": action.version,
            "kind": "Action",
        },
        "manifest": {"file": "operation-manifest.json", "sha256": _digest(manifest)},
        "artifact": {"file": "graph/approve.py", "sha256": digest_file("approve.py")},
        "dependencies": [
            {
                "identity": item["identity"],
                "version": item["version"],
                "file": "graph/order.py"
                if item["identity"] == order_key.identity
                else "graph/reserve.py"
                if item["identity"] == reserve_key.identity
                else "graph/budget.py",
                "sha256": item["digest"],
            }
            for item in dependencies
        ],
    }
    config_path.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    source_record = cast(dict[str, object], config["operation_source"])
    identity_record = cast(dict[str, str], source_record["operation"])
    operation = OperationIdentity(identity_record["identity"], identity_record["version"], "Action")
    manifest_bytes = (inputs_root / "operation-manifest.json").read_bytes()
    manifest = cast(dict[str, object], json.loads(manifest_bytes))
    dependencies = tuple(
        sorted(
            DependencyPin(str(item["identity"]), str(item["version"]), str(item["digest"]))
            for item in cast(list[dict[str, object]], manifest["dependencies"])
        )
    )
    trusted = TrustedOperationPin(
        operation=operation,
        manifest_bytes=manifest_bytes,
        manifest_digest=_digest(manifest_bytes),
        artifact_bytes=(graph / "approve.py").read_bytes(),
        artifact_digest=str(manifest["artifact_digest"]),
        dependencies=dependencies,
        dependency_artifacts=tuple(
            sorted(
                (
                    item.identity,
                    item.version,
                    (
                        graph
                        / (
                            "order.py"
                            if item.identity == order_key.identity
                            else "reserve.py"
                            if item.identity == reserve_key.identity
                            else "budget.py"
                        )
                    ).read_bytes(),
                )
                for item in dependencies
            )
        ),
    )
    return load(inputs_root), trusted


def _stage_artifacts(
    root: Path, inputs: ApprovalCandidateInputs
) -> tuple[InstalledCandidate, ResolvedRevision]:
    pins: CandidatePins = inputs.candidate
    wheelhouse = inputs.wheelhouse
    environment = root / "environment"
    site_packages = environment / "lib" / "site-packages"
    admitted: list[AdmittedWheel] = []
    for pin in pins.wheels:
        path = wheelhouse / pin.filename
        if not path.is_file() or digest_path(path) != pin.digest:
            raise DispatchRefused("a staged wheel disagrees with its trusted pin")
        with zipfile.ZipFile(path) as archive:
            archive.extractall(site_packages)
        admitted.append(
            AdmittedWheel(pin.name, pin.version, pin.kind, pin.filename, pin.digest, path)
        )
    python = environment / "bin" / "python"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_bytes(b"lab python marker\n")
    installed = InstalledCandidate(
        admission=CandidateAdmission(
            ref=pins.ref,
            revision=pins.revision,
            provenance=pins.provenance,
            inventory=tuple(admitted),
            directory=wheelhouse,
            requirements_path=inputs.root / "uv.lock",
        ),
        environment=environment,
        python=python,
        module_origin=site_packages / "codology" / "__init__.py",
        inventory=tuple(
            sorted((pin.name.lower().replace("_", "-"), pin.version) for pin in pins.wheels)
        ),
    )
    wheel = PulledArtifact(
        ref=pins.ref,
        revision=pins.revision,
        path=wheelhouse / next(item.filename for item in pins.wheels if item.kind == PACKAGE),
        provenance=pins.provenance,
        digest=pins.provenance.digest,
        closure=pins.provenance.closure,
    )
    logic = (
        LogicComponent(
            inputs.operation.identity,
            inputs.operation.version,
            "root",
            inputs.verified_pin.artifact_digest,
        ),
        *tuple(
            LogicComponent(item.identity, item.version, "child", item.digest)
            for item in inputs.verified_pin.dependencies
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
        revision=pins.revision,
        path=ontology_path,
        provenance=ArtifactProvenance(
            format=PROVENANCE_FORMAT,
            kind=ONTOLOGY,
            name=ontology_ref.name,
            version=ontology_ref.version,
            digest=_digest(ontology_bytes),
            revision=pins.revision,
            files=(
                ArtifactFile(
                    "operation-manifest.json",
                    _digest(ontology_bytes),
                    len(ontology_bytes),
                ),
            ),
            closure=graph_closure,
        ),
        digest=_digest(ontology_bytes),
        closure=graph_closure,
    )
    record = RevisionRecord(
        revision=REVISION,
        wheel=pins.ref,
        ontology=ontology_ref,
        wheel_digest=pins.provenance.digest,
        ontology_digest=ontology.digest,
        compatibility=COMPATIBILITY,
        logic=logic,
    )
    pin = RevisionPin(REVISION, logic, COMPATIBILITY)
    return installed, ResolvedRevision(pin, record, wheel, ontology, logic)


def build_lab(root: Path) -> DispatchLab:
    """Stage one locked candidate and its exact-dispatch trust facts."""
    module = _stage_lab(root)
    inputs, trusted_pin = _stage_inputs(root, module)
    installed, resolved = _stage_artifacts(root, inputs)
    database = root / "business.sqlite3"
    module.build_database(database)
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
    graph_digest, sources = graph_fingerprint(module.linked())
    bound = module.bound()
    deployment = module.deployment_provider()
    trust = ExecutionBindingTrust(
        revision=REVISION,
        record=resolved.record,
        operation=module.APPROVE_KEY,
        graph=GraphPin(
            graph_digest, tuple(SourcePin(item.module, item.digest) for item in sources)
        ),
        binding=BindingPin.from_bound(bound),
        provider=ProviderPin(
            deployment.name,
            deployment.kind,
            tuple(sorted(item.value for item in deployment.capabilities)),
            wiring.SESSION,
        ),
        runtime=RuntimePin(inputs.candidate.provenance.digest, installed.inventory),
    )
    closure_root = root / "closure"
    closure_root.mkdir()
    return DispatchLab(
        root=root,
        lab=module,
        inputs=inputs,
        trusted_pin=trusted_pin,
        trust=trust,
        pin=resolved.pin,
        resolved=resolved,
        installed=installed,
        database=database,
        store_path=root / "durable-locators.sqlite3",
        closure_root=closure_root,
        provider=module.provider(database),
        bound=bound,
    )


def verify_binding(lab: DispatchLab) -> Callable[[VerifiedOperationPin], None]:
    """The host gate, checked against the pin the resolver actually verified."""

    def check(pin: VerifiedOperationPin) -> None:
        trust = lab.trust
        if pin.operation.kind != "Action" or (pin.operation.identity, pin.operation.version) != (
            trust.operation.identity,
            trust.operation.version,
        ):
            raise ValueError("the live pin names another operation")
        logic = (
            LogicComponent(
                pin.operation.identity, pin.operation.version, "root", pin.artifact_digest
            ),
            *tuple(
                LogicComponent(item.identity, item.version, "child", item.digest)
                for item in pin.dependencies
            ),
        )
        live_pin = RevisionPin(trust.revision, logic, trust.record.compatibility)
        if live_pin != lab.resolved.pin or tuple(sorted(logic)) != tuple(
            sorted(trust.record.logic)
        ):
            raise ValueError("the live pin differs from the trusted revision")
        verify_execution_binding(
            trust,
            pin=live_pin,
            resolved=lab.resolved,
            installed=lab.installed,
            linked=lab.lab.linked(),
            bound=lab.bound,
            provider=lab.provider,
            validation=lab.lab.validation(),
            host=lab.lab.host(lab.database),
            active=lab.lab.compatibility(),
        )

    return check
