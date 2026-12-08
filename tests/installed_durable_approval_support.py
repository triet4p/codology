"""Child-side host wiring and independent observation for installed approval cases."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, cast

from approval_candidate_inputs import CONFIG_NAME, ApprovalCandidateInputs
from host_durable_approval_inputs import DispatchLab
from host_durable_approval_pins import _swapped_pin, _tampered_pin
from host_durable_approval_support import (
    RESOLVER,
    SUBJECT,
    body,
    decide,
    invoke_dispatch,
    issue_locator,
    open_host,
    order_handle,
    pending_intent,
    refused,
    refused_callback,
    refused_resume,
    resume,
)
from installed_durable_approval_inputs import trusted_pin_from_inputs

from codology.artifacts.build import ArtifactProvenance, PinnedComponent, digest_path
from codology.artifacts.candidate import (
    AdmittedWheel,
    CandidateAdmission,
    CandidatePins,
    WheelPin,
)
from codology.artifacts.candidate_install import InstalledCandidate
from codology.artifacts.channel import ArtifactRef, PulledArtifact
from codology.artifacts.revision_resolution import (
    ResolvedRevision,
    decode_pin,
)
from codology.host.authority.policy import (
    HostAuthorityDecision,
    HostPolicyAuthority,
    OperationTarget,
)
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.authority.session import SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.pending_closure import (
    PendingClosureError,
    PendingClosureStore,
)
from codology.host.read.durable_resolver import HostDurableLocatorResolver
from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    VerifiedOperationPin,
)
from examples.conditional_approval.durable_budget import ActionBudgetDurableInvoker

HOST_B = "budget-resolver-b"
HOST_B_CREDENTIAL = "resolver-credential-host-b-0002"
UNENROLLED_CREDENTIAL = "resolver-credential-unenrolled"
CASE_NAME = "case.json"
RESTORED_NAME = "restored.json"
NOW = 2_000_000_000.0


class CaseObservationError(RuntimeError):
    """A case could not be observed without violating its isolation."""


@dataclass(frozen=True, slots=True)
class LoadedCase:
    """The real objects reconstructed from one staged case record."""

    root: Path
    app: Path
    lab: DispatchLab
    installed: InstalledCandidate
    closure: PendingClosureStore
    config: dict[str, Any]


def _read_json(path: Path) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


def _load_graph(app: Path) -> Any:
    sys.path.insert(0, str(app))
    try:
        source = app / "examples" / "evolution_pending" / "lab.py"
        spec = importlib.util.spec_from_file_location("approval_dispatch_lab", source)
        if spec is None or spec.loader is None:
            raise CaseObservationError("the staged approval graph cannot be loaded")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(app))


def _candidate_inputs(root: Path, document: dict[str, Any]) -> ApprovalCandidateInputs:
    operation_record = cast(dict[str, str], document["operation_source"]["operation"])
    operation = OperationIdentity(
        operation_record["identity"],
        operation_record["version"],
        cast(Literal["Function", "Action"], operation_record["kind"]),
    )
    pin_reference = str(document["operation_source"]["pin_reference"])
    verified = VerifiedOperationPin(
        operation=operation,
        manifest_digest=str(document["operation_source"]["manifest"]["sha256"]),
        artifact_digest=str(document["operation_source"]["artifact"]["sha256"]),
        dependencies=tuple(
            sorted(
                DependencyPin(str(item["identity"]), str(item["version"]), str(item["sha256"]))
                for item in document["operation_source"]["dependencies"]
            )
        ),
    )
    candidate_record = cast(dict[str, Any], document["candidate"])
    pins = CandidatePins(
        ref=ArtifactRef(**candidate_record["ref"]),
        revision=str(candidate_record["revision"]),
        provenance=ArtifactProvenance.from_dict(candidate_record["provenance"]),
        wheels=tuple(WheelPin(**cast(dict[str, str], item)) for item in candidate_record["wheels"]),
    )
    graph_files = tuple(
        (str(item["file"]), str(item["sha256"])) for item in document["graph"]["files"]
    )
    return ApprovalCandidateInputs(
        root=root,
        operation=operation,
        pin_reference=pin_reference,
        verified_pin=verified,
        candidate=pins,
        wheelhouse=root / str(candidate_record["wheelhouse"]),
        roots=tuple(cast(list[str], candidate_record["roots"])),
        extras=tuple(cast(list[str], document["extras"])),
        graph_files=graph_files,
    )


def _admission(record: dict[str, Any]) -> CandidateAdmission:
    wheels = tuple(
        AdmittedWheel(
            str(item["name"]),
            str(item["version"]),
            str(item["kind"]),
            str(item["filename"]),
            str(item["digest"]),
            Path(str(item["path"])),
        )
        for item in record["wheels"]
    )
    return CandidateAdmission(
        ref=ArtifactRef(**record["ref"]),
        revision=str(record["revision"]),
        provenance=ArtifactProvenance.from_dict(record["provenance"]),
        inventory=wheels,
        directory=Path(str(record["directory"])),
        requirements_path=Path(str(record["requirements"])),
    )


def _installed(record: dict[str, Any]) -> InstalledCandidate:
    admission = _admission(record["admission"])
    return InstalledCandidate(
        admission=admission,
        environment=Path(str(record["environment"])),
        python=Path(str(record["python"])),
        module_origin=Path(str(record["module_origin"])),
        inventory=tuple((str(item[0]), str(item[1])) for item in record["inventory"]),
    )


def _component_closure(record: dict[str, Any]) -> tuple[PinnedComponent, ...]:
    return tuple(
        PinnedComponent(
            str(item["name"]), str(item["version"]), str(item["kind"]), str(item["digest"])
        )
        for item in record["closure"]
    )


def load_case(root: Path) -> LoadedCase:
    """Reconstruct one staged case without consulting a wheelhouse or checkout."""
    root = root.resolve()
    config = _read_json(root / CASE_NAME)
    override = root / RESTORED_NAME
    if override.is_file():
        config.update(_read_json(override))
    app = Path(str(config["app"]))
    inputs_root = Path(str(config["inputs"]))
    inputs = _candidate_inputs(inputs_root, _read_json(inputs_root / CONFIG_NAME))
    trusted_pin = trusted_pin_from_inputs(inputs)
    graph = _load_graph(app)
    from codology.host.execution_binding_records import ExecutionBindingTrust

    trust = ExecutionBindingTrust.from_document(config["trust"])
    pin_payload = json.dumps(config["resolved"]["pin"], sort_keys=True, separators=(",", ":"))
    pin = decode_pin(pin_payload)
    if pin is None:
        raise CaseObservationError("the staged exact pin cannot be decoded")
    resolved_record = cast(dict[str, Any], config["resolved"])
    wheel_record = resolved_record["wheel"]
    ontology_record = resolved_record["ontology"]
    wheel = PulledArtifact(
        ref=ArtifactRef(**wheel_record["ref"]),
        revision=str(wheel_record["revision"]),
        path=Path(str(wheel_record["path"])),
        provenance=ArtifactProvenance.from_dict(wheel_record["provenance"]),
        digest=str(wheel_record["digest"]),
        closure=_component_closure(wheel_record),
    )
    ontology = PulledArtifact(
        ref=ArtifactRef(**ontology_record["ref"]),
        revision=str(ontology_record["revision"]),
        path=Path(str(ontology_record["path"])),
        provenance=ArtifactProvenance.from_dict(ontology_record["provenance"]),
        digest=str(ontology_record["digest"]),
        closure=_component_closure(ontology_record),
    )
    resolved = ResolvedRevision(pin, trust.record, wheel, ontology, trust.record.logic)
    installed = _installed(config)
    database = Path(str(config["database"]))
    lab = DispatchLab(
        root=root,
        lab=graph,
        inputs=inputs,
        trusted_pin=trusted_pin,
        trust=trust,
        pin=pin,
        resolved=resolved,
        installed=installed,
        database=database,
        store_path=Path(str(config["store"])),
        closure_root=Path(str(config["closure"])),
        provider=graph.provider(database),
        bound=graph.bound(),
    )
    return LoadedCase(
        root=root,
        app=app,
        lab=lab,
        installed=installed,
        closure=PendingClosureStore(lab.closure_root),
        config=config,
    )


def verify_installed(installed: InstalledCandidate) -> str:
    """Confirm the running interpreter imported only the installed candidate."""
    import codology

    origin = Path(codology.__file__).resolve()
    site_packages = (installed.python.parents[1] / "Lib" / "site-packages").resolve()
    if not origin.is_relative_to(site_packages):
        raise CaseObservationError("the child imported codology outside its environment")
    if origin != installed.module_origin.resolve():
        raise CaseObservationError("the installed module origin changed")
    expected = tuple(sorted(installed.inventory))
    found: list[tuple[str, str]] = []
    for distribution in importlib.metadata.distributions():
        name = distribution.metadata["Name"]
        canonical = name.lower().replace("_", "-")
        if any(canonical == key.lower().replace("_", "-") for key, _ in expected):
            found.append((canonical, distribution.version))
    if tuple(sorted(found)) != expected:
        raise CaseObservationError("the installed inventory disagrees with the admitted pins")
    return str(origin)


class RevokeBeforePersistence(HostPolicyAuthority):  # pyright: ignore[reportGeneralTypeIssues]
    """Revoke the requester only after the first invoke checks have passed."""

    def __init__(self, sessions: SessionRegistry, store: AuthorityStore) -> None:
        super().__init__(sessions)
        self._store = store
        self._seen = 0

    def authorize(self, ticket: object, **kwargs: object) -> HostAuthorityDecision:
        decision = super().authorize(ticket, **kwargs)  # type: ignore[arg-type]
        target = cast(OperationTarget, kwargs["target"])
        if (
            target.operation == "invoke"
            and target.definition.identity == "procurement.approve_purchase_order"
        ):
            self._seen += 1
            if self._seen == 1:
                self._store.revoke_permission(
                    SUBJECT,
                    "tenant-a",
                    "invoke",
                    "procurement.approve_purchase_order",
                    "approve",
                    "team-1",
                    actor="operator",
                )
        return decision


class InterruptedClosureStore(PendingClosureStore):
    """Fail while retaining bytes, after one blob was already copied."""

    def __init__(self, root: Path, *, fail_after: int = 1) -> None:
        super().__init__(root)
        self._remaining = fail_after

    def _retain(self, source: Path, digest: str) -> None:
        if self._remaining > 0:
            self._remaining -= 1
            super()._retain(source, digest)
            return
        partial = self.blob_path(digest)
        partial.parent.mkdir(parents=True, exist_ok=True)
        partial.write_bytes(source.read_bytes()[:8])
        raise PendingClosureError("retention interrupted")


def _with_resolver_identity(
    host: Any,
    *,
    host_id: str,
    credential: str,
    trust: ResolverTrustStore,
    external_verify: Callable[[VerifiedOperationPin], None],
) -> Any:
    resolver = HostDurableLocatorResolver(
        host.resolver._contract,
        host.store,
        trust,
        namespace_id=host.resolver._namespace_id,
        host_id=host_id,
        resolver_credential=credential,
        host_namespace=host.resolver._host_namespace,
        pin_reference=host.resolver._pin_reference,
        clock=lambda: NOW,
    )
    invoker = ActionBudgetDurableInvoker(
        host.invoke,
        resolver,
        host.policy,
        host.ticket,
        child="durable-approval-child",
        channel="durable-approval-channel",
        external_verify=external_verify,
    )
    return replace(host, resolver=resolver, invoker=invoker)


def open_configured(loaded: LoadedCase, flags: dict[str, Any]) -> Any:
    """Open a fresh session and apply only the named lab configuration."""
    from host_durable_approval_support import verify_binding

    trust_suffix = str(flags.get("trust_suffix", "case"))
    verifier = verify_binding(loaded.lab)
    host = open_host(
        loaded.lab,
        namespace=str(flags.get("namespace", "approval-dispatch-namespace")),
        issuer_audience=str(flags.get("issuer_audience", RESOLVER)),
        tenant=str(flags.get("tenant", "tenant-a")),
        subject=str(flags.get("subject", SUBJECT)),
        trust_suffix=trust_suffix,
        wrong_audience=bool(flags.get("wrong_audience", False)),
        omit_pin=bool(flags.get("omit_pin", False)),
        pin=(
            _swapped_pin(loaded.lab)
            if flags.get("swapped_pin")
            else _tampered_pin(loaded.lab)
            if flags.get("tampered_pin")
            else None
        ),
        external_verify=verifier,
        wrong_graph=bool(flags.get("wrong_graph", False)),
        wrong_provider=bool(flags.get("wrong_provider", False)),
        omit_closure_gate=bool(flags.get("omit_closure_gate", False)),
        closure_store=(
            InterruptedClosureStore(loaded.closure.root)
            if flags.get("interrupted_sealer")
            else None
        ),
        policy_factory=(
            (
                lambda registry: RevokeBeforePersistence(
                    registry, AuthorityStore(loaded.root / "authority.sqlite3")
                )
            )
            if flags.get("revoke_before_persist")
            else None
        ),
        resume_unit_hook=(
            (lambda: revoke(loaded, SUBJECT, "write", "procurement.purchase_order", "status"))
            if flags.get("last_gate_revocation")
            else None
        ),
    )
    if flags.get("host_b"):
        trust = ResolverTrustStore(loaded.root / f"resolver-trust-{trust_suffix}.sqlite3")
        trust.enroll(
            host_id=HOST_B,
            role="resolver",
            namespace=str(flags.get("namespace", "approval-dispatch-namespace")),
            audience=str(flags.get("audience", RESOLVER)),
            credential=HOST_B_CREDENTIAL,
            expires_at=NOW + 100,
        )
        host = _with_resolver_identity(
            host,
            host_id=HOST_B,
            credential=HOST_B_CREDENTIAL,
            trust=trust,
            external_verify=verifier,
        )
    if flags.get("unenrolled"):
        blank = ResolverTrustStore(loaded.root / f"resolver-trust-{trust_suffix}-blank.sqlite3")
        blank.initialize()
        host = _with_resolver_identity(
            host,
            host_id=RESOLVER,
            credential=UNENROLLED_CREDENTIAL,
            trust=blank,
            external_verify=verifier,
        )
    return host


def revoke(loaded: LoadedCase, subject: str, operation: str, definition: str, action: str) -> None:
    store = AuthorityStore(loaded.root / "authority.sqlite3")
    store.revoke_permission(
        subject, "tenant-a", operation, definition, action, "team-1", actor="operator"
    )


def readonly_rows(
    path: Path, query: str, parameters: tuple[object, ...] = ()
) -> tuple[tuple[object, ...], ...]:
    """Observe SQLite independently, read-only and query-only."""
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        if connection.execute("PRAGMA query_only").fetchone() != (1,):
            raise CaseObservationError("the observer did not open query-only")
        return tuple(connection.execute(query, parameters).fetchall())


def observe(loaded: LoadedCase) -> dict[str, Any]:
    """Take a complete snapshot of the case's business and decision state."""
    database = loaded.lab.database
    return {
        "orders": readonly_rows(
            database,
            "SELECT id, tenant, scope, status, approved_amount, version "
            "FROM purchase_orders ORDER BY id",
        ),
        "budgets": readonly_rows(
            database,
            "SELECT id, tenant, scope, ceiling, reserved, version FROM budgets ORDER BY id",
        ),
        "ledger": readonly_rows(
            database,
            "SELECT tenant, principal, action, request_key, status FROM request_ledger "
            "ORDER BY request_key",
        ),
        "decisions": readonly_rows(
            database,
            "SELECT callback_key, execution_id, decision, intent_fingerprint, principal "
            "FROM approval_decisions ORDER BY callback_key",
        ),
        "audit": readonly_rows(
            database,
            "SELECT callback_key, execution_id, principal, code FROM approval_audit "
            "ORDER BY attempt_id",
        ),
        "outbox": readonly_rows(
            database, "SELECT id, dedup_id, payload, status FROM approval_outbox ORDER BY id"
        ),
        "outcomes": readonly_rows(
            database,
            "SELECT callback_key, execution_id, outcome FROM approval_resume_outcomes "
            "ORDER BY callback_key",
        ),
        "receipts": tuple(
            (
                str(execution_id),
                str(status),
                hashlib.sha256(str(payload).encode("utf-8")).hexdigest(),
            )
            for execution_id, status, payload in readonly_rows(
                database,
                "SELECT execution_id, status, payload FROM request_ledger ORDER BY execution_id",
            )
        ),
        "locators": (
            readonly_rows(
                loaded.lab.store_path,
                "SELECT record_id FROM durable_locator_record ORDER BY record_id",
            )
            if loaded.lab.store_path.is_file()
            else ()
        ),
        "blobs": tuple(
            sorted((path.name, digest_path(path)) for path in loaded.closure.root.glob("blobs/*"))
        ),
    }


def execution_id_for(database: Path, request_key: str) -> str:
    rows = readonly_rows(
        database,
        "SELECT execution_id FROM request_ledger WHERE request_key = ?",
    )
    if len(rows) != 1:
        raise CaseObservationError("the execution is not uniquely stored")
    return str(rows[0][0])


def row(snapshot: dict[str, Any], table: str, key: str) -> tuple[object, ...]:
    rows = cast(tuple[tuple[object, ...], ...], snapshot[table])
    return next(item for item in rows if item[0] == key)


__all__ = [
    "HOST_B",
    "HOST_B_CREDENTIAL",
    "RESOLVER",
    "SUBJECT",
    "LoadedCase",
    "CaseObservationError",
    "InterruptedClosureStore",
    "RevokeBeforePersistence",
    "body",
    "decide",
    "execution_id_for",
    "invoke_dispatch",
    "issue_locator",
    "load_case",
    "observe",
    "open_configured",
    "order_handle",
    "pending_intent",
    "readonly_rows",
    "refused",
    "refused_callback",
    "refused_resume",
    "resume",
    "revoke",
    "row",
    "verify_installed",
]
