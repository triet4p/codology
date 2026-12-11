"""Authority, guard, pin and lost-ACK vectors for the host acceptance runner."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import cast

from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit
from codology.host.approval import DECIDE_TOOL_NAME, PENDING_TOOL_NAME
from codology.host.authority.store import AuthorityStore
from codology.host.business import QUERY_TOOL_NAME
from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.read.function import FUNCTION_TOOL_NAME
from codology.host.records import RECORD_TOOL_NAME
from codology.host.rpc import HostToolCall
from codology.host.workflow import RESUME_TOOL_NAME
from examples.conditional_approval import database
from examples.conditional_approval import declarations as d
from examples.conditional_approval.host_acceptance_observer import observe
from examples.conditional_approval.host_acceptance_support import (
    APPROVAL_ACTION,
    APPROVER,
    FUNCTION_ONLY,
    NO_BUDGET_READ,
    NO_DELEGATION,
    NO_FIELD_WRITE,
    REQUESTER,
    SCOPE,
    TENANT,
    WRONG_SCOPE,
    LostResumeAckProvider,
    RequesterHost,
    approve_execution,
    check,
    expect_refusal,
    handle_keys,
    invoke_host,
    make_approver,
    make_fixture,
    make_raw_provider,
    make_requester,
    record_reply,
    reply_body,
)


def _record_denied(host: RequesterHost, request_key: str, case: str, execution_id: str) -> None:
    """Prove a record lookup outside live record authority returns no stored result."""
    reply = host.record.dispatch(
        HostToolCall(
            "acceptance-record-denied",
            "acceptance-record-denied-use",
            RECORD_TOOL_NAME,
            {"request_key": request_key},
        ),
        host.grants(),
    )
    if reply.is_error:
        expect_refusal(reply, case, execution_id, "COMMITTED")
        return
    body = reply_body(reply, case)
    check(body.get("status") != "COMMITTED", case)
    check(execution_id not in json.dumps(body), case)


def lost_ack_vectors(root: Path) -> None:
    fast_fixture = make_fixture(root, "lost-fast-ack", amount=99_999, layout="standard")
    raw = make_raw_provider(fast_fixture, lost_fast_ack=True)
    host = make_requester(fast_fixture, provider_override=raw)
    try:
        order, budget = handle_keys(host)
        uncertain = reply_body(
            host.dispatch(
                INVOKE_TOOL_NAME,
                {
                    "order_handle": order,
                    "budget_handle": budget,
                    "reason": "budget approval requested",
                    "request_key": "acceptance-lost-fast-ack",
                },
            ),
            "lost_fast_ack",
        )
        check(uncertain.get("status") == "UNKNOWN", "fast_lost_ack_unknown")
        committed = observe(fast_fixture.business, fast_fixture.layout)
        check(committed.orders[0][3:6] == ("APPROVED", 99_999, 2), "fast_lost_ack_committed")
        check(
            len(committed.ledger) == 1 and committed.ledger[0][-1] == "COMMITTED",
            "fast_lost_ack_ledger_once",
        )
        check(
            len(committed.outbox) == 1 and committed.outbox[0][-1] == "PENDING",
            "fast_lost_ack_intent_once",
        )
        # Same host and the same issued refs still describe the committed intent,
        # so the exact-key replay must return the stored outcome without handlers.
        handler_reads = host.provider.fetch_calls
        writes: list[int] = []

        def record_write(_write: WriteStatement) -> None:
            writes.append(1)

        host.raw_provider.write_observer = record_write
        replay = invoke_host(host, order, budget, "acceptance-lost-fast-ack")
        check(replay.get("deduplicated") is True, "fast_lost_ack_replay")
        check(replay.get("execution_id") == committed.ledger[0][4], "fast_lost_ack_replay_exact")
        check(host.provider.fetch_calls == handler_reads, "fast_lost_ack_no_handler_read")
        check(not writes, "fast_lost_ack_no_handler_write")
        check(
            observe(fast_fixture.business, fast_fixture.layout) == committed,
            "fast_lost_ack_replay_observer",
        )
    finally:
        host.close()

    reopened = make_requester(fast_fixture)
    try:
        reconcile = record_reply(reopened, "acceptance-lost-fast-ack")
        check(reconcile.get("status") == "COMMITTED", "fast_ack_reconcile")
        check(
            observe(fast_fixture.business, fast_fixture.layout) == committed, "fast_ack_one_commit"
        )
        execution_id = cast(str, reconcile["execution_id"])
        order, budget = handle_keys(reopened)
        for subject, tenant, case in (
            (NO_FIELD_WRITE, TENANT, "fast_ack_other_requester_denied"),
            ("tenant-b-requester", database.FOREIGN_TENANT, "fast_ack_wrong_tenant_denied"),
        ):
            denied = make_requester(fast_fixture, subject=subject, tenant=tenant)
            try:
                _record_denied(denied, "acceptance-lost-fast-ack", case, execution_id)
            finally:
                denied.close()
        check(
            observe(fast_fixture.business, fast_fixture.layout) == committed,
            "fast_ack_denied_record_no_change",
        )
        # Re-reading after commit yields newer instance revisions: the same key
        # now names a different intent and must be refused without stored data.
        misuse = reopened.dispatch(
            INVOKE_TOOL_NAME,
            {
                "order_handle": order,
                "budget_handle": budget,
                "reason": "budget approval requested",
                "request_key": "acceptance-lost-fast-ack",
            },
        )
        expect_refusal(misuse, "fast_ack_key_misuse", execution_id, "COMMITTED")
        check(
            observe(fast_fixture.business, fast_fixture.layout) == committed,
            "fast_ack_misuse_no_write",
        )
        AuthorityStore(fast_fixture.authority_path).revoke_permission(
            REQUESTER, TENANT, "record", d.ROOT, APPROVAL_ACTION, SCOPE, actor="acceptance-operator"
        )
        revoked = make_requester(fast_fixture)
        try:
            _record_denied(
                revoked, "acceptance-lost-fast-ack", "fast_ack_revoked_record_denied", execution_id
            )
        finally:
            revoked.close()
        check(
            observe(fast_fixture.business, fast_fixture.layout) == committed,
            "fast_ack_revoked_record_no_change",
        )
    finally:
        reopened.close()

    resume_fixture = make_fixture(root, "lost-resume-ack", amount=120_000, layout="standard")
    initial = make_requester(resume_fixture)
    try:
        order, budget = handle_keys(initial)
        pending = invoke_host(initial, order, budget, "acceptance-lost-resume-ack")
        execution_id = cast(str, pending["execution_id"])
        approve_execution(resume_fixture, initial.resume_provider, execution_id)
    finally:
        initial.close()

    raw = make_raw_provider(resume_fixture)
    hooked_resume = LostResumeAckProvider(raw)
    lost = make_requester(
        resume_fixture,
        default_next=True,
        provider_override=raw,
        resume_override=hooked_resume,
    )
    try:
        unknown = reply_body(
            lost.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}),
            "lost_resume_ack",
        )
        check(unknown.get("status") == "UNKNOWN", "resume_lost_ack_unknown")
        committed = observe(resume_fixture.business, resume_fixture.layout)
        check(committed.orders[0][3:6] == ("APPROVED", 120_000, 2), "resume_lost_ack_committed")
        check(
            len(committed.outbox) == 1 and len(committed.resume_outcomes) == 1,
            "resume_lost_ack_once",
        )
    finally:
        lost.close()

    reopened = make_requester(resume_fixture, default_next=True)
    try:
        replay = reply_body(
            reopened.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}),
            "resume_ack_reconcile",
        )
        check(replay.get("status") == "COMMITTED", "resume_ack_reconciled")
        check(
            record_reply(reopened, "acceptance-lost-resume-ack").get("status") == "COMMITTED",
            "resume_ack_record",
        )
        check(
            observe(resume_fixture.business, resume_fixture.layout) == committed,
            "resume_ack_one_commit",
        )
    finally:
        reopened.close()


def pin_vectors(root: Path) -> None:
    fixture = make_fixture(root, "pin-vectors", amount=120_000, layout="standard")
    host = make_requester(fixture)
    try:
        order, budget = handle_keys(host)
        pending_result = invoke_host(host, order, budget, "acceptance-pin-001")
        execution_id = cast(str, pending_result["execution_id"])

        # A tenant-B actor and the requester cannot inspect/decide this approval.
        outsider = make_approver(
            fixture,
            host.resume_provider,
            subject="tenant-b-requester",
            tenant=database.FOREIGN_TENANT,
        )
        try:
            expect_refusal(
                outsider.dispatch(PENDING_TOOL_NAME, {"execution_id": execution_id}),
                "approval_wrong_tenant",
                "CANARY",
            )
        finally:
            outsider.close()

        host.authority.grant_permission(
            REQUESTER, TENANT, "approval", d.ROOT, "approve", SCOPE, actor="acceptance-operator"
        )
        host.authority.grant_role(
            REQUESTER, TENANT, d.APPROVAL_ROLE, SCOPE, actor="acceptance-operator"
        )
        self_approver = make_approver(
            fixture, host.resume_provider, subject=REQUESTER, tenant=TENANT
        )
        try:
            expect_refusal(
                self_approver.dispatch(PENDING_TOOL_NAME, {"execution_id": execution_id}),
                "approval_self_approval",
                "CANARY",
            )
        finally:
            self_approver.close()

        approver = make_approver(fixture, host.resume_provider)
        try:
            pending = reply_body(
                approver.dispatch(PENDING_TOOL_NAME, {"execution_id": execution_id}),
                "approval_pending",
            )
            expect_refusal(
                approver.dispatch(
                    DECIDE_TOOL_NAME,
                    {
                        "execution_id": execution_id,
                        "intent_fingerprint": "0" * 64,
                        "decision": "approve",
                        "reason": "finance confirmed budget",
                    },
                ),
                "approval_wrong_fingerprint",
                "CANARY",
            )
            check(
                not observe(fixture.business, fixture.layout).decisions,
                "wrong_fingerprint_no_decision",
            )
            check(bool(pending.get("intent_fingerprint")), "approval_fingerprint_issued")
        finally:
            approver.close()
        approve_execution(fixture, host.resume_provider, execution_id)
        approved = observe(fixture.business, fixture.layout)
        check(len(approved.decisions) == 1, "valid_approver_only")
        check(not approved.outbox, "decision_did_not_write_outbox")
        host.close()
        host = None  # type: ignore[assignment]

        for mode in ("missing", "wrong"):
            if mode == "wrong":
                with closing(sqlite3.connect(fixture.business)) as connection:
                    stored = connection.execute(
                        "SELECT payload FROM request_ledger WHERE request_key = ?",
                        ("acceptance-pin-001",),
                    ).fetchone()
                    check(stored is not None, "wrong_pin_payload_present")
                    payload = json.loads(cast(str, stored[0]))
                    payload["material_intent"]["manifest_digest"] = "0" * 64
                    connection.execute(
                        "UPDATE request_ledger SET payload = ? WHERE request_key = ?",
                        (
                            json.dumps(payload, sort_keys=True, separators=(",", ":")),
                            "acceptance-pin-001",
                        ),
                    )
                    connection.commit()
            pin_mode = "missing" if mode == "missing" else "complete"
            reopened = make_requester(fixture, default_next=True, pin_mode=pin_mode)
            try:
                writes: list[int] = []

                def record_write(_write: WriteStatement, seen: list[int] = writes) -> None:
                    seen.append(1)

                reopened.raw_provider.write_observer = record_write
                reply = reopened.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id})
                if reply.is_error:
                    expect_refusal(reply, "pin_" + mode, "CANARY")
                else:
                    body = reply_body(reply, "pin_" + mode)
                    check(body.get("status") == "DENIED", "pin_" + mode + "_denied")
                check(not writes, "pin_" + mode + "_before_handler_write")
                check(
                    observe(fixture.business, fixture.layout) == approved,
                    "pin_" + mode + "_no_change",
                )
            finally:
                reopened.close()
    finally:
        if host is not None:
            host.close()


def resume_gate_vectors(root: Path) -> None:
    requester_fixture = make_fixture(
        root, "resume-requester-revoked", amount=120_000, layout="standard"
    )
    initial = make_requester(requester_fixture)
    try:
        order, budget = handle_keys(initial)
        pending = invoke_host(initial, order, budget, "acceptance-resume-revoke-requester")
        execution_id = cast(str, pending["execution_id"])
        approve_execution(requester_fixture, initial.resume_provider, execution_id)
    finally:
        initial.close()

    raw = make_raw_provider(requester_fixture)

    def revoke_requester() -> None:
        AuthorityStore(requester_fixture.authority_path).revoke_permission(
            REQUESTER, TENANT, "write", d.ORDER, "status", SCOPE, actor="acceptance-operator"
        )

    revoked_provider = RevokeBeforeResumeProvider(raw, revoke_requester)
    reopened = make_requester(
        requester_fixture,
        default_next=True,
        provider_override=raw,
        resume_override=revoked_provider,
    )
    try:
        before = observe(requester_fixture.business, requester_fixture.layout)
        result = reply_body(
            reopened.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}),
            "resume_requester_revoked",
        )
        check(result.get("status") == "DENIED", "resume_requester_denied")
        check(
            observe(requester_fixture.business, requester_fixture.layout) == before,
            "resume_requester_rollback",
        )
    finally:
        reopened.close()

    approver_fixture = make_fixture(
        root, "resume-approver-revoked", amount=120_000, layout="standard"
    )
    initial = make_requester(approver_fixture)
    try:
        order, budget = handle_keys(initial)
        pending = invoke_host(initial, order, budget, "acceptance-resume-revoke-approver")
        execution_id = cast(str, pending["execution_id"])
        approve_execution(approver_fixture, initial.resume_provider, execution_id)
    finally:
        initial.close()

    raw = make_raw_provider(approver_fixture)

    def revoke_approver() -> None:
        AuthorityStore(approver_fixture.authority_path).revoke_permission(
            APPROVER, TENANT, "approval", d.ROOT, "approve", SCOPE, actor="acceptance-operator"
        )

    reapproval_provider = RevokeBeforeResumeProvider(raw, revoke_approver)
    reopened = make_requester(
        approver_fixture,
        default_next=True,
        provider_override=raw,
        resume_override=reapproval_provider,
    )
    try:
        before = observe(approver_fixture.business, approver_fixture.layout)
        result = reply_body(
            reopened.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}),
            "resume_approver_revoked",
        )
        check(result.get("status") == "AWAITING_APPROVAL", "approver_reapproval_required")
        after = observe(approver_fixture.business, approver_fixture.layout)
        check(
            after.orders == before.orders and after.budgets == before.budgets,
            "approver_revoke_no_business",
        )
        check(not after.outbox, "approver_revoke_no_effect")
        check(after.resume_outcomes[-1][-1] == "REAPPROVAL", "approver_revoke_reapproval_outcome")
    finally:
        reopened.close()


def material_reapproval(root: Path) -> None:
    fixture = make_fixture(root, "material-reapproval", amount=120_000, layout="standard")
    host = make_requester(fixture)
    try:
        order, budget = handle_keys(host)
        pending = invoke_host(host, order, budget, "acceptance-material-reapproval")
        execution_id = cast(str, pending["execution_id"])
        approve_execution(fixture, host.resume_provider, execution_id)
        with closing(sqlite3.connect(fixture.business)) as connection:
            connection.execute(
                "UPDATE purchase_orders SET amount = ? WHERE id = 'PO-1'", (130_000,)
            )
            connection.commit()
        changed = observe(fixture.business, fixture.layout)
        host.close()
        host = None  # type: ignore[assignment]

        reopened = make_requester(fixture, default_next=True)
        try:
            reapproval = reply_body(
                reopened.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}),
                "material_change_reapproval",
            )
            check(reapproval.get("status") == "AWAITING_APPROVAL", "new_approval_required")
            awaiting = observe(fixture.business, fixture.layout)
            check(
                awaiting.orders == changed.orders and awaiting.budgets == changed.budgets,
                "material_reapproval_no_write",
            )
            check(awaiting.resume_outcomes[-1][-1] == "REAPPROVAL", "material_reapproval_outcome")
            check(not awaiting.outbox, "material_reapproval_no_outbox")
            expect_refusal(
                reopened.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}),
                "old_decision_cannot_reuse",
                "CANARY",
            )
            approve_execution(fixture, reopened.resume_provider, execution_id)
            committed = reply_body(
                reopened.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}),
                "new_approval_resume",
            )
            check(committed.get("status") == "COMMITTED", "new_approval_commits")
            after = observe(fixture.business, fixture.layout)
            check(after.orders[0][3:6] == ("APPROVED", 130_000, 2), "material_order")
            check(after.budgets[0][4:6] == (130_000, 2), "material_budget")
            check(
                len(after.outbox) == 1 and len(after.decisions) == 2,
                "material_one_effect_two_decisions",
            )
        finally:
            reopened.close()
    finally:
        if host is not None:
            host.close()


def guard_vectors(root: Path) -> None:
    stale_fixture = make_fixture(root, "stale-ref", amount=99_999, layout="standard")
    stale_host = make_requester(stale_fixture)
    try:
        order, budget = handle_keys(stale_host)
        with closing(sqlite3.connect(stale_fixture.business)) as connection:
            connection.execute("UPDATE purchase_orders SET version = version + 1 WHERE id = 'PO-1'")
            connection.commit()
        before = observe(stale_fixture.business, stale_fixture.layout)
        handler_reads = stale_host.provider.fetch_calls
        writes: list[int] = []

        def record_write(_write: WriteStatement) -> None:
            writes.append(1)

        stale_host.raw_provider.write_observer = record_write
        expect_refusal(
            stale_host.dispatch(
                INVOKE_TOOL_NAME,
                {
                    "order_handle": order,
                    "budget_handle": budget,
                    "reason": "budget approval requested",
                    "request_key": "acceptance-stale-ref",
                },
            ),
            "stale_refusal",
            "CANARY",
        )
        check(stale_host.provider.fetch_calls == handler_reads, "stale_ref_before_handler")
        check(not writes, "stale_ref_no_handler_write")
        check(
            observe(stale_fixture.business, stale_fixture.layout) == before,
            "stale_ref_no_mutation",
        )
    finally:
        stale_host.close()

    remap_fixture = make_fixture(root, "remap-field-denial", amount=99_999, layout="field_remap")
    no_write = make_requester(remap_fixture, subject=NO_FIELD_WRITE)
    try:
        before = observe(remap_fixture.business, remap_fixture.layout)
        order, budget = handle_keys(no_write)
        expect_refusal(
            no_write.dispatch(
                INVOKE_TOOL_NAME,
                {
                    "order_handle": order,
                    "budget_handle": budget,
                    "reason": "budget approval requested",
                    "request_key": "acceptance-remap-no-field",
                },
            ),
            "remap_field_write_denied",
            "CANARY",
        )
        check(
            observe(remap_fixture.business, remap_fixture.layout) == before, "remap_denial_atomic"
        )
    finally:
        no_write.close()

    revoke_fixture = make_fixture(root, "revoke-after-plan", amount=99_999, layout="standard")
    revoked = make_requester(revoke_fixture)
    try:
        before = observe(revoke_fixture.business, revoke_fixture.layout)
        order, budget = handle_keys(revoked)
        stages: list[int] = []

        def revoke_after_first_stage(_statement: object) -> None:
            stages.append(1)
            if len(stages) == 1:
                revoked.authority.revoke_permission(
                    REQUESTER,
                    TENANT,
                    "write",
                    d.ORDER,
                    "status",
                    SCOPE,
                    actor="acceptance-operator",
                )

        revoked.raw_provider.write_observer = revoke_after_first_stage
        expect_refusal(
            revoked.dispatch(
                INVOKE_TOOL_NAME,
                {
                    "order_handle": order,
                    "budget_handle": budget,
                    "reason": "budget approval requested",
                    "request_key": "acceptance-revoke-after-plan",
                },
            ),
            "revoke_after_plan",
            "CANARY",
        )
        check(bool(stages), "revoke_hook_after_stage")
        check(
            observe(revoke_fixture.business, revoke_fixture.layout) == before,
            "revoke_after_plan_rollback",
        )
    finally:
        revoked.close()

    unavailable_fixture = make_fixture(
        root, "authority-lost-after-plan", amount=99_999, layout="standard"
    )
    unavailable = make_requester(unavailable_fixture)
    try:
        before = observe(unavailable_fixture.business, unavailable_fixture.layout)
        order, budget = handle_keys(unavailable)
        stages: list[int] = []

        def remove_authority_after_stage(_statement: object) -> None:
            if not stages:
                stages.append(1)
                unavailable_fixture.authority_path.rename(
                    unavailable_fixture.authority_path.with_suffix(".offline")
                )

        unavailable.raw_provider.write_observer = remove_authority_after_stage
        expect_refusal(
            unavailable.dispatch(
                INVOKE_TOOL_NAME,
                {
                    "order_handle": order,
                    "budget_handle": budget,
                    "reason": "budget approval requested",
                    "request_key": "acceptance-authority-loss",
                },
            ),
            "authority_lost_after_plan",
            "CANARY",
        )
        check(bool(stages), "authority_loss_hook_after_stage")
        check(
            observe(unavailable_fixture.business, unavailable_fixture.layout) == before,
            "authority_loss_rollback",
        )
    finally:
        unavailable.close()


def authority_vectors(root: Path) -> None:
    fixture = make_fixture(root, "authority-vectors", amount=99_999, layout="standard")

    function_only = make_requester(fixture, subject=FUNCTION_ONLY)
    try:
        before = observe(fixture.business, fixture.layout)
        reply_body(
            function_only.function.dispatch(
                HostToolCall(
                    "acceptance-function-only",
                    "acceptance-function-only-use",
                    FUNCTION_TOOL_NAME,
                    {"arguments": {}},
                ),
                function_only.grants(),
            ),
            "function_only_projection",
        )
        check(function_only.provider.fetch_calls > 0, "function_handler_ran")
        order, budget = handle_keys(function_only)
        begin_calls = function_only.provider.begin_calls
        expect_refusal(
            function_only.dispatch(
                INVOKE_TOOL_NAME,
                {
                    "order_handle": order,
                    "budget_handle": budget,
                    "reason": "budget approval requested",
                    "request_key": "acceptance-function-only-write",
                },
            ),
            "function_read_does_not_authorize_action",
            "CANARY",
        )
        check(function_only.provider.begin_calls == begin_calls, "action_denied_before_provider")
        expect_refusal(
            function_only.record.dispatch(
                HostToolCall(
                    "acceptance-no-record",
                    "acceptance-no-record-use",
                    RECORD_TOOL_NAME,
                    {"request_key": "acceptance-function-only-write"},
                ),
                function_only.grants(),
            ),
            "record_permission_separate",
            "CANARY",
        )
        check(observe(fixture.business, fixture.layout) == before, "function_only_no_mutation")
    finally:
        function_only.close()

    no_budget_read = make_requester(fixture, subject=NO_BUDGET_READ)
    try:
        no_budget_read.provider.fetch_calls = 0
        reply = no_budget_read.function.dispatch(
            HostToolCall(
                "acceptance-missing-dependency",
                "acceptance-missing-dependency-use",
                FUNCTION_TOOL_NAME,
                {"arguments": {}},
            ),
            no_budget_read.grants(),
        )
        expect_refusal(reply, "function_dependency_read_missing", "CANARY")
        check(no_budget_read.provider.fetch_calls == 0, "function_denied_before_provider")
    finally:
        no_budget_read.close()

    no_delegation = make_requester(fixture, subject=NO_DELEGATION)
    try:
        no_delegation.provider.begin_calls = 0
        expect_refusal(
            no_delegation.dispatch(
                INVOKE_TOOL_NAME,
                {
                    "order_handle": "href_untrusted",
                    "budget_handle": "href_untrusted",
                    "reason": "budget approval requested",
                    "request_key": "acceptance-no-delegation",
                },
            ),
            "child_delegation_missing",
            "CANARY",
        )
        check(no_delegation.provider.begin_calls == 0, "delegation_denied_preflight")
    finally:
        no_delegation.close()

    wrong_scope = make_requester(fixture, subject=WRONG_SCOPE)
    try:
        reply = wrong_scope.dispatch(
            QUERY_TOOL_NAME, {"definition": d.ORDER, "limit": 10, "count": True}
        )
        expect_refusal(reply, "scope_mismatch", "CANARY_SCOPE_SENTINEL")
    finally:
        wrong_scope.close()

    expired_fixture = make_fixture(root, "expired-session", amount=99_999, layout="standard")
    clock = [time.monotonic()]
    expired = make_requester(expired_fixture, clock=lambda: clock[0])
    try:
        grants = expired.grants()
        clock[0] += 28_801
        expired.provider.fetch_calls = 0
        reply = expired.function.dispatch(
            HostToolCall(
                "acceptance-expired",
                "acceptance-expired-use",
                FUNCTION_TOOL_NAME,
                {"arguments": {}},
            ),
            grants,
        )
        expect_refusal(reply, "expired_session", "CANARY")
        check(expired.provider.fetch_calls == 0, "expired_before_provider")
    finally:
        expired.close()

    unavailable_fixture = make_fixture(
        root, "authority-unavailable", amount=99_999, layout="standard"
    )
    unavailable = make_requester(unavailable_fixture)
    try:
        grants = unavailable.grants()
        offline = unavailable_fixture.authority_path.with_suffix(".offline")
        unavailable_fixture.authority_path.rename(offline)
        unavailable.provider.fetch_calls = 0
        reply = unavailable.function.dispatch(
            HostToolCall(
                "acceptance-unavailable",
                "acceptance-unavailable-use",
                FUNCTION_TOOL_NAME,
                {"arguments": {}},
            ),
            grants,
        )
        expect_refusal(reply, "authority_unavailable", "CANARY")
        check(unavailable.provider.fetch_calls == 0, "unavailable_before_provider")
    finally:
        unavailable.close()

    tenant_fixture = make_fixture(root, "tenant-canary", amount=99_999, layout="standard")
    requester = make_requester(tenant_fixture)
    foreign = make_requester(
        tenant_fixture, subject="tenant-b-requester", tenant=database.FOREIGN_TENANT
    )
    try:
        order_reply = reply_body(
            requester.dispatch(
                QUERY_TOOL_NAME, {"definition": d.ORDER, "limit": 10, "count": True}
            ),
            "tenant_a_query",
        )
        check(
            [cast(dict[str, object], row)["key"] for row in cast(list[object], order_reply["rows"])]
            == ["PO-1"],
            "scope_canary_hidden",
        )
        check("CANARY_SCOPE_SENTINEL" not in json.dumps(order_reply), "scope_canary_redacted")
        foreign_order = reply_body(
            foreign.dispatch(QUERY_TOOL_NAME, {"definition": d.ORDER, "limit": 10, "count": True}),
            "tenant_b_query",
        )
        foreign_rows = cast(list[object], foreign_order["rows"])
        check(
            [cast(dict[str, object], row)["key"] for row in foreign_rows] == ["PO-9"],
            "tenant_canary_hidden",
        )
        check("PO-1" not in json.dumps(foreign_order), "foreign_tenant_redacted")
        a_order, a_budget = handle_keys(requester)
        begin_calls = foreign.provider.begin_calls
        expect_refusal(
            foreign.dispatch(
                INVOKE_TOOL_NAME,
                {
                    "order_handle": a_order,
                    "budget_handle": a_budget,
                    "reason": "budget approval requested",
                    "request_key": "acceptance-cross-tenant-handle",
                },
            ),
            "cross_tenant_handle",
            "PO-1",
            "CANARY",
        )
        check(foreign.provider.begin_calls == begin_calls, "cross_tenant_denied_preflight")
    finally:
        requester.close()
        foreign.close()


class RevokeBeforeResumeProvider(ResumeSQLiteProvider):
    """Revoke live requester authority after planning and before the resume unit."""

    def __init__(self, provider: SQLiteProvider, revoke: Callable[[], None]) -> None:
        super().__init__(provider)
        self._revoke = revoke
        self._armed = True

    def resume_unit(self) -> ResumeSQLiteUnit:
        if self._armed:
            self._armed = False
            self._revoke()
        return super().resume_unit()
