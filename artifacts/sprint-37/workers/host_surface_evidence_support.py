"""Support for the S37-T03 host-surface evidence runner.

Provisions the T02 principals into the conditional-approval fixture authority
(real HostLogin passwords kept in memory by the runner), opens real sessions,
and wires the governed host toolsets: read/invoke/resume workflow, Function,
record/reconcile, approval (approver only) and the host-internal durable
Budget locator issuer/resolver/invoker. Toolset construction follows the
shipped acceptance wiring in ``examples.conditional_approval``.
"""

from __future__ import annotations

import hashlib
import inspect
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from codology.actions.ledger import EXECUTION_READ_PERMISSION
from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.adapters.sqlite.resume import ResumeSQLiteProvider
from codology.host.approval import ApprovalContract, HostApprovalToolset
from codology.host.authority.login import HostLogin, hash_credential
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.authority.store import AuthorityStore
from codology.host.business import HostReadToolset, ReadResource
from codology.host.invoke import HostBusinessToolset, HostInvokeToolset
from codology.host.read.durable_issuer import HostDurableLocatorIssuer
from codology.host.read.durable_resolver import (
    DurableResolveContract,
    DurableResolveResource,
    HostDurableLocatorResolver,
)
from codology.host.read.function import HostFunctionToolset
from codology.host.read.operation_pin import DependencyPin, OperationIdentity, TrustedOperationPin
from codology.host.records import HostRecordToolset, RecordContract
from codology.host.workflow import HostActionWorkflowToolset, HostResumeToolset, ResumeContract
from codology.read.query import OrderBy
from codology.adapters.sqlite.audit import recorder_for_provider as _recorder_for_provider
from codology.adapters.value_codec import FieldCodec, StorageProfile
from codology.declarations import Function, Module
from codology.host.read.authority import HostFunctionGrant, HostReadAuthority, HostReadResource
from codology.host.read.function import HostFunctionReadContract
from codology.host.read.function_call import FunctionContext, bind_function, bind_function_contract
from codology.model.linking import link
from codology.model.loading import ModuleDeclarations, load
from codology.model.snapshot import snapshot
from codology.model.value_types import LogicalType
from codology.read.function_read import FunctionReadProvider
from codology.read.typed_object import KeyEntry
from examples.conditional_approval import declarations as d
from examples.conditional_approval import wiring
from examples.conditional_approval.durable_budget import (
    ActionBudgetDurableInvoker,
    ActionBudgetLocatorIssuer,
    budget_read_authority,
)
from examples.conditional_approval.host_acceptance_support import (
    FUNCTION_KEY,
    ProviderProbe,
    _function_contract,
    _invoke_contract,
    make_fixture,
    make_raw_provider,
)

TENANT = wiring.TENANT if hasattr(wiring, "TENANT") else "tenant-a"
FOREIGN = "tenant-b"
SCOPE = "team-1"
OPERATOR = "s37-t03-operator"
ORDER_READ = "purchase_order.read"
BUDGET_READ = "budget.read"
APPROVAL_ACTION = "approve"
FUNCTION_PERMISSION = "procurement.finance_projection.invoke"

SUBJECTS: dict[str, tuple[str, str]] = {
    "app": ("app-inbox", TENANT),
    "automation": ("automation-reconciler", TENANT),
    "ai": ("ai-requester", TENANT),
    "approver": ("approver-reviewer", TENANT),
    "self": ("self-actor", TENANT),
    "foreign": ("t03-foreign-requester", FOREIGN),
}
REQUESTER_KEYS = ("app", "automation", "ai")


def binding(key: str, suffix: str = "") -> tuple[str, str]:
    base = SUBJECTS[key][0]
    return (f"s37t03-{base}{suffix}", f"s37t03-pipe-{base}{suffix}")


def _grant_function_reads(store: AuthorityStore, subject: str, tenant: str) -> None:
    store.grant_permission(
        subject, tenant, "function", FUNCTION_KEY.identity, "invoke", SCOPE, actor=OPERATOR
    )
    for definition, order_field, fields in (
        (d.ORDER, "status", ("status", "amount")),
        (d.BUDGET, "ceiling", ("ceiling", "reserved")),
    ):
        for operation, action in (
            ("projection", "projection"),
            ("order", "order"),
            ("order", order_field),
            ("cursor", "cursor"),
            ("predicate", "predicate"),
        ):
            store.grant_permission(
                subject, tenant, operation, definition, action, SCOPE, actor=OPERATOR
            )
        for field in fields:
            store.grant_permission(
                subject, tenant, "projection", definition, field, SCOPE, actor=OPERATOR
            )


