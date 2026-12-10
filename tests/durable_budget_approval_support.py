"""File-backed worlds for the durable Budget approval dispatch.

Each world is one business SQLite file (standard layout or FIELD remap), one
locator store, one resolver-trust store, one authority store and one pending
closure store. Hosts are reopened over the same files with fresh sessions to
model issuer exit and restart; a second enrolled resolver identity models
the cross-host case. The closure trust is fabricated from the actual linked
graph and bound action so sealing and the resume gate check real bytes.
"""

# pyright: reportPrivateUsage=false
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from durable_budget_closure_support import (
    COMPATIBILITY,
    PIN_REFERENCE,
    _closure_material,
    _ClosureMaterial,
    _ClosureStore,
    _field_resources,
    _FieldExactReader,
    _FieldResumeProvider,
    _HookResumeProvider,
    _PinCatalog,
    _RevisionClosureStore,
    _trusted_pin,
)

from codology.actions.binding import BoundAction
from codology.actions.engine import ScopedEngineProvider
from codology.actions.resume import ResumeProvider
from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.adapters.sqlite.preflight import HostPreflight
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.resume import (
    ResumeSQLiteProvider,
)
from codology.adapters.sqlite.storage import StorageBoundProvider
from codology.adapters.value_codec import StorageProfile
from codology.host.approval import (
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
    ApprovalContract,
    ApprovalStore,
    HostApprovalToolset,
)
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.business import HostReadToolset, ResolvableProvider
from codology.host.invoke import HostBusinessToolset, HostInvokeToolset, InvokeContract
from codology.host.pending_closure import PendingClosureGate, PendingClosureStore
from codology.host.read.durable_issuer import HostDurableLocatorIssuer
from codology.host.read.durable_resolver import (
    DurableResolveContract,
    DurableResolveResource,
    HostDurableLocatorResolver,
)
from codology.host.read.operation_pin import (
    TrustedOperationPin,
)
from codology.host.rpc import HostToolCall, ToolReply
from codology.host.workflow import (
    RESUME_TOOL_NAME,
    HostActionWorkflowToolset,
    HostResumeToolset,
    ResumeContract,
)
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey
from codology.model.validation import AuthorValidation, validate_modules
from codology.read.exact_read import ExactRowReader
from codology.read.query import OrderBy, ReadGrant, SecureQueryProvider, query
from codology.read.typed_object import KeyEntry
from conformance.field_fixture import build_field_database, field_provider
from conformance.fieldmap import FieldMappedProvider
from conformance.fixtures import build_database as build_standard_database
from examples.atomic_approval import wiring
from examples.procurement_finance import approval_runtime, runtime
from examples.procurement_finance.durable_approval import (
    BUDGET_PROJECTION,
    BudgetLocatorIssuer,
    DurableBudgetApprover,
    budget_read_authority,
    limit_read_resource,
    order_read_resource,
)

CHILD = "durable-budget-child"
CHANNEL = "durable-budget-channel"
SUBJECT = "procurement-requester"
APPROVER = "finance-approver"
TENANT = wiring.TENANT_A
SCOPE = wiring.SCOPE
NAMESPACE = "durable-budget-namespace"
HOST_NAMESPACE = "durable-budget-host"
LINEAGE = "durable-budget"
ISSUER_HOST = "budget-issuer"
RESOLVER_HOST = "budget-resolver"
RESOLVER_B_HOST = "budget-resolver-b"
ISSUER_CREDENTIAL = "issuer-credential-budget-0001"
RESOLVER_CREDENTIAL = "resolver-credential-budget-0001"
RESOLVER_B_CREDENTIAL = "resolver-credential-budget-b-01"
TRUST_ROOT = b"durable-budget-trust-root-2026-0000000000000"
NOW = 2_000_000_000.0
REQUEST_KEY = "durable-budget-approve-1"
REASON = "finance review required"

APPROVE_KEY = approval_runtime.APPROVE_KEY
ORDER_KEY = approval_runtime.ORDER_KEY
BUDGET_KEY = approval_runtime.BUDGET_KEY
LIMIT_KEY = approval_runtime.LIMIT_KEY
RESERVE_KEY = approval_runtime.RESERVE_KEY

