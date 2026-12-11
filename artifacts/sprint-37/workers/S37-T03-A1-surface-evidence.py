"""Host-surface evidence runner for S37-T03 (contract m4-consumer/1.0.0 §6/§9/§12).

Runs the real governed host toolsets in-process as the trusted host parent over
file-backed SQLite fixtures: real AuthorityStore + HostLogin sessions for the
T02 principals, HostReadToolset (query/resolve), HostInvokeToolset +
HostActionWorkflowToolset (invoke/resume), HostFunctionToolset, HostRecordToolset
(reconcile), HostApprovalToolset (approver only) and the host-internal durable
Budget locator issuer/resolver/invoker. Every case prints one JSON line; exit
code is non-zero when any case fails. Deployment lives under .tmp/ and is
removed at teardown. Passwords are runtime values kept in memory only.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import traceback
from contextlib import closing
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from codology.adapters.sqlite.resume import ResumeSQLiteProvider
from codology.host.approval import DECIDE_TOOL_NAME, PENDING_TOOL_NAME
from codology.host.authority.policy import OperationTarget, PermissionClaim
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.store import AuthorityStore
from codology.host.business import QUERY_TOOL_NAME, RESOLVE_TOOL_NAME
from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.read.function import FUNCTION_TOOL_NAME
from codology.host.read.durable_resolver import DurableResolveRefused
from codology.host.records import RECORD_TOOL_NAME
from codology.host.rpc import HostToolCall
from codology.host.workflow import RESUME_TOOL_NAME
from examples.conditional_approval import declarations as d
from examples.conditional_approval import wiring
from examples.conditional_approval.host_acceptance_observer import observe
from codology.host.read.durable_resolver import DurableTargetStale
from host_surface_evidence_support import (
    APPROVAL_ACTION,
    SCOPE,
    TENANT,
    Bundle,
    make_approver_host,
    make_durable,
    make_fixture,
    make_requester_host,
    both_resources,
    provision_subjects,
)
from host_surface_scenarios_main import (
    RESULTS,
    RevokeOnceResumeProvider,
    _call_id,
    body,
    budget_handle,
    budget_row,
    call,
    case,
    decide_approve,
    fresh_fixture,
    invoke_args,
    order_handle,
    po_row,
    refused,
    rows_of,
    scenario_function,
    scenario_main_and_traverse,
    scenario_n10_projection,
    validate_invoke,
)

ROOT = Path(".tmp") / "s37-m4" / "t03-surface"


def scenario_fast_replay_and_ordinary(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("fast-99999", amount=99_999, passwords=passwords)
    bundle = make_requester_host(fixture, "app", passwords, resources=both_resources())
    try:
        oh, bh = order_handle(bundle), budget_handle(bundle)
        reply = call(bundle, INVOKE_TOOL_NAME, invoke_args(oh, bh, "t03-fast-001"))
        ibody = body(reply) or {}
        obs = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "O01-ordinary-invoke-fast-commit",
            ibody.get("status") == "COMMITTED"
            and tuple(po_row(obs)[3:6]) == ("APPROVED", 99_999, 2)
            and tuple(budget_row(obs)[4:6]) == (99_999, 2)
            and not obs.decisions,
            f"status={ibody.get('status')} po={po_row(obs)} budget={budget_row(obs)}",
        )
        fetches = bundle.provider.fetch_calls
        replay = call(bundle, INVOKE_TOOL_NAME, invoke_args(oh, bh, "t03-fast-001"))
        rbody = body(replay) or {}
        obs2 = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P10-replay-idempotent",
            rbody.get("deduplicated") is True
            and bundle.provider.fetch_calls == fetches
            and obs2 == obs,
            f"replay={json.dumps(rbody, default=str)[:220]} fetches_before={fetches} after={bundle.provider.fetch_calls}",
        )
    finally:
        bundle.close()

    # P-09 via durable path (same code path as P-06, amount below threshold)
    fixture2 = fresh_fixture("fast-durable", amount=99_999, passwords=passwords)
    bundle2 = make_requester_host(fixture2, "app", passwords)
    try:
        durable = make_durable(fixture2, bundle2)
        locator = durable.issuer.issue("s37t03-p09-issue")
        reply = durable.invoker.invoke(
            locator,
            order_handle(bundle2),
            reason="budget approval requested",
            request_key="t03-p09-fast",
            grants=bundle2.grants(),
        )
        ibody = body(reply) or {}
        obs = observe(fixture2.business, fixture2.layout)  # type: ignore[attr-defined]
        case(
            "P09-durable-fast-commit",
            ibody.get("status") == "COMMITTED"
            and tuple(po_row(obs)[3:6]) == ("APPROVED", 99_999, 2)
            and tuple(budget_row(obs)[4:6]) == (99_999, 2)
            and not obs.decisions
            and len(obs.outbox) == 1,
            f"status={ibody.get('status')} decisions={len(obs.decisions)} outbox={len(obs.outbox)}",
        )
    finally:
        bundle2.close()


def scenario_validate_revoke(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("validate-revoke", amount=99_999, passwords=passwords)
    bundle = make_requester_host(fixture, "ai", passwords, resources=both_resources())
    try:
        oh, bh = order_handle(bundle), budget_handle(bundle)
        ok_validate = validate_invoke(bundle, oh)
        store = AuthorityStore(fixture.authority_path)
        store.revoke_permission(
            "ai-requester",
            TENANT,
            "invoke",
            d.ROOT,
            APPROVAL_ACTION,
            SCOPE,
            actor="s37-t03-operator",
        )
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        begins = bundle.provider.begin_calls
        reply = call(bundle, INVOKE_TOOL_NAME, invoke_args(oh, bh, "t03-valrev-001"))
        case(
            "V01-revoke-between-validate-invoke",
            ok_validate
            and refused(reply, "invoke refused")
            and bundle.provider.begin_calls == begins
            and observe(fixture.business, fixture.layout) == before,  # type: ignore[attr-defined]
            f"validate_ok={ok_validate} reply={getattr(reply, 'texts', ())} begin_delta={bundle.provider.begin_calls - begins}",
        )
    finally:
        bundle.close()


def scenario_revoke_after_plan(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("revoke-after-plan", amount=99_999, passwords=passwords)
    bundle = make_requester_host(fixture, "app", passwords, resources=both_resources())
    try:
        oh, bh = order_handle(bundle), budget_handle(bundle)
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        stages: list[int] = []

        def revoke_after_stage(_statement: object) -> None:
            stages.append(1)
            if len(stages) == 1:
                AuthorityStore(fixture.authority_path).revoke_permission(  # type: ignore[attr-defined]
                    "app-inbox", TENANT, "write", d.ORDER, "status", SCOPE, actor="s37-t03-operator"
                )

        bundle.raw_provider.write_observer = revoke_after_stage  # type: ignore[attr-defined]
        reply = call(bundle, INVOKE_TOOL_NAME, invoke_args(oh, bh, "t03-n03c-001"))
        case(
            "N03c-revoke-at-final-gate-rollback",
            bool(stages)
            and refused(reply, "invoke refused")
            and observe(fixture.business, fixture.layout) == before,  # type: ignore[attr-defined]
            f"stages={len(stages)} reply={getattr(reply, 'texts', ())} observer_unchanged=True",
        )
    finally:
        bundle.close()


def scenario_handle_locator_forgery(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("forgery-120k", amount=120_000, passwords=passwords)
    bundle = make_requester_host(fixture, "app", passwords)
    auto = make_requester_host(fixture, "automation", passwords)
    try:
        fake = call(
            bundle, RESOLVE_TOOL_NAME, {"definition": d.ORDER, "handle": "href_forged-token"}
        )
        case(
            "N05-fake-handle", refused(fake, "read refused"), f"texts={getattr(fake, 'texts', ())}"
        )
        # automation's handle presented by app session
        auto_handle = order_handle(auto)
        cross = call(bundle, RESOLVE_TOOL_NAME, {"definition": d.ORDER, "handle": auto_handle})
        case(
            "N05-cross-session-handle",
            refused(cross, "read refused"),
            f"texts={getattr(cross, 'texts', ())}",
        )

        durable = make_durable(fixture, bundle)
        locator = durable.issuer.issue("s37t03-n05-issue")
        tampered = locator[:-1] + ("A" if locator[-1] != "A" else "B")
        oh = order_handle(bundle)
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        r1 = durable.invoker.invoke(
            tampered,
            oh,
            reason="budget approval requested",
            request_key="t03-n05-tamper",
            grants=bundle.grants(),
        )
        r2 = durable.invoker.invoke(
            oh,
            oh,
            reason="budget approval requested",
            request_key="t03-n05-handle-as-locator",
            grants=bundle.grants(),
        )  # type: ignore[arg-type]
        case(
            "N05-tampered-and-handle-as-locator",
            refused(r1, "invoke refused")
            and refused(r2, "invoke refused")
            and observe(fixture.business, fixture.layout) == before,  # type: ignore[attr-defined]
            f"tampered={getattr(r1, 'texts', ())} handle_as_locator={getattr(r2, 'texts', ())} observer_unchanged=True",
        )
    finally:
        bundle.close()
        auto.close()


def scenario_self_approval_and_decide_negatives(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("self-120k", amount=120_000, passwords=passwords)
    bundle = make_requester_host(fixture, "self", passwords, resources=both_resources())
    try:
        reply = call(
            bundle,
            INVOKE_TOOL_NAME,
            invoke_args(order_handle(bundle), budget_handle(bundle), "t03-self-001"),
        )
        ibody = body(reply) or {}
        execution_id = str(ibody.get("execution_id", ""))
        case(
            "N08-setup-self-invoke-pending",
            ibody.get("status") == "AWAITING_APPROVAL" and bool(execution_id),
            f"status={ibody.get('status')}",
        )
        if not execution_id:
            return
        approver = make_approver_host(
            fixture, "self", passwords, bundle.resume_provider, suffix="-selfappr"
        )
        cid = _call_id()
        pending = approver.toolset.dispatch(
            HostToolCall(cid, cid + "-use", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            approver.grants(),  # type: ignore[arg-type]
        )
        case(
            "N08-self-approval-pending-refused",
            refused(pending, "approval refused"),
            f"texts={getattr(pending, 'texts', ())}",
        )
        approver.close()

        # N-13: wrong fingerprint / non-enum decision / extra callback_key, by real approver
        real = make_approver_host(fixture, "approver", passwords, bundle.resume_provider)
        cid = _call_id()
        pending2 = real.toolset.dispatch(
            HostToolCall(cid, cid + "-use", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            real.grants(),  # type: ignore[arg-type]
        )
        fingerprint = str((body(pending2) or {}).get("intent_fingerprint", ""))
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]

        def decide(args: dict[str, object]) -> object:
            cid2 = _call_id()
            return real.toolset.dispatch(
                HostToolCall(cid2, cid2 + "-use", DECIDE_TOOL_NAME, args),
                real.grants(),  # type: ignore[arg-type]
            )

        r_wrong = decide(
            {
                "execution_id": execution_id,
                "intent_fingerprint": "sha256:" + "0" * 64,
                "decision": "approve",
                "reason": "finance confirmed budget",
            }
        )
        r_enum = decide(
            {
                "execution_id": execution_id,
                "intent_fingerprint": fingerprint,
                "decision": "APPROVE",
                "reason": "finance confirmed budget",
            }
        )
        r_extra = decide(
            {
                "execution_id": execution_id,
                "intent_fingerprint": fingerprint,
                "decision": "approve",
                "reason": "finance confirmed budget",
                "callback_key": "forged",
            }
        )
        case(
            "N13-decide-fingerprint-enum-extrakey",
            refused(r_wrong, "approval refused")
            and refused(r_enum, "approval refused")
            and refused(r_extra, "approval refused")
            and observe(fixture.business, fixture.layout).decisions == before.decisions,  # type: ignore[attr-defined]
            f"wrong={getattr(r_wrong, 'texts', ())} enum={getattr(r_enum, 'texts', ())} extra={getattr(r_extra, 'texts', ())} decisions={len(before.decisions)}",
        )

        # N-13 deadline: expire the stored approval by rewriting its expiry in the ledger payload.
        deadline_ok = False
        deadline_detail = "payload shape not rewritten"
        try:
            with closing(sqlite3.connect(fixture.business)) as conn:  # type: ignore[attr-defined]
                payload = conn.execute(
                    "SELECT payload FROM request_ledger WHERE execution_id = ?", (execution_id,)
                ).fetchone()[0]
                text = str(payload)
                if "expires_at" in text:
                    import re

                    new_text, n = re.subn(
                        r'"expires_at"\s*:\s*"[^"]*"',
                        '"expires_at": "2000-01-01T00:00:00+00:00"',
                        text,
                        count=1,
                    )
                    if n:
                        conn.execute(
                            "UPDATE request_ledger SET payload = ? WHERE execution_id = ?",
                            (new_text, execution_id),
                        )
                        conn.commit()
                        deadline_before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
                        cid3 = _call_id()
                        r_dead = real.toolset.dispatch(
                            HostToolCall(
                                cid3,
                                cid3 + "-use",
                                DECIDE_TOOL_NAME,
                                {
                                    "execution_id": execution_id,
                                    "intent_fingerprint": fingerprint,
                                    "decision": "approve",
                                    "reason": "finance confirmed budget",
                                },
                            ),
                            real.grants(),  # type: ignore[arg-type]
                        )
                        after_dead = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
                        deadline_ok = (
                            refused(r_dead, "approval refused")
                            and len(after_dead.decisions) == len(deadline_before.decisions)
                            and after_dead.orders == deadline_before.orders
                            and after_dead.budgets == deadline_before.budgets
                            and after_dead.outbox == deadline_before.outbox
                        )
                        deadline_detail = f"expired decide texts={getattr(r_dead, 'texts', ())} decisions={len(after_dead.decisions)} (before={len(deadline_before.decisions)}) orders_eq={after_dead.orders == deadline_before.orders} budgets_eq={after_dead.budgets == deadline_before.budgets} outbox_eq={after_dead.outbox == deadline_before.outbox}"
                    else:
                        deadline_detail = "expires_at pattern not matched"
                else:
                    deadline_detail = "no expires_at in payload"
        except Exception as exc:
            deadline_detail = f"deadline setup error {type(exc).__name__}"
        case("N13-decide-after-deadline", deadline_ok, deadline_detail)
        real.close()
    finally:
        bundle.close()


def _pending_approved(
    fixture: object, passwords: dict[str, str], request_key: str
) -> tuple[str, Bundle]:
    bundle = make_requester_host(fixture, "app", passwords, resources=both_resources())
    reply = call(
        bundle,
        INVOKE_TOOL_NAME,
        invoke_args(order_handle(bundle), budget_handle(bundle), request_key),
    )
    execution_id = str((body(reply) or {}).get("execution_id", ""))
    decided, _ = decide_approve(fixture, passwords, bundle.resume_provider, execution_id)
    assert getattr(decided, "is_error", True) is False, "setup decide failed"
    return execution_id, bundle


def scenario_n14(passwords: dict[str, str]) -> None:
    # (a) requester write revoked at resume gate -> body DENIED + rollback
    fixture = fresh_fixture("n14a-denied", amount=120_000, passwords=passwords)
    execution_id, bundle = _pending_approved(fixture, passwords, "t03-n14a-001")
    raw = bundle.raw_provider
    bundle.close()

    def revoke_requester() -> None:
        AuthorityStore(fixture.authority_path).revoke_permission(  # type: ignore[attr-defined]
            "app-inbox", TENANT, "write", d.ORDER, "status", SCOPE, actor="s37-t03-operator"
        )

    hook = RevokeOnceResumeProvider(make_raw_for(fixture), revoke_requester)
    reopened = make_requester_host(
        fixture,
        "app",
        passwords,
        suffix="-n14a",
        default_next=True,
        raw_provider=raw,
        resume_provider=hook,
    )
    try:
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        cid = _call_id()
        reply = reopened.workflow.dispatch(
            HostToolCall(cid, cid + "-use", RESUME_TOOL_NAME, {"execution_id": execution_id}),
            reopened.grants(),  # type: ignore[arg-type]
        )
        rbody = body(reply) or {}
        after = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "N14a-requester-revoked-resume-denied",
            getattr(reply, "is_error", True) is False
            and rbody.get("status") == "DENIED"
            and after.orders == before.orders
            and after.budgets == before.budgets
            and not after.outbox,
            f"body_status={rbody.get('status')} is_error={getattr(reply, 'is_error', None)} outbox={len(after.outbox)}",
        )
    finally:
        reopened.close()

    # (b) recorded approver revoked at resume gate -> body AWAITING_APPROVAL + REAPPROVAL stored
    fixture2 = fresh_fixture("n14b-reapproval", amount=120_000, passwords=passwords)
    execution_id2, bundle2 = _pending_approved(fixture2, passwords, "t03-n14b-001")
    raw2 = bundle2.raw_provider
    bundle2.close()

    def revoke_approver() -> None:
        AuthorityStore(fixture2.authority_path).revoke_permission(  # type: ignore[attr-defined]
            "approver-reviewer",
            TENANT,
            "approval",
            d.ROOT,
            APPROVAL_ACTION,
            SCOPE,
            actor="s37-t03-operator",
        )

    hook2 = RevokeOnceResumeProvider(make_raw_for(fixture2), revoke_approver)
    reopened2 = make_requester_host(
        fixture2,
        "app",
        passwords,
        suffix="-n14b",
        default_next=True,
        raw_provider=raw2,
        resume_provider=hook2,
    )
    try:
        before = observe(fixture2.business, fixture2.layout)  # type: ignore[attr-defined]
        cid = _call_id()
        reply = reopened2.workflow.dispatch(
            HostToolCall(cid, cid + "-use", RESUME_TOOL_NAME, {"execution_id": execution_id2}),
            reopened2.grants(),  # type: ignore[arg-type]
        )
        rbody = body(reply) or {}
        after = observe(fixture2.business, fixture2.layout)  # type: ignore[attr-defined]
        case(
            "N14b-approver-revoked-resume-reapproval",
            getattr(reply, "is_error", True) is False
            and rbody.get("status") == "AWAITING_APPROVAL"
            and after.orders == before.orders
            and after.budgets == before.budgets
            and not after.outbox
            and bool(after.resume_outcomes)
            and after.resume_outcomes[-1][-1] == "REAPPROVAL",
            f"body_status={rbody.get('status')} outcomes={after.resume_outcomes} outbox={len(after.outbox)}",
        )
    finally:
        reopened2.close()


def make_raw_for(fixture: object) -> object:
    from examples.conditional_approval.host_acceptance_support import make_raw_provider

    return make_raw_provider(fixture)  # type: ignore[arg-type]


def scenario_n11_n12(passwords: dict[str, str]) -> None:
    # N-11 (i): durable pin version 2.1.0 -> refused before handler
    fixture = fresh_fixture("n11-pin", amount=99_999, passwords=passwords)
    bundle = make_requester_host(fixture, "app", passwords)
    try:
        durable = make_durable(fixture, bundle, resolver_pin_version="2.1.0")
        locator = durable.issuer.issue("s37t03-n11-issue")
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        begins = bundle.provider.begin_calls
        reply = durable.invoker.invoke(
            locator,
            order_handle(bundle),
            reason="budget approval requested",
            request_key="t03-n11-001",
            grants=bundle.grants(),
        )
        case(
            "N11-wrong-pin-durable-refused",
            refused(reply, "invoke refused")
            and bundle.provider.begin_calls == begins
            and observe(fixture.business, fixture.layout) == before,  # type: ignore[attr-defined]
            f"texts={getattr(reply, 'texts', ())} begin_delta={bundle.provider.begin_calls - begins}",
        )
    finally:
        bundle.close()

    # N-12: stale exact locator after independent budget revision bump.
    fixture2 = fresh_fixture("n12-stale", amount=120_000, passwords=passwords)
    bundle2 = make_requester_host(fixture2, "app", passwords)
    try:
        durable2 = make_durable(fixture2, bundle2)
        locator2 = durable2.issuer.issue("s37t03-n12-issue")
        with closing(sqlite3.connect(fixture2.business)) as conn:  # type: ignore[attr-defined]
            conn.execute("UPDATE budgets SET reserved = 5, version = version + 1 WHERE id = 'B-1'")
            conn.commit()
        before = observe(fixture2.business, fixture2.layout)  # type: ignore[attr-defined]
        begins = bundle2.provider.begin_calls
        reply = durable2.invoker.invoke(
            locator2,
            order_handle(bundle2),
            reason="budget approval requested",
            request_key="t03-n12-001",
            grants=bundle2.grants(),
        )
        tool_ok = (
            refused(reply, "invoke refused")
            and bundle2.provider.begin_calls == begins
            and observe(fixture2.business, fixture2.layout) == before
        )  # type: ignore[attr-defined]
        # In-process layer (§7.2): direct resolver raises a typed refusal.
        resolver = durable2.resolver
        snapshot = resolver.authority.snapshot(
            bundle2.policy,
            bundle2.ticket,
            child=bundle2.child,
            channel=bundle2.channel,  # type: ignore[arg-type]
            declared={},
            boundary=PrincipalBoundary(bundle2.policy),
        )
        inprocess_detail = "no exception raised"
        inprocess_ok = False
        try:
            resolver.resolve(
                locator2, snapshot=snapshot, expected_definition=wiring.BUDGET_KEY, revision="exact"
            )  # type: ignore[arg-type]
        except DurableTargetStale as exc:
            inprocess_detail = f"DurableTargetStale ({type(exc).__name__})"
            inprocess_ok = True
        except DurableResolveRefused as exc:
            inprocess_detail = f"DurableResolveRefused reason={getattr(exc, 'reason', '?')}"
            inprocess_ok = "stale" in str(getattr(exc, "reason", "")).lower()
        except Exception as exc:
            inprocess_detail = f"{type(exc).__name__} reason={getattr(exc, 'reason', '?')}"
            inprocess_ok = "stale" in str(getattr(exc, "reason", "")).lower()
        case(
            "N12-stale-durable-tool-layer",
            tool_ok,
            f"texts={getattr(reply, 'texts', ())} begin_delta={bundle2.provider.begin_calls - begins}",
        )
        case(
            "N12-stale-durable-inprocess-layer",
            inprocess_ok,
            inprocess_detail + " -> CONFLICT/read per §7.2",
        )
        # current_state attempt must stay refused (resource does not declare it)
        current_detail = "no exception raised"
        current_ok = False
        try:
            resolver.resolve(
                locator2,
                snapshot=snapshot,
                expected_definition=wiring.BUDGET_KEY,
                revision="current",
            )  # type: ignore[arg-type]
        except DurableResolveRefused as exc:
            current_detail = f"DurableResolveRefused reason={getattr(exc, 'reason', '?')}"
            current_ok = getattr(exc, "reason", None) == "revision"
        except Exception as exc:
            current_detail = f"unexpected {type(exc).__name__} reason={getattr(exc, 'reason', '?')}"
            current_ok = False
        case("N12-current-state-not-declared-refused", current_ok, current_detail)
    finally:
        bundle2.close()


def scenario_record_negatives(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("record-neg", amount=99_999, passwords=passwords)
    bundle = make_requester_host(fixture, "app", passwords, resources=both_resources())
    try:
        reply = call(
            bundle,
            INVOKE_TOOL_NAME,
            invoke_args(order_handle(bundle), budget_handle(bundle), "t03-rec-001"),
        )
        case(
            "N15-setup-commit",
            (body(reply) or {}).get("status") == "COMMITTED",
            f"status={(body(reply) or {}).get('status')}",
        )
        auto = make_requester_host(fixture, "automation", passwords)
        cid = _call_id()
        cross = auto.record.dispatch(
            HostToolCall(cid, cid + "-use", RECORD_TOOL_NAME, {"request_key": "t03-rec-001"}),
            auto.grants(),  # type: ignore[arg-type]
        )
        cross_body = body(cross) or {}
        case(
            "N15-record-cross-requester-unknown",
            getattr(cross, "is_error", True) is False
            and cross_body.get("status") == "UNKNOWN"
            and "execution_id" not in cross_body,
            f"body={cross_body} (indistinguishable from absent key per §6.10)",
        )
        AuthorityStore(fixture.authority_path).revoke_permission(
            "automation-reconciler",
            TENANT,
            "record",
            d.ROOT,
            APPROVAL_ACTION,
            SCOPE,
            actor="s37-t03-operator",
        )  # type: ignore[attr-defined]
        cid = _call_id()
        denied = auto.record.dispatch(
            HostToolCall(cid, cid + "-use", RECORD_TOOL_NAME, {"request_key": "t03-rec-001"}),
            auto.grants(),
        )  # type: ignore[arg-type]
        case(
            "N15-record-without-execution-read-refused",
            refused(denied, "record refused"),
            f"texts={getattr(denied, 'texts', ())}",
        )
        auto.close()
        cid = _call_id()
        unknown = bundle.record.dispatch(
            HostToolCall(cid, cid + "-use", RECORD_TOOL_NAME, {"request_key": "t03-rec-unknown"}),
            bundle.grants(),  # type: ignore[arg-type]
        )
        ubody = body(unknown) or {}
        case(
            "N15-record-unknown-key",
            getattr(unknown, "is_error", True) is False and ubody.get("status") == "UNKNOWN",
            f"body={ubody}",
        )
        cid = _call_id()
        extra = bundle.record.dispatch(
            HostToolCall(
                cid,
                cid + "-use",
                RECORD_TOOL_NAME,
                {"request_key": "t03-rec-001", "tenant": TENANT},
            ),
            bundle.grants(),  # type: ignore[arg-type]
        )
        case(
            "N15-record-self-declared-refused",
            refused(extra, "record refused"),
            f"texts={getattr(extra, 'texts', ())}",
        )
    finally:
        bundle.close()


def main() -> int:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir(parents=True)
    passwords: dict[str, str] = {}
    scenarios = [
        scenario_main_and_traverse,
        scenario_function,
        scenario_n10_projection,
        scenario_fast_replay_and_ordinary,
        scenario_validate_revoke,
        scenario_revoke_after_plan,
        scenario_handle_locator_forgery,
        scenario_self_approval_and_decide_negatives,
        scenario_n14,
        scenario_n11_n12,
        scenario_record_negatives,
    ]
    for scenario in scenarios:
        try:
            scenario(passwords)
        except Exception:
            case(
                f"{scenario.__name__}-exception",
                False,
                traceback.format_exc(limit=5).replace("\n", " | ")[:1200],
            )
    failed = [name for name, ok, _ in RESULTS if not ok]
    print(json.dumps({"summary": {"total": len(RESULTS), "failed": failed}}))
    shutil.rmtree(ROOT, ignore_errors=True)
    print(json.dumps({"teardown": "removed" if not ROOT.exists() else "FAILED"}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
