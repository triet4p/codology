"""Installed-candidate Library audit runner (staged; see common)."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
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
    _body,
    _CountingProvider,
    _dispatch,
    _DownReader,
    _origin,
)
from key_lifecycle_support import lifecycle_registry  # noqa: E402
from library_workflow_candidate_runner import (  # noqa: E402
    LIBRARIAN,
    LIBRARY_SCOPE,
    LIBRARY_TENANT,
    _build_lib_world,
    _lib_create_draft,
    _lib_lend,
    _lib_loan_ref,
    _LibWorld,  # noqa: E402
)

from codology.actions.audit import AuditFactReader, new_audit_fact  # noqa: E402
from codology.adapters.sqlite.audit import SqliteAuditRecorder  # noqa: E402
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
from codology.host.authority.policy import AUDIT_OPERATION  # noqa: E402
from codology.host.authority.principal import PrincipalBoundary  # noqa: E402
from codology.host.read.function import FUNCTION_TOOL_NAME, HostFunctionToolset  # noqa: E402
from codology.host.rpc import HostToolCall  # noqa: E402
from codology.model.snapshot import DefinitionKey  # noqa: E402
from examples.governed_read import model as library_model  # noqa: E402
from examples.governed_read import wiring as library_wiring  # noqa: E402
from examples.governed_read.loan_returning import LoanReturnRefused, return_loan  # noqa: E402

# ---------------------------------------------------------------------------
# Library domain
# ---------------------------------------------------------------------------


def _lib_return(
    world: _LibWorld,
    *,
    ticket_kind: str = "librarian",
    scopes: tuple[str, ...] = (LIBRARY_SCOPE,),
    request_key: str = "audit-return-1",
) -> dict[str, object]:
    ticket, grants = (
        (world.creator_ticket, world.creator_grants)
        if ticket_kind == "creator"
        else (world.ticket, world.grants)
    )
    try:
        result = return_loan(
            boundary=PrincipalBoundary(world.host.policy),
            ticket=ticket,
            child="guide-librarian-child",
            channel="guide-librarian-channel",
            grants=grants,
            linked=library_model.LIBRARY.declarations,
            provider=world.raw,
            registry=lifecycle_registry(world.host.key_registry),
            proof=world.proof,
            loan_ref=_lib_loan_ref(world),
            request_key=request_key,
            scopes=scopes,
        )
        execution_id = result.execution.execution_id if result.execution else None
        return {"status": str(result.attempt.code), "execution_id": execution_id}
    except LoanReturnRefused:
        return {"status": "REFUSED", "execution_id": None}


def _lib_provision_auditors(world: _LibWorld) -> None:
    authority = world.host.authority
    for subject in (AUDITOR, AUDITOR_RO, AUDITOR_WRONG, BUSINESS_ONLY):
        authority.create_account(
            subject, f"{subject}@example.test", actor="operator", credential_hash="local-test-hash"
        )
        authority.add_membership(subject, LIBRARY_TENANT, actor="operator")
    for definition in (library_model.RETURN, library_model.SUMMARY):
        authority.grant_permission(
            AUDITOR,
            LIBRARY_TENANT,
            AUDIT_OPERATION,
            definition.identity,
            "read",
            LIBRARY_SCOPE,
            actor="operator",
        )
        authority.grant_permission(
            AUDITOR,
            LIBRARY_TENANT,
            AUDIT_OPERATION,
            definition.identity,
            "export",
            LIBRARY_SCOPE,
            actor="operator",
        )
        authority.grant_permission(
            AUDITOR_RO,
            LIBRARY_TENANT,
            AUDIT_OPERATION,
            definition.identity,
            "read",
            LIBRARY_SCOPE,
            actor="operator",
        )
        authority.grant_permission(
            AUDITOR_WRONG,
            LIBRARY_TENANT,
            AUDIT_OPERATION,
            definition.identity,
            "read",
            "scope-other",
            actor="operator",
        )
    for operation, action in (("invoke", "return"), ("query", "read")):
        authority.grant_permission(
            BUSINESS_ONLY,
            LIBRARY_TENANT,
            operation,
            library_model.RETURN.identity,
            action,
            LIBRARY_SCOPE,
            actor="operator",
        )


def _lib_audit_sessions(world: _LibWorld) -> dict[str, tuple[object, object]]:
    sessions: dict[str, tuple[object, object]] = {}
    for subject in (AUDITOR, AUDITOR_RO, AUDITOR_WRONG, BUSINESS_ONLY):
        ticket = world.host.registry.open(
            LoginIdentity(subject, 1),
            tenant=LIBRARY_TENANT,
            child=AUDIT_CHILD,
            channel=AUDIT_CHANNEL,
        )
        grants = world.host.registry.authorize(ticket, child=AUDIT_CHILD, channel=AUDIT_CHANNEL)
        sessions[subject] = (ticket, grants)
    return sessions


def _lib_read_toolset(
    world: _LibWorld,
    definition: DefinitionKey,
    *,
    subject: str = AUDITOR,
    reader: AuditFactReader | None = None,
) -> tuple[HostAuditReadToolset, object]:
    ticket, grants = _lib_audit_sessions(world)[subject]
    recorder = SqliteAuditRecorder(world.host.database)
    contract = AuditReadContract(
        definition=definition,
        scopes=(LIBRARY_SCOPE,),
        reader=reader if reader is not None else recorder,
        audit_recorder=recorder,
    )
    toolset = HostAuditReadToolset(contract)
    toolset.bind(ticket, child=AUDIT_CHILD, channel=AUDIT_CHANNEL, policy=world.host.policy)  # type: ignore[arg-type]
    return toolset, grants


def _lib_export_toolset(
    world: _LibWorld, definition: DefinitionKey, *, subject: str = AUDITOR
) -> tuple[HostAuditExportToolset, object]:
    ticket, grants = _lib_audit_sessions(world)[subject]
    recorder = SqliteAuditRecorder(world.host.database)
    contract = AuditExportContract(
        definition=definition,
        scopes=(LIBRARY_SCOPE,),
        reader=recorder,
        audit_recorder=recorder,
    )
    toolset = HostAuditExportToolset(contract)
    toolset.bind(ticket, child=AUDIT_CHILD, channel=AUDIT_CHANNEL, policy=world.host.policy)  # type: ignore[arg-type]
    return toolset, grants


def _library_vector(
    vector: str, layout: str, work: Path, options: dict[str, object]
) -> dict[str, object]:
    report: dict[str, object] = {"domain": "library", "layout": layout, "vector": vector}
    build_layout = "standard" if layout == "standard" else "field"
    audit_vectors = {
        "audit_read_return",
        "audit_read_function",
        "audit_business_only",
        "audit_wrong_scope_auditor",
        "audit_continuation_revoke",
        "audit_malformed_cursor",
        "audit_self_declared",
        "audit_export_happy",
        "audit_export_readonly",
        "audit_unavailable",
        "audit_corrupt",
        "audit_missing_correlation",
    }
    if vector in audit_vectors:
        world = _build_lib_world(work, build_layout, create=False)
        correlation = str(options.get("correlation", ""))
        if vector == "audit_read_return":
            toolset, grants = _lib_read_toolset(world, library_model.RETURN)
            reply = _dispatch(
                toolset, AUDIT_READ_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="OK" if not reply.is_error else "REFUSED",
                reply_text=reply.texts[0] if reply.texts else "",
                body=_body(reply),
            )
        elif vector == "audit_read_function":
            toolset, grants = _lib_read_toolset(world, library_model.SUMMARY)
            reply = _dispatch(
                toolset, AUDIT_READ_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="OK" if not reply.is_error else "REFUSED",
                reply_text=reply.texts[0] if reply.texts else "",
                body=_body(reply),
            )
        elif vector == "audit_business_only":
            toolset, grants = _lib_read_toolset(world, library_model.RETURN, subject=BUSINESS_ONLY)
            reply = _dispatch(
                toolset, AUDIT_READ_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="REFUSED" if reply.is_error else "OK",
                text=reply.texts[0] if reply.texts else "",
            )
        elif vector == "audit_wrong_scope_auditor":
            toolset, grants = _lib_read_toolset(world, library_model.RETURN, subject=AUDITOR_WRONG)
            reply = _dispatch(
                toolset, AUDIT_READ_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="REFUSED" if reply.is_error else "OK",
                text=reply.texts[0] if reply.texts else "",
            )
        elif vector in ("audit_continuation_revoke", "audit_malformed_cursor"):
            recorder = SqliteAuditRecorder(world.host.database)
            for index in range(3):
                recorder.record_attempt(
                    new_audit_fact(
                        actor_ref="seed-actor",
                        tenant_id=LIBRARY_TENANT,
                        scopes=(LIBRARY_SCOPE,),
                        operation_kind="action_invoke",
                        definition=library_model.RETURN,
                        decision_class="DENIED",
                        outcome_class="DENIED",
                        correlation_id=f"seed-continuation-{index}",
                    )
                )
            toolset, grants = _lib_read_toolset(world, library_model.RETURN)
            page1 = _dispatch(toolset, AUDIT_READ_TOOL_NAME, {"limit": 1}, grants, "call-page-1")
            body1 = _body(page1)
            cursor = str(body1.get("next_cursor")) if body1 and body1.get("next_cursor") else ""
            if vector == "audit_malformed_cursor":
                tampered = cursor[:-2] + "xx" if len(cursor) > 2 else "tampered"
                reply2 = _dispatch(
                    toolset,
                    AUDIT_READ_TOOL_NAME,
                    {"cursor": tampered, "limit": 1},
                    grants,
                    "call-page-2",
                )
                report.update(
                    page1=body1,
                    status="REFUSED" if reply2.is_error else "OK",
                    text=reply2.texts[0] if reply2.texts else "",
                )
            else:
                world.host.authority.revoke_permission(
                    AUDITOR,
                    LIBRARY_TENANT,
                    AUDIT_OPERATION,
                    library_model.RETURN.identity,
                    "read",
                    LIBRARY_SCOPE,
                    actor="operator",
                )
                reply2 = _dispatch(
                    toolset,
                    AUDIT_READ_TOOL_NAME,
                    {"cursor": cursor, "limit": 1},
                    grants,
                    "call-page-2",
                )
                report.update(
                    page1=body1,
                    status="REFUSED" if reply2.is_error else "OK",
                    text=reply2.texts[0] if reply2.texts else "",
                )
        elif vector == "audit_self_declared":
            toolset, grants = _lib_read_toolset(world, library_model.RETURN)
            reply = _dispatch(
                toolset,
                AUDIT_READ_TOOL_NAME,
                {"correlation_id": correlation, "tenant_id": "tenant-other"},
                grants,
            )
            report.update(
                status="REFUSED" if reply.is_error else "OK",
                text=reply.texts[0] if reply.texts else "",
            )
        elif vector == "audit_export_happy":
            toolset, grants = _lib_export_toolset(world, library_model.RETURN)
            reply = _dispatch(
                toolset, AUDIT_EXPORT_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="OK" if not reply.is_error else "REFUSED",
                reply_text=reply.texts[0] if reply.texts else "",
                body=_body(reply),
            )
        elif vector == "audit_export_readonly":
            toolset, grants = _lib_export_toolset(world, library_model.RETURN, subject=AUDITOR_RO)
            reply = _dispatch(
                toolset, AUDIT_EXPORT_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="REFUSED" if reply.is_error else "OK",
                text=reply.texts[0] if reply.texts else "",
            )
        elif vector == "audit_unavailable":
            toolset, grants = _lib_read_toolset(world, library_model.RETURN, reader=_DownReader())
            reply = _dispatch(
                toolset, AUDIT_READ_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="REFUSED" if reply.is_error else "OK",
                text=reply.texts[0] if reply.texts else "",
            )
        elif vector == "audit_corrupt":
            with closing(sqlite3.connect(world.host.database)) as connection:
                connection.execute(
                    "UPDATE business_audit SET changes_json = ? WHERE correlation_id = ?",
                    ('{"broken"', correlation),
                )
                connection.commit()
            toolset, grants = _lib_read_toolset(world, library_model.RETURN)
            reply = _dispatch(
                toolset, AUDIT_READ_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="OK" if not reply.is_error else "REFUSED",
                reply_text=reply.texts[0] if reply.texts else "",
                body=_body(reply),
            )
        elif vector == "audit_missing_correlation":
            toolset, grants = _lib_read_toolset(world, library_model.RETURN)
            reply = _dispatch(
                toolset, AUDIT_READ_TOOL_NAME, {"correlation_id": correlation}, grants
            )
            report.update(
                status="OK" if not reply.is_error else "REFUSED",
                reply_text=reply.texts[0] if reply.texts else "",
                body=_body(reply),
            )
        return report

    world = _build_lib_world(work, build_layout, create=True)
    _lib_provision_auditors(world)
    _lib_create_draft(world)
    _lib_lend(world)
    if vector in ("function_happy", "function_missing_invoke", "function_dependency_denied"):
        if vector == "function_missing_invoke":
            world.host.authority.revoke_permission(
                library_wiring.SUBJECT,
                LIBRARY_TENANT,
                "function",
                library_model.SUMMARY.identity,
                "invoke",
                LIBRARY_SCOPE,
                actor="operator",
            )
        if vector == "function_dependency_denied":
            world.host.authority.revoke_permission(
                library_wiring.SUBJECT,
                LIBRARY_TENANT,
                "query",
                library_model.BOOK.identity,
                "read",
                LIBRARY_SCOPE,
                actor="operator",
            )
        original = world.host.function_tools._contract  # type: ignore[attr-defined]
        counter = _CountingProvider(original.provider)
        counting_contract = replace(original, provider=counter)
        toolset = HostFunctionToolset(counting_contract)
        toolset.bind(
            world.host.session,
            child=library_wiring.CHILD,
            channel=library_wiring.CHANNEL,
            policy=world.host.policy,
        )
        reply = toolset.dispatch(
            HostToolCall("call-fn-1", "toolu-fn-1", FUNCTION_TOOL_NAME, {"arguments": {}}),
            world.host.grants,
        )
        body = _body(reply)
        report.update(
            status="OK" if not reply.is_error else "REFUSED",
            text=reply.texts[0] if reply.texts else "",
            provider_calls=counter.calls,
            call_id=(body.get("call_id") if body else None),
            result=(body.get("result") if body else None),
        )
        return report
    if vector == "action_happy":
        report.update(_lib_return(world, request_key="audit-return-happy-1"))
        return report
    if vector == "action_replay":
        ref = _lib_loan_ref(world)

        def _return_with_ref(request_key: str) -> dict[str, object]:
            try:
                result = return_loan(
                    boundary=PrincipalBoundary(world.host.policy),
                    ticket=world.ticket,
                    child="guide-librarian-child",
                    channel="guide-librarian-channel",
                    grants=world.grants,
                    linked=library_model.LIBRARY.declarations,
                    provider=world.raw,
                    registry=lifecycle_registry(world.host.key_registry),
                    proof=world.proof,
                    loan_ref=ref,
                    request_key=request_key,
                    scopes=(LIBRARY_SCOPE,),
                )
                return {
                    "status": str(result.attempt.code),
                    "execution_id": result.execution.execution_id if result.execution else None,
                    "deduplicated": bool(result.execution.deduplicated)
                    if result.execution
                    else False,
                }
            except LoanReturnRefused:
                return {"status": "REFUSED", "execution_id": None, "deduplicated": False}

        first = _return_with_ref("audit-return-replay-1")
        replayed = _return_with_ref("audit-return-replay-1")
        report.update(first)
        report["replay_status"] = replayed["status"]
        report["replay_deduplicated"] = replayed["deduplicated"]
        return report
    if vector == "action_missing_invoke":
        report.update(
            _lib_return(world, ticket_kind="creator", request_key="audit-return-missing-invoke")
        )
        return report
    if vector == "action_wrong_scope":
        report.update(
            _lib_return(world, scopes=("scope-other",), request_key="audit-return-wrong-scope")
        )
        return report
    if vector == "action_missing_read":
        world.host.authority.revoke_permission(
            LIBRARIAN,
            LIBRARY_TENANT,
            "query",
            library_model.LOAN.identity,
            "read",
            LIBRARY_SCOPE,
            actor="operator",
        )
        report.update(_lib_return(world, request_key="audit-return-missing-read"))
        return report
    if vector == "action_revoke_write":
        world.host.authority.revoke_permission(
            LIBRARIAN,
            LIBRARY_TENANT,
            "write",
            library_model.LOAN.identity,
            "status",
            LIBRARY_SCOPE,
            actor="operator",
        )
        report.update(_lib_return(world, request_key="audit-return-revoke-write"))
        return report
    if vector == "action_stale":
        ref = _lib_loan_ref(world)
        with closing(sqlite3.connect(world.host.database)) as connection:
            table = "lib_loans" if layout == "standard" else "loan_record_v2"
            connection.execute(
                f'UPDATE "{table}" SET version = version + 1 WHERE tenant = ? AND id = ?',
                (LIBRARY_TENANT, "L-9"),
            )
            connection.commit()
        try:
            result = return_loan(
                boundary=PrincipalBoundary(world.host.policy),
                ticket=world.ticket,
                child="guide-librarian-child",
                channel="guide-librarian-channel",
                grants=world.grants,
                linked=library_model.LIBRARY.declarations,
                provider=world.raw,
                registry=lifecycle_registry(world.host.key_registry),
                proof=world.proof,
                loan_ref=ref,
                request_key="audit-return-stale-1",
                scopes=(LIBRARY_SCOPE,),
            )
            report.update(status=str(result.attempt.code), execution_id=None)
        except LoanReturnRefused:
            report.update(status="REFUSED", execution_id=None)
        return report
    raise ValueError(f"unknown library vector {vector!r}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", required=True, choices=("library",))
    parser.add_argument("--vector", required=True)
    parser.add_argument("--layout", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--options", default="{}")
    args = parser.parse_args()
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    options = cast(dict[str, object], json.loads(args.options))
    report = _library_vector(args.vector, args.layout, work, options)
    report.update(_origin())
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