def _grant_requester(store: AuthorityStore, subject: str, tenant: str) -> None:
    for operation, definition, action in (
        ("query", d.ORDER, "read"),
        ("query", d.BUDGET, "read"),
        ("invoke", d.ROOT, APPROVAL_ACTION),
        ("invoke", d.RESERVE, "reserve"),
        ("record", d.ROOT, APPROVAL_ACTION),
        ("write", d.ORDER, "status"),
        ("write", d.BUDGET, "reserved"),
    ):
        store.grant_permission(
            subject, tenant, operation, definition, action, SCOPE, actor=OPERATOR
        )
    _grant_function_reads(store, subject, tenant)


def provision_subjects(fixture: object, passwords: dict[str, str]) -> None:
    """Add the T02 principals (plus a self-actor) to the fixture authority."""
    store = AuthorityStore(fixture.authority_path)  # type: ignore[attr-defined]
    for key, (subject, tenant) in SUBJECTS.items():
        passwords[key] = "t03-" + key + "-runtime-secret-value"
        store.create_account(
            subject,
            subject + "@example.test",
            actor=OPERATOR,
            credential_hash=hash_credential(passwords[key]),
        )
        store.add_membership(subject, tenant, actor=OPERATOR)
    for key in REQUESTER_KEYS:
        subject, tenant = SUBJECTS[key]
        _grant_requester(store, subject, tenant)
    subject, tenant = SUBJECTS["self"]
    _grant_requester(store, subject, tenant)
    store.grant_permission(
        subject, tenant, "approval", d.ROOT, APPROVAL_ACTION, SCOPE, actor=OPERATOR
    )
    store.grant_role(subject, tenant, d.APPROVAL_ROLE, SCOPE, actor=OPERATOR)
    subject, tenant = SUBJECTS["approver"]
    store.grant_permission(
        subject, tenant, "approval", d.ROOT, APPROVAL_ACTION, SCOPE, actor=OPERATOR
    )
    store.grant_role(subject, tenant, d.APPROVAL_ROLE, SCOPE, actor=OPERATOR)
    subject, tenant = SUBJECTS["foreign"]
    _grant_requester(store, subject, tenant)


def order_only_resources() -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            wiring.ORDER_KEY,
            d.PurchaseOrder,
            (PermissionClaim(d.ORDER, "read", ORDER_READ),),
            (SCOPE,),
            ("status", "amount"),
            OrderBy("status"),
        ),
    )


def both_resources() -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            wiring.ORDER_KEY,
            d.PurchaseOrder,
            (PermissionClaim(d.ORDER, "read", ORDER_READ),),
            (SCOPE,),
            ("status", "amount"),
            OrderBy("status"),
        ),
        ReadResource(
            wiring.BUDGET_KEY,
            d.Budget,
            (PermissionClaim(d.BUDGET, "read", BUDGET_READ),),
            (SCOPE,),
            ("ceiling", "reserved"),
            OrderBy("ceiling"),
        ),
    )


@dataclass(slots=True)
class Bundle:
    key: str
    subject: str
    tenant: str
    child: str
    channel: str
    authority: AuthorityStore
    registry: object
    ticket: object
    policy: HostPolicyAuthority
    workflow: HostActionWorkflowToolset
    function: HostFunctionToolset
    record: HostRecordToolset
    invoke: HostInvokeToolset
    provider: ProviderProbe
    raw_provider: object
    resume_provider: ResumeSQLiteProvider

    def grants(self) -> object:
        return self.registry.authorize(  # type: ignore[attr-defined]
            self.ticket, child=self.child, channel=self.channel
        )

    def dispatch(self, call: object) -> object:
        return self.workflow.dispatch(call, self.grants())  # type: ignore[attr-defined]

    def close(self) -> None:
        self.workflow.close()
        self.function.close()
        self.record.close()


def _open_session(
    fixture: object, key: str, passwords: dict[str, str], suffix: str
) -> tuple[object, object, HostPolicyAuthority, object, str, str]:
    from codology.host.authority.session import SessionRegistry

    subject, tenant = SUBJECTS[key]
    store = AuthorityStore(fixture.authority_path)  # type: ignore[attr-defined]
    guard = Path(fixture.root) / "login-guard.sqlite3"  # type: ignore[attr-defined]
    login = HostLogin(store, guard)
    identity = login.login(subject + "@example.test", passwords[key])
    registry = SessionRegistry(store)
    child, channel = binding(key, suffix)
    ticket = registry.open(identity, tenant=tenant, child=child, channel=channel)
    return store, registry, HostPolicyAuthority(registry), ticket, child, channel


