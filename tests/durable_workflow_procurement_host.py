"""Procurement host building and real-candidate closure for the installed runner.

Staged beside the application and executed only by the installed-candidate
child. Worlds are built through the real runtime surfaces; the closure
material is rebuilt from the parent-admitted candidate config and every
digest is rechecked against the files on disk. Nothing is fabricated and
no checkout test-support module is imported.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import hashlib
import inspect
import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import codology  # noqa: E402
from codology.actions.binding import BoundAction  # noqa: E402
from codology.adapters.sqlite.provider import SQLiteProvider  # noqa: E402
from codology.adapters.sqlite.storage import StorageBoundProvider  # noqa: E402
from codology.artifacts.build import ArtifactProvenance, PinnedComponent, digest_path  # noqa: E402
from codology.artifacts.candidate import AdmittedWheel, CandidateAdmission  # noqa: E402
from codology.artifacts.candidate_install import InstalledCandidate  # noqa: E402
from codology.artifacts.channel import ArtifactRef, PulledArtifact  # noqa: E402
from codology.artifacts.revision_resolution import ResolvedRevision, decode_pin  # noqa: E402
from codology.host.authority.keys import HostKeyRegistry  # noqa: E402
from codology.host.authority.resolver_trust import ResolverTrustStore  # noqa: E402
from codology.host.authority.store import AuthorityStore  # noqa: E402
from codology.host.execution_binding_records import ExecutionBindingTrust  # noqa: E402
from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    TrustedOperationPin,
)
from codology.model.linking import LinkedDeclarations  # noqa: E402
from codology.model.snapshot import DefinitionKey  # noqa: E402
from codology.read.query import OrderBy, ReadGrant, SecureQueryProvider, query  # noqa: E402
from codology.read.typed_object import KeyEntry  # noqa: E402
from conformance.field_fixture import build_field_database, field_provider  # noqa: E402
from conformance.fieldmap import FieldMappedProvider  # noqa: E402
from conformance.fixtures import build_database as build_standard_database  # noqa: E402
from examples.atomic_approval import wiring  # noqa: E402
from examples.procurement_finance import approval_runtime, runtime  # noqa: E402
from examples.procurement_finance.durable_approval import pin_dependencies  # noqa: E402

NOW = 2_000_000_000.0
PROC_TENANT = wiring.TENANT_A
PROC_SCOPE = wiring.SCOPE
PROC_PIN_REFERENCE = "durable-budget-pin"
PROC_ISSUER_HOST = "budget-issuer"
PROC_RESOLVER_HOST = "budget-resolver"
PROC_RESOLVER_B_HOST = "budget-resolver-b"
PROC_ISSUER_CREDENTIAL = "issuer-credential-budget-0001"
PROC_RESOLVER_CREDENTIAL = "resolver-credential-budget-0001"
PROC_RESOLVER_B_CREDENTIAL = "resolver-credential-budget-b-01"
APPROVE_KEY = approval_runtime.APPROVE_KEY
ORDER_KEY = approval_runtime.ORDER_KEY
BUDGET_KEY = approval_runtime.BUDGET_KEY
LIMIT_KEY = approval_runtime.LIMIT_KEY

_APPROVAL_TABLES = """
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
"""


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


class _ProcPinCatalog:
    def __init__(self, pin: TrustedOperationPin | None) -> None:
        self._pin = pin

    def find(self, pin_reference: str) -> TrustedOperationPin | None:
        return self._pin if pin_reference == PROC_PIN_REFERENCE else None


def _proc_trusted_pin(linked: LinkedDeclarations, *, wrong: bool = False) -> TrustedOperationPin:
    operation = OperationIdentity(APPROVE_KEY.identity, APPROVE_KEY.version, "Action")
    artifact_bytes = inspect.getsource(approval_runtime.ApprovePurchaseOrder).encode("utf-8")
    dependencies: list[DependencyPin] = []
    artifacts: list[tuple[str, str, bytes]] = []
    for key, digest in pin_dependencies(linked):
        dependencies.append(DependencyPin(key.identity, key.version, digest))
        declaration = linked.definitions[key.identity].definition.declaration
        artifacts.append((key.identity, key.version, inspect.getsource(declaration).encode()))
    manifest = json.dumps(
        {
            "format": "codology.operation-pin/1",
            "operation": {
                "identity": operation.identity,
                "version": operation.version,
                "kind": "Action",
            },
            "artifact_digest": _digest(artifact_bytes),
            "dependencies": [
                {"identity": i.identity, "version": i.version, "digest": i.digest}
                for i in sorted(dependencies, key=lambda item: item.identity)
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    pin = TrustedOperationPin(
        operation=operation,
        manifest_bytes=manifest,
        manifest_digest=_digest(manifest),
        artifact_bytes=artifact_bytes,
        artifact_digest=_digest(artifact_bytes),
        dependencies=tuple(sorted(dependencies, key=lambda item: item.identity)),
        dependency_artifacts=tuple(sorted(artifacts)),
    )
    if wrong:
        pin = replace(pin, artifact_digest="sha256:" + "0" * 64)
    return pin


def _real_closure(
    config_path: Path,
) -> tuple[ExecutionBindingTrust, ResolvedRevision, InstalledCandidate]:
    """Rebuild seal/resume material from the parent-admitted real candidate."""
    config = json.loads(config_path.read_text(encoding="utf-8"))
    trust = ExecutionBindingTrust.from_document(config["trust"])
    pin = decode_pin(json.dumps(config["resolved_pin"], sort_keys=True, separators=(",", ":")))
    if pin is None:
        raise ValueError("candidate config pin cannot be decoded")

    def _pulled(record: Mapping[str, object]) -> PulledArtifact:
        path = Path(str(record["path"]))
        if digest_path(path) != str(record["digest"]):
            raise ValueError("candidate config artifact digest mismatch")
        provenance = ArtifactProvenance.from_dict(cast(dict[str, object], record["provenance"]))
        closure = tuple(
            PinnedComponent(
                str(c["name"]),
                str(c["version"]),
                str(c.get("role") or c.get("kind") or ""),
                str(c["digest"]),
            )
            for c in cast(list[Mapping[str, object]], record.get("closure", []))
        )
        return PulledArtifact(
            ArtifactRef(**cast(dict[str, str], record["ref"])),
            str(record["revision"]),
            path,
            provenance,
            str(record["digest"]),
            closure,
        )

    wheel = _pulled(cast(Mapping[str, object], config["wheel"]))
    ontology = _pulled(cast(Mapping[str, object], config["ontology"]))
    resolved = ResolvedRevision(pin, trust.record, wheel, ontology, trust.record.logic)
    admission_cfg = cast(Mapping[str, object], config["admission"])
    inventory = tuple(
        AdmittedWheel(
            str(w["name"]),
            str(w["version"]),
            str(w["kind"]),
            str(w["filename"]),
            str(w["digest"]),
            Path(str(w["path"])),
        )
        for w in cast(list[Mapping[str, object]], admission_cfg["inventory"])
    )
    admission = CandidateAdmission(
        ArtifactRef(**cast(dict[str, str], admission_cfg["ref"])),
        str(admission_cfg["revision"]),
        ArtifactProvenance.from_dict(cast(dict[str, object], admission_cfg["provenance"])),
        inventory,
        Path(str(admission_cfg["directory"])),
        Path(str(admission_cfg["requirements_path"])),
    )
    installed = InstalledCandidate(
        admission,
        Path(str(config["environment"])),
        Path(str(config["python"])),
        Path(str(config["module_origin"])),
        cast(
            tuple[tuple[str, str], ...],
            tuple(
                tuple(str(x) for x in cast(list[object], item))
                for item in cast(list[object], config["inventory"])
            ),
        ),
    )
    if Path(codology.__file__).resolve() != installed.module_origin.resolve():
        raise ValueError("running codology is not the admitted candidate")
    return trust, resolved, installed


def _proc_authority(path: Path) -> AuthorityStore:
    authority = AuthorityStore(path)
    if path.is_file():
        return authority
    authority.initialize()
    authority.create_tenant(PROC_TENANT, "Tenant A", actor="operator")
    authority.create_tenant(wiring.TENANT_B, "Tenant B", actor="operator")
    for subject in ("procurement-requester", "finance-approver"):
        authority.create_account(
            subject, subject + "@example.test", actor="operator", credential_hash="hash"
        )
        authority.add_membership(subject, PROC_TENANT, actor="operator")
    authority.grant_permission(
        "finance-approver",
        PROC_TENANT,
        "approval",
        APPROVE_KEY.identity,
        "approve",
        PROC_SCOPE,
        actor="operator",
    )
    authority.grant_role(
        "finance-approver", PROC_TENANT, "finance_director", PROC_SCOPE, actor="operator"
    )
    subject = "procurement-requester"
    for operation, definition, action in (
        ("query", ORDER_KEY.identity, "read"),
        ("query", BUDGET_KEY.identity, "read"),
        ("query", LIMIT_KEY.identity, "read"),
        ("invoke", APPROVE_KEY.identity, "approve"),
        ("invoke", "finance.reserve_budget", "reserve"),
        ("write", ORDER_KEY.identity, "status"),
        ("write", ORDER_KEY.identity, "approved_amount"),
        ("write", BUDGET_KEY.identity, "reserved"),
        ("write", BUDGET_KEY.identity, "available_after_reservation"),
        ("write", BUDGET_KEY.identity, "available_source_key"),
        ("write", BUDGET_KEY.identity, "available_source_revision"),
        ("write", BUDGET_KEY.identity, "available_source_ceiling_minor"),
        ("write", BUDGET_KEY.identity, "available_reserved_after_minor"),
        ("record", APPROVE_KEY.identity, "approve"),
    ):
        authority.grant_permission(
            subject, PROC_TENANT, operation, definition, action, PROC_SCOPE, actor="operator"
        )
    for operation in ("projection", "order", "cursor", "predicate", "count"):
        authority.grant_permission(
            subject,
            PROC_TENANT,
            operation,
            BUDGET_KEY.identity,
            operation,
            PROC_SCOPE,
            actor="operator",
        )
    authority.grant_permission(
        subject, PROC_TENANT, "order", BUDGET_KEY.identity, "ceiling", PROC_SCOPE, actor="operator"
    )
    for field_name in ("ceiling", "reserved"):
        authority.grant_permission(
            subject,
            PROC_TENANT,
            "projection",
            BUDGET_KEY.identity,
            field_name,
            PROC_SCOPE,
            actor="operator",
        )
    return authority


@dataclass(frozen=True, slots=True)
class _ProcWorld:
    root: Path
    layout: str
    database: Path
    store_path: Path
    trust_path: Path
    authority_path: Path
    closure_root: Path
    provider: SQLiteProvider | FieldMappedProvider
    linked: LinkedDeclarations
    bound: BoundAction
    trusted_pin: TrustedOperationPin
    keys: HostKeyRegistry


def _build_proc_world(root: Path, layout: str, *, create: bool) -> _ProcWorld:
    root.mkdir(parents=True, exist_ok=True)
    database = root / "business.sqlite3"
    if create:
        if layout == "standard":
            build_standard_database(database)
            provider: SQLiteProvider | FieldMappedProvider = wiring.sqlite_provider(database)
        else:
            build_field_database(database)
            provider = field_provider(database)
        with sqlite3.connect(database) as connection:
            connection.executescript(_APPROVAL_TABLES)
            connection.commit()
    elif layout == "standard":
        provider = wiring.sqlite_provider(database)
    else:
        provider = field_provider(database)
    linked = approval_runtime.linked_graph()
    bound = approval_runtime.bound_approval()
    trusted = _proc_trusted_pin(linked)
    keys = HostKeyRegistry(cast(StorageBoundProvider, provider), (BUDGET_KEY,))
    if create:
        keys.issue(KeyEntry(BUDGET_KEY, PROC_TENANT, "B-1"))
    return _ProcWorld(
        root,
        layout,
        database,
        root / "durable-locators.sqlite3",
        root / "resolver-trust.sqlite3",
        root / "authority.sqlite3",
        root / "closure",
        provider,
        linked,
        bound,
        trusted,
        keys,
    )


def _proc_set_settlement(world: _ProcWorld, amount: int | None) -> None:
    with closing(sqlite3.connect(world.database)) as connection:
        if world.layout == "standard":
            connection.execute(
                "UPDATE purchase_orders SET settlement_amount = ? WHERE tenant = ? AND id = 'PO-1'",
                (amount, PROC_TENANT),
            )
        else:
            connection.execute(
                "UPDATE po_doc SET po_settlement_minor = ? WHERE tenant_id = ? AND po_key = 'PO-1'",
                (amount, PROC_TENANT),
            )
        connection.commit()


def _proc_set_ceiling(world: _ProcWorld, ceiling: int) -> None:
    with closing(sqlite3.connect(world.database)) as connection:
        if world.layout == "standard":
            connection.execute(
                "UPDATE budget_limits SET ceiling = ?, version = version + 1 "
                "WHERE tenant = ? AND id = 'BL-1'",
                (ceiling, PROC_TENANT),
            )
        else:
            connection.execute(
                "UPDATE limit_doc SET ceiling_minor = ?, rev = rev + 1 "
                "WHERE tenant_id = ? AND limit_row_key = 'BL-1'",
                (ceiling, PROC_TENANT),
            )
        connection.commit()


def _proc_set_limit_ref(world: _ProcWorld, budget_ref: str) -> None:
    with closing(sqlite3.connect(world.database)) as connection:
        if world.layout == "standard":
            connection.execute(
                "UPDATE budget_limits SET budget_key = ? WHERE tenant = ? AND id = 'BL-1'",
                (budget_ref, PROC_TENANT),
            )
        else:
            connection.execute(
                "UPDATE limit_doc SET budget_ref = ? "
                "WHERE tenant_id = ? AND limit_row_key = 'BL-1'",
                (budget_ref, PROC_TENANT),
            )
        connection.commit()


def _trust_has_rows(path: Path) -> bool:
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as connection:
            row = connection.execute("SELECT COUNT(*) FROM host_enrollment").fetchone()
            return row is not None and int(row[0]) > 0
    except Exception:
        return False


def _proc_enroll(world: _ProcWorld) -> None:
    trust = ResolverTrustStore(world.trust_path)
    trust.initialize()
    if _trust_has_rows(world.trust_path):
        return
    trust.enroll(
        host_id=PROC_ISSUER_HOST,
        role="issuer",
        namespace="durable-budget-namespace",
        audience=PROC_RESOLVER_HOST,
        credential=PROC_ISSUER_CREDENTIAL,
        expires_at=NOW + 100,
    )
    trust.enroll(
        host_id=PROC_RESOLVER_HOST,
        role="resolver",
        namespace="durable-budget-namespace",
        audience=PROC_RESOLVER_HOST,
        credential=PROC_RESOLVER_CREDENTIAL,
        expires_at=NOW + 100,
    )
    trust.enroll(
        host_id=PROC_RESOLVER_B_HOST,
        role="resolver",
        namespace="durable-budget-namespace",
        audience=PROC_RESOLVER_B_HOST,
        credential=PROC_RESOLVER_B_CREDENTIAL,
        expires_at=NOW + 100,
    )
    trust.enroll(
        host_id=PROC_ISSUER_HOST + "-b",
        role="issuer",
        namespace="durable-budget-namespace",
        audience=PROC_RESOLVER_B_HOST,
        credential=PROC_ISSUER_CREDENTIAL + "-b",
        expires_at=NOW + 100,
    )


def _row_revisions(provider: object) -> tuple[tuple[DefinitionKey, str, int], ...]:
    principal = wiring.alice()
    found: list[tuple[DefinitionKey, str, int]] = []
    for definition, target, permission in (
        (ORDER_KEY, runtime.PurchaseOrder, wiring.READ_ORDER),
        (BUDGET_KEY, runtime.Budget, wiring.READ_BUDGET),
        (LIMIT_KEY, runtime.BudgetLimit, wiring.READ_LIMIT),
    ):
        page = query(
            provider=cast(SecureQueryProvider, provider),
            principal=principal,
            grant=ReadGrant(
                principal.identity, definition, principal.tenant, (PROC_SCOPE,), permission
            ),
            from_=definition,
            target=target,
            order=OrderBy("id"),
            limit=10,
        )
        found.extend(
            (row.definition, row.key, row.instance_version)
            for row in page.rows
            if row.key in ("PO-1", "B-1", "BL-1")
        )
    return tuple(found)


__all__ = [
    "_ProcPinCatalog",
    "_ProcWorld",
    "_build_proc_world",
    "_proc_authority",
    "_proc_enroll",
    "_proc_set_ceiling",
    "_proc_set_limit_ref",
    "_proc_set_settlement",
    "_proc_trusted_pin",
    "_real_closure",
    "_row_revisions",
]