LAYOUTS = ("standard", "field")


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


def _authority(path: Path) -> AuthorityStore:
    authority = AuthorityStore(path)
    if path.is_file():
        return authority
    authority.initialize()
    authority.create_tenant(TENANT, "Tenant A", actor="operator")
    authority.create_tenant(wiring.TENANT_B, "Tenant B", actor="operator")
    for subject in (SUBJECT, APPROVER):
        authority.create_account(
            subject, subject + "@example.test", actor="operator", credential_hash="hash"
        )
        authority.add_membership(subject, TENANT, actor="operator")
    authority.grant_permission(
        APPROVER, TENANT, "approval", APPROVE_KEY.identity, "approve", SCOPE, actor="operator"
    )
    authority.grant_role(APPROVER, TENANT, "finance_director", SCOPE, actor="operator")
    for operation, definition, action in (
        ("query", ORDER_KEY.identity, "read"),
        ("query", BUDGET_KEY.identity, "read"),
        ("query", LIMIT_KEY.identity, "read"),
        ("invoke", APPROVE_KEY.identity, "approve"),
        ("invoke", RESERVE_KEY.identity, "reserve"),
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
            SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
        )
    for operation in ("projection", "order", "cursor", "predicate", "count"):
        authority.grant_permission(
            SUBJECT, TENANT, operation, BUDGET_KEY.identity, operation, SCOPE, actor="operator"
        )
    authority.grant_permission(
        SUBJECT, TENANT, "order", BUDGET_KEY.identity, "ceiling", SCOPE, actor="operator"
    )
    for field_name in ("ceiling", "reserved"):
        authority.grant_permission(
            SUBJECT,
            TENANT,
            "projection",
            BUDGET_KEY.identity,
            field_name,
            SCOPE,
            actor="operator",
        )
    return authority


@dataclass(frozen=True, slots=True)
class World:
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
    material: _ClosureMaterial
    keys: HostKeyRegistry


@dataclass(slots=True)
class Host:
    world: World
    authority: AuthorityStore
    registry: SessionRegistry
    ticket: HostSession
    grants: SessionGrantSet
    policy: HostPolicyAuthority
    read: HostReadToolset
    invoke: HostInvokeToolset
    workflow: HostActionWorkflowToolset
    resolver: HostDurableLocatorResolver
    issuer: HostDurableLocatorIssuer
    locator_issuer: BudgetLocatorIssuer
    approver: DurableBudgetApprover
    resume_provider: ResumeSQLiteProvider
    closure: PendingClosureStore

    def close(self) -> None:
        self.workflow.close()
        self.invoke.close()
        self.read.close()


def _row_revisions(
    provider: SQLiteProvider | FieldMappedProvider,
) -> tuple[tuple[DefinitionKey, str, int], ...]:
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
            grant=ReadGrant(principal.identity, definition, principal.tenant, (SCOPE,), permission),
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


def build_world(root: Path, layout: str) -> World:
    """Create one file-backed world in the given layout."""
    if layout not in LAYOUTS:
        raise ValueError(f"unknown layout {layout!r}")
    root.mkdir(parents=True, exist_ok=True)
    database = root / "business.sqlite3"
    if layout == "standard":
        build_standard_database(database)
        provider: SQLiteProvider | FieldMappedProvider = wiring.sqlite_provider(database)
    else:
        build_field_database(database)
        provider = field_provider(database)
    with sqlite3.connect(database) as connection:
        connection.executescript(_APPROVAL_TABLES)
        connection.commit()
    linked = approval_runtime.linked_graph()
    bound = approval_runtime.bound_approval()
    material = _closure_material(root, linked, bound)
    trusted = _trusted_pin(linked)
    keys = HostKeyRegistry(cast(StorageBoundProvider, provider), (BUDGET_KEY,))
    keys.issue(KeyEntry(BUDGET_KEY, TENANT, "B-1"))
    return World(
        root=root,
        layout=layout,
        database=database,
        store_path=root / "durable-locators.sqlite3",
        trust_path=root / "resolver-trust.sqlite3",
        authority_path=root / "authority.sqlite3",
        closure_root=root / "closure",
        provider=provider,
        linked=linked,
        bound=bound,
        trusted_pin=trusted,
        material=material,
        keys=keys,
    )


