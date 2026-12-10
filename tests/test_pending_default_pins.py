"""Pending work and committed replay keep their exact pin across a default flip.

Each case seals waiting work against the candidate the default names at
creation time, flips the default to the other candidate, and resumes from a
fresh host over the same files. Expectations are pinned literals checked
through the raw observer in ``pending_default_support`` (business rows,
revisions, ledger, approval decisions/audit and outbox tables); refusals
must leave that snapshot byte-identical. The Library half of the lane
(durable ``ReturnLoan`` locator under a two-reference pin catalog) lives
in ``test_pending_default_library.py`` and shares this report.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from durable_budget_approval_support import (
    APPROVER,
    RESOLVER_B_HOST,
    build_world,
    open_approver,
)
from durable_budget_approval_support import (
    SCOPE as PROC_SCOPE,
)
from durable_budget_approval_support import (
    TENANT as PROC_TENANT,
)
from durable_budget_approval_support import (
    approve_pending as decide_and_approve,
)
from durable_budget_approval_support import (
    resume as resume_execution,
)
from durable_budget_closure_support import _ClosureMaterial
from pending_default_support import (
    BASELINE,
    EXTENDED,
    REVISIONS,
    CandidateDefault,
    World,
    blob_facts,
    build_candidates,
    candidate_facts,
    invoke_host,
    observe_state,
    open_candidate_host,
    record_case,
    reply_body,
    retained_root_digest,
    start_pending,
    write_report,
)

from codology.host.approval import DECIDE_TOOL_NAME, PENDING_TOOL_NAME
from codology.host.read.durable_issuer import DurableLocatorIssueRefused
from codology.host.rpc import HostToolCall
from examples.procurement_finance.durable_approval import APPROVE_KEY, BUDGET_KEY

SUBJECT = "procurement-requester"


@pytest.fixture(autouse=True, scope="session")
def _write_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_PENDING_DEFAULT_REPORT")
    if report_path:
        write_report(report_path)


@pytest.fixture
def work_root(tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "pending-default"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _pending_world(
    root: Path, layout: str, default_name: str, request_key: str
) -> tuple[World, dict[str, _ClosureMaterial], CandidateDefault, str, dict[str, object]]:
    world = build_world(root, layout)
    candidates = build_candidates(world)
    default = CandidateDefault(default_name)
    execution_id, closure = start_pending(
        world,
        candidates,
        default,
        request_key=request_key,
        operation_ref=f"op-{request_key}",
    )
    return world, candidates, default, execution_id, closure


def _committed_order(state: dict[str, object]) -> list[str]:
    return cast(list[str], state["order"])


def _approved_budget(state: dict[str, object]) -> list[str]:
    return cast(list[str], state["budget"])


PENDING_ORDER = ["PENDING_APPROVAL", "None", "120000", "1"]
PENDING_BUDGET = ["100000", "0", "None", "None", "None", "None", "None", "1"]
COMMITTED_ORDER = ["APPROVED", "120000", "120000", "2"]
COMMITTED_BUDGET = ["100000", "120000", "80000", "BL-1", "2", "200000", "120000", "2"]


@pytest.mark.parametrize("layout", ["standard", "field"])
def test_baseline_pending_resumes_under_extended_default(work_root: Path, layout: str) -> None:
    world, candidates, default, execution_id, closure = _pending_world(
        work_root / layout, layout, BASELINE, "flip-b1-pending-1"
    )
    pending = observe_state(world)
    assert _committed_order(pending) == PENDING_ORDER
    assert _approved_budget(pending) == PENDING_BUDGET

    default.flip_to(EXTENDED)
    host = open_candidate_host(world, candidates, default)
    try:
        decide_and_approve(host, execution_id)
        resumed = reply_body(resume_execution(host, execution_id))
    finally:
        host.close()

    assert resumed == {"execution_id": execution_id, "status": "COMMITTED"}
    seen = observe_state(world)
    assert _committed_order(seen) == COMMITTED_ORDER
    assert _approved_budget(seen) == COMMITTED_BUDGET
    assert cast(list[str], seen["limit"]) == ["B-1", "200000", "2"]
    ledger = cast(list[list[str]], seen["ledger"])
    assert len(ledger) == 1
    assert ledger[0][3] == "flip-b1-pending-1"
    assert ledger[0][4] == "COMMITTED"
    assert ledger[0][5] == APPROVE_KEY.version
    assert ledger[0][6] == execution_id
    record_case(
        "pending_resume.baseline_to_extended",
        "procurement_finance",
        layout,
        verdict="PASS",
        default_at_create=BASELINE,
        default_at_resume=EXTENDED,
        sealed_revision=REVISIONS[BASELINE],
        execution_id=execution_id,
        handler_calls_delta=1,
        ledger_rows=1,
        state_before_digest=pending["digest"],
        state_after_digest=seen["digest"],
        retained_blob=blob_facts(world, closure),
        sealed_candidate=candidate_facts(candidates[BASELINE]),
    )


@pytest.mark.parametrize("layout", ["standard", "field"])
def test_extended_pending_resumes_under_baseline_default(work_root: Path, layout: str) -> None:
    world, candidates, default, execution_id, closure = _pending_world(
        work_root / layout, layout, EXTENDED, "flip-b2-pending-1"
    )
    pending = observe_state(world)
    assert _committed_order(pending) == PENDING_ORDER

    default.flip_to(BASELINE)
    host = open_candidate_host(world, candidates, default)
    try:
        decide_and_approve(host, execution_id)
        resumed = reply_body(resume_execution(host, execution_id))
    finally:
        host.close()

    assert resumed == {"execution_id": execution_id, "status": "COMMITTED"}
    seen = observe_state(world)
    assert _committed_order(seen) == COMMITTED_ORDER
    assert _approved_budget(seen) == COMMITTED_BUDGET
    ledger = cast(list[list[str]], seen["ledger"])
    assert len(ledger) == 1 and ledger[0][4] == "COMMITTED" and ledger[0][6] == execution_id
    record_case(
        "pending_resume.extended_to_baseline",
        "procurement_finance",
        layout,
        verdict="PASS",
        default_at_create=EXTENDED,
        default_at_resume=BASELINE,
        sealed_revision=REVISIONS[EXTENDED],
        execution_id=execution_id,
        handler_calls_delta=1,
        ledger_rows=1,
        state_before_digest=pending["digest"],
        state_after_digest=seen["digest"],
        retained_blob=blob_facts(world, closure),
        sealed_candidate=candidate_facts(candidates[EXTENDED]),
    )


def test_missing_retained_blob_refuses_after_flip(work_root: Path) -> None:
    world, candidates, default, execution_id, closure = _pending_world(
        work_root / "field", "field", BASELINE, "flip-missing-blob-1"
    )
    default.flip_to(EXTENDED)
    host = open_candidate_host(world, candidates, default)
    try:
        decide_and_approve(host, execution_id)
        before = observe_state(world)
        blob = host.closure.blob_path(retained_root_digest(closure))
        assert blob.is_file()
        blob.unlink()
        reply = resume_execution(host, execution_id)
        assert reply.is_error is True
        after_error = observe_state(world)
    finally:
        host.close()

    assert after_error["digest"] == before["digest"]
    assert _committed_order(after_error) == PENDING_ORDER
    record_case(
        "refusal.missing_retained_blob",
        "procurement_finance",
        "field",
        verdict="PASS",
        refusal="retained closure artifact is missing",
        reply_text=reply.texts[0] if reply.texts else "",
        default_at_create=BASELINE,
        default_at_resume=EXTENDED,
        sealed_revision=REVISIONS[BASELINE],
        execution_id=execution_id,
        handler_calls_delta=0,
        state_digest_before=before["digest"],
        state_digest_after=after_error["digest"],
    )


def test_unknown_retained_revision_refuses_without_fallback(work_root: Path) -> None:
    world, candidates, default, execution_id, _closure = _pending_world(
        work_root / "field", "field", BASELINE, "flip-wrong-revision-1"
    )
    default.flip_to(EXTENDED)
    host = open_candidate_host(
        world,
        candidates,
        default,
        closure_materials={REVISIONS[EXTENDED]: candidates[EXTENDED]},
    )
    try:
        decide_and_approve(host, execution_id)
        before = observe_state(world)
        reply = resume_execution(host, execution_id)
        assert reply.is_error is True
        after_error = observe_state(world)
    finally:
        host.close()

    assert after_error["digest"] == before["digest"]
    assert _committed_order(after_error) == PENDING_ORDER
    record_case(
        "refusal.unknown_retained_revision",
        "procurement_finance",
        "field",
        verdict="PASS",
        refusal="no retained candidate matches the closure revision",
        reply_text=reply.texts[0] if reply.texts else "",
        default_at_create=BASELINE,
        default_at_resume=EXTENDED,
        sealed_revision=REVISIONS[BASELINE],
        execution_id=execution_id,
        handler_calls_delta=0,
        state_digest_before=before["digest"],
        state_digest_after=after_error["digest"],
    )


def test_wrong_operation_pin_refuses_fast_invoke_after_flip(work_root: Path) -> None:
    world = build_world(work_root / "field", "field")
    candidates = build_candidates(world)
    default = CandidateDefault(BASELINE)
    host = open_candidate_host(world, candidates, default)
    locator = host.locator_issuer.issue("op-wrong-pin-1")
    host.close()

    default.flip_to(EXTENDED)
    bad_pin = replace(world.trusted_pin, artifact_digest="sha256:" + "0" * 64)
    reopened = open_candidate_host(world, candidates, default, pin_override=bad_pin)
    try:
        before = observe_state(world)
        reply = invoke_host(reopened, locator, request_key="flip-wrong-pin-1")
        assert reply.is_error is True
        after_error = observe_state(world)
    finally:
        reopened.close()

    assert after_error["digest"] == before["digest"]
    assert cast(list[list[str]], after_error["ledger"]) == []
    record_case(
        "refusal.wrong_operation_pin",
        "procurement_finance",
        "field",
        verdict="PASS",
        refusal="operation pin artifact digest mismatch",
        default_at_create=BASELINE,
        default_at_resume=EXTENDED,
        handler_calls_delta=0,
        ledger_rows=0,
        state_digest_before=before["digest"],
        state_digest_after=after_error["digest"],
    )


def test_revoked_approval_refuses_until_regranted(work_root: Path) -> None:
    world, candidates, default, execution_id, _closure = _pending_world(
        work_root / "field", "field", BASELINE, "flip-revoke-approval-1"
    )
    default.flip_to(EXTENDED)
    host = open_candidate_host(world, candidates, default)
    try:
        host.authority.revoke_permission(
            APPROVER,
            PROC_TENANT,
            "approval",
            APPROVE_KEY.identity,
            "approve",
            PROC_SCOPE,
            actor="operator",
        )
        before = observe_state(world)
        toolset, grants = open_approver(host)
        try:
            pending_reply = toolset.dispatch(
                HostToolCall(
                    "call-pending",
                    "toolu-pending-flip",
                    PENDING_TOOL_NAME,
                    {"execution_id": execution_id},
                ),
                grants,
            )
            refusal = "approval grant revoked"
            if pending_reply.is_error is False:
                fingerprint = reply_body(pending_reply)["intent_fingerprint"]
                assert isinstance(fingerprint, str)
                decided = toolset.dispatch(
                    HostToolCall(
                        "call-decision",
                        "toolu-decision-flip",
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
                assert decided.is_error is True
        finally:
            toolset.close()
        assert observe_state(world)["digest"] == before["digest"]
        assert cast(list[list[str]], before["decisions"]) == []

        host.authority.grant_permission(
            APPROVER,
            PROC_TENANT,
            "approval",
            APPROVE_KEY.identity,
            "approve",
            PROC_SCOPE,
            actor="operator",
        )
        decide_and_approve(host, execution_id)
        resumed = reply_body(resume_execution(host, execution_id))
        assert resumed == {"execution_id": execution_id, "status": "COMMITTED"}
    finally:
        host.close()

    seen = observe_state(world)
    assert _committed_order(seen) == COMMITTED_ORDER
    record_case(
        "refusal.revoked_approval_then_regrant",
        "procurement_finance",
        "field",
        verdict="PASS",
        refusal=refusal,
        default_at_create=BASELINE,
        default_at_resume=EXTENDED,
        execution_id=execution_id,
        handler_calls_delta=1,
        state_digest_refused=before["digest"],
        state_after_digest=seen["digest"],
    )


def test_revoked_write_at_resume_denied_then_regrant_commits(work_root: Path) -> None:
    world, candidates, default, execution_id, _closure = _pending_world(
        work_root / "field", "field", BASELINE, "flip-revoke-write-1"
    )
    default.flip_to(EXTENDED)
    fired: list[bool] = []

    authority_host = open_candidate_host(world, candidates, default)

    def revoke_once() -> None:
        if fired:
            return
        fired.append(True)
        authority_host.authority.revoke_permission(
            SUBJECT,
            PROC_TENANT,
            "write",
            BUDGET_KEY.identity,
            "available_after_reservation",
            PROC_SCOPE,
            actor="operator",
        )

    reopened = open_candidate_host(world, candidates, default, resume_hook=revoke_once)

    try:
        decide_and_approve(reopened, execution_id)
        before = observe_state(world)
        denied = reply_body(resume_execution(reopened, execution_id))
        assert denied == {"execution_id": execution_id, "status": "DENIED"}
        assert fired == [True]
        assert observe_state(world)["digest"] == before["digest"]
        reopened.authority.grant_permission(
            SUBJECT,
            PROC_TENANT,
            "write",
            BUDGET_KEY.identity,
            "available_after_reservation",
            PROC_SCOPE,
            actor="operator",
        )
        committed = reply_body(resume_execution(reopened, execution_id))
        assert committed == {"execution_id": execution_id, "status": "COMMITTED"}
    finally:
        reopened.close()
        authority_host.close()

    seen = observe_state(world)
    assert _committed_order(seen) == COMMITTED_ORDER
    record_case(
        "refusal.revoked_write_at_resume_then_regrant",
        "procurement_finance",
        "field",
        verdict="PASS",
        refusal="field-write grant revoked at commit",
        denied_status="DENIED",
        default_at_create=BASELINE,
        default_at_resume=EXTENDED,
        execution_id=execution_id,
        handler_calls_delta=1,
        state_digest_refused=before["digest"],
        state_after_digest=seen["digest"],
    )


def test_revoked_invoke_and_read_refuse_fast_path(work_root: Path) -> None:
    world = build_world(work_root / "field", "field")
    candidates = build_candidates(world)
    default = CandidateDefault(BASELINE)
    host = open_candidate_host(world, candidates, default)
    try:
        locator = host.locator_issuer.issue("op-revoke-fast-1")
        before = observe_state(world)

        host.authority.revoke_permission(
            SUBJECT,
            PROC_TENANT,
            "invoke",
            APPROVE_KEY.identity,
            "approve",
            PROC_SCOPE,
            actor="operator",
        )
        reply = invoke_host(host, locator, request_key="flip-revoke-invoke-1")
        assert reply.is_error is True
        assert observe_state(world)["digest"] == before["digest"]
        host.authority.grant_permission(
            SUBJECT,
            PROC_TENANT,
            "invoke",
            APPROVE_KEY.identity,
            "approve",
            PROC_SCOPE,
            actor="operator",
        )

        host.authority.revoke_permission(
            SUBJECT, PROC_TENANT, "query", BUDGET_KEY.identity, "read", PROC_SCOPE, actor="operator"
        )
        with pytest.raises(DurableLocatorIssueRefused):
            host.locator_issuer.issue("op-revoke-read-1")
        assert observe_state(world)["digest"] == before["digest"]
        host.authority.grant_permission(
            SUBJECT, PROC_TENANT, "query", BUDGET_KEY.identity, "read", PROC_SCOPE, actor="operator"
        )

        committed = reply_body(invoke_host(host, locator, request_key="flip-revoke-fast-1"))
        assert committed["status"] == "COMMITTED"
    finally:
        host.close()

    seen = observe_state(world)
    assert _committed_order(seen) == ["APPROVED", "40000", "40000", "2"]
    record_case(
        "refusal.revoked_invoke_and_read",
        "procurement_finance",
        "field",
        verdict="PASS",
        refusal="invoke grant revoked; budget read grant revoked at issuance",
        default_at_create=BASELINE,
        default_at_resume=BASELINE,
        handler_calls_delta=1,
        ledger_rows=1,
        state_digest_refused=before["digest"],
        state_after_digest=seen["digest"],
    )


def test_pending_and_committed_replay_after_flips_do_not_rerun(work_root: Path) -> None:
    world, candidates, default, execution_id, _closure = _pending_world(
        work_root / "field", "field", BASELINE, "flip-replay-1"
    )
    default.flip_to(EXTENDED)
    host = open_candidate_host(world, candidates, default)
    try:
        locator = host.locator_issuer.issue("op-replay-flip-2")
        before = observe_state(world)
        replay = reply_body(invoke_host(host, locator, request_key="flip-replay-1"))
        assert replay["status"] == "AWAITING_APPROVAL"
        assert replay["execution_id"] == execution_id
        assert observe_state(world)["digest"] == before["digest"]

        modified = invoke_host(
            host, locator, request_key="flip-replay-1", reason="a different reason"
        )
        assert modified.is_error is True
        assert observe_state(world)["digest"] == before["digest"]

        decide_and_approve(host, execution_id)
        committed = reply_body(resume_execution(host, execution_id))
        assert committed == {"execution_id": execution_id, "status": "COMMITTED"}
        settled = observe_state(world)
    finally:
        host.close()

    default.flip_to(BASELINE)
    reopened = open_candidate_host(world, candidates, default)
    try:
        again = reply_body(resume_execution(reopened, execution_id))
        assert again == {"execution_id": execution_id, "status": "COMMITTED"}
    finally:
        reopened.close()

    seen = observe_state(world)
    assert seen["digest"] == settled["digest"]
    ledger = cast(list[list[str]], seen["ledger"])
    assert len(ledger) == 1 and ledger[0][4] == "COMMITTED"
    record_case(
        "replay.pending_and_committed",
        "procurement_finance",
        "field",
        verdict="PASS",
        default_at_create=BASELINE,
        default_at_pending_replay=EXTENDED,
        default_at_committed_replay=BASELINE,
        execution_id=execution_id,
        handler_calls_delta=0,
        ledger_rows=1,
        state_before_replay_digest=before["digest"],
        state_after_replay_digest=settled["digest"],
        modified_intent_refused=True,
    )


def test_fast_cross_host_on_field_after_flip(work_root: Path) -> None:
    world = build_world(work_root / "field", "field")
    candidates = build_candidates(world)
    default = CandidateDefault(BASELINE)
    issuer_host = open_candidate_host(world, candidates, default, resolver_host=RESOLVER_B_HOST)
    locator = issuer_host.locator_issuer.issue("op-cross-flip-1")
    issuer_host.close()

    default.flip_to(EXTENDED)
    resolver_host = open_candidate_host(world, candidates, default, resolver_host=RESOLVER_B_HOST)
    try:
        reply = reply_body(invoke_host(resolver_host, locator, request_key="flip-cross-1"))
        assert reply["status"] == "COMMITTED"
    finally:
        resolver_host.close()

    seen = observe_state(world)
    assert _committed_order(seen) == ["APPROVED", "40000", "40000", "2"]
    assert cast(list[str], seen["budget"]) == [
        "100000",
        "40000",
        "60000",
        "BL-1",
        "1",
        "100000",
        "40000",
        "2",
    ]
    ledger = cast(list[list[str]], seen["ledger"])
    assert len(ledger) == 1 and ledger[0][4] == "COMMITTED"
    record_case(
        "fast_cross_host.enrolled_resolver",
        "procurement_finance",
        "field",
        verdict="PASS",
        default_at_create=BASELINE,
        default_at_resume=EXTENDED,
        handler_calls_delta=1,
        ledger_rows=1,
        state_after_digest=seen["digest"],
    )
