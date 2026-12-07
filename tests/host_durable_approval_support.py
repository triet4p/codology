"""Live host toolsets and assertions for the durable approval dispatch lab.

Artifact staging, trusted inputs and the exact binding gate live in
``host_durable_approval_inputs``; this module opens one session over those
facts and drives the host-internal Budget dispatch seam.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

from host_durable_approval_inputs import (
    AMOUNT,
    BUDGET_READ,
    CHANNEL,
    CHILD,
    HOST_NAMESPACE,
    ISSUER,
    ISSUER_CREDENTIAL,
    LINEAGE,
    NAMESPACE,
    NOW,
    PIN_REFERENCE,
    REQUEST_KEY,
    RESOLVER,
    RESOLVER_CREDENTIAL,
    SCOPE,
    SUBJECT,
    TENANT,
    TRUST_ROOT,
    DispatchLab,
    DispatchRefused,
    _digest,
    build_lab,
    verify_binding,
)

from codology import OrderBy, query
from codology.actions.waiting import AwaitingExecution
from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.adapters.sqlite.resume import ResumeSQLiteProvider
from codology.host.approval import ApprovalContract, HostApprovalToolset
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.business import HostReadToolset, ReadResource
from codology.host.invoke import HostBusinessToolset, HostInvokeToolset, InvokeContract
from codology.host.pending_closure import PendingClosureStore
from codology.host.read.authority import HostReadAuthority, HostReadResource
from codology.host.read.durable_issuer import HostDurableLocatorIssuer
from codology.host.read.durable_resolver import (
    DurableResolveContract,
    DurableResolveResource,
    HostDurableLocatorResolver,
)
from codology.host.read.operation_pin import TrustedOperationPin, VerifiedOperationPin
from codology.host.rpc import ToolReply
from codology.host.workflow import (
    HostActionWorkflowToolset,
    HostResumeToolset,
    ResumeContract,
)
from codology.read.typed_object import KeyEntry
from examples.atomic_approval import wiring
from examples.conditional_approval.durable_budget import ActionBudgetDurableInvoker
from examples.procurement_finance import runtime


def _authority(root: Path, order_identity: str) -> AuthorityStore:
    path = root / "authority.sqlite3"
    authority = AuthorityStore(path)
    if path.is_file():
        return authority
    authority.initialize()
    authority.create_tenant(TENANT, "Tenant A", actor="operator")
    authority.create_tenant(wiring.TENANT_B, "Tenant B", actor="operator")
    for subject in (SUBJECT, "finance-approver"):
        authority.create_account(
            subject, subject + "@example.test", actor="operator", credential_hash="hash"
        )
        authority.add_membership(subject, TENANT, actor="operator")
    foreign = "tenant-b-requester"
    authority.create_account(
        foreign, foreign + "@example.test", actor="operator", credential_hash="hash"
    )
    authority.add_membership(foreign, wiring.TENANT_B, actor="operator")
    authority.grant_permission(
        "finance-approver",
        TENANT,
        "approval",
        wiring.APPROVE_KEY.identity,
        "approve",
        SCOPE,
        actor="operator",
    )
    authority.grant_role("finance-approver", TENANT, "finance_director", SCOPE, actor="operator")
    for operation, definition, action in (
        ("query", order_identity, "read"),
        ("query", wiring.BUDGET_KEY.identity, "read"),
        ("invoke", wiring.APPROVE_KEY.identity, "approve"),
        ("invoke", wiring.RESERVE_KEY.identity, "reserve"),
        ("write", order_identity, "status"),
        ("write", order_identity, "approved_amount"),
        ("write", wiring.BUDGET_KEY.identity, "reserved"),
        ("record", wiring.APPROVE_KEY.identity, "approve"),
    ):
        authority.grant_permission(
            SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
        )
    for definition in (order_identity, wiring.BUDGET_KEY.identity):
        for operation in ("projection", "order", "cursor", "predicate", "count"):
            authority.grant_permission(
                SUBJECT, TENANT, operation, definition, operation, SCOPE, actor="operator"
            )
    authority.grant_permission(
        SUBJECT, TENANT, "order", wiring.BUDGET_KEY.identity, "ceiling", SCOPE, actor="operator"
    )
    authority.grant_permission(
        SUBJECT, TENANT, "order", order_identity, "id", SCOPE, actor="operator"
    )
    for field in ("ceiling", "reserved"):
        authority.grant_permission(
            SUBJECT,
            TENANT,
            "projection",
            wiring.BUDGET_KEY.identity,
            field,
            SCOPE,
            actor="operator",
        )
    return authority


def _read_resources(lab: DispatchLab) -> tuple[ReadResource, ...]:
    order_key = lab.lab.order_key()
    return (
        ReadResource(
            order_key,
            lab.lab.order_type(),
            (PermissionClaim(order_key.identity, "read", wiring.READ_ORDER),),
            (SCOPE,),
            ("status", "approved_amount"),
            OrderBy("id"),
        ),
        ReadResource(
            wiring.BUDGET_KEY,
            runtime.Budget,
            (PermissionClaim(wiring.BUDGET_KEY.identity, "read", wiring.READ_BUDGET),),
            (SCOPE,),
            ("ceiling", "reserved"),
            OrderBy("id"),
        ),
    )


def _invoke_contract(lab: DispatchLab, seal: Callable[[AwaitingExecution], str]) -> InvokeContract:
    order_key = lab.lab.order_key()
    return InvokeContract(
        action=wiring.APPROVE_KEY,
        order=order_key,
        budget=wiring.BUDGET_KEY,
        linked=lab.lab.linked(),
        bound=lab.bound,
        provider=lab.provider,
        claims=(
            PermissionClaim(wiring.APPROVE_KEY.identity, "approve", wiring.APPROVE_PERMISSION),
            PermissionClaim(wiring.RESERVE_KEY.identity, "reserve", wiring.RESERVE_PERMISSION),
        ),
        read_claims={
            order_key: PermissionClaim(order_key.identity, "read", wiring.READ_ORDER),
            wiring.BUDGET_KEY: PermissionClaim(
                wiring.BUDGET_KEY.identity, "read", wiring.READ_BUDGET
            ),
        },
        write_claims={
            order_key: (
                PermissionClaim(order_key.identity, "status", "field.write"),
                PermissionClaim(order_key.identity, "approved_amount", "field.write"),
            ),
            wiring.BUDGET_KEY: (
                PermissionClaim(wiring.BUDGET_KEY.identity, "reserved", "field.write"),
            ),
        },
        record_claim=PermissionClaim(
            wiring.APPROVE_KEY.identity, "approve", wiring.EXECUTION_READ_PERMISSION
        ),
        scopes=(SCOPE,),
        currency="USD",
        seal_pending=seal,
    )


@dataclass(frozen=True, slots=True)
class DispatchHost:
    lab: DispatchLab
    workflow: HostActionWorkflowToolset
    grants: SessionGrantSet
    ticket: HostSession
    registry: SessionRegistry
    authority: AuthorityStore
    resolver: HostDurableLocatorResolver
    invoker: ActionBudgetDurableInvoker
    issuer: HostDurableLocatorIssuer
    store: SQLiteDurableLocatorStore
    policy: HostPolicyAuthority
    invoke: HostInvokeToolset
    approval: HostApprovalToolset
    keys: HostKeyRegistry


def open_host(
    lab: DispatchLab,
    *,
    pin: TrustedOperationPin | None = None,
    namespace: str = NAMESPACE,
    tenant: str = TENANT,
    wrong_audience: bool = False,
    external_verify: Callable[[VerifiedOperationPin], None] | None = None,
    trust_suffix: str = "main",
    omit_pin: bool = False,
    subject: str = SUBJECT,
) -> DispatchHost:
    """Open one live session over the staged candidate's real host toolsets."""
    authority = _authority(lab.root, lab.lab.order_key().identity)
    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(subject, 1), tenant=tenant, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    binder = PendingClosureStore(lab.closure_root).bind(
        trust=lab.trust, resolved=lab.resolved, installed=lab.installed
    )
    read = HostReadToolset(lab.provider, _read_resources(lab))
    invoke = HostInvokeToolset(read, _invoke_contract(lab, binder.seal))
    business = HostBusinessToolset(read, invoke)
    resume = HostResumeToolset(
        ResumeContract(
            invoke,
            ResumeSQLiteProvider(lab.provider),
            authority,
            approval_action="approve",
            revisions=(lab.lab.linked(),),
            bindings={wiring.APPROVE_KEY: lab.bound},
        )
    )
    workflow = HostActionWorkflowToolset(business, resume)
    workflow.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    grants = registry.authorize(ticket, child=CHILD, channel=CHANNEL)

    keys = HostKeyRegistry(lab.provider, (wiring.BUDGET_KEY,))
    keys.issue(KeyEntry(wiring.BUDGET_KEY, TENANT, "B-1"))
    store = SQLiteDurableLocatorStore(lab.store_path, namespace_id=namespace, trust_root=TRUST_ROOT)
    store.initialize()
    trust = ResolverTrustStore(lab.root / f"resolver-trust-{trust_suffix}.sqlite3")
    trust.initialize()
    trust.enroll(
        host_id=ISSUER,
        role="issuer",
        namespace=namespace,
        audience=RESOLVER,
        credential=ISSUER_CREDENTIAL,
        expires_at=NOW + 100,
    )
    audience = "wrong-audience" if wrong_audience else RESOLVER
    trust.enroll(
        host_id=RESOLVER,
        role="resolver",
        namespace=namespace,
        audience=audience,
        credential=RESOLVER_CREDENTIAL,
        expires_at=NOW + 100,
    )
    chosen = pin if pin is not None else lab.trusted_pin

    class _Catalog:
        def __init__(self, selected: TrustedOperationPin) -> None:
            self.selected = selected

        def find(self, reference: str) -> TrustedOperationPin | None:
            return self.selected if reference == lab.inputs.pin_reference else None

    pins = None if omit_pin else _Catalog(chosen)
    operation = None if omit_pin else lab.inputs.operation

    issuer = HostDurableLocatorIssuer(
        store,
        trust,
        namespace_id=namespace,
        issuer_credential=ISSUER_CREDENTIAL,
        host_namespace=HOST_NAMESPACE,
        lineage=LINEAGE,
        pin_reference=PIN_REFERENCE,
        operation=operation,
        pins=pins,  # type: ignore[arg-type]
        clock=lambda: NOW,
    )
    read_authority = HostReadAuthority(
        (
            HostReadResource(
                wiring.BUDGET_KEY,
                BUDGET_READ,
                (SCOPE,),
                frozenset({"projection", "order", "cursor", "predicate"}),
                {"projection": ("ceiling", "reserved"), "order": ("ceiling",)},
            ),
        ),
        (),
    )
    resolver = HostDurableLocatorResolver(
        DurableResolveContract(
            authority=read_authority,
            reader=SQLiteExactReader(lab.provider),
            keys=keys,
            resources=(
                DurableResolveResource(wiring.BUDGET_KEY, runtime.Budget, ("ceiling", "reserved")),
            ),
            operation=operation,
            pins=pins,  # type: ignore[arg-type]
        ),
        store,
        trust,
        namespace_id=namespace,
        host_id=audience,
        resolver_credential=RESOLVER_CREDENTIAL,
        host_namespace=HOST_NAMESPACE,
        pin_reference=PIN_REFERENCE,
        clock=lambda: NOW,
    )
    invoker = ActionBudgetDurableInvoker(
        invoke,
        resolver,
        policy,
        ticket,
        child=CHILD,
        channel=CHANNEL,
        budget_definition=wiring.BUDGET_KEY,
        external_verify=external_verify,
    )
    approval = HostApprovalToolset(
        ApprovalContract(
            action=wiring.APPROVE_KEY,
            action_name="approve",
            provider=ResumeSQLiteProvider(lab.provider),
            scopes=(SCOPE,),
        )
    )
    approval.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return DispatchHost(
        lab=lab,
        workflow=workflow,
        grants=grants,
        ticket=ticket,
        registry=registry,
        authority=authority,
        resolver=resolver,
        invoker=invoker,
        issuer=issuer,
        store=store,
        policy=policy,
        invoke=invoke,
        approval=approval,
        keys=keys,
    )