def make_requester_host(
    fixture: object,
    key: str,
    passwords: dict[str, str],
    *,
    suffix: str = "",
    default_next: bool = False,
    resources: tuple[ReadResource, ...] | None = None,
    resume_provider: ResumeSQLiteProvider | None = None,
    raw_provider: object | None = None,
) -> Bundle:
    store, registry, policy, ticket, child, channel = _open_session(fixture, key, passwords, suffix)
    raw = raw_provider if raw_provider is not None else make_raw_provider(fixture)  # type: ignore[arg-type]
    probe = ProviderProbe(raw)
    read = HostReadToolset(cast(object, probe), resources or order_only_resources())  # type: ignore[arg-type]
    graph = wiring.newer_default_graph() if default_next else wiring.current_graph()
    action_key = wiring.ROOT_NEXT_KEY if default_next else wiring.ROOT_KEY
    bound = wiring.bound_next(graph) if default_next else wiring.bound_root(graph)
    invoke = HostInvokeToolset(read, _invoke_contract(probe, action_key, graph, bound))
    business = HostBusinessToolset(read, invoke)
    pinned_graph = wiring.current_graph()
    newer_graph = wiring.newer_default_graph()
    revisions = (pinned_graph, newer_graph)
    bindings = {
        wiring.ROOT_KEY: wiring.bound_root(pinned_graph),
        wiring.ROOT_NEXT_KEY: wiring.bound_next(newer_graph),
    }
    resume_prov = resume_provider or ResumeSQLiteProvider(raw)  # type: ignore[arg-type]
    resume = HostResumeToolset(
        ResumeContract(
            invoke,
            resume_prov,
            store,  # type: ignore[arg-type]
            approval_action=APPROVAL_ACTION,
            revisions=revisions,
            bindings=bindings,
        )
    )
    workflow = HostActionWorkflowToolset(business, resume)
    workflow.bind(ticket, child=child, channel=channel, policy=policy)  # type: ignore[arg-type]
    function = HostFunctionToolset(_function_contract(probe))
    function.bind(ticket, child=child, channel=channel, policy=policy)  # type: ignore[arg-type]
    record = HostRecordToolset(
        RecordContract(
            action=action_key,
            provider=resume_prov,
            claim=PermissionClaim(d.ROOT, APPROVAL_ACTION, EXECUTION_READ_PERMISSION),
            scopes=(SCOPE,),
        )
    )
    record.bind(ticket, child=child, channel=channel, policy=policy)  # type: ignore[arg-type]
    subject, tenant = SUBJECTS[key]
    return Bundle(
        key,
        subject,
        tenant,
        child,
        channel,
        store,
        registry,
        ticket,
        policy,
        workflow,
        function,
        record,
        invoke,
        probe,
        raw,
        resume_prov,
    )


@dataclass(slots=True)
class ApproverBundle:
    key: str
    subject: str
    child: str
    channel: str
    registry: object
    ticket: object
    toolset: HostApprovalToolset

    def grants(self) -> object:
        return self.registry.authorize(self.ticket, child=self.child, channel=self.channel)  # type: ignore[attr-defined]

    def close(self) -> None:
        self.toolset.close()


def make_approver_host(
    fixture: object,
    key: str,
    passwords: dict[str, str],
    provider: ResumeSQLiteProvider,
    *,
    suffix: str = "",
) -> ApproverBundle:
    store, registry, policy, ticket, child, channel = _open_session(fixture, key, passwords, suffix)
    toolset = HostApprovalToolset(
        ApprovalContract(
            action=wiring.ROOT_KEY,
            action_name=APPROVAL_ACTION,
            provider=provider,
            scopes=(SCOPE,),
        )
    )
    toolset.bind(ticket, child=child, channel=channel, policy=policy)  # type: ignore[arg-type]
    return ApproverBundle(key, SUBJECTS[key][0], child, channel, registry, ticket, toolset)


# --- Durable Budget locator wiring (host-internal seam) ---

