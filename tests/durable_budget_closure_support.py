"""Closure fabrication and FIELD resume ports for the durable Budget lab.

The fabricated candidate is built from the actual linked graph and bound
action: a real wheel zip, a minimal installed environment whose inventory
matches the trust record, and an ontology artifact carrying the exact
logic closure. Sealing and the resume gate therefore check real digests.
The FIELD providers translate declared names to the renamed physical
columns for exact reads and for resume-unit writes and freshness guards.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import hashlib
import inspect
import io
import json
import sqlite3
import zipfile
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

from codology.actions.audit import AuditFact
from codology.actions.binding import BoundAction, SessionPlan
from codology.actions.decision import DecisionRecord, ExecutionSnapshot
from codology.actions.ledger import LedgerEntry, RequestScope
from codology.actions.outbox import EffectEnvelope
from codology.actions.ports import (
    ApplyResult,
    FreshnessGuard,
    GuardedWrite,
    TransactionUnavailable,
    UnitOfWork,
)
from codology.actions.resume import ResumeOutcome
from codology.adapters.sqlite.provider import SQLiteDecisionUnit, SQLiteProvider
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit
from codology.adapters.sqlite.storage import StorageBinding
from codology.artifacts.build import (
    ONTOLOGY,
    PROVENANCE_FORMAT,
    WHEEL,
    ArtifactFile,
    ArtifactProvenance,
    PinnedComponent,
    digest_bytes,
)
from codology.artifacts.candidate import PACKAGE, AdmittedWheel, CandidateAdmission
from codology.artifacts.candidate_install import InstalledCandidate
from codology.artifacts.channel import ArtifactRef, PulledArtifact
from codology.artifacts.revision_resolution import (
    Compatibility,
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
from codology.host.pending_closure import PendingClosureError, PendingClosureStore
from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    TrustedOperationPin,
)
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey
from codology.read.exact_read import ExactReadRefused
from codology.read.mapping import ResourceBinding
from codology.read.query import (
    QueryPage,
    QueryRequest,
    QueryRow,
    ReadGrant,
    VersionedRef,
    issue_provenance,
)
from conformance.field_fixture import FIELD_MAPS
from conformance.fieldmap import FieldMap, FieldMappedProvider
from examples.atomic_approval import wiring
from examples.procurement_finance import approval_runtime
from examples.procurement_finance.durable_approval import pin_dependencies

PIN_REFERENCE = "durable-budget-pin"
REVISION = "durable-budget-approval-revision"
WHEEL_VERSION = "1.0.0"
COMPATIBILITY = Compatibility(
    "mapping/durable-budget", "schema/durable-budget/1", "codec/minor-money"
)

APPROVE_KEY = approval_runtime.APPROVE_KEY
ORDER_KEY = wiring.ORDER_KEY
BUDGET_KEY = wiring.BUDGET_KEY
LIMIT_KEY = wiring.LIMIT_KEY
RESERVE_KEY = wiring.RESERVE_KEY


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _source_digest(declaration: type[object]) -> str:
    return _digest(inspect.getsource(declaration).encode("utf-8"))


class _PinCatalog:
    def __init__(self, pin: TrustedOperationPin) -> None:
        self._pin = pin

    def find(self, reference: str) -> TrustedOperationPin | None:
        return self._pin if reference == PIN_REFERENCE else None


def _trusted_pin(linked: LinkedDeclarations) -> TrustedOperationPin:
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
                {"identity": item.identity, "version": item.version, "digest": item.digest}
                for item in sorted(dependencies, key=lambda item: item.identity)
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return TrustedOperationPin(
        operation=operation,
        manifest_bytes=manifest,
        manifest_digest=_digest(manifest),
        artifact_bytes=artifact_bytes,
        artifact_digest=_digest(artifact_bytes),
        dependencies=tuple(sorted(dependencies, key=lambda item: item.identity)),
        dependency_artifacts=tuple(sorted(artifacts)),
    )


class _ClosureStore(PendingClosureStore):
    """Serve the fabricated installed candidate the trust was sealed against."""

    def __init__(self, root: Path, *, installed: InstalledCandidate) -> None:
        super().__init__(root)
        self._installed = installed

    def installed(self, record: object) -> InstalledCandidate:
        return self._installed


class _RevisionClosureStore(PendingClosureStore):
    """Serve the installed candidate named by the retained closure record.

    The record sealed into the ledger carries its exact revision; the store
    selects the fabricated installed candidate by that revision alone, never
    by the candidate a host would seal new work against.
    """

    def __init__(self, root: Path, *, materials: Mapping[str, _ClosureMaterial]) -> None:
        super().__init__(root)
        self._materials = dict(materials)

    def installed(self, record: object) -> InstalledCandidate:
        revision = getattr(record, "revision", None)
        material = self._materials.get(revision) if isinstance(revision, str) else None
        if material is None:
            raise PendingClosureError("no retained candidate matches the closure revision.")
        return material.installed


@dataclass(frozen=True, slots=True)
class _ClosureMaterial:
    trust: ExecutionBindingTrust
    resolved: ResolvedRevision
    installed: InstalledCandidate


def _closure_material(
    root: Path,
    linked: LinkedDeclarations,
    bound: BoundAction,
    *,
    revision: str = REVISION,
    candidate_label: str = "Fabricated candidate root package.",
) -> _ClosureMaterial:
    wheelhouse = root / "wheelhouse"
    wheelhouse.mkdir(parents=True, exist_ok=True)
    root_bytes = f'"""{candidate_label}"""\n'.encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        entry = zipfile.ZipInfo("codology/__init__.py", date_time=(1980, 1, 1, 0, 0, 0))
        entry.external_attr = 0o644 << 16
        archive.writestr(entry, root_bytes)
    wheel_bytes = buffer.getvalue()
    filename = f"codology-{WHEEL_VERSION}-py3-none-any.whl"
    wheel_path = wheelhouse / filename
    wheel_path.write_bytes(wheel_bytes)
    wheel_digest = digest_bytes(wheel_bytes)

    environment = root / "environment"
    site_packages = environment / "Lib" / "site-packages"
    (site_packages / "codology").mkdir(parents=True, exist_ok=True)
    (site_packages / "codology" / "__init__.py").write_bytes(root_bytes)
    dist_info = site_packages / f"codology-{WHEEL_VERSION}.dist-info"
    dist_info.mkdir(parents=True, exist_ok=True)
    (dist_info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: codology\nVersion: {WHEEL_VERSION}\n", encoding="utf-8"
    )
    python = environment / "bin" / "python"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_bytes(b"lab python marker\n")

    approve_digest = _source_digest(approval_runtime.ApprovePurchaseOrder)
    logic = (
        LogicComponent(APPROVE_KEY.identity, APPROVE_KEY.version, "root", approve_digest),
        *tuple(
            LogicComponent(key.identity, key.version, "child", digest)
            for key, digest in pin_dependencies(linked)
        ),
    )
    ontology_bytes = json.dumps(
        {
            "candidate": candidate_label,
            "operation": APPROVE_KEY.identity,
            "version": APPROVE_KEY.version,
        },
        sort_keys=True,
    ).encode("utf-8")
    ontology_path = root / "operation-manifest.json"
    ontology_path.write_bytes(ontology_bytes)
    ontology_digest = digest_bytes(ontology_bytes)

    wheel_ref = ArtifactRef(WHEEL, "codology", WHEEL_VERSION)
    ontology_ref = ArtifactRef(ONTOLOGY, "approval-graph", APPROVE_KEY.version)
    wheel_provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=WHEEL,
        name="codology",
        version=WHEEL_VERSION,
        digest=wheel_digest,
        revision=revision,
        files=(ArtifactFile(filename, wheel_digest, len(wheel_bytes)),),
        closure=(),
    )
    closure = tuple(
        PinnedComponent(item.name, item.version, item.role, item.digest) for item in logic
    )
    ontology_provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=ONTOLOGY,
        name="approval-graph",
        version=APPROVE_KEY.version,
        revision=revision,
        digest=ontology_digest,
        files=(ArtifactFile("operation-manifest.json", ontology_digest, len(ontology_bytes)),),
        closure=closure,
    )
    record = RevisionRecord(
        revision, wheel_ref, ontology_ref, wheel_digest, ontology_digest, COMPATIBILITY, logic
    )
    pin = RevisionPin(revision, logic, COMPATIBILITY)
    resolved = ResolvedRevision(
        pin,
        record,
        PulledArtifact(wheel_ref, revision, wheel_path, wheel_provenance, wheel_digest, ()),
        PulledArtifact(
            ontology_ref, revision, ontology_path, ontology_provenance, ontology_digest, closure
        ),
        logic,
    )
    admission = CandidateAdmission(
        wheel_ref,
        revision,
        wheel_provenance,
        (AdmittedWheel("codology", WHEEL_VERSION, PACKAGE, filename, wheel_digest, wheel_path),),
        wheelhouse,
        root / "requirements.txt",
    )
    installed = InstalledCandidate(
        admission,
        environment,
        python,
        site_packages / "codology" / "__init__.py",
        (("codology", WHEEL_VERSION),),
    )
    graph_digest, sources = graph_fingerprint(linked)
    deployment_provider = wiring.deployment().providers[0]
    trust = ExecutionBindingTrust(
        revision,
        record,
        APPROVE_KEY,
        GraphPin(graph_digest, tuple(SourcePin(item.module, item.digest) for item in sources)),
        BindingPin.from_bound(bound),
        ProviderPin(
            deployment_provider.name,
            deployment_provider.kind,
            tuple(sorted(capability.value for capability in deployment_provider.capabilities)),
            wiring.SESSION,
        ),
        RuntimePin(wheel_digest, (("codology", WHEEL_VERSION),)),
    )
    return _ClosureMaterial(trust, resolved, installed)


class _FieldExactReader:
    """Exact Budget lookup through the renamed FIELD columns."""

    def __init__(self, provider: FieldMappedProvider) -> None:
        self._provider = provider
        self._maps = {item.identity: item for item in FIELD_MAPS}

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        mapping = self._maps.get(definition.identity)
        if mapping is None or mapping.definition_version != definition.version:
            raise ExactReadRefused("binding")
        if any(name not in mapping.fields for name in fields):
            raise ExactReadRefused("binding")
        try:
            columns = ", ".join(
                dict.fromkeys(
                    (
                        mapping.key_column,
                        mapping.version_column,
                        mapping.tenant_column,
                        mapping.scope_column,
                        *(mapping.physical(name) for name in fields),
                    )
                )
            )
            with closing(
                sqlite3.connect(
                    self._provider.database,
                    timeout=provider_timeout(self._provider),
                    isolation_level=None,
                )
            ) as connection:
                connection.execute("PRAGMA query_only = ON")
                counted = connection.execute(
                    f"SELECT COUNT(*) FROM {mapping.table} "
                    f"WHERE {mapping.tenant_column} = ? AND {mapping.key_column} = ?",
                    (tenant, key),
                ).fetchone()
                if counted is None or int(counted[0]) != 1:
                    raise ExactReadRefused("target")
                found = connection.execute(
                    f"SELECT {columns} FROM {mapping.table} "
                    f"WHERE {mapping.tenant_column} = ? AND {mapping.scope_column} = ? "
                    f"AND {mapping.key_column} = ?",
                    (tenant, scope, key),
                ).fetchone()
        except ExactReadRefused:
            raise
        except (sqlite3.Error, TypeError, ValueError):
            raise ExactReadRefused("unavailable") from None
        if found is None:
            return None
        names = list(
            dict.fromkeys(
                (
                    mapping.key_field,
                    mapping.version_field,
                    mapping.tenant_field,
                    mapping.scope_field,
                    *fields,
                )
            )
        )
        physical = list(
            dict.fromkeys(
                (
                    mapping.key_column,
                    mapping.version_column,
                    mapping.tenant_column,
                    mapping.scope_column,
                    *(mapping.physical(name) for name in fields),
                )
            )
        )
        by_logical = {
            logical: found[physical.index(mapping.physical(logical))]
            if logical in mapping.fields
            else found[names.index(logical)]
            for logical in names
        }
        values = {name: by_logical[name] for name in fields}
        return QueryRow.issue(
            definition,
            str(by_logical[mapping.key_field]),
            int(by_logical[mapping.version_field]),  # type: ignore[arg-type]
            values,
            provenance=issue_provenance(tenant, (scope,)),
        )


def provider_timeout(provider: FieldMappedProvider) -> float:
    inner = provider._inner
    return float(inner.timeout)


class _TranslatedResumeUnit(ResumeSQLiteUnit):
    """A resume unit whose guarded writes speak declared field names."""

    def __init__(self, inner: ResumeSQLiteUnit, maps: Mapping[str, FieldMap]) -> None:
        self._inner = inner
        self._maps = maps

    def _translated(self, write: GuardedWrite) -> GuardedWrite:
        mapping = self._maps[write.resource]
        changes = tuple(
            replace(item, column=mapping.physical(item.column)) for item in write.changes
        )
        conditions = tuple(
            replace(item, column=mapping.physical(item.column)) for item in write.conditions
        )
        return replace(write, changes=changes, conditions=conditions)

    def apply(self, write: GuardedWrite) -> ApplyResult:
        return self._inner.apply(self._translated(write))

    def check_guard(self, guard: FreshnessGuard) -> None:
        mapping = self._maps[guard.resource]
        conditions = tuple(
            replace(item, column=mapping.physical(item.column)) for item in guard.conditions
        )
        self._inner.check_guard(replace(guard, conditions=conditions))

    def find_execution(self, execution_id: str) -> ExecutionSnapshot | None:
        return self._inner.find_execution(execution_id)

    def find_decision(self, callback_key: str) -> DecisionRecord | None:
        return self._inner.find_decision(callback_key)

    def find_outcome(self, callback_key: str) -> ResumeOutcome | None:
        return self._inner.find_outcome(callback_key)

    def record_effect(self, envelope: EffectEnvelope) -> bool:
        return self._inner.record_effect(envelope)

    def transition_committed(
        self, execution_id: str, fingerprint: str, action_version: str, payload: str
    ) -> bool:
        return self._inner.transition_committed(execution_id, fingerprint, action_version, payload)

    def transition_reapproval(self, execution_id: str, fingerprint: str, payload: str) -> bool:
        return self._inner.transition_reapproval(execution_id, fingerprint, payload)

    def transition_rejected(self, execution_id: str) -> bool:
        return self._inner.transition_rejected(execution_id)

    def record_outcome(self, record: ResumeOutcome) -> bool:
        return self._inner.record_outcome(record)

    def record_audit(self, fact: AuditFact) -> None:
        self._inner.record_audit(fact)

    def commit(self) -> None:
        self._inner.commit()

    def rollback(self) -> None:
        self._inner.rollback()

    def close(self) -> None:
        self._inner.close()


class _FieldResumeProvider(ResumeSQLiteProvider):
    """Resume ports over the FIELD provider with column translation."""

    def __init__(
        self, provider: FieldMappedProvider, hook: Callable[[], None] | None = None
    ) -> None:
        self._field = provider
        self._inner_sqlite = provider._inner
        self._helper = ResumeSQLiteProvider(self._inner_sqlite)
        self._hook = hook
        self.database = provider.database
        self.timeout = self._inner_sqlite.timeout
        self.resources = provider.resources
        self.resume_table = "approval_resume_outcomes"
        self.session = wiring.SESSION
        self._maps: Mapping[str, FieldMap] = {item.identity: item for item in FIELD_MAPS}

    @property
    def binding_provider(self) -> SQLiteProvider:
        return cast(SQLiteProvider, self)

    def storage_binding(self, definition: DefinitionKey) -> StorageBinding | None:
        return self._field.storage_binding(definition)

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        return self._field.fetch(request)

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        return self._field.resolve(ref, grant)

    def begin(self, plan: SessionPlan) -> UnitOfWork:
        return self._field.begin(plan)

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        return self._field.lookup(scope, request_key)

    def decision_unit(self) -> SQLiteDecisionUnit:
        return self._field.decision_unit()

    def find_execution(self, execution_id: str) -> ExecutionSnapshot | None:
        return self._helper.find_execution(execution_id)

    def read_decision(self, callback_key: str) -> DecisionRecord | None:
        return self._helper.read_decision(callback_key)

    def resume_unit(self) -> ResumeSQLiteUnit:
        try:
            connection = sqlite3.connect(self.database, timeout=self.timeout, isolation_level=None)
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"could not open the resume session: {exc}") from exc
        try:
            connection.execute(f"PRAGMA busy_timeout = {round(self.timeout * 1000)}")
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            connection.close()
            raise TransactionUnavailable(f"could not start the resume unit: {exc}") from exc
        except BaseException:
            connection.close()
            raise
        if self._hook is not None:
            self._hook()
        unit = ResumeSQLiteUnit(
            connection,
            self._inner_sqlite.resources,
            self._inner_sqlite.ledger_table,
            self._inner_sqlite.decision_table,
            self.resume_table,
            self._inner_sqlite.outbox_table,
            self._inner_sqlite.effect_dedup,
        )
        return _TranslatedResumeUnit(unit, self._maps)


class _HookResumeProvider(ResumeSQLiteProvider):
    def __init__(self, provider: SQLiteProvider, hook: Callable[[], None]) -> None:
        super().__init__(provider)
        self._hook = hook

    def _new_unit(self, connection: sqlite3.Connection) -> ResumeSQLiteUnit:
        self._hook()
        return super()._new_unit(connection)


def _field_resources() -> tuple[ResourceBinding, ...]:
    bindings: list[ResourceBinding] = []
    for mapping in FIELD_MAPS:
        properties = tuple(
            name
            for name in mapping.fields
            if name
            not in (
                mapping.key_field,
                mapping.version_field,
                mapping.tenant_field,
                mapping.scope_field,
            )
        )
        bindings.append(
            ResourceBinding(
                mapping.identity,
                mapping.definition_version,
                mapping.table,
                tuple(mapping.physical(name) for name in properties),
                key_column=mapping.key_column,
                version_column=mapping.version_column,
                tenant_column=mapping.tenant_column,
                scope_column=mapping.scope_column,
                currency=mapping.currency,
            )
        )
    return tuple(bindings)


__all__ = [
    "COMPATIBILITY",
    "PIN_REFERENCE",
    "REVISION",
    "WHEEL_VERSION",
    "_ClosureMaterial",
    "_ClosureStore",
    "_RevisionClosureStore",
    "_FieldExactReader",
    "_FieldResumeProvider",
    "_HookResumeProvider",
    "_PinCatalog",
    "_closure_material",
    "_field_resources",
    "_trusted_pin",
]