def _enroll_trust(world: World, *, audience: str) -> ResolverTrustStore:
    trust = ResolverTrustStore(world.trust_path)
    trust.initialize()
    return trust


def _ensure_enrolled(world: World) -> None:
    path = world.trust_path
    existed = path.is_file()
    trust = _enroll_trust(world, audience=RESOLVER_HOST)
    if existed:
        return
    trust.enroll(
        host_id=ISSUER_HOST,
        role="issuer",
        namespace=NAMESPACE,
        audience=RESOLVER_HOST,
        credential=ISSUER_CREDENTIAL,
        expires_at=NOW + 100,
    )
    trust.enroll(
        host_id=RESOLVER_HOST,
        role="resolver",
        namespace=NAMESPACE,
        audience=RESOLVER_HOST,
        credential=RESOLVER_CREDENTIAL,
        expires_at=NOW + 100,
    )
    trust.enroll(
        host_id=RESOLVER_B_HOST,
        role="resolver",
        namespace=NAMESPACE,
        audience=RESOLVER_B_HOST,
        credential=RESOLVER_B_CREDENTIAL,
        expires_at=NOW + 100,
    )
    trust.enroll(
        host_id=ISSUER_HOST + "-b",
        role="issuer",
        namespace=NAMESPACE,
        audience=RESOLVER_B_HOST,
        credential=ISSUER_CREDENTIAL + "-b",
        expires_at=NOW + 100,
    )