_NAMESPACE = "s37t03-budget-locators"
_ISSUER = "s37t03-issuer"
_AUDIENCE = "s37t03-resolver"
_ISSUER_CREDENTIAL = "s37t03-issuer-credential-0001"
_RESOLVER_CREDENTIAL = "s37t03-resolver-credential-0001"
_HOST_NAMESPACE = "s37t03-host"
_LINEAGE = "s37t03-conditional-approval"
_PIN_REFERENCE = "s37t03-action-budget-pin"
_TRUST_ROOT = b"s37t03 durable locator trust root 2026-12-11"
_NOW = 2_000_000_000.0


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _trusted_pin(version: str = "2.0.0") -> TrustedOperationPin:
    operation = OperationIdentity(d.ROOT, version, "Action")
    root_artifact = inspect.getsource(d.ApprovePurchaseOrder).encode("utf-8")
    artifact_digest = _digest(root_artifact)
    pins: list[DependencyPin] = []
    artifacts: list[tuple[str, str, bytes]] = []
    for declaration in (d.PurchaseOrder, d.Budget, d.ReserveBudget):
        content = inspect.getsource(declaration).encode("utf-8")
        digest = _digest(content)
        pins.append(DependencyPin(str(declaration.identity), str(declaration.version), digest))
        artifacts.append((str(declaration.identity), str(declaration.version), content))
    ordered = tuple(sorted(pins))
    ordered_artifacts = tuple(sorted(artifacts))
    manifest = json.dumps(
        {
            "format": "codology.operation-pin/1",
            "operation": {
                "identity": operation.identity,
                "version": operation.version,
                "kind": operation.kind,
            },
            "artifact_digest": artifact_digest,
            "dependencies": [
                {"identity": item.identity, "version": item.version, "digest": item.digest}
                for item in ordered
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
        artifact_bytes=root_artifact,
        artifact_digest=artifact_digest,
        dependencies=ordered,
        dependency_artifacts=ordered_artifacts,
    )


class _PinCatalog:
    def __init__(self, pin: TrustedOperationPin | None) -> None:
        self._pin = pin

    def find(self, reference: str) -> TrustedOperationPin | None:
        return self._pin if reference == _PIN_REFERENCE else None


@dataclass(slots=True)
class DurableEnv:
    issuer: ActionBudgetLocatorIssuer
    resolver: HostDurableLocatorResolver
    invoker: ActionBudgetDurableInvoker


def make_durable(
    fixture: object,
    bundle: Bundle,
    *,
    pin_version: str = "2.0.0",
    resolver_pin_version: str | None = None,
) -> DurableEnv:
    from codology.host.authority.keys import HostKeyRegistry

    root = Path(fixture.root)  # type: ignore[attr-defined]
    keys = HostKeyRegistry(bundle.raw_provider, (wiring.BUDGET_KEY,))  # type: ignore[arg-type]
    try:
        keys.issue(KeyEntry(wiring.BUDGET_KEY, TENANT, "B-1"))
    except Exception:
        pass
    store = SQLiteDurableLocatorStore(
        root / "durable-locators.sqlite3", namespace_id=_NAMESPACE, trust_root=_TRUST_ROOT
    )
    try:
        store.initialize()
    except Exception:
        pass
    trust = ResolverTrustStore(root / "resolver-trust.sqlite3")
    try:
        trust.initialize()
    except Exception:
        pass
    for host_id, role, credential in (
        (_ISSUER, "issuer", _ISSUER_CREDENTIAL),
        (_AUDIENCE, "resolver", _RESOLVER_CREDENTIAL),
    ):
        try:
            trust.enroll(
                host_id=host_id,
                role=role,
                namespace=_NAMESPACE,
                audience=_AUDIENCE,
                credential=credential,
                expires_at=_NOW + 100_000,
            )
        except Exception:
            pass
    operation = OperationIdentity(wiring.ROOT_KEY.identity, wiring.ROOT_KEY.version, "Action")
    catalog = _PinCatalog(_trusted_pin(pin_version))
    resolver_catalog = _PinCatalog(_trusted_pin(resolver_pin_version or pin_version))
    issuer_core = HostDurableLocatorIssuer(
        store,
        trust,
        namespace_id=_NAMESPACE,
        issuer_credential=_ISSUER_CREDENTIAL,
        host_namespace=_HOST_NAMESPACE,
        lineage=_LINEAGE,
        pin_reference=_PIN_REFERENCE,
        operation=operation,
        pins=catalog,  # type: ignore[arg-type]
        clock=lambda: _NOW,
    )
    issuer = ActionBudgetLocatorIssuer(
        bundle.raw_provider,  # type: ignore[arg-type]
        bundle.policy,
        bundle.ticket,  # type: ignore[arg-type]
        keys,
        issuer_core,
        child=bundle.child,
        channel=bundle.channel,
    )
    resolver = HostDurableLocatorResolver(
        DurableResolveContract(
            authority=budget_read_authority(),
            reader=SQLiteExactReader(bundle.raw_provider),  # type: ignore[arg-type]
            keys=keys,
            resources=(
                DurableResolveResource(wiring.BUDGET_KEY, d.Budget, ("ceiling", "reserved")),
            ),
            operation=operation,
            pins=resolver_catalog,
        ),
        store,
        trust,
        namespace_id=_NAMESPACE,
        host_id=_AUDIENCE,
        resolver_credential=_RESOLVER_CREDENTIAL,
        host_namespace=_HOST_NAMESPACE,
        pin_reference=_PIN_REFERENCE,
        clock=lambda: _NOW,
    )
    invoker = ActionBudgetDurableInvoker(
        bundle.invoke,
        resolver,
        bundle.policy,
        bundle.ticket,  # type: ignore[arg-type]
        child=bundle.child,
        channel=bundle.channel,
    )
    return DurableEnv(issuer, resolver, invoker)


def make_read_only_toolset(
    fixture: object,
    key: str,
    passwords: dict[str, str],
    *,
    suffix: str,
    resources: tuple[ReadResource, ...],
    raw_provider: object,
) -> tuple[HostReadToolset, object, object, str, str]:
    """Bind a standalone real HostReadToolset for projection-refusal cases."""
    _store, registry, policy, ticket, child, channel = _open_session(
        fixture, key, passwords, suffix
    )
    read = HostReadToolset(raw_provider, resources)  # type: ignore[arg-type]
    read.bind(ticket, child=child, channel=channel, policy=policy)  # type: ignore[arg-type]
    return read, registry, ticket, child, channel


class ThrowingProjection(Function):
    """Function whose handler always raises, for the handler-throws variant."""

    identity = FUNCTION_KEY.identity
    version = FUNCTION_KEY.version
    permission = FUNCTION_PERMISSION
    reads = (d.PurchaseOrder, d.Budget)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        raise RuntimeError("throwing projection handler")


class ThrowingProjectionModule(Module):
    identity = "s37t03.throwing_projection"
    version = "1.0.0"
    exports = (ThrowingProjection,)


def throwing_function_toolset(provider: object) -> HostFunctionToolset:
    """Real HostFunctionToolset over a handler that throws on every call."""
    graph = link(
        load(
            ModuleDeclarations(
                d.Procurement,
                (
                    d.PurchaseOrder,
                    d.ApprovePurchaseOrder,
                    d.OrderApprovedPayload,
                    d.NotifyWarehouse,
                ),
            ),
            ModuleDeclarations(d.Finance, (d.Budget, d.ReserveBudget)),
            ModuleDeclarations(ThrowingProjectionModule, (ThrowingProjection,)),
        )
    )
    published = snapshot(graph)
    bound = bind_function(published, FUNCTION_KEY)
    result_codec = FieldCodec(
        "result", LogicalType.INTEGER, lambda value: type(value) is int, True, False
    )
    contract = bind_function_contract(graph, bound, {}, result_codec, storage=StorageProfile.SQLITE)
    authority = HostReadAuthority(
        (
            HostReadResource(
                wiring.ORDER_KEY,
                ORDER_READ,
                (SCOPE,),
                frozenset({"projection", "predicate", "order", "cursor"}),
                {"projection": ("status", "amount"), "order": ("status",)},
            ),
            HostReadResource(
                wiring.BUDGET_KEY,
                BUDGET_READ,
                (SCOPE,),
                frozenset({"projection", "predicate", "order", "cursor"}),
                {"projection": ("ceiling", "reserved"), "order": ("ceiling",)},
            ),
        ),
        (),
        (HostFunctionGrant(FUNCTION_KEY, FUNCTION_PERMISSION, (SCOPE,)),),
    )
    read_contract = HostFunctionReadContract(
        published,
        graph,
        bound,
        contract,
        authority,
        cast(FunctionReadProvider, provider),
        audit_recorder=_recorder_for_provider(provider),  # type: ignore[arg-type]
    )
    return HostFunctionToolset(read_contract)


__all__ = [
    "FOREIGN",
    "SCOPE",
    "SUBJECTS",
    "TENANT",
    "Bundle",
    "DurableEnv",
    "both_resources",
    "make_approver_host",
    "make_durable",
    "make_fixture",
    "make_requester_host",
    "order_only_resources",
    "provision_subjects",
]
