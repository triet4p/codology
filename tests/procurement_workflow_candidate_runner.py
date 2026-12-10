"""Installed-candidate runner for the durable Procurement workflow.

This module is staged beside a byte-pinned application outside the checkout
and executed with the admitted candidate environment's interpreter, one
fresh process per phase. It imports no checkout test support module: every
host surface it drives is a real runtime module from the staged
application or the installed ``codology`` package. The opaque locator is
the only durable hand-off between processes; the parent transfers it (and
a waiting execution id) as plain strings. Expected business values are
computed nowhere here — the parent observer judges every row.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

from durable_workflow_field_ports import (  # noqa: E402
    FieldExactReader,
    FieldResumeProvider,
    HookResumeProvider,
    _FaultProvider,
    _park_at_race_barrier,
    field_resources,
)

import codology  # noqa: E402
from codology.actions.engine import ScopedEngineProvider  # noqa: E402
from codology.actions.ledger import LedgerProvider  # noqa: E402
from codology.actions.results import reconcile as reconcile_execution  # noqa: E402
from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore  # noqa: E402
from codology.adapters.sqlite.exact_read import SQLiteExactReader  # noqa: E402
from codology.adapters.sqlite.preflight import HostPreflight  # noqa: E402
from codology.adapters.sqlite.provider import SQLiteProvider  # noqa: E402
from codology.adapters.sqlite.resume import ResumeSQLiteProvider  # noqa: E402
from codology.adapters.value_codec import StorageProfile  # noqa: E402
from codology.artifacts.revision_resolution import (  # noqa: E402
    Compatibility,
)
from codology.host.approval import (  # noqa: E402
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
    ApprovalContract,
    ApprovalStore,
    HostApprovalToolset,
)
from codology.host.authority.login import LoginIdentity  # noqa: E402
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim  # noqa: E402
from codology.host.authority.resolver_trust import ResolverTrustStore  # noqa: E402
from codology.host.authority.session import (  # noqa: E402
    HostSession,
    SessionGrantSet,
    SessionRegistry,
)
from codology.host.authority.store import AuthorityStore  # noqa: E402
from codology.host.business import HostReadToolset, ResolvableProvider  # noqa: E402
from codology.host.invoke import HostBusinessToolset, HostInvokeToolset, InvokeContract  # noqa: E402
from codology.host.pending_closure import PendingClosureGate, PendingClosureStore  # noqa: E402
from codology.host.read.durable_issuer import HostDurableLocatorIssuer  # noqa: E402
from codology.host.read.durable_resolver import (  # noqa: E402
    DurableResolveContract,
    DurableResolveResource,
    HostDurableLocatorResolver,
)
from codology.host.rpc import HostToolCall, ToolReply  # noqa: E402
from codology.host.workflow import (  # noqa: E402
    RESUME_TOOL_NAME,
    HostActionWorkflowToolset,
    HostResumeToolset,
    ResumeContract,
)
from codology.model.snapshot import DefinitionKey  # noqa: E402
from codology.model.validation import validate_modules  # noqa: E402
from codology.read.exact_read import ExactRowReader  # noqa: E402
from codology.read.query import (  # noqa: E402
    Principal,
    SecureQueryProvider,
)
from conformance.fieldmap import FieldMappedProvider  # noqa: E402
from examples.atomic_approval import wiring  # noqa: E402
from examples.procurement_finance import approval_runtime, runtime  # noqa: E402
from examples.procurement_finance.durable_approval import (  # noqa: E402
    BUDGET_PROJECTION,
    BudgetLocatorIssuer,
    DurableBudgetApprover,
    budget_read_authority,
    limit_read_resource,
    order_read_resource,
)

NOW = 2_000_000_000.0


from durable_workflow_procurement_host import (  # noqa: E402
    _build_proc_world,
    _proc_authority,
    _proc_enroll,
    _proc_set_ceiling,
    _proc_set_limit_ref,
    _proc_set_settlement,
    _proc_trusted_pin,
    _ProcPinCatalog,
    _ProcWorld,
    _real_closure,
    _row_revisions,
)


def _origin() -> dict[str, object]:
    origin = Path(codology.__file__).resolve()
    inventory = sorted(
        (d.metadata["Name"].lower().replace("_", "-"), d.version)
        for d in importlib.metadata.distributions()
    )
    return {
        "pid": os.getpid(),
        "codology_origin": str(origin),
        "origin_in_site_packages": "site-packages" in origin.parts,
        "inventory": [list(item) for item in inventory],
    }


def _body(reply: ToolReply) -> dict[str, object] | None:
    if reply.is_error or not reply.texts:
        return None
    parsed: object = json.loads(reply.texts[0])
    return cast(dict[str, object], parsed) if isinstance(parsed, dict) else None


# ---------------------------------------------------------------------------
# Procurement domain
# ---------------------------------------------------------------------------

PROC_CHILD = "durable-budget-child"
PROC_CHANNEL = "durable-budget-channel"
PROC_SUBJECT = "procurement-requester"
PROC_APPROVER = "finance-approver"
PROC_TENANT = wiring.TENANT_A
PROC_SCOPE = wiring.SCOPE
PROC_NAMESPACE = "durable-budget-namespace"
PROC_HOST_NAMESPACE = "durable-budget-host"
PROC_LINEAGE = "durable-budget"
PROC_ISSUER_HOST = "budget-issuer"
PROC_RESOLVER_HOST = "budget-resolver"
PROC_RESOLVER_B_HOST = "budget-resolver-b"
PROC_ISSUER_CREDENTIAL = "issuer-credential-budget-0001"
PROC_RESOLVER_CREDENTIAL = "resolver-credential-budget-0001"
PROC_RESOLVER_B_CREDENTIAL = "resolver-credential-budget-b-01"
PROC_TRUST_ROOT = b"durable-budget-trust-root-2026-0000000000000"
PROC_PIN_REFERENCE = "durable-budget-pin"
PROC_REASON = "budget confirmed"
PROC_COMPATIBILITY = Compatibility(
    "mapping/durable-budget", "schema/durable-budget/1", "codec/minor-money"
)
APPROVE_KEY = approval_runtime.APPROVE_KEY
ORDER_KEY = approval_runtime.ORDER_KEY
BUDGET_KEY = approval_runtime.BUDGET_KEY
LIMIT_KEY = approval_runtime.LIMIT_KEY
RESERVE_KEY = approval_runtime.RESERVE_KEY


@dataclass(slots=True)
class _ProcHost:
    world: _ProcWorld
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


def _claim(definition: DefinitionKey, action: str, permission: str) -> PermissionClaim:
    return PermissionClaim(definition.identity, action, permission)


def _open_proc_host(
    world: _ProcWorld, config_path: Path, options: Mapping[str, object]
) -> _ProcHost:
    _proc_enroll(world)
    authority = _proc_authority(world.authority_path)
    registry = SessionRegistry(authority)
    ticket = registry.open(
        LoginIdentity(PROC_SUBJECT, 1), tenant=PROC_TENANT, child=PROC_CHILD, channel=PROC_CHANNEL
    )
    policy = HostPolicyAuthority(registry)
    provider = world.provider
    invoke_provider: object = provider
    fault_mode = options.get("commit_fault")
    if fault_mode:
        if not isinstance(provider, FieldMappedProvider):
            raise ValueError("commit faults are wired for the field layout only")
        invoke_provider = _FaultProvider(
            provider,
            str(fault_mode),
            world.root / "fault-barrier.json",
        )
    read = HostReadToolset(
        cast(ResolvableProvider, provider), (order_read_resource(), limit_read_resource())
    )
    closure = PendingClosureStore(world.closure_root)
    trust, resolved, installed = _real_closure(config_path)
    binder = closure.bind(trust=trust, resolved=resolved, installed=installed)
    contract = InvokeContract(
        action=APPROVE_KEY,
        order=ORDER_KEY,
        budget=BUDGET_KEY,
        limit=LIMIT_KEY,
        linked=world.linked,
        bound=world.bound,
        provider=cast(ScopedEngineProvider, invoke_provider),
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
            BUDGET_KEY: tuple(
                _claim(BUDGET_KEY, f, "field.write")
                for f in (
                    "reserved",
                    "available_after_reservation",
                    "available_source_key",
                    "available_source_revision",
                    "available_source_ceiling_minor",
                    "available_reserved_after_minor",
                )
            ),
        },
        record_claim=_claim(APPROVE_KEY, "approve", "execution.read"),
        scopes=(PROC_SCOPE,),
        currency="USD",
        seal_pending=binder.seal,
    )
    invoke = HostInvokeToolset(read, contract)
    fired: list[bool] = []

    def _revoke_once() -> None:
        if fired:
            return
        fired.append(True)
        authority.revoke_permission(
            PROC_SUBJECT,
            PROC_TENANT,
            "write",
            BUDGET_KEY.identity,
            "available_after_reservation",
            PROC_SCOPE,
            actor="operator",
        )

    hook = _revoke_once if options.get("resume_hook") == "revoke_derived_once" else None
    if world.layout == "standard":
        resume_provider_obj: ResumeSQLiteProvider = (
            HookResumeProvider(cast(SQLiteProvider, provider), hook)
            if hook is not None
            else ResumeSQLiteProvider(cast(SQLiteProvider, provider))
        )
        resources = tuple(cast(SQLiteProvider, provider).resources.values())
    else:
        resume_provider_obj = FieldResumeProvider(cast(FieldMappedProvider, provider))
        resources = field_resources()
    gate_database_value = options.get("gate_database")
    gate_database = Path(str(gate_database_value)) if gate_database_value else world.database
    gate = PendingClosureGate(
        closure,
        validation=validate_modules(*approval_runtime.declarations()),
        host=HostPreflight(
            StorageProfile.SQLITE, gate_database, resources, wiring.deployment().providers[0]
        ),
        active=PROC_COMPATIBILITY,
        row_revisions=lambda live: _row_revisions(provider),
    )
    resume = HostResumeToolset(
        ResumeContract(
            invoke,
            resume_provider_obj,
            authority,
            approval_action="approve",
            revisions=(world.linked,),
            bindings={APPROVE_KEY: world.bound},
            closure_gate=gate,
        )
    )
    workflow = HostActionWorkflowToolset(HostBusinessToolset(read, invoke), resume)
    workflow.bind(ticket, child=PROC_CHILD, channel=PROC_CHANNEL, policy=policy)
    grants = registry.authorize(ticket, child=PROC_CHILD, channel=PROC_CHANNEL)
    store = SQLiteDurableLocatorStore(
        world.store_path, namespace_id=PROC_NAMESPACE, trust_root=PROC_TRUST_ROOT
    )
    store.initialize()
    trust_store = ResolverTrustStore(world.trust_path)
    pin_mode = str(options.get("pin", "normal"))
    chosen_pin = _proc_trusted_pin(world.linked, wrong=pin_mode == "wrong")
    omit_pin = pin_mode == "missing"
    pins = None if omit_pin else _ProcPinCatalog(chosen_pin)
    operation = None if omit_pin else chosen_pin.operation
    resolver_name = str(options.get("resolver", "a"))
    if resolver_name == "b":
        resolver_host, resolver_cred, issuer_cred = (
            PROC_RESOLVER_B_HOST,
            PROC_RESOLVER_B_CREDENTIAL,
            PROC_ISSUER_CREDENTIAL + "-b",
        )
    elif resolver_name == "unenrolled":
        resolver_host, resolver_cred, issuer_cred = (
            PROC_RESOLVER_HOST,
            "never-enrolled-credential",
            PROC_ISSUER_CREDENTIAL,
        )
    else:
        resolver_host, resolver_cred, issuer_cred = (
            PROC_RESOLVER_HOST,
            PROC_RESOLVER_CREDENTIAL,
            PROC_ISSUER_CREDENTIAL,
        )
    issuer = HostDurableLocatorIssuer(
        store,
        trust_store,
        namespace_id=PROC_NAMESPACE,
        issuer_credential=issuer_cred,
        host_namespace=PROC_HOST_NAMESPACE,
        lineage=PROC_LINEAGE,
        pin_reference=PROC_PIN_REFERENCE,
        operation=operation,
        pins=pins,
        clock=lambda: NOW,
    )
    reader_obj: ExactRowReader = (
        SQLiteExactReader(cast(SQLiteProvider, provider))
        if world.layout == "standard"
        else FieldExactReader(cast(FieldMappedProvider, provider))
    )
    resolver = HostDurableLocatorResolver(
        DurableResolveContract(
            authority=budget_read_authority(),
            reader=reader_obj,
            keys=world.keys,
            resources=(DurableResolveResource(BUDGET_KEY, runtime.Budget, BUDGET_PROJECTION),),
            operation=operation,
            pins=pins,
        ),
        store,
        trust_store,
        namespace_id=PROC_NAMESPACE,
        host_id=resolver_host,
        resolver_credential=resolver_cred,
        host_namespace=PROC_HOST_NAMESPACE,
        pin_reference=PROC_PIN_REFERENCE,
        clock=lambda: NOW,
    )
    locator_issuer = BudgetLocatorIssuer(
        cast(SecureQueryProvider, provider),
        policy,
        ticket,
        world.keys,
        issuer,
        child=PROC_CHILD,
        channel=PROC_CHANNEL,
    )
    approver = DurableBudgetApprover(
        invoke,
        resolver,
        read,
        provider,
        policy,
        ticket,
        child=PROC_CHILD,
        channel=PROC_CHANNEL,
        linked=world.linked,
    )
    return _ProcHost(
        world,
        authority,
        registry,
        ticket,
        grants,
        policy,
        read,
        invoke,
        workflow,
        resolver,
        issuer,
        locator_issuer,
        approver,
        resume_provider_obj,
        closure,
    )


def _proc_decide(host: _ProcHost, execution_id: str, decision: str) -> dict[str, object]:
    registry = SessionRegistry(host.authority)
    ticket = registry.open(
        LoginIdentity(PROC_APPROVER, 1),
        tenant=PROC_TENANT,
        child="finance-approver-child",
        channel="finance-approver-channel",
    )
    toolset = HostApprovalToolset(
        ApprovalContract(
            action=APPROVE_KEY,
            action_name="approve",
            provider=cast(ApprovalStore, host.resume_provider),
            scopes=(PROC_SCOPE,),
        )
    )
    toolset.bind(
        ticket,
        child="finance-approver-child",
        channel="finance-approver-channel",
        policy=HostPolicyAuthority(registry),
    )
    grants = registry.authorize(
        ticket, child="finance-approver-child", channel="finance-approver-channel"
    )
    try:
        pending_reply = toolset.dispatch(
            HostToolCall(
                "call-pending", "toolu-pending", PENDING_TOOL_NAME, {"execution_id": execution_id}
            ),
            grants,
        )
        if pending_reply.is_error:
            return {"decide_error": True, "stage": "pending"}
        pending = _body(pending_reply) or {}
        fingerprint = pending.get("intent_fingerprint")
        decided = toolset.dispatch(
            HostToolCall(
                "call-decision",
                "toolu-decision",
                DECIDE_TOOL_NAME,
                {
                    "execution_id": execution_id,
                    "intent_fingerprint": fingerprint,
                    "decision": decision,
                    "reason": "budget confirmed",
                },
            ),
            grants,
        )
        body = _body(decided)
        return {
            "decide_error": decided.is_error,
            "decision": body.get("decision") if body else None,
        }
    finally:
        toolset.close()


def _proc_resume(host: _ProcHost, execution_id: str) -> dict[str, object]:
    reply = host.workflow.dispatch(
        HostToolCall(
            "call-resume", "toolu-resume", RESUME_TOOL_NAME, {"execution_id": execution_id}
        ),
        host.grants,
    )
    body = _body(reply)
    return {"is_error": reply.is_error, "body": body}


def _procurement_phase(
    phase: str,
    layout: str,
    work: Path,
    options: Mapping[str, object],
    locator: str | None,
    execution_id: str | None,
    config_path: Path,
) -> dict[str, object]:
    report: dict[str, object] = {"domain": "procurement", "layout": layout, "phase": phase}
    host: _ProcHost | None = None
    try:
        if phase == "seed_issue":
            world = _build_proc_world(work, layout, create=True)
            if "settlement" in options:
                settlement = options["settlement"]
                _proc_set_settlement(
                    world, None if settlement is None else int(cast(int, settlement))
                )
            if "ceiling" in options:
                _proc_set_ceiling(world, int(cast(int, options["ceiling"])))
            if options.get("limit_ref"):
                _proc_set_limit_ref(world, str(options["limit_ref"]))
            host = _open_proc_host(world, config_path, options)
            issued = host.locator_issuer.issue(str(options.get("operation_ref", "op-seed-1")))
            report.update(status="ISSUED", locator=issued)
            return report
        if phase == "issue":
            world = _build_proc_world(work, layout, create=False)
            host = _open_proc_host(world, config_path, options)
            issued = host.locator_issuer.issue(str(options.get("operation_ref", "op-issue-2")))
            report.update(status="ISSUED", locator=issued)
            return report
        if phase == "invoke":
            world = _build_proc_world(work, layout, create=False)
            host = _open_proc_host(world, config_path, options)
            if options.get("revoke_write") is True:
                host.authority.revoke_permission(
                    PROC_SUBJECT,
                    PROC_TENANT,
                    "write",
                    BUDGET_KEY.identity,
                    "reserved",
                    PROC_SCOPE,
                    actor="operator",
                )
                host.grants = host.registry.authorize(
                    host.ticket, child=PROC_CHILD, channel=PROC_CHANNEL
                )
            race_slot = _park_at_race_barrier(work, options)
            reply = host.approver.invoke(
                locator,
                "PO-1",
                reason=str(options.get("reason", PROC_REASON)),
                request_key=str(options.get("request_key", "fast-commit-1")),
                grants=host.grants,
            )
            body = _body(reply)
            report.update(
                status=(body or {}).get("status"),
                is_error=reply.is_error,
                execution_id=(body or {}).get("execution_id"),
                race_slot=race_slot,
                body=body,
            )
            return report
        if phase == "decide_resume":
            world = _build_proc_world(work, layout, create=False)
            host = _open_proc_host(world, config_path, options)
            assert execution_id is not None
            events: list[dict[str, object]] = []
            if options.get("regrant_derived") is True:
                host.authority.grant_permission(
                    PROC_SUBJECT,
                    PROC_TENANT,
                    "write",
                    BUDGET_KEY.identity,
                    "available_after_reservation",
                    PROC_SCOPE,
                    actor="operator",
                )
            if options.get("revoke_approver_first") is True:
                host.authority.revoke_permission(
                    PROC_APPROVER,
                    PROC_TENANT,
                    "approval",
                    APPROVE_KEY.identity,
                    "approve",
                    PROC_SCOPE,
                    actor="operator",
                )
                events.append(
                    {"revoked_approver_decide": _proc_decide(host, execution_id, "approve")}
                )
                host.authority.grant_permission(
                    PROC_APPROVER,
                    PROC_TENANT,
                    "approval",
                    APPROVE_KEY.identity,
                    "approve",
                    PROC_SCOPE,
                    actor="operator",
                )
                if options.get("stop_after_revoked_decide") is True:
                    report["events"] = events
                    return report
            decision = str(options.get("decision", "approve"))
            if decision != "none":
                events.append({"decide": _proc_decide(host, execution_id, decision)})
            first = _proc_resume(host, execution_id)
            events.append({"resume": first})
            first_body = cast(dict[str, object], first.get("body") or {})
            if first_body.get("status") == "DENIED" and options.get("regrant_after_deny") is True:
                host.authority.grant_permission(
                    PROC_SUBJECT,
                    PROC_TENANT,
                    "write",
                    BUDGET_KEY.identity,
                    "available_after_reservation",
                    PROC_SCOPE,
                    actor="operator",
                )
                events.append({"resume_after_regrant": _proc_resume(host, execution_id)})
            elif (
                first_body.get("status") == "AWAITING_APPROVAL"
                and options.get("second_cycle") is True
            ):
                events.append({"decide2": _proc_decide(host, execution_id, "approve")})
                events.append({"resume2": _proc_resume(host, execution_id)})
            if options.get("resume_replay") is True:
                events.append({"resume_replay": _proc_resume(host, execution_id)})
            report["events"] = events
            return report
        if phase == "reconcile":
            world = _build_proc_world(work, layout, create=False)
            host = _open_proc_host(world, config_path, options)
            request_key = str(options.get("request_key", ""))
            if options.get("revoke_record_first") is True:
                host.authority.revoke_permission(
                    PROC_SUBJECT,
                    PROC_TENANT,
                    "record",
                    APPROVE_KEY.identity,
                    "approve",
                    PROC_SCOPE,
                    actor="operator",
                )
                host.grants = host.registry.authorize(
                    host.ticket, child=PROC_CHILD, channel=PROC_CHANNEL
                )
            record_present = any(
                grant.operation == "record"
                and grant.definition == APPROVE_KEY.identity
                and grant.action == "approve"
                and grant.scope == PROC_SCOPE
                for grant in host.grants.permissions
            )
            if not record_present:
                report.update(status="DENIED", record_grant_present=False, request_key=request_key)
                return report
            principal_tenant = str(options.get("principal_tenant", PROC_TENANT))
            principal = Principal(
                identity=PROC_SUBJECT,
                tenant=principal_tenant,
                permissions=frozenset({"execution.read"}),
            )
            result = reconcile_execution(
                provider=cast(LedgerProvider, world.provider),
                principal=principal,
                action=APPROVE_KEY,
                request_key=request_key,
            )
            report.update(
                status=result.attempt.code,
                record_grant_present=True,
                principal_tenant=principal_tenant,
                request_key=request_key,
                execution_id=result.execution.execution_id if result.execution else None,
                deduplicated=result.execution.deduplicated if result.execution else None,
            )
            return report
        raise ValueError(f"unknown procurement phase {phase!r}")
    finally:
        if host is not None:
            host.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", required=True, choices=("procurement",))
    parser.add_argument("--phase", required=True)
    parser.add_argument("--layout", required=True, choices=("standard", "field"))
    parser.add_argument("--work", required=True)
    parser.add_argument("--options", default="{}")
    parser.add_argument("--locator", default="")
    parser.add_argument("--execution-id", default="")
    parser.add_argument("--candidate-config", default="")
    parser.add_argument("--locator-for-wrong-type", default="")
    args = parser.parse_args()
    options = cast(dict[str, object], json.loads(args.options))
    report = _procurement_phase(
        args.phase,
        args.layout,
        Path(args.work),
        options,
        args.locator or None,
        args.execution_id or None,
        Path(args.candidate_config),
    )
    report.update(_origin())
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
