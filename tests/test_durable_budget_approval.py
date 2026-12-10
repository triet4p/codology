"""Durable ``Budget`` locator through the approval-bearing Procurement graph.

Every expectation is observed through fresh read-only connections over the
business file and the locator/closure stores — never through the module
under test. The host derives the amount from the order row it reads fresh,
so scenarios set the settlement amount and the Finance limit ceiling raw,
exactly where a concurrent writer would leave them.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from durable_budget_approval_support import (
    APPROVE_KEY,
    BUDGET_KEY,
    LAYOUTS,
    REQUEST_KEY,
    RESOLVER_B_HOST,
    SCOPE,
    SUBJECT,
    TENANT,
    Host,
    World,
    approve_pending,
    build_world,
    ledger_row,
    observe,
    open_approver,
    open_host,
    resume,
    set_limit_budget_ref,
    set_limit_ceiling,
    set_settlement,
    tamper_closure_blob,
)
from durable_budget_closure_support import _FieldResumeProvider

from codology.actions.audit import new_audit_fact
from codology.adapters.sqlite.audit import SqliteAuditRecorder
from codology.host.approval import DECIDE_TOOL_NAME, PENDING_TOOL_NAME
from codology.host.rpc import HostToolCall, ToolReply
from conformance.fieldmap import FieldMappedProvider


def _body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False, reply.texts
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def _invoke(host: Host, locator: str, *, request_key: str = REQUEST_KEY) -> ToolReply:
    return host.approver.invoke(
        locator,
        "PO-1",
        reason="budget confirmed",
        request_key=request_key,
        grants=host.grants,
    )


@pytest.mark.parametrize("layout", LAYOUTS)
def test_fast_path_commits_once_with_host_derived_amount(tmp_path: Path, layout: str) -> None:
    world = build_world(tmp_path / layout, layout)
    host = open_host(world)
    try:
        locator = host.locator_issuer.issue("op-fast-1")
        reply = _invoke(host, locator, request_key="fast-commit-1")
    finally:
        host.close()

    body = _body(reply)
    assert body["status"] == "COMMITTED"
    seen = observe(world)
    assert seen["order"] == ("APPROVED", 40_000, 40_000, 2)
    assert seen["budget"] == (100_000, 40_000, 60_000, "BL-1", 1, 100_000, 40_000, 2)
    assert seen["limit"] == ("B-1", 100_000, 1)
    assert seen["other_tenant"] == ("PENDING_APPROVAL", 7)
    ledger = cast(list[tuple[object, ...]], seen["ledger"])
    assert len(ledger) == 1
    assert ledger[0][2] == APPROVE_KEY.identity
    assert ledger[0][3] == "fast-commit-1"
    assert ledger[0][4] == "COMMITTED"
    assert ledger[0][5] == APPROVE_KEY.version


@pytest.mark.parametrize("layout", LAYOUTS)
def test_approval_pends_with_exact_closure_then_fresh_resume_commits(
    tmp_path: Path, layout: str
) -> None:
    world = build_world(tmp_path / layout, layout)
    set_settlement(world, 120_000)
    set_limit_ceiling(world, 200_000)
    host = open_host(world)
    locator = host.locator_issuer.issue("op-approval-1")
    reply = _invoke(host, locator, request_key="approval-commit-1")
    body = _body(reply)
    assert body["status"] == "AWAITING_APPROVAL"
    execution_id = body["execution_id"]
    assert isinstance(execution_id, str) and execution_id

    # While waiting, nothing business-side has moved and the retained
    pending = observe(world)
    assert pending["order"] == ("PENDING_APPROVAL", None, 120_000, 1)
    assert pending["budget"] == (100_000, 0, None, None, None, None, None, 1)
    ledger = ledger_row(world, "approval-commit-1")
    assert ledger is not None
    assert ledger[4] == "AWAITING_APPROVAL"
    assert ledger[6] == execution_id
    payload = json.loads(str(ledger[7]))
    closure_document = cast(dict[str, object], json.loads(str(payload["closure"])))
    root_document = cast(dict[str, object], json.loads(str(closure_document["root"])))
    root_digest = str(root_document["digest"])
    blob = host.closure.blob_path(root_digest)
    assert blob.is_file()
    host.close()

    # Fresh requester and approver sessions over the same files resume it.
    reopened = open_host(world)
    try:
        approve_pending(reopened, execution_id)
        resumed = _body(resume(reopened, execution_id))
    finally:
        reopened.close()
    assert resumed == {"execution_id": execution_id, "status": "COMMITTED"}

    seen = observe(world)
    assert seen["order"] == ("APPROVED", 120_000, 120_000, 2)
    assert seen["budget"] == (100_000, 120_000, 80_000, "BL-1", 2, 200_000, 120_000, 2)
    assert seen["limit"] == ("B-1", 200_000, 2)
    done = ledger_row(world, "approval-commit-1")
    assert done is not None
    assert done[4] == "COMMITTED"


def _start_pending(world: World, request_key: str) -> tuple[Host, str]:
    """Seed the approval scenario, invoke it and return the waiting host."""
    set_settlement(world, 120_000)
    set_limit_ceiling(world, 200_000)
    host = open_host(world)
    locator = host.locator_issuer.issue(f"op-{request_key}")
    body = _body(_invoke(host, locator, request_key=request_key))
    assert body["status"] == "AWAITING_APPROVAL"
    execution_id = body["execution_id"]
    assert isinstance(execution_id, str) and execution_id
    return host, execution_id


def _assert_pending_unchanged(world: World, request_key: str) -> None:
    seen = observe(world)
    assert seen["order"] == ("PENDING_APPROVAL", None, 120_000, 1)
    assert seen["budget"] == (100_000, 0, None, None, None, None, None, 1)
    row = ledger_row(world, request_key)
    assert row is not None
    assert row[4] == "AWAITING_APPROVAL"


@pytest.mark.parametrize("layout", LAYOUTS)
def test_fast_insufficient_limit_refuses_without_mutation(tmp_path: Path, layout: str) -> None:
    world = build_world(tmp_path / layout, layout)
    set_limit_ceiling(world, 30_000)
    host = open_host(world)
    try:
        locator = host.locator_issuer.issue("op-insufficient-1")
        reply = _invoke(host, locator, request_key="fast-insufficient-1")
    finally:
        host.close()

    assert reply.is_error is True
    seen = observe(world)
    assert seen["order"] == ("PENDING_APPROVAL", None, 40_000, 1)
    assert seen["budget"] == (100_000, 0, None, None, None, None, None, 1)
    assert seen["ledger"] == []


@pytest.mark.parametrize("layout", LAYOUTS)
def test_stale_budget_locator_refuses_before_dispatch(tmp_path: Path, layout: str) -> None:
    world = build_world(tmp_path / layout, layout)
    host = open_host(world)
    locator = host.locator_issuer.issue("op-stale-1")
    # A concurrent commit advances only the budget revision after issuance.
    with closing(sqlite3.connect(world.database)) as connection:
        if layout == "standard":
            connection.execute(
                "UPDATE budgets SET version = version + 1 WHERE tenant = ? AND id = 'B-1'",
                (TENANT,),
            )
        else:
            connection.execute(
                "UPDATE budget_doc SET rev = rev + 1 WHERE tenant_id = ? AND budget_key = 'B-1'",
                (TENANT,),
            )
        connection.commit()
    try:
        reply = _invoke(host, locator, request_key="fast-stale-1")
    finally:
        host.close()

    assert reply.is_error is True
    seen = observe(world)
    assert seen["order"] == ("PENDING_APPROVAL", None, 40_000, 1)
    assert seen["budget"] == (100_000, 0, None, None, None, None, None, 2)
    assert seen["ledger"] == []


def test_wrong_operation_pin_refuses_before_dispatch(tmp_path: Path) -> None:
    world = build_world(tmp_path / "standard", "standard")
    host = open_host(world)
    locator = host.locator_issuer.issue("op-pin-1")
    host.close()
    bad_pin = replace(world.trusted_pin, artifact_digest="sha256:" + "0" * 64)
    reopened = open_host(world, pin_override=bad_pin)
    try:
        reply = _invoke(reopened, locator, request_key="fast-pin-1")
    finally:
        reopened.close()

    assert reply.is_error is True
    seen = observe(world)
    assert seen["order"] == ("PENDING_APPROVAL", None, 40_000, 1)
    assert seen["ledger"] == []


def test_missing_settlement_amount_refuses_derivation(tmp_path: Path) -> None:
    world = build_world(tmp_path / "standard", "standard")
    set_settlement(world, None)
    host = open_host(world)
    try:
        locator = host.locator_issuer.issue("op-noamount-1")
        reply = _invoke(host, locator, request_key="fast-noamount-1")
    finally:
        host.close()

    assert reply.is_error is True
    seen = observe(world)
    assert seen["order"] == ("PENDING_APPROVAL", None, None, 1)
    assert seen["ledger"] == []


def test_field_remapped_limit_source_refuses_without_mutation(tmp_path: Path) -> None:
    world = build_world(tmp_path / "field", "field")
    set_limit_budget_ref(world, "B-9")
    host = open_host(world)
    try:
        locator = host.locator_issuer.issue("op-remap-1")
        reply = _invoke(host, locator, request_key="fast-remap-1")
    finally:
        host.close()

    assert reply.is_error is True
    seen = observe(world)
    assert seen["order"] == ("PENDING_APPROVAL", None, 40_000, 1)
    assert seen["budget"] == (100_000, 0, None, None, None, None, None, 1)
    assert seen["ledger"] == []


def test_fast_field_write_revoke_refuses_without_mutation(tmp_path: Path) -> None:
    world = build_world(tmp_path / "standard", "standard")
    host = open_host(world)
    locator = host.locator_issuer.issue("op-revoke-1")
    host.authority.revoke_permission(
        SUBJECT, TENANT, "write", BUDGET_KEY.identity, "reserved", SCOPE, actor="operator"
    )
    try:
        reply = _invoke(host, locator, request_key="fast-revoke-1")
    finally:
        host.close()

    assert reply.is_error is True
    seen = observe(world)
    assert seen["order"] == ("PENDING_APPROVAL", None, 40_000, 1)
    assert seen["budget"] == (100_000, 0, None, None, None, None, None, 1)
    assert seen["ledger"] == []


@pytest.mark.parametrize("layout", LAYOUTS)
def test_pending_replay_same_intent_no_rerun_and_other_intent_refuses(
    tmp_path: Path, layout: str
) -> None:
    world = build_world(tmp_path / layout, layout)
    host, execution_id = _start_pending(world, "pending-replay-1")
    locator = host.locator_issuer.issue("op-replay-2")
    try:
        replay = _body(_invoke(host, locator, request_key="pending-replay-1"))
        assert replay["status"] == "AWAITING_APPROVAL"
        assert replay["execution_id"] == execution_id
        assert (
            host.approver.invoke(
                locator,
                "PO-1",
                reason="a different reason",
                request_key="pending-replay-1",
                grants=host.grants,
            ).is_error
            is True
        )
    finally:
        host.close()

    ledger = cast(list[tuple[object, ...]], observe(world)["ledger"])
    assert len(ledger) == 1
    _assert_pending_unchanged(world, "pending-replay-1")


@pytest.mark.parametrize("layout", LAYOUTS)
def test_commit_adjacent_revoke_at_resume_rolls_back_then_regrant_commits(
    tmp_path: Path, layout: str
) -> None:
    world = build_world(tmp_path / layout, layout)
    host, execution_id = _start_pending(world, "resume-revoke-1")
    host.close()
    fired: list[bool] = []

    def revoke_once() -> None:
        if fired:
            return
        fired.append(True)
        host.authority.revoke_permission(
            SUBJECT,
            TENANT,
            "write",
            BUDGET_KEY.identity,
            "available_after_reservation",
            SCOPE,
            actor="operator",
        )

    reopened = open_host(world, resume_hook=revoke_once)
    try:
        approve_pending(reopened, execution_id)
        denied = _body(resume(reopened, execution_id))
        assert denied == {"execution_id": execution_id, "status": "DENIED"}
        assert fired == [True]
        _assert_pending_unchanged(world, "resume-revoke-1")
        reopened.authority.grant_permission(
            SUBJECT,
            TENANT,
            "write",
            BUDGET_KEY.identity,
            "available_after_reservation",
            SCOPE,
            actor="operator",
        )
        committed = _body(resume(reopened, execution_id))
        assert committed == {"execution_id": execution_id, "status": "COMMITTED"}
    finally:
        reopened.close()

    seen = observe(world)
    assert seen["order"] == ("APPROVED", 120_000, 120_000, 2)
    assert seen["budget"] == (100_000, 120_000, 80_000, "BL-1", 2, 200_000, 120_000, 2)


def test_changed_closure_refuses_resume_without_mutation(tmp_path: Path) -> None:
    world = build_world(tmp_path / "standard", "standard")
    host, execution_id = _start_pending(world, "closure-tamper-1")
    tamper_closure_blob(world, host, "closure-tamper-1")
    host.close()
    reopened = open_host(world)
    try:
        approve_pending(reopened, execution_id)
        reply = resume(reopened, execution_id)
    finally:
        reopened.close()

    assert reply.is_error is True
    _assert_pending_unchanged(world, "closure-tamper-1")


def test_wrong_storage_gate_refuses_resume_without_mutation(tmp_path: Path) -> None:
    world = build_world(tmp_path / "standard", "standard")
    host, execution_id = _start_pending(world, "wrong-storage-1")
    host.close()
    other = tmp_path / "other.sqlite3"
    shutil.copyfile(world.database, other)
    reopened = open_host(world, gate_database=other)
    try:
        approve_pending(reopened, execution_id)
        reply = resume(reopened, execution_id)
    finally:
        reopened.close()

    assert reply.is_error is True
    _assert_pending_unchanged(world, "wrong-storage-1")


def test_resume_sufficient_source_change_requires_reapproval_then_commits(
    tmp_path: Path,
) -> None:
    world = build_world(tmp_path / "standard", "standard")
    host, execution_id = _start_pending(world, "resume-reapprove-1")
    host.close()
    set_limit_ceiling(world, 150_000)
    reopened = open_host(world)
    try:
        approve_pending(reopened, execution_id)
        first = _body(resume(reopened, execution_id))
        assert first == {"execution_id": execution_id, "status": "AWAITING_APPROVAL"}
        _assert_pending_unchanged(world, "resume-reapprove-1")
        approve_pending(reopened, execution_id)
        second = _body(resume(reopened, execution_id))
        assert second == {"execution_id": execution_id, "status": "COMMITTED"}
    finally:
        reopened.close()

    seen = observe(world)
    assert seen["order"] == ("APPROVED", 120_000, 120_000, 2)
    assert seen["budget"] == (100_000, 120_000, 30_000, "BL-1", 3, 150_000, 120_000, 2)
    assert seen["limit"] == ("B-1", 150_000, 3)


def test_resume_insufficient_source_change_rejects_without_mutation(tmp_path: Path) -> None:
    world = build_world(tmp_path / "standard", "standard")
    host, execution_id = _start_pending(world, "resume-insufficient-1")
    host.close()
    set_limit_ceiling(world, 100_000)
    reopened = open_host(world)
    try:
        approve_pending(reopened, execution_id)
        rejected = _body(resume(reopened, execution_id))
    finally:
        reopened.close()

    assert rejected == {"execution_id": execution_id, "status": "REJECTED"}
    seen = observe(world)
    assert seen["order"] == ("PENDING_APPROVAL", None, 120_000, 1)
    assert seen["budget"] == (100_000, 0, None, None, None, None, None, 1)
    row = ledger_row(world, "resume-insufficient-1")
    assert row is not None
    assert row[4] == "REJECTED"


def test_committed_resume_replay_does_not_rerun(tmp_path: Path) -> None:
    world = build_world(tmp_path / "standard", "standard")
    host, execution_id = _start_pending(world, "resume-replay-1")
    host.close()
    reopened = open_host(world)
    try:
        approve_pending(reopened, execution_id)
        first = _body(resume(reopened, execution_id))
        assert first == {"execution_id": execution_id, "status": "COMMITTED"}
        settled = observe(world)
        again = _body(resume(reopened, execution_id))
        assert again == {"execution_id": execution_id, "status": "COMMITTED"}
    finally:
        reopened.close()

    assert observe(world) == settled


def test_revoked_approver_cannot_decide_until_regranted(tmp_path: Path) -> None:
    world = build_world(tmp_path / "standard", "standard")
    host, execution_id = _start_pending(world, "approver-revoke-1")
    host.authority.revoke_permission(
        "finance-approver",
        TENANT,
        "approval",
        APPROVE_KEY.identity,
        "approve",
        SCOPE,
        actor="operator",
    )
    toolset, grants = open_approver(host)
    try:
        pending_reply = toolset.dispatch(
            HostToolCall(
                "call-pending", "toolu-pending", PENDING_TOOL_NAME, {"execution_id": execution_id}
            ),
            grants,
        )
        if pending_reply.is_error is False:
            fingerprint = _body(pending_reply)["intent_fingerprint"]
            assert isinstance(fingerprint, str)
            decided = toolset.dispatch(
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
            assert decided.is_error is True
    finally:
        toolset.close()
    with closing(sqlite3.connect(f"file:{world.database}?mode=ro", uri=True)) as connection:
        decisions = connection.execute("SELECT COUNT(*) FROM approval_decisions").fetchone()
    assert decisions == (0,)
    _assert_pending_unchanged(world, "approver-revoke-1")
    host.authority.grant_permission(
        "finance-approver",
        TENANT,
        "approval",
        APPROVE_KEY.identity,
        "approve",
        SCOPE,
        actor="operator",
    )
    try:
        approve_pending(host, execution_id)
        committed = _body(resume(host, execution_id))
        assert committed == {"execution_id": execution_id, "status": "COMMITTED"}
    finally:
        host.close()


def test_cross_host_resolver_commits_fast_path(tmp_path: Path) -> None:
    world = build_world(tmp_path / "standard", "standard")
    issuer_host = open_host(world, resolver_host=RESOLVER_B_HOST)
    locator = issuer_host.locator_issuer.issue("op-cross-host-1")
    issuer_host.close()
    resolver_host = open_host(world, resolver_host=RESOLVER_B_HOST)
    try:
        reply = _invoke(resolver_host, locator, request_key="cross-host-1")
    finally:
        resolver_host.close()

    assert _body(reply)["status"] == "COMMITTED"
    seen = observe(world)
    assert seen["order"] == ("APPROVED", 40_000, 40_000, 2)
    assert seen["budget"] == (100_000, 40_000, 60_000, "BL-1", 1, 100_000, 40_000, 2)


def test_field_translated_resume_unit_delegates_audit_recording(tmp_path: Path) -> None:
    world = build_world(tmp_path / "field", "field")
    SqliteAuditRecorder(world.database)
    provider = _FieldResumeProvider(cast(FieldMappedProvider, world.provider))
    unit = provider.resume_unit()
    try:
        unit.record_audit(
            new_audit_fact(
                actor_ref=SUBJECT,
                tenant_id=TENANT,
                scopes=(SCOPE,),
                operation_kind="action_resume",
                definition=APPROVE_KEY,
                decision_class="ALLOW",
                outcome_class="COMMITTED",
                correlation_id="exec-delegation-1",
                policy_revision="policy-delegation-1",
            )
        )
        unit.commit()
    finally:
        unit.close()
    with closing(sqlite3.connect(world.database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT actor_ref, operation_kind, definition_identity, decision_class, "
            "outcome_class, correlation_id FROM business_audit ORDER BY rowid"
        ).fetchall()
    assert rows == [
        (SUBJECT, "action_resume", APPROVE_KEY.identity, "ALLOW", "COMMITTED", "exec-delegation-1")
    ]