def issue_locator(host: DispatchHost, reference: str) -> str:
    """Issue one exact Budget locator through the authorized host read seam."""
    authority = host.resolver.authority.snapshot(
        host.policy,
        host.ticket,
        child=CHILD,
        channel=CHANNEL,
        declared={},
        boundary=PrincipalBoundary(host.policy),
    )
    grant = authority.read_grant(wiring.BUDGET_KEY)
    policy = authority.query_policy(wiring.BUDGET_KEY)
    principal = authority.principal((wiring.BUDGET_KEY,))
    if grant is None or policy is None or principal is None:
        raise DispatchRefused("no live Budget read authority")
    page = query(
        provider=host.lab.provider,
        principal=principal,
        grant=grant,
        from_=wiring.BUDGET_KEY,
        target=runtime.Budget,
        order=OrderBy("ceiling"),
        limit=1,
        count_requested=False,
        policy=policy,
    )
    if len(page.rows) != 1 or page.rows[0].key != "B-1":
        raise DispatchRefused("the authorized Budget row is absent")
    return host.issuer.issue(
        page.rows[0], authority, origin=host.issuer.bind_origin(), operation_ref=reference
    )


def invoke_dispatch(
    host: DispatchHost,
    locator: str,
    order_handle: str,
    *,
    amount: object = AMOUNT,
    reason: str = "finance review required",
    request_key: str = REQUEST_KEY,
) -> ToolReply:
    """Call the host-internal adapter; no Budget handle and no child tool."""
    return host.invoker.invoke(
        locator,
        order_handle,
        reason=reason,
        request_key=request_key,
        grants=host.grants,
        amount_minor=amount,
    )


