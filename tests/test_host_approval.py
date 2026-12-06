"""Deterministic checks for the host approval callback gate."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from host_approval_support import (
    ACTION,
    APPROVER,
    APPROVER_B,
    OUTSIDER,
    REQUESTER,
    SCOPE,
    TENANT,
    TENANT_B,
    approver_toolset,
    decide,
    enter_pending,
    expect_refused,
    grant_permission,
    open_session,
    provision,
    read_awaiting_state,
    read_pending,
    reply_body,
    requester_toolset,
    seed_waiting,
    tool_call,
)

from codology.host_approval import PENDING_TOOL_NAME
from codology.host.approval import PENDING_TOOL_NAME
from examples.break_glass_access import database, wiring


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-approval" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_decision_replay_is_idempotent_and_writes_no_business_state(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    fingerprint = cast(
        str, read_pending(approval_tools, approver, execution_id)["intent_fingerprint"]
    )
    first = reply_body(decide(approval_tools, approver, execution_id, fingerprint))
    assert first["deduplicated"] is False
    second = reply_body(
        decide(approval_tools, approver, execution_id, fingerprint, call_id="decide-again")
    )
    assert second["status"] == "AWAITING_APPROVAL"
    assert second["decision"] == "APPROVE"
    assert second["deduplicated"] is True
    assert database.count_rows(fixture.business, "approval_decisions") == 1
    assert database.count_rows(fixture.business, "approval_audit") == 2
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )


@pytest.mark.parametrize(
    "approver_rows",
    ["no_role", "no_permission", "wrong_scope"],
)
def test_pending_and_decide_require_live_role_permission_and_scope(
    root: Path, approver_rows: str
) -> None:
    fixture = provision(root, approver_rows=approver_rows)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    expect_refused(
        approval_tools.dispatch(
            tool_call("pending", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            approver.grants,
        ),
        "approval refused",
    )
    expect_refused(
        decide(approval_tools, approver, execution_id, "0" * 64),
        "approval refused",
    )
    assert database.count_rows(fixture.business, "approval_decisions") == 0
    assert database.count_rows(fixture.business, "approval_audit") == 0
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )


def test_wrong_tenant_and_outsider_are_refused_before_a_decision(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    request_tools = requester_toolset(fixture, requester)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    for subject, tenant in ((APPROVER_B, TENANT_B), (OUTSIDER, TENANT)):
        session = open_session(fixture, subject, tenant, suffix=subject)
        tools = approver_toolset(fixture, session, suffix=subject)
        expect_refused(
            tools.dispatch(
                tool_call("pending-" + subject, PENDING_TOOL_NAME, {"execution_id": execution_id}),
                session.grants,
            ),
            "approval refused",
        )
        expect_refused(decide(tools, session, execution_id, "0" * 64), "approval refused")
    # The wrong-tenant approver receives its own live approval grants, but the
    # stored approval tenant still refuses the callback gate.
    assert database.count_rows(fixture.business, "approval_decisions") == 0
    assert database.count_rows(fixture.business, "approval_audit") == 0


def test_self_approval_is_refused_even_with_live_approval_grants(root: Path) -> None:
    fixture = provision(root)
    grant_permission(
        fixture.authority,
        REQUESTER,
        TENANT,
        "approval",
        ACTION.identity,
        "approve",
        SCOPE,
    )
    fixture.authority.grant_role(REQUESTER, TENANT, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    requester = open_session(fixture, REQUESTER)
    request_tools = requester_toolset(fixture, requester)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    approval_tools = approver_toolset(fixture, requester)
    expect_refused(
        approval_tools.dispatch(
            tool_call("pending-self", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            requester.grants,
        ),
        "approval refused",
    )
    expect_refused(decide(approval_tools, requester, execution_id, "0" * 64), "approval refused")
    assert database.count_rows(fixture.business, "approval_decisions") == 0
    assert database.count_rows(fixture.business, "approval_audit") == 0


def test_intent_mismatch_is_refused_without_a_decision(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    fingerprint = cast(
        str, read_pending(approval_tools, approver, execution_id)["intent_fingerprint"]
    )
    expect_refused(
        decide(approval_tools, approver, execution_id, fingerprint + "x"),
        "approval refused",
    )
    assert database.count_rows(fixture.business, "approval_decisions") == 0
    assert database.count_rows(fixture.business, "approval_audit") == 0


def test_expired_approval_is_refused_before_a_decision(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    approval_tools = approver_toolset(fixture, approver)
    execution_id = seed_waiting(fixture, requester, expiration="2000-01-01T00:00:00Z")
    expect_refused(
        approval_tools.dispatch(
            tool_call("pending-expired", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            approver.grants,
        ),
        "approval refused",
    )
    expect_refused(decide(approval_tools, approver, execution_id, "0" * 64), "approval refused")
    assert database.count_rows(fixture.business, "approval_decisions") == 0
    assert database.count_rows(fixture.business, "approval_audit") == 0
    assert database.outbox_state(fixture.business) == []