def open_host(
    world: World,
    *,
    subject: str = SUBJECT,
    resolver_host: str = RESOLVER_HOST,
    gate_database: Path | None = None,
    resume_hook: Callable[[], None] | None = None,
    omit_pin: bool = False,
    pin_override: TrustedOperationPin | None = None,
    seal_material: _ClosureMaterial | None = None,
    closure_materials: Mapping[str, _ClosureMaterial] | None = None,
) -> Host:
    """Open fresh host objects and a fresh session over the world's files."""
    _ensure_enrolled(world)
    authority = _authority(world.authority_path)
    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(subject, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    provider = world.provider
    read = HostReadToolset(
        cast(ResolvableProvider, provider), (order_read_resource(), limit_read_resource())
    )
    if closure_materials is None:
        closure: PendingClosureStore = _ClosureStore(
            world.closure_root, installed=world.material.installed
        )
    else:
        closure = _RevisionClosureStore(world.closure_root, materials=closure_materials)
    seal_source = world.material if seal_material is None else seal_material
    binder = closure.bind(
        trust=seal_source.trust,
        resolved=seal_source.resolved,
        installed=seal_source.installed,
    )
    contract = InvokeContract(
        action=APPROVE_KEY,
        order=ORDER_KEY,
        budget=BUDGET_KEY,
        limit=LIMIT_KEY,
        linked=world.linked,
        bound=world.bound,
        provider=cast(ScopedEngineProvider, provider),
        claims=(
            _claim(APPROVE_KEY, "approve", wiring.APPROVE_PERMISSION),
            _claim(RESERVE_KEY, "reserve", wiring.RESERVE_PERMISSION),
        ),
        read_claims={
            ORDER_KEY: _claim(ORDER_KEY, "read", wiring.READ_ORDER),
            BUDGET_KEY: _claim(BUDGET_KEY, "read", wiring.READ_BUDGET),
            LIMIT_KEY: _claim(LIMIT_KEY, "read", wiring.READ_LIMIT),
        },
        write_claims={
            ORDER_KEY: (
                _claim(ORDER_KEY, "status", "field.write"),
                _claim(ORDER_KEY, "approved_amount", "field.write"),
            ),
            BUDGET_KEY: (
                _claim(BUDGET_KEY, "reserved", "field.write"),
                _claim(BUDGET_KEY, "available_after_reservation", "field.write"),
                _claim(BUDGET_KEY, "available_source_key", "field.write"),
                _claim(BUDGET_KEY, "available_source_revision", "field.write"),
                _claim(BUDGET_KEY, "available_source_ceiling_minor", "field.write"),
                _claim(BUDGET_KEY, "available_reserved_after_minor", "field.write"),
            ),
        },
        record_claim=_claim(APPROVE_KEY, "approve", "execution.read"),
        scopes=(SCOPE,),
        currency="USD",
        seal_pending=binder.seal,
    )
    invoke = HostInvokeToolset(read, contract)

    if world.layout == "standard":
        resume_provider_obj: ResumeSQLiteProvider = (
            _HookResumeProvider(cast(SQLiteProvider, provider), resume_hook)
            if resume_hook is not None
            else ResumeSQLiteProvider(cast(SQLiteProvider, provider))
        )
        base_provider = provider
    else:
        resume_provider_obj = _FieldResumeProvider(cast(FieldMappedProvider, provider), resume_hook)
        base_provider = provider
    validation: AuthorValidation = validate_modules(*approval_runtime.declarations())
    if world.layout == "standard":
        resources = tuple(cast(SQLiteProvider, provider).resources.values())
    else:
        resources = _field_resources()
    gate = PendingClosureGate(
        closure,
        validation=validation,
        host=HostPreflight(
            StorageProfile.SQLITE,
            gate_database or world.database,
            resources,
            wiring.deployment().providers[0],
        ),
        active=COMPATIBILITY,
        row_revisions=lambda live: _row_revisions(base_provider),
    )
    resume = HostResumeToolset(
        ResumeContract(
            invoke,
            cast(ResumeProvider, resume_provider_obj),
            authority,
            approval_action="approve",
            revisions=(world.linked,),
            bindings={APPROVE_KEY: world.bound},
            closure_gate=gate,
        )
    )
    workflow = HostActionWorkflowToolset(HostBusinessToolset(read, invoke), resume)
    workflow.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    grants = registry.authorize(ticket, child=CHILD, channel=CHANNEL)

    store = SQLiteDurableLocatorStore(
        world.store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT
    )
    store.initialize()
    trust_store = ResolverTrustStore(world.trust_path)
    chosen_pin = pin_override or world.trusted_pin
    pins = None if omit_pin else _PinCatalog(chosen_pin)
    operation = None if omit_pin else chosen_pin.operation
    issuer_audience = RESOLVER_HOST if resolver_host == RESOLVER_HOST else RESOLVER_B_HOST
    issuer_credential = (
        ISSUER_CREDENTIAL if resolver_host == RESOLVER_HOST else ISSUER_CREDENTIAL + "-b"
    )
    resolver_credential = (
        RESOLVER_CREDENTIAL if resolver_host == RESOLVER_HOST else RESOLVER_B_CREDENTIAL
    )
    issuer = HostDurableLocatorIssuer(
        store,
        trust_store,
        namespace_id=NAMESPACE,
        issuer_credential=issuer_credential,
        host_namespace=HOST_NAMESPACE,
        lineage=LINEAGE,
        pin_reference=PIN_REFERENCE,
        operation=operation,
        pins=pins,  # type: ignore[arg-type]
        clock=lambda: NOW,
    )
    reader: object = (
        SQLiteExactReader(cast(SQLiteProvider, provider))
        if world.layout == "standard"
        else _FieldExactReader(cast(FieldMappedProvider, provider))
    )
    resolver = HostDurableLocatorResolver(
        DurableResolveContract(
            authority=budget_read_authority(),
            reader=cast(ExactRowReader, reader),
            keys=world.keys,
            resources=(DurableResolveResource(BUDGET_KEY, runtime.Budget, BUDGET_PROJECTION),),
            operation=operation,
            pins=pins,  # type: ignore[arg-type]
        ),
        store,
        trust_store,
        namespace_id=NAMESPACE,
        host_id=issuer_audience,
        resolver_credential=resolver_credential,
        host_namespace=HOST_NAMESPACE,
        pin_reference=PIN_REFERENCE,
        clock=lambda: NOW,
    )
    locator_issuer = BudgetLocatorIssuer(
        cast(SecureQueryProvider, provider),
        policy,
        ticket,
        world.keys,
        issuer,
        child=CHILD,
        channel=CHANNEL,
    )
    approver = DurableBudgetApprover(
        invoke,
        resolver,
        read,
        provider,
        policy,
        ticket,
        child=CHILD,
        channel=CHANNEL,
        linked=world.linked,
    )
    return Host(
        world=world,
        authority=authority,
        registry=registry,
        ticket=ticket,
        grants=grants,
        policy=policy,
        read=read,
        invoke=invoke,
        workflow=workflow,
        resolver=resolver,
        issuer=issuer,
        locator_issuer=locator_issuer,
        approver=approver,
        resume_provider=resume_provider_obj,
        closure=closure,
    )


def _claim(definition: DefinitionKey, action: str, permission: str) -> PermissionClaim:
    return PermissionClaim(definition.identity, action, permission)


def open_approver(host: Host) -> tuple[HostApprovalToolset, SessionGrantSet]:
    """Open a fresh approver session over the host's authority and files."""
    registry = SessionRegistry(host.authority)
    ticket = registry.open(
        LoginIdentity(APPROVER, 1),
        tenant=TENANT,
        child="finance-approver-child",
        channel="finance-approver-channel",
    )
    toolset = HostApprovalToolset(
        ApprovalContract(
            action=APPROVE_KEY,
            action_name="approve",
            provider=cast(ApprovalStore, host.resume_provider),
            scopes=(SCOPE,),
        )
    )
    toolset.bind(
        ticket,
        child="finance-approver-child",
        channel="finance-approver-channel",
        policy=HostPolicyAuthority(registry),
    )
    return toolset, registry.authorize(
        ticket, child="finance-approver-child", channel="finance-approver-channel"
    )


def approve_pending(host: Host, execution_id: str, *, subject: str = APPROVER) -> dict[str, object]:
    """Record the independent approver's decision for one waiting execution."""
    toolset, grants = open_approver(host)
    try:
        pending = _body(
            toolset.dispatch(
                HostToolCall(
                    "call-pending",
                    "toolu-pending",
                    PENDING_TOOL_NAME,
                    {"execution_id": execution_id},
                ),
                grants,
            )
        )
        fingerprint = pending["intent_fingerprint"]
        assert isinstance(fingerprint, str)
        decision = _body(
            toolset.dispatch(
                HostToolCall(
                    "call-decision",
                    "toolu-decision",
                    DECIDE_TOOL_NAME,
                    {
                        "execution_id": execution_id,
                        "intent_fingerprint": fingerprint,
                        "decision": "approve",
                        "reason": "budget confirmed",
                    },
                ),
                grants,
            )
        )
        assert decision["decision"] == "APPROVE"
        return decision
    finally:
        toolset.close()


def resume(host: Host, execution_id: str) -> ToolReply:
    """Resume one waiting execution through the requester's workflow tool."""
    return host.workflow.dispatch(
        HostToolCall(
            "call-resume", "toolu-resume", RESUME_TOOL_NAME, {"execution_id": execution_id}
        ),
        host.grants,
    )


def _body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False, reply.texts
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def body_or_none(reply: ToolReply) -> dict[str, object] | None:
    if reply.is_error:
        return None
    parsed: object = json.loads(reply.texts[0])
    return cast(dict[str, object], parsed) if isinstance(parsed, dict) else None


def set_settlement(world: World, amount: int | None) -> None:
    """Rewrite the order's settlement amount without touching its revision."""
    with closing(sqlite3.connect(world.database)) as connection:
        if world.layout == "standard":
            connection.execute(
                "UPDATE purchase_orders SET settlement_amount = ? WHERE tenant = ? AND id = 'PO-1'",
                (amount, TENANT),
            )
        else:
            connection.execute(
                "UPDATE po_doc SET po_settlement_minor = ? WHERE tenant_id = ? AND po_key = 'PO-1'",
                (amount, TENANT),
            )
        connection.commit()


def set_limit_ceiling(world: World, ceiling: int) -> None:
    """Advance the Finance limit exactly as its authorized writer would."""
    with closing(sqlite3.connect(world.database)) as connection:
        if world.layout == "standard":
            connection.execute(
                "UPDATE budget_limits SET ceiling = ?, version = version + 1 "
                "WHERE tenant = ? AND id = 'BL-1'",
                (ceiling, TENANT),
            )
        else:
            connection.execute(
                "UPDATE limit_doc SET ceiling_minor = ?, rev = rev + 1 "
                "WHERE tenant_id = ? AND limit_row_key = 'BL-1'",
                (ceiling, TENANT),
            )
        connection.commit()


def set_limit_budget_ref(world: World, budget_key: str) -> None:
    """Point the remapped limit source at another budget row."""
    with closing(sqlite3.connect(world.database)) as connection:
        if world.layout == "standard":
            connection.execute(
                "UPDATE budget_limits SET budget_key = ? WHERE tenant = ? AND id = 'BL-1'",
                (budget_key, TENANT),
            )
        else:
            connection.execute(
                "UPDATE limit_doc SET budget_ref = ? "
                "WHERE tenant_id = ? AND limit_row_key = 'BL-1'",
                (budget_key, TENANT),
            )
        connection.commit()


def observe(world: World) -> dict[str, object]:
    """Read the business rows and ledger through a fresh raw connection."""
    with closing(sqlite3.connect(f"file:{world.database}?mode=ro", uri=True)) as connection:
        if world.layout == "standard":
            order = connection.execute(
                "SELECT status, approved_amount, settlement_amount, version "
                "FROM purchase_orders WHERE tenant = ? AND id = 'PO-1'",
                (TENANT,),
            ).fetchone()
            budget = connection.execute(
                "SELECT ceiling, reserved, available_after_reservation, available_source_key, "
                "available_source_revision, available_source_ceiling_minor, "
                "available_reserved_after_minor, version FROM budgets "
                "WHERE tenant = ? AND id = 'B-1'",
                (TENANT,),
            ).fetchone()
            limit = connection.execute(
                "SELECT budget_key, ceiling, version FROM budget_limits "
                "WHERE tenant = ? AND id = 'BL-1'",
                (TENANT,),
            ).fetchone()
            ledger = connection.execute(
                "SELECT tenant, principal, action, request_key, status, "
                "action_version, execution_id, payload FROM request_ledger ORDER BY request_key"
            ).fetchall()
            other_tenant = connection.execute(
                "SELECT status, version FROM purchase_orders "
                "WHERE tenant = 'tenant-b' AND id = 'PO-1'"
            ).fetchone()
        else:
            order = connection.execute(
                "SELECT po_status, approved_amt, po_settlement_minor, rev "
                "FROM po_doc WHERE tenant_id = ? AND po_key = 'PO-1'",
                (TENANT,),
            ).fetchone()
            budget = connection.execute(
                "SELECT ceiling_minor, reserved_minor, avail_after_minor, avail_src_key, "
                "avail_src_rev, avail_ceiling_minor, avail_reserved_minor, rev "
                "FROM budget_doc WHERE tenant_id = ? AND budget_key = 'B-1'",
                (TENANT,),
            ).fetchone()
            limit = connection.execute(
                "SELECT budget_ref, ceiling_minor, rev FROM limit_doc "
                "WHERE tenant_id = ? AND limit_row_key = 'BL-1'",
                (TENANT,),
            ).fetchone()
            ledger = connection.execute(
                "SELECT tenant, principal, action, request_key, status, "
                "action_version, execution_id, payload FROM ledger_entry ORDER BY request_key"
            ).fetchall()
            other_tenant = connection.execute(
                "SELECT po_status, rev FROM po_doc WHERE tenant_id = 'tenant-b' AND po_key = 'PO-1'"
            ).fetchone()
    return {
        "order": order,
        "budget": budget,
        "limit": limit,
        "ledger": ledger,
        "other_tenant": other_tenant,
    }


def ledger_row(world: World, request_key: str = REQUEST_KEY) -> tuple[object, ...] | None:
    for row in cast(list[tuple[object, ...]], observe(world)["ledger"]):
        if row[3] == request_key:
            return row
    return None


def tamper_closure_blob(world: World, host: Host, request_key: str = REQUEST_KEY) -> None:
    """Corrupt the retained root wheel blob sealed for the waiting execution."""
    row = ledger_row(world, request_key)
    assert row is not None
    document = json.loads(str(row[7]))
    closure_document = cast(dict[str, object], json.loads(str(document.get("closure"))))
    root_document = cast(dict[str, object], json.loads(str(closure_document.get("root"))))
    blob = host.closure.blob_path(str(root_document["digest"]))
    with blob.open("ab") as stream:
        stream.write(b"tampered")
