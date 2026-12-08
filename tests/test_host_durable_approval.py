"""Exact dispatch from a durable Budget into the pinned approval Action.

These checks exercise the dispatch gate: the host-internal adapter validates
amount input, resolves one exact Budget, checks the trusted operation and
execution binding before dispatch, then holds the exact closure and live
authority through approval and resume. Installed-process and second-host
evidence belongs to a later lane.
"""

from __future__ import annotations

import json
import shutil
import sqlite3

# pyright: reportPrivateUsage=false
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from host_durable_approval_pins import _swapped_pin, _tampered_pin
from host_durable_approval_support import (
    AMOUNT,
    PIN_REFERENCE,
    REQUEST_KEY,
    RESOLVER_CREDENTIAL,
    SCOPE,
    SUBJECT,
    TENANT,
    DispatchHost,
    DispatchLab,
    approval_call,
    approval_outcomes,
    body,
    build_lab,
    closure_blobs,
    closure_record,
    decide,
    invoke_dispatch,
    issue_locator,
    ledger_payload,
    ledger_rows,
    observe,
    open_host,
    order_handle,
    pending_intent,
    refused,
    refused_callback,
    refused_resume,
    resume,
    set_ledger_document,
    verify_binding,
    waiting_record,
)

from codology.host.approval import PENDING_TOOL_NAME
from codology.host.authority.policy import (
    HostAuthorityDecision,
    HostPolicyAuthority,
    OperationTarget,
)
from codology.host.authority.session import HostSession, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.pending_closure import (
    PendingClosureError,
    PendingClosureRecord,
    PendingClosureStore,
)
from codology.host.read.operation_pin import VerifiedOperationPin
from examples.atomic_approval import wiring


