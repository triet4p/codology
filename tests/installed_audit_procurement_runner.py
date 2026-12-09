"""Installed-candidate Procurement audit runner (staged; see common)."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import argparse
import decimal
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

from installed_audit_runner_common import (  # noqa: E402
    AUDIT_CHANNEL,
    AUDIT_CHILD,
    AUDITOR,
    AUDITOR_RO,
    AUDITOR_WRONG,
    BUSINESS_ONLY,
    PROC_SCOPE,
    PROC_TENANT,
    _body,
    _dispatch,
    _origin,
)

from codology.actions.audit import AuditFactReader, new_audit_fact  # noqa: E402
from codology.actions.engine import ActionResult, ScopedEngineProvider  # noqa: E402
from codology.adapters.sqlite.audit import SqliteAuditRecorder, recorder_for_provider  # noqa: E402
from codology.host.audit_export import (  # noqa: E402
    AUDIT_EXPORT_TOOL_NAME,
    AuditExportContract,
    HostAuditExportToolset,
)
from codology.host.audit_read import (  # noqa: E402
    AUDIT_READ_TOOL_NAME,
    AuditReadContract,
    HostAuditReadToolset,
)
from codology.host.authority.login import LoginIdentity  # noqa: E402
from codology.host.authority.policy import AUDIT_OPERATION, HostPolicyAuthority  # noqa: E402
from codology.host.authority.session import SessionRegistry  # noqa: E402
from codology.host.authority.store import AuthorityStore  # noqa: E402
from codology.model.snapshot import DefinitionKey  # noqa: E402
from codology.money import MinorMoney  # noqa: E402
from codology.read.query import Principal, ReadGrant, SecureQueryProvider, VersionedRef  # noqa: E402
from conformance.field_fixture import build_field_database, field_provider  # noqa: E402
from examples.atomic_approval import consumer as atomic_consumer  # noqa: E402
from examples.atomic_approval import wiring as atomic_wiring  # noqa: E402
from examples.atomic_approval.database import build_database as build_atomic_database  # noqa: E402
from examples.conditional_approval import consumer as conditional_consumer  # noqa: E402
from examples.conditional_approval import declarations as conditional_d  # noqa: E402
from examples.conditional_approval import wiring as conditional_wiring  # noqa: E402

# ---------------------------------------------------------------------------
# Procurement domain
# ---------------------------------------------------------------------------


def _proc_provision_auditors(work: Path, definition: DefinitionKey) -> Path:
    authority_path = work / "proc-audit-authority.sqlite3"
    if authority_path.is_file():
        return authority_path
    authority = AuthorityStore(authority_path)
    authority.initialize()
    authority.create_tenant(PROC_TENANT, "Tenant A", actor="operator")
    for subject in (AUDITOR, AUDITOR_RO, AUDITOR_WRONG, BUSINESS_ONLY):
        authority.create_account(
            subject, f"{subject}@example.test", actor="operator", credential_hash="local-test-hash"
        )
        authority.add_membership(subject, PROC_TENANT, actor="operator")
    authority.grant_permission(
        AUDITOR,
        PROC_TENANT,
        AUDIT_OPERATION,
        definition.identity,
        "read",
        PROC_SCOPE,
        actor="operator",
    )
    authority.grant_permission(
        AUDITOR,
        PROC_TENANT,
        AUDIT_OPERATION,
        definition.identity,
        "export",
        PROC_SCOPE,
        actor="operator",
    )
    authority.grant_permission(
        AUDITOR_RO,
        PROC_TENANT,
        AUDIT_OPERATION,
        definition.identity,
        "read",
        PROC_SCOPE,
        actor="operator",
    )
    authority.grant_permission(
        AUDITOR_WRONG,
        PROC_TENANT,
        AUDIT_OPERATION,
        definition.identity,
        "read",
        "team-2",
        actor="operator",
    )
    return authority_path


def _proc_audit_tools(
    work: Path,
    database: Path,
    definition: DefinitionKey,
    *,
    subject: str = AUDITOR,
    reader: AuditFactReader | None = None,
) -> tuple[HostAuditReadToolset, HostAuditExportToolset, object, HostPolicyAuthority]:
    authority_path = _proc_provision_auditors(work, definition)
    authority = AuthorityStore(authority_path)
    registry = SessionRegistry(authority)
    ticket = registry.open(
        LoginIdentity(subject, 1), tenant=PROC_TENANT, child=AUDIT_CHILD, channel=AUDIT_CHANNEL
    )
    grants = registry.authorize(ticket, child=AUDIT_CHILD, channel=AUDIT_CHANNEL)
    policy = HostPolicyAuthority(registry)
    recorder = SqliteAuditRecorder(database)
    read_contract = AuditReadContract(
        definition=definition,
        scopes=(PROC_SCOPE,),
        reader=reader if reader is not None else recorder,
        audit_recorder=recorder,
    )
    read_toolset = HostAuditReadToolset(read_contract)
    read_toolset.bind(ticket, child=AUDIT_CHILD, channel=AUDIT_CHANNEL, policy=policy)
    export_contract = AuditExportContract(
        definition=definition,
        scopes=(PROC_SCOPE,),
        reader=recorder,
        audit_recorder=recorder,
    )
    export_toolset = HostAuditExportToolset(export_contract)
    export_toolset.bind(ticket, child=AUDIT_CHILD, channel=AUDIT_CHANNEL, policy=policy)
    return read_toolset, export_toolset, grants, policy


def _atomic_refs(
    provider: SecureQueryProvider, principal: Principal
) -> tuple[
    VersionedRef[object], VersionedRef[object], VersionedRef[object], dict[DefinitionKey, ReadGrant]
]:
    grants = atomic_wiring.grants_for(principal)
    order = next(
        row
        for row in atomic_consumer.find_orders(provider, principal, grants).rows
        if row.key == "PO-1"
    )
    budget = atomic_consumer.find_budget(provider, principal, grants, "B-1")
    limit = atomic_consumer.find_budget_limit(provider, principal, grants, "B-1")
    return (
        cast(VersionedRef[object], order.as_ref()),
        cast(VersionedRef[object], budget.as_ref()),
        cast(VersionedRef[object], limit.as_ref()),
        grants,
    )


def _atomic_approve(
    provider: ScopedEngineProvider,
    principal: Principal,
    refs: tuple[VersionedRef[object], VersionedRef[object], VersionedRef[object]],
    grants: Mapping[DefinitionKey, ReadGrant],
    request_key: str,
) -> dict[str, object]:
    from codology.actions.engine import invoke

    result = invoke(
        linked=atomic_wiring.linked_graph(),
        action=atomic_wiring.APPROVE_KEY,
        bound=atomic_wiring.bound_approval(),
        provider=provider,
        principal=principal,
        grants=grants,
        parameters={
            "order": refs[0],
            "budget": refs[1],
            "limit": refs[2],
            "reason": "approved after budget check",
            "amount": MinorMoney.from_decimal(decimal.Decimal("40000"), "USD"),
        },
        request_key=request_key,
        audit=recorder_for_provider(provider),
    )
    return {
        "status": str(result.attempt.code),
        "execution_id": result.execution.execution_id if result.execution else None,
        "deduplicated": bool(result.execution.deduplicated) if result.execution else False,
    }


def _conditional_invoke(host: conditional_wiring.Host) -> ActionResult:
    order = conditional_consumer.typed_ref(
        host, conditional_wiring.ORDER_KEY, conditional_d.PurchaseOrder, "PO-1"
    )
    budget = conditional_consumer.typed_ref(
        host, conditional_wiring.BUDGET_KEY, conditional_d.Budget, "B-1"
    )
    return conditional_consumer.request_approval(
        host,
        order=cast(VersionedRef[conditional_d.PurchaseOrder], order),
        budget=cast(VersionedRef[conditional_d.Budget], budget),
        request_key=conditional_wiring.REQUEST_KEY,
        reason=conditional_wiring.REASON,
    )


def _procurement_vector(
    vector: str, layout: str, work: Path, options: dict[str, object]
) -> dict[str, object]:
    report: dict[str, object] = {"domain": "procurement", "layout": layout, "vector": vector}
    correlation = str(options.get("correlation", ""))
    if vector in (
        "audit_read_atomic",
        "audit_continuation_revoke_proc",
        "audit_export_happy_proc",
        "audit_export_readonly_proc",
    ):
        database = work / "atomic.sqlite3"
        subject = AUDITOR_RO if vector == "audit_export_readonly_proc" else AUDITOR
        read_toolset, export_toolset, grants, _policy = _proc_audit_tools(
            work, database, atomic_wiring.APPROVE_KEY, subject=subject
        )
        if vector == "audit_read_atomic":
            reply = _dispatch(
                read_toolset, AUDIT_READ_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="OK" if not reply.is_error else "REFUSED",
                reply_text=reply.texts[0] if reply.texts else "",
                body=_body(reply),
            )
        elif vector == "audit_export_happy_proc":
            reply = _dispatch(
                export_toolset, AUDIT_EXPORT_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="OK" if not reply.is_error else "REFUSED",
                reply_text=reply.texts[0] if reply.texts else "",
                body=_body(reply),
            )
        elif vector == "audit_export_readonly_proc":
            reply = _dispatch(
                export_toolset, AUDIT_EXPORT_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="REFUSED" if reply.is_error else "OK",
                text=reply.texts[0] if reply.texts else "",
            )
        else:
            recorder = SqliteAuditRecorder(database)
            for index in range(3):
                recorder.record_attempt(
                    new_audit_fact(
                        actor_ref="seed-actor",
                        tenant_id=PROC_TENANT,
                        scopes=(PROC_SCOPE,),
                        operation_kind="action_invoke",
                        definition=atomic_wiring.APPROVE_KEY,
                        decision_class="DENIED",
                        outcome_class="DENIED",
                        correlation_id=f"seed-proc-continuation-{index}",
                    )
                )
            page1 = _dispatch(
                read_toolset, AUDIT_READ_TOOL_NAME, {"limit": 1}, grants, "call-proc-page-1"
            )
            body1 = _body(page1)
            cursor = str(body1.get("next_cursor")) if body1 and body1.get("next_cursor") else ""
            authority_path = _proc_provision_auditors(work, atomic_wiring.APPROVE_KEY)
            AuthorityStore(authority_path).revoke_permission(
                AUDITOR,
                PROC_TENANT,
                AUDIT_OPERATION,
                atomic_wiring.APPROVE_KEY.identity,
                "read",
                PROC_SCOPE,
                actor="operator",
            )
            reply2 = _dispatch(
                read_toolset,
                AUDIT_READ_TOOL_NAME,
                {"cursor": cursor, "limit": 1},
                grants,
                "call-proc-page-2",
            )
            report.update(
                page1=body1,
                status="REFUSED" if reply2.is_error else "OK",
                text=reply2.texts[0] if reply2.texts else "",
            )
        return report
    if vector == "audit_read_conditional":
        database = work / "conditional.sqlite3"
        read_toolset, _, grants, _ = _proc_audit_tools(work, database, conditional_wiring.ROOT_KEY)
        reply = _dispatch(
            read_toolset, AUDIT_READ_TOOL_NAME, {"correlation_id": correlation}, grants
        )
        report.update(
            status="OK" if not reply.is_error else "REFUSED",
            reply_text=reply.texts[0] if reply.texts else "",
            body=_body(reply),
        )
        return report

    if layout == "field":
        database = build_field_database(work / "field.sqlite3")
        provider = field_provider(database)
        principal = atomic_wiring.alice()
        _refs_all = _atomic_refs(cast(SecureQueryProvider, provider), principal)
        refs_tuple, grants_map = _refs_all[:3], _refs_all[3]
        if vector == "field_fast_missing_permission":
            noperm = type(principal)(
                principal.identity,
                principal.tenant,
                frozenset(p for p in principal.permissions if "approve" not in p),
            )
            report.update(
                _atomic_approve(
                    cast(ScopedEngineProvider, provider),
                    noperm,
                    refs_tuple,
                    grants_map,
                    "audit-field-deny-1",
                )
            )
        else:
            report.update(
                _atomic_approve(
                    cast(ScopedEngineProvider, provider),
                    principal,
                    refs_tuple,
                    grants_map,
                    "audit-field-happy-1",
                )
            )
        report["database"] = str(database)
        return report

    if vector.startswith("approval_"):
        database = conditional_wiring.install(work / "conditional.sqlite3", amount=120_000)
        host = conditional_wiring.open_host(database)
        _proc_provision_auditors(work, conditional_wiring.ROOT_KEY)
        waiting = _conditional_invoke(host)
        assert waiting.execution is not None
        execution_id = waiting.execution.execution_id
        approval = waiting.execution.required_approval
        assert approval is not None
        report["execution_id"] = execution_id
        report["status"] = str(waiting.attempt.code)
        if vector == "approval_waiting_selfdeny":
            denied = conditional_consumer.decide(
                host, execution_id, approval, principal=host.requester
            )
            report["decide_status"] = str(denied.attempt.code)
        elif vector == "approval_happy_resume_replay":
            decided = conditional_consumer.decide(host, execution_id, approval)
            report["decide_status"] = str(decided.attempt.code)
            resumed = conditional_consumer.resume_execution(
                host, execution_id, approval.callback_key
            )
            report["resume_status"] = str(resumed.attempt.code)
            replayed = conditional_consumer.resume_execution(
                host, execution_id, approval.callback_key
            )
            report["replay_status"] = str(replayed.attempt.code)
        elif vector == "approval_resume_revoked":
            decided = conditional_consumer.decide(host, execution_id, approval)
            report["decide_status"] = str(decided.attempt.code)
            host.authority.revoked.add(approval.approval_id)
            resumed = conditional_consumer.resume_execution(
                host, execution_id, approval.callback_key
            )
            report["resume_status"] = str(resumed.attempt.code)
        return report

    database = build_atomic_database(work / "atomic.sqlite3")
    _proc_provision_auditors(work, atomic_wiring.APPROVE_KEY)
    provider = atomic_wiring.sqlite_provider(database)
    principal = atomic_wiring.alice()
    _refs_all = _atomic_refs(provider, principal)
    refs_tuple, grants_map = _refs_all[:3], _refs_all[3]
    if vector == "fast_happy_replay":
        first = _atomic_approve(provider, principal, refs_tuple, grants_map, "audit-fast-happy-1")
        replayed = _atomic_approve(
            provider, principal, refs_tuple, grants_map, "audit-fast-happy-1"
        )
        report.update(first)
        report["replay_status"] = replayed["status"]
        report["replay_deduplicated"] = replayed["deduplicated"]
    elif vector == "fast_missing_permission":
        noperm = type(principal)(
            principal.identity,
            principal.tenant,
            frozenset(p for p in principal.permissions if "approve" not in p),
        )
        report.update(
            _atomic_approve(provider, noperm, refs_tuple, grants_map, "audit-fast-deny-1")
        )
    elif vector == "fast_dependency_missing_grant":
        reduced = {k: v for k, v in grants_map.items() if k != atomic_wiring.BUDGET_KEY}
        report.update(_atomic_approve(provider, principal, refs_tuple, reduced, "audit-fast-dep-1"))
    elif vector == "fast_wrong_scope_grants":
        wrong = atomic_wiring.grants_for(principal, scopes=("team-2",))
        report.update(_atomic_approve(provider, principal, refs_tuple, wrong, "audit-fast-scope-1"))
    else:
        raise ValueError(f"unknown procurement vector {vector!r}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", required=True, choices=("procurement",))
    parser.add_argument("--vector", required=True)
    parser.add_argument("--layout", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--options", default="{}")
    args = parser.parse_args()
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    options = cast(dict[str, object], json.loads(args.options))
    report = _procurement_vector(args.vector, args.layout, work, options)
    report.update(_origin())
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