def body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False, reply.texts
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def refused(reply: ToolReply, *canaries: str) -> None:
    assert reply.is_error is True
    assert reply.texts == ("invoke refused",)
    for canary in canaries:
        assert canary not in " ".join(reply.texts)


def order_handle(host: DispatchHost) -> str:
    from codology.host.business import QUERY_TOOL_NAME
    from codology.host.rpc import HostToolCall

    reply = host.workflow.dispatch(
        HostToolCall(
            "order-page",
            "toolu-order-page",
            QUERY_TOOL_NAME,
            {"definition": host.lab.lab.order_key().identity, "limit": 10, "count": True},
        ),
        host.grants,
    )
    rows = cast(list[dict[str, object]], body(reply)["rows"])
    row = next(item for item in rows if item.get("key") == "PO-1")
    handle = row["handle"]
    assert isinstance(handle, str)
    return handle


def ledger_rows(database: Path) -> tuple[tuple[object, ...], ...]:
    with sqlite3.connect(database) as connection:
        return tuple(
            connection.execute(
                "SELECT tenant, principal, action, request_key, status FROM request_ledger"
            ).fetchall()
        )


def observe(database: Path) -> dict[str, object]:
    with sqlite3.connect(database) as connection:
        return {
            "orders": tuple(
                connection.execute(
                    "SELECT id, tenant, scope, status, approved_amount, version "
                    "FROM purchase_orders ORDER BY id"
                ).fetchall()
            ),
            "budgets": tuple(
                connection.execute(
                    "SELECT id, tenant, scope, ceiling, reserved, version FROM budgets ORDER BY id"
                ).fetchall()
            ),
            "ledger": tuple(connection.execute("SELECT * FROM request_ledger").fetchall()),
            "decisions": tuple(connection.execute("SELECT * FROM approval_decisions").fetchall()),
            "audit": tuple(connection.execute("SELECT * FROM approval_audit").fetchall()),
        }