@pytest.fixture()
def lab(tmp_path: Path) -> Iterator[DispatchLab]:
    root = tmp_path / "dispatch-lab"
    try:
        yield build_lab(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_dispatch_creates_one_pending_execution_with_a_real_sealer(lab: DispatchLab) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    try:
        before = observe(lab.database)
        locator = issue_locator(host, "issue-dispatch-positive")
        handle = order_handle(host)
        reply = invoke_dispatch(host, locator, handle)

        pending = body(reply)
        execution_id = pending["execution_id"]
        assert pending["status"] == "AWAITING_APPROVAL"
        assert pending["request_key"] == REQUEST_KEY
        assert isinstance(execution_id, str) and execution_id
        assert locator not in execution_id
        after = observe(lab.database)

        assert after["orders"] == before["orders"]
        assert after["budgets"] == before["budgets"]
        assert after["decisions"] == before["decisions"] == ()
        assert after["audit"] == before["audit"] == ()
        ledger = ledger_rows(lab.database)
        assert len(ledger) == 1
        assert ledger[0][:2] == ("tenant-a", "procurement-requester")
        assert ledger[0][3] == REQUEST_KEY
        assert "AWAITING" in str(ledger[0][4])
        assert any(lab.closure_root.iterdir())
    finally:
        host.workflow.close()


def test_dispatch_stale_budget_revision_refuses_without_a_record(lab: DispatchLab) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    try:
        locator = issue_locator(host, "issue-dispatch-stale")
        handle = order_handle(host)
        with sqlite3.connect(lab.database) as connection:
            connection.execute(
                "UPDATE budgets SET version = version + 1 WHERE tenant = 'tenant-a' AND id = 'B-1'"
            )
        before = observe(lab.database)
        refused(invoke_dispatch(host, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()


def test_dispatch_wrong_audience_refuses_before_a_business_read(lab: DispatchLab) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    other = open_host(
        lab, wrong_audience=True, trust_suffix="audience", external_verify=verify_binding(lab)
    )
    try:
        locator = issue_locator(host, "issue-dispatch-audience")
        handle = order_handle(host)
        before = observe(lab.database)
        refused(invoke_dispatch(other, locator, handle), locator, RESOLVER_CREDENTIAL)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()
        other.workflow.close()


def test_dispatch_wrong_tenant_refuses_before_a_business_read(lab: DispatchLab) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    other = open_host(
        lab,
        tenant="tenant-b",
        subject="tenant-b-requester",
        trust_suffix="other",
        external_verify=verify_binding(lab),
    )
    try:
        locator = issue_locator(host, "issue-dispatch-tenant")
        handle = order_handle(host)
        before = observe(lab.database)
        refused(invoke_dispatch(other, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()
        other.workflow.close()


def test_dispatch_revoked_invoke_authority_refuses_before_pending(lab: DispatchLab) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    try:
        locator = issue_locator(host, "issue-dispatch-revoked")
        handle = order_handle(host)
        host.authority.revoke_permission(
            "procurement-requester",
            "tenant-a",
            "invoke",
            "procurement.approve_purchase_order",
            "approve",
            "team-1",
            actor="operator",
        )
        before = observe(lab.database)
        refused(invoke_dispatch(host, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()


def test_dispatch_tampered_binding_pin_refuses_before_a_business_read(lab: DispatchLab) -> None:
    issuer_host = open_host(lab, trust_suffix="issuer")
    bad_host = open_host(
        lab,
        pin=_tampered_pin(lab),
        trust_suffix="dispatch",
        external_verify=verify_binding(lab),
    )
    try:
        locator = issue_locator(issuer_host, "issue-dispatch-badpin")
        handle = order_handle(issuer_host)
        before = observe(lab.database)
        refused(invoke_dispatch(bad_host, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        issuer_host.workflow.close()
        bad_host.workflow.close()


@pytest.mark.parametrize("amount", (None, True, 0, -1, 1_000_000_001))
def test_dispatch_invalid_amount_is_refused_before_resolution(
    lab: DispatchLab, amount: object
) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    try:
        locator = issue_locator(host, f"issue-dispatch-amount-{amount}")
        handle = order_handle(host)
        before = observe(lab.database)
        refused(invoke_dispatch(host, locator, handle, amount=amount), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()


def test_dispatch_missing_operation_pin_refuses_without_a_record(lab: DispatchLab) -> None:
    issuer_host = open_host(lab, trust_suffix="issuer")
    no_pin = open_host(
        lab, omit_pin=True, trust_suffix="no-pin", external_verify=verify_binding(lab)
    )
    try:
        locator = issue_locator(issuer_host, "issue-dispatch-nopin")
        handle = order_handle(issuer_host)
        before = observe(lab.database)
        refused(invoke_dispatch(no_pin, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        issuer_host.workflow.close()
        no_pin.workflow.close()


def test_dispatch_without_a_binding_verifier_refuses_before_pending(lab: DispatchLab) -> None:
    host = open_host(lab)
    try:
        locator = issue_locator(host, "issue-dispatch-no-verifier")
        handle = order_handle(host)
        before = observe(lab.database)
        refused(invoke_dispatch(host, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()


def test_dispatch_swapped_self_consistent_pin_refuses_before_pending(lab: DispatchLab) -> None:
    issuer_host = open_host(lab, trust_suffix="issuer")
    swapped_host = open_host(
        lab,
        pin=_swapped_pin(lab),
        trust_suffix="swapped",
        external_verify=verify_binding(lab),
    )
    try:
        locator = issue_locator(issuer_host, "issue-dispatch-swapped")
        handle = order_handle(issuer_host)
        before = observe(lab.database)
        refused(invoke_dispatch(swapped_host, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        issuer_host.workflow.close()
        swapped_host.workflow.close()


def test_external_binding_gate_refuses_swapped_live_pin(lab: DispatchLab) -> None:
    check = verify_binding(lab)
    trusted = lab.trusted_pin
    check(
        VerifiedOperationPin(
            operation=trusted.operation,
            manifest_digest=trusted.manifest_digest,
            artifact_digest=trusted.artifact_digest,
            dependencies=trusted.dependencies,
        )
    )
    swapped = _swapped_pin(lab)
    with pytest.raises(ValueError):
        check(
            VerifiedOperationPin(
                operation=swapped.operation,
                manifest_digest=swapped.manifest_digest,
                artifact_digest=swapped.artifact_digest,
                dependencies=swapped.dependencies,
            )
        )


class _RevokeAfterSecondInvoke(HostPolicyAuthority):  # pyright: ignore[reportGeneralTypeIssues]
    """Revoke requester invoke authority after the pre-wait policy checks."""

    def __init__(self, sessions: SessionRegistry, authority: AuthorityStore) -> None:
        super().__init__(sessions)
        self._authority = authority
        self._seen = 0

    def authorize(self, ticket: HostSession, **kwargs: object) -> HostAuthorityDecision:
        decision = super().authorize(ticket, **kwargs)  # type: ignore[arg-type]
        target = cast(OperationTarget, kwargs["target"])
        if (
            target.operation == "invoke"
            and target.definition.identity == wiring.APPROVE_KEY.identity
        ):
            self._seen += 1
            if self._seen == 1:
                self._authority.revoke_permission(
                    SUBJECT,
                    TENANT,
                    "invoke",
                    wiring.APPROVE_KEY.identity,
                    "approve",
                    SCOPE,
                    actor="operator",
                )
        return decision


class _InterruptedClosureStore(PendingClosureStore):
    """Fail inside a real seal after part of the retained bytes is copied."""

    def __init__(self, root: Path, *, fail_after: int) -> None:
        super().__init__(root)
        self._remaining = fail_after

    def _retain(self, source: Path, digest: str) -> None:
        if self._remaining == 0:
            raise PendingClosureError("the sealer was interrupted")
        self._remaining -= 1
        super()._retain(source, digest)


def _execution_id(lab: DispatchLab, request_key: str | None = None) -> str:
    with sqlite3.connect(lab.database) as connection:
        if request_key is None:
            row = connection.execute("SELECT execution_id FROM request_ledger").fetchone()
        else:
            row = connection.execute(
                "SELECT execution_id FROM request_ledger WHERE request_key = ?",
                (request_key,),
            ).fetchone()
    if row is None:
        raise AssertionError("no pending execution was recorded")
    return cast(str, row[0])


def _open_pending(
    lab: DispatchLab, request_key: str = REQUEST_KEY, *, trust_suffix: str = "requester"
) -> DispatchHost:
    host = open_host(lab, external_verify=verify_binding(lab), trust_suffix=trust_suffix)
    locator = issue_locator(host, f"issue-lifecycle-{request_key}")
    pending = body(invoke_dispatch(host, locator, order_handle(host), request_key=request_key))
    assert pending["status"] == "AWAITING_APPROVAL"
    return host


def _open_approved(
    lab: DispatchLab, request_key: str = REQUEST_KEY
) -> tuple[DispatchHost, DispatchHost, str]:
    requester = open_host(lab, external_verify=verify_binding(lab), trust_suffix="requester")
    approver = open_host(
        lab,
        subject="finance-approver",
        trust_suffix="approver",
        external_verify=verify_binding(lab),
    )
    locator = issue_locator(requester, f"issue-lifecycle-{request_key}")
    pending = body(
        invoke_dispatch(requester, locator, order_handle(requester), request_key=request_key)
    )
    execution_id = cast(str, pending["execution_id"])
    fingerprint = cast(str, pending_intent(approver, execution_id)["intent_fingerprint"])
    decision = body(decide(approver, execution_id, fingerprint))
    assert decision["decision"] == "APPROVE"
    return requester, approver, execution_id


def _row(state: dict[str, object], table: str, key: str) -> tuple[object, ...]:
    rows = cast(tuple[tuple[object, ...], ...], state[table])
    return next(row for row in rows if row[0] == key)


def test_pending_closure_binds_one_exact_execution(lab: DispatchLab) -> None:
    host = open_host(lab, external_verify=verify_binding(lab), trust_suffix="requester")
    before = observe(lab.database)
    locator = issue_locator(host, "issue-lifecycle-closure")
    pending = body(invoke_dispatch(host, locator, order_handle(host)))
    execution_id = cast(str, pending["execution_id"])
    after = observe(lab.database)

    waiting = waiting_record(lab.database, execution_id)
    record = cast(PendingClosureRecord, closure_record(host, execution_id))
    assert record.execution_id == execution_id
    assert record.revision == lab.resolved.pin.revision
    assert record.pin_document() == lab.resolved.pin.document()
    assert record.trust_document() == lab.trust.to_document()
    assert record.source_manifest_document() == lab.trust.graph.to_document()
    assert PendingClosureRecord.from_document(record.document()) == record
    versions = {
        (item.identity, item.key, item.version) for item in waiting.material_intent.object_versions
    }
    assert (
        wiring.BUDGET_KEY.identity,
        "B-1",
        cast(tuple[object, ...], before["budgets"][0])[5],  # type: ignore[index]
    ) in versions
    assert (
        lab.lab.order_key().identity,
        "PO-1",
        cast(tuple[object, ...], before["orders"][0])[5],  # type: ignore[index]
    ) in versions
    assert after["orders"] == before["orders"]
    assert after["budgets"] == before["budgets"]
    assert after["decisions"] == before["decisions"] == ()
    assert after["outbox"] == before["outbox"] == ()
    assert ledger_rows(lab.database) == (
        ("tenant-a", SUBJECT, wiring.APPROVE_KEY.identity, REQUEST_KEY, "AWAITING_APPROVAL"),
    )
    assert closure_blobs(lab)


def test_pending_requester_authority_is_rechecked_before_persistence(lab: DispatchLab) -> None:
    authority = AuthorityStore(lab.root / "authority.sqlite3")
    host = open_host(
        lab,
        external_verify=verify_binding(lab),
        policy_factory=lambda registry: _RevokeAfterSecondInvoke(registry, authority),
    )
    before = observe(lab.database)
    locator = issue_locator(host, "issue-lifecycle-live-authority")
    refused(invoke_dispatch(host, locator, order_handle(host)), locator, PIN_REFERENCE)
    assert observe(lab.database) == before
    assert ledger_rows(lab.database) == ()
    assert approval_outcomes(lab.database) == ()


def test_pending_interrupted_sealer_leaves_no_serviceable_record(lab: DispatchLab) -> None:
    store = _InterruptedClosureStore(lab.closure_root, fail_after=1)
    host = open_host(lab, closure_store=store, external_verify=verify_binding(lab))
    before = observe(lab.database)
    locator = issue_locator(host, "issue-lifecycle-interrupted")
    refused(invoke_dispatch(host, locator, order_handle(host)), locator, PIN_REFERENCE)
    assert observe(lab.database) == before
    assert ledger_rows(lab.database) == ()
    assert approval_outcomes(lab.database) == ()


def test_pending_approver_preview_and_decision_are_independent(lab: DispatchLab) -> None:
    requester = open_host(lab, external_verify=verify_binding(lab), trust_suffix="requester")
    locator = issue_locator(requester, "issue-lifecycle-approver")
    pending = body(invoke_dispatch(requester, locator, order_handle(requester)))
    execution_id = cast(str, pending["execution_id"])
    approver = open_host(
        lab,
        subject="finance-approver",
        trust_suffix="approver",
        external_verify=verify_binding(lab),
    )
    preview = pending_intent(approver, execution_id)
    fingerprint = cast(str, preview["intent_fingerprint"])
    assert preview["execution_id"] == execution_id
    assert preview["requester"] == SUBJECT
    assert (
        preview["intent_fingerprint"]
        == waiting_record(lab.database, execution_id).material_intent.fingerprint
    )
    material = cast(dict[str, object], preview["material"])
    objects = cast(list[dict[str, object]], material["objects"])
    assert any(item.get("identity") == wiring.BUDGET_KEY.identity for item in objects)
    before = observe(lab.database)
    decided = body(decide(approver, execution_id, fingerprint))
    assert decided["decision"] == "APPROVE"
    after = observe(lab.database)
    assert after["orders"] == before["orders"]
    assert after["budgets"] == before["budgets"]
    assert after["ledger"] == before["ledger"]
    assert after["outbox"] == before["outbox"] == ()
    decisions = cast(tuple[tuple[object, ...], ...], after["decisions"])
    assert len(decisions) == 1
    decision = decisions[0]
    assert (decision[1], decision[3], decision[4]) == (execution_id, "APPROVE", fingerprint)


def test_pending_wrong_approver_self_approval_and_intent_refuse(lab: DispatchLab) -> None:
    host = _open_pending(lab)
    execution_id = _execution_id(lab)
    foreign = open_host(
        lab,
        subject="tenant-b-requester",
        tenant=wiring.TENANT_B,
        trust_suffix="wrong-approver",
    )
    refused_callback(approval_call(foreign, PENDING_TOOL_NAME, {"execution_id": execution_id}))
    refused_callback(decide(foreign, execution_id, "0" * 64))
    host.authority.grant_permission(
        SUBJECT, TENANT, "approval", wiring.APPROVE_KEY.identity, "approve", SCOPE, actor="operator"
    )
    host.authority.grant_role(SUBJECT, TENANT, "finance_director", SCOPE, actor="operator")
    self_host = open_host(lab, trust_suffix="self-approver")
    refused_callback(approval_call(self_host, PENDING_TOOL_NAME, {"execution_id": execution_id}))
    refused_callback(decide(self_host, execution_id, "0" * 64))
    approver = open_host(
        lab,
        subject="finance-approver",
        trust_suffix="approver",
        external_verify=verify_binding(lab),
    )
    fingerprint = cast(str, pending_intent(approver, execution_id)["intent_fingerprint"])
    refused_callback(decide(approver, execution_id, fingerprint + "x"))
    after = observe(lab.database)
    assert after["decisions"] == after["audit"] == ()
    assert after["outbox"] == ()
    assert ledger_rows(lab.database) == (
        ("tenant-a", SUBJECT, wiring.APPROVE_KEY.identity, REQUEST_KEY, "AWAITING_APPROVAL"),
    )


def test_resume_reopened_session_commits_once_and_replays(lab: DispatchLab) -> None:
    _, _, execution_id = _open_approved(lab)
    before = observe(lab.database)
    reopened = open_host(lab, external_verify=verify_binding(lab), trust_suffix="resume")
    committed = body(resume(reopened, execution_id))
    assert committed == {"execution_id": execution_id, "status": "COMMITTED"}
    after = observe(lab.database)
    order = _row(after, "orders", "PO-1")
    budget = _row(after, "budgets", "B-1")
    assert order[3:6] == ("APPROVED", AMOUNT, 2)
    assert budget[4:6] == (AMOUNT, 2)
    assert budget[3] == _row(before, "budgets", "B-1")[3]
    assert ledger_rows(lab.database)[0][4] == "COMMITTED"
    assert after["decisions"] == before["decisions"]
    outbox = cast(tuple[tuple[object, ...], ...], after["outbox"])
    assert len(outbox) == 1
    assert outbox[0][0] == f"{execution_id}:procurement.purchase_order_approved"
    assert outbox[0][3] == "PENDING"
    document = cast(dict[str, Any], json.loads(str(outbox[0][2])))
    assert document["effect"] == {
        "identity": "procurement.purchase_order_approved",
        "version": "1.0.0",
    }
    assert document["execution_id"] == execution_id
    assert document["action"] == {
        "identity": "procurement.approve_purchase_order",
        "version": "1.1.0",
    }
    assert document["approver"] == "finance-approver"
    assert document["payload"]["approved_amount"] == AMOUNT
    assert "PO-1" in json.dumps(document["payload"]["order"])
    assert [row[2] for row in approval_outcomes(lab.database)] == ["COMMITTED"]
    outcomes = approval_outcomes(lab.database)
    replay = body(resume(reopened, execution_id))
    assert replay == {"execution_id": execution_id, "status": "COMMITTED"}
    assert observe(lab.database) == after
    assert approval_outcomes(lab.database) == outcomes


def test_resume_requester_revocation_after_decision_refuses(lab: DispatchLab) -> None:
    host, _, execution_id = _open_approved(lab)
    host.authority.revoke_permission(
        SUBJECT, TENANT, "invoke", wiring.APPROVE_KEY.identity, "approve", SCOPE, actor="operator"
    )
    before = observe(lab.database)
    reopened = open_host(lab, external_verify=verify_binding(lab), trust_suffix="resume")
    refused_resume(resume(reopened, execution_id), execution_id)
    assert observe(lab.database) == before
    assert approval_outcomes(lab.database) == ()


def test_resume_approver_revocation_after_decision_refuses(lab: DispatchLab) -> None:
    host, _, execution_id = _open_approved(lab)
    host.authority.revoke_permission(
        "finance-approver",
        TENANT,
        "approval",
        wiring.APPROVE_KEY.identity,
        "approve",
        SCOPE,
        actor="operator",
    )
    before = observe(lab.database)
    reopened = open_host(lab, external_verify=verify_binding(lab), trust_suffix="resume")
    assert body(resume(reopened, execution_id))["status"] == "DENIED"
    assert observe(lab.database) == before
    assert approval_outcomes(lab.database) == ()


def test_resume_last_gate_revocation_rolls_back_all_writes(lab: DispatchLab) -> None:
    host, _, execution_id = _open_approved(lab)

    def revoke_field() -> None:
        host.authority.revoke_permission(
            SUBJECT, TENANT, "write", wiring.ORDER_KEY.identity, "status", SCOPE, actor="operator"
        )

    before = observe(lab.database)
    reopened = open_host(
        lab,
        external_verify=verify_binding(lab),
        trust_suffix="resume",
        resume_unit_hook=revoke_field,
    )
    assert body(resume(reopened, execution_id))["status"] == "DENIED"
    assert observe(lab.database) == before
    assert approval_outcomes(lab.database) == ()


@pytest.mark.parametrize("drift", ("graph", "provider"))
def test_resume_refuses_wrong_graph_or_provider_before_handlers(
    lab: DispatchLab, drift: str
) -> None:
    _, _, execution_id = _open_approved(lab)
    before = observe(lab.database)
    reopened = open_host(
        lab,
        external_verify=verify_binding(lab),
        trust_suffix="resume",
        wrong_graph=drift == "graph",
        wrong_provider=drift == "provider",
    )
    refused_resume(resume(reopened, execution_id), execution_id)
    assert observe(lab.database) == before
    assert approval_outcomes(lab.database) == ()


def test_resume_requires_a_closure_gate_for_a_sealed_pending(lab: DispatchLab) -> None:
    _, _, execution_id = _open_approved(lab)
    before = observe(lab.database)
    reopened = open_host(lab, external_verify=verify_binding(lab), omit_closure_gate=True)
    refused_resume(resume(reopened, execution_id), execution_id)
    assert observe(lab.database) == before
    assert approval_outcomes(lab.database) == ()


@pytest.mark.parametrize("case", ("missing", "digest", "foreign"))
def test_resume_refuses_missing_tampered_or_foreign_receipt(lab: DispatchLab, case: str) -> None:
    _, _, execution_id = _open_approved(lab)
    document = cast(dict[str, object], json.loads(ledger_payload(lab.database, execution_id)[0]))
    if case == "foreign":
        _open_pending(lab, request_key="other-lifecycle-request", trust_suffix="other-requester")
        other_id = _execution_id(lab, "other-lifecycle-request")
        foreign = waiting_record(lab.database, other_id).closure
        assert foreign is not None
        document["closure"] = foreign
    elif case == "missing":
        document.pop("closure", None)
    else:
        document["record_digest"] = "sha256:" + "0" * 64
    set_ledger_document(lab.database, execution_id, document)
    before = observe(lab.database)
    reopened = open_host(lab, external_verify=verify_binding(lab), trust_suffix="resume")
    refused_resume(resume(reopened, execution_id), execution_id)
    assert observe(lab.database) == before
    assert approval_outcomes(lab.database) == ()


@pytest.mark.parametrize("case", ("missing", "tampered"))
def test_resume_refuses_missing_or_changed_retained_blob(lab: DispatchLab, case: str) -> None:
    requester, _, execution_id = _open_approved(lab)
    record = cast(PendingClosureRecord, closure_record(requester, execution_id))
    digest = cast(str, record.root_document()["digest"])
    path = requester.closure.blob_path(digest)
    if case == "missing":
        path.unlink()
    else:
        path.write_bytes(b"retained bytes changed")
    before = observe(lab.database)
    reopened = open_host(lab, external_verify=verify_binding(lab), trust_suffix="resume")
    refused_resume(resume(reopened, execution_id), execution_id)
    assert observe(lab.database) == before
    assert approval_outcomes(lab.database) == ()


def test_resume_reapproves_changed_material_intent_without_a_business_commit(
    lab: DispatchLab,
) -> None:
    _, _, execution_id = _open_approved(lab)
    old_waiting = waiting_record(lab.database, execution_id)
    old_fingerprint = old_waiting.material_intent.fingerprint
    with sqlite3.connect(lab.database) as connection:
        connection.execute(
            "UPDATE budgets SET reserved = reserved + 1, version = version + 1 "
            "WHERE tenant = ? AND id = 'B-1'",
            (TENANT,),
        )
        connection.commit()
    before = observe(lab.database)
    reopened = open_host(lab, external_verify=verify_binding(lab), trust_suffix="resume")
    result = body(resume(reopened, execution_id))
    assert result == {"execution_id": execution_id, "status": "AWAITING_APPROVAL"}
    after = observe(lab.database)
    assert after["orders"] == before["orders"]
    assert after["budgets"] == before["budgets"]
    assert after["decisions"] == before["decisions"]
    assert after["outbox"] == before["outbox"] == ()
    payload = ledger_payload(lab.database, execution_id)
    updated = waiting_record(lab.database, execution_id)
    assert updated.material_intent.fingerprint != old_fingerprint
    assert updated.material_intent.cycle == old_waiting.material_intent.cycle + 1
    assert updated.required_approval.callback_key != old_waiting.required_approval.callback_key
    assert payload[2] == "AWAITING_APPROVAL"
    assert [row[2] for row in approval_outcomes(lab.database)] == ["REAPPROVAL"]