def _tampered_pin(lab: DispatchLab) -> TrustedOperationPin:
    """A byte-consistent pin whose source digest differs from the loaded graph."""
    original = lab.trusted_pin
    changed = original.artifact_bytes + b" changed\n"
    manifest = cast(dict[str, object], json.loads(original.manifest_bytes))
    manifest["artifact_digest"] = _digest(changed)
    manifest_bytes = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    return replace(
        original,
        artifact_bytes=changed,
        artifact_digest=_digest(changed),
        manifest_bytes=manifest_bytes,
        manifest_digest=_digest(manifest_bytes),
    )


def _swapped_pin(lab: DispatchLab) -> TrustedOperationPin:
    """A byte-consistent pin whose two dependency digests were exchanged."""
    original = lab.trusted_pin
    pins = list(original.dependencies)
    first, last = pins[0], pins[-1]
    swapped_deps = tuple(
        sorted(
            [
                replace(first, digest=last.digest),
                *pins[1:-1],
                replace(last, digest=first.digest),
            ]
        )
    )
    contents = {identity: content for identity, _, content in original.dependency_artifacts}
    swapped_artifacts = tuple(
        sorted(
            (
                item.identity,
                item.version,
                contents[
                    last.identity
                    if item.identity == first.identity
                    else first.identity
                    if item.identity == last.identity
                    else item.identity
                ],
            )
            for item in swapped_deps
        )
    )
    manifest = cast(dict[str, object], json.loads(original.manifest_bytes))
    manifest["dependencies"] = [
        {"identity": item.identity, "version": item.version, "digest": item.digest}
        for item in swapped_deps
    ]
    manifest_bytes = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    return replace(
        original,
        manifest_bytes=manifest_bytes,
        manifest_digest=_digest(manifest_bytes),
        dependencies=swapped_deps,
        dependency_artifacts=swapped_artifacts,
    )


__all__ = [
    "AMOUNT",
    "DispatchHost",
    "DispatchLab",
    "DispatchRefused",
    "ISSUER_CREDENTIAL",
    "NAMESPACE",
    "PIN_REFERENCE",
    "REQUEST_KEY",
    "RESOLVER_CREDENTIAL",
    "body",
    "build_lab",
    "invoke_dispatch",
    "issue_locator",
    "ledger_rows",
    "observe",
    "open_host",
    "order_handle",
    "refused",
    "verify_binding",
    "_tampered_pin",
    "_swapped_pin",
]
