"""Deterministic checks for the host break-glass request and resume gates."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import cast
from uuid import uuid4
import sqlite3

import pytest
from codology.actions.binding import SessionPlan
from codology.actions.ports import ApplyResult, GuardedWrite, TransactionUnavailable, UnitOfWork
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit
from codology.read.mapping import ResourceBinding
from codology.host.authority.store import AuthorityStore
from host_approval_support import (
    ACTION,
    APPROVER,
    AUDIT_SESSION,
    CHILD_ACTION,
    GRANT_REQUEST,
    REQUEST_KEY,
    REQUESTER,
    SCOPE,
    TENANT,
    approver_toolset,
    decide,
    enter_pending,
    expect_refused,
    grant_permission,
    open_session,
    provision,
    read_awaiting_state,
    read_pending,
    read_state,
    reply_body,
    request_resume,
    requester_toolset,
    query_handles,
    tool_call,
)

class RevokingProvider(ResumeSQLiteProvider):
    def __init__(self, path: Path, revoke: Callable[[], None], *, gate: str) -> None:
        super().__init__(wiring.sqlite_provider(path))
        self._revoke = revoke
        self._gate = gate

    def begin(self, plan: SessionPlan) -> UnitOfWork:
        if self._gate == "pending":
            self._revoke()
        return super().begin(plan)

    def resume_unit(self) -> ResumeSQLiteUnit:
        if self._gate == "resume":
            self._revoke()
        return super().resume_unit()


class FailingResumeUnit(ResumeSQLiteUnit):
    def __init__(
        self,
        connection: sqlite3.Connection,
        resources: Mapping[str, ResourceBinding],
        ledger_table: str,
        decision_table: str,
        resume_table: str,
        outbox_table: str,
        effect_dedup: str | None,
    ) -> None:
        super().__init__(
            connection, resources, ledger_table, decision_table, resume_table, outbox_table, effect_dedup
        )
        self.applies = 0

    def apply(self, write: GuardedWrite) -> ApplyResult:
        result = super().apply(write)
        self.applies += 1
        if self.applies == 1:
            raise TransactionUnavailable("injected failure after a guarded mutation")
        return result


class FailingResumeProvider(ResumeSQLiteProvider):
    def __init__(self, path: Path) -> None:
        super().__init__(wiring.sqlite_provider(path))

    def _new_unit(self, connection: sqlite3.Connection) -> ResumeSQLiteUnit:
        return FailingResumeUnit(
            connection,
            self.resources,
            self._provider.ledger_table,
            self._provider.decision_table,
            self.resume_table,
            self._provider.outbox_table,
            self._provider.effect_dedup,
        )



from codology.host.approval import PENDING_TOOL_NAME
from codology.host.break_glass import INVOKE_TOOL_NAME, RESUME_TOOL_NAME
from examples.break_glass_access import database, wiring


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-approval" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_allow_records_callback_separately_and_resume_commits_one_unit(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    waiting = enter_pending(fixture, requester, request_tools)
    execution_id = cast(str, waiting["execution_id"])

    pending = read_pending(approval_tools, approver, execution_id)
    assert pending["status"] == "AWAITING_APPROVAL"
    assert pending["requester"] == REQUESTER
    assert pending["tenant"] == TENANT
    assert pending["role"] == wiring.APPROVAL_ROLE
    assert pending["scope"] == [SCOPE]
    assert pending["self_approval"] is False
    assert "callback_key" not in json.dumps(pending)
    material = cast(dict[str, object], pending["material"])
    assert {item["key"] for item in cast(list[dict[str, object]], material["objects"])} == {
        "AGR-1",
        "AS-1",
    }

    approved = reply_body(
        decide(
            approval_tools,
            approver,
            execution_id,
            cast(str, pending["intent_fingerprint"]),
        )
    )
    assert approved["status"] == "AWAITING_APPROVAL"
    assert approved["decision"] == "APPROVE"
    assert approved["deduplicated"] is False
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )
    assert database.count_rows(fixture.business, "approval_decisions") == 1
    assert database.count_rows(fixture.business, "approval_audit") == 1

    finished = reply_body(request_resume(request_tools, requester, execution_id))
    assert finished["status"] == "COMMITTED"
    assert finished["execution_id"] == execution_id
    assert {item["key"] for item in cast(list[dict[str, object]], finished["committed"])} == {
        "AGR-1",
        "AS-1",
    }
    assert read_state(fixture.business) == (
        ("GRANTED", 90, "ROUTINE", 2),
        ("OPEN", 2),
        [("1.0.0", "COMMITTED", execution_id)],
        1,
        1,
        1,
        1,
        0,
        0,
    )

    replay = reply_body(
        request_resume(request_tools, requester, execution_id, call_id="resume-again")
    )
    assert replay["status"] == "COMMITTED"
    assert replay["deduplicated"] is True
    assert read_state(fixture.business) == (
        ("GRANTED", 90, "ROUTINE", 2),
        ("OPEN", 2),
        [("1.0.0", "COMMITTED", execution_id)],
        1,
        1,
        1,
        1,
        0,
        0,
    )

def test_approved_action_resumes_after_host_restart_with_new_default(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(
        str, enter_pending(fixture, requester, requester_toolset(fixture, requester))["execution_id"]
    )
    fingerprint = cast(
        str, read_pending(approval_tools, approver, execution_id)["intent_fingerprint"]
    )
    reply_body(decide(approval_tools, approver, execution_id, fingerprint))

    new_authority = AuthorityStore(fixture.root / "authority.sqlite3")
    fixture.authority = new_authority
    fixture.provider = ResumeSQLiteProvider(wiring.sqlite_provider(fixture.business))
    old_graph = fixture.surface.linked
    graph = wiring.next_graph()
    fixture.surface = replace(
        fixture.surface,
        action=wiring.ROOT_NEXT_KEY,
        linked=graph,
        bound=wiring.bound_next(graph),
        provider=fixture.provider,
        pinned_revisions=(old_graph, graph),
        pinned_bindings={
            ACTION: wiring.bound_root(old_graph),
            wiring.ROOT_NEXT_KEY: wiring.bound_next(graph),
        },
    )
    reopened = open_session(fixture, REQUESTER, suffix="reopened")
    resumed = reply_body(
        request_resume(requester_toolset(fixture, reopened, suffix="reopened"), reopened, execution_id)
    )
    assert resumed["status"] == "COMMITTED"
    assert resumed["execution_id"] == execution_id
    assert read_state(fixture.business) == (
        ("GRANTED", 90, "ROUTINE", 2),
        ("OPEN", 2),
        [("1.0.0", "COMMITTED", execution_id)],
        1,
        1,
        1,
        1,
        0,
        0,
    )


def test_requester_reauthorization_blocks_pending_after_permission_revoke(root: Path) -> None:
    fixture = provision(root)

    def revoke() -> None:
        fixture.authority.revoke_permission(
            REQUESTER, TENANT, "invoke", ACTION.identity, "approve", SCOPE, actor="operator"
        )

    fixture.surface = replace(
        fixture.surface, provider=RevokingProvider(fixture.business, revoke, gate="pending")
    )
    requester = open_session(fixture, REQUESTER)
    request_tools = requester_toolset(fixture, requester)
    request_handle, session_handle = query_handles(request_tools, requester)
    expect_refused(
        request_tools.dispatch(
            tool_call(
                "invoke-revoked",
                INVOKE_TOOL_NAME,
                {
                    "request_handle": request_handle,
                    "session_handle": session_handle,
                    "reason": "revoke before pending",
                    "request_key": REQUEST_KEY,
                },
            ),
            requester.grants,
        ),
        "break-glass refused",
    )
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [],
        0,
        0,
        0,
    )


def test_write_revoke_after_recompute_blocks_resume_commit(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(
        str, enter_pending(fixture, requester, requester_toolset(fixture, requester))["execution_id"]
    )
    fingerprint = cast(
        str, read_pending(approval_tools, approver, execution_id)["intent_fingerprint"]
    )
    reply_body(decide(approval_tools, approver, execution_id, fingerprint))

    def revoke() -> None:
        fixture.authority.revoke_permission(
            REQUESTER,
            TENANT,
            "write",
            GRANT_REQUEST.identity,
            "status",
            SCOPE,
            actor="operator",
        )

    fixture.surface = replace(
        fixture.surface, provider=RevokingProvider(fixture.business, revoke, gate="resume")
    )
    request_tools = requester_toolset(fixture, requester)
    result = reply_body(request_resume(request_tools, requester, execution_id))
    assert result["status"] == "DENIED"
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )
    assert database.count_rows(fixture.business, "approval_resume_outcomes") == 0

def test_resume_failure_after_first_write_rolls_back_the_unit(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(
        str, enter_pending(fixture, requester, requester_toolset(fixture, requester))["execution_id"]
    )
    fingerprint = cast(
        str, read_pending(approval_tools, approver, execution_id)["intent_fingerprint"]
    )
    reply_body(decide(approval_tools, approver, execution_id, fingerprint))

    fixture.surface = replace(fixture.surface, provider=FailingResumeProvider(fixture.business))
    request_tools = requester_toolset(fixture, requester)
    result = reply_body(request_resume(request_tools, requester, execution_id))
    assert result["status"] == "UNKNOWN"
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )
    assert database.count_rows(fixture.business, "approval_resume_outcomes") == 0

def test_resume_before_any_decision_is_refused(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    request_tools = requester_toolset(fixture, requester)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    expect_refused(request_resume(request_tools, requester, execution_id), "break-glass refused")
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )
    assert database.count_rows(fixture.business, "approval_resume_outcomes") == 0


@pytest.mark.parametrize(
    ("operation", "definition", "action"),
    [
        ("invoke", ACTION.identity, "approve"),
        ("invoke", CHILD_ACTION.identity, "record"),
        ("query", GRANT_REQUEST.identity, "read"),
        ("query", AUDIT_SESSION.identity, "read"),
        ("record", ACTION.identity, "approve"),
    ],
)
def test_requester_authority_is_rechecked_before_resume(
    root: Path, operation: str, definition: str, action: str
) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    fingerprint = cast(
        str, read_pending(approval_tools, approver, execution_id)["intent_fingerprint"]
    )
    reply_body(decide(approval_tools, approver, execution_id, fingerprint))
    stale_grants = requester.grants
    fixture.authority.revoke_permission(
        REQUESTER, TENANT, operation, definition, action, SCOPE, actor="operator"
    )
    expect_refused(request_resume(request_tools, requester, execution_id), "break-glass refused")
    assert stale_grants.subject == REQUESTER
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )
    assert database.count_rows(fixture.business, "approval_resume_outcomes") == 0


def test_approver_revocation_after_decision_blocks_business_commit(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    fingerprint = cast(
        str, read_pending(approval_tools, approver, execution_id)["intent_fingerprint"]
    )
    reply_body(decide(approval_tools, approver, execution_id, fingerprint))
    fixture.authority.revoke_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    replay = reply_body(request_resume(request_tools, requester, execution_id))
    assert replay["status"] in ("AWAITING_APPROVAL", "DENIED")
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )
    assert database.count_rows(fixture.business, "approval_resume_outcomes") == 0


def test_resume_requires_the_stored_requester_identity(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    fingerprint = cast(
        str, read_pending(approval_tools, approver, execution_id)["intent_fingerprint"]
    )
    reply_body(decide(approval_tools, approver, execution_id, fingerprint))

    fixture.authority.create_account(
        "requester-other", "other@example.test", actor="operator", credential_hash="hash"
    )
    fixture.authority.add_membership("requester-other", TENANT, actor="operator")
    for operation, definition, action in (
        ("query", GRANT_REQUEST.identity, "read"),
        ("query", AUDIT_SESSION.identity, "read"),
        ("invoke", ACTION.identity, "approve"),
        ("invoke", CHILD_ACTION.identity, "record"),
        ("record", ACTION.identity, "approve"),
    ):
        grant_permission(
            fixture.authority, "requester-other", TENANT, operation, definition, action, SCOPE
        )
    other = open_session(fixture, "requester-other", suffix="other")
    other_tools = requester_toolset(fixture, other, suffix="other")
    expect_refused(request_resume(other_tools, other, execution_id), "break-glass refused")
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )


def test_argument_allowlists_and_closed_toolsets_refuse(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    expect_refused(
        approval_tools.dispatch(
            tool_call(
                "pending-extra",
                PENDING_TOOL_NAME,
                {"execution_id": execution_id, "tenant": TENANT},
            ),
            approver.grants,
        ),
        "approval refused",
    )
    expect_refused(
        request_tools.dispatch(
            tool_call(
                "resume-extra",
                RESUME_TOOL_NAME,
                {"execution_id": execution_id, "subject": REQUESTER},
            ),
            requester.grants,
        ),
        "break-glass refused",
    )
    expect_refused(
        request_tools.dispatch(
            tool_call(
                "invoke-extra",
                INVOKE_TOOL_NAME,
                {
                    "request_handle": "href_fake",
                    "session_handle": "href_fake",
                    "reason": "reason",
                    "request_key": REQUEST_KEY,
                    "tenant": TENANT,
                },
            ),
            requester.grants,
        ),
        "break-glass refused",
    )
    approval_tools.close()
    expect_refused(
        approval_tools.dispatch(
            tool_call("pending-closed", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            approver.grants,
        ),
        "approval refused",
    )
    request_tools.close()
    expect_refused(
        request_tools.dispatch(
            tool_call("resume-closed", RESUME_TOOL_NAME, {"execution_id": execution_id}),
            requester.grants,
        ),
        "break-glass refused",
    )


def test_approver_needs_no_requester_session_and_resume_rechecks_a_fresh_login(
    root: Path,
) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    stale_grants = requester.grants
    assert requester.registry.logout(requester.ticket) is True
    request_tools.close()

    pending = read_pending(approval_tools, approver, execution_id)
    reply_body(
        decide(
            approval_tools,
            approver,
            execution_id,
            cast(str, pending["intent_fingerprint"]),
        )
    )

    fresh = open_session(fixture, REQUESTER, suffix="fresh")
    fresh_tools = requester_toolset(fixture, fresh, suffix="fresh")
    finished = reply_body(request_resume(fresh_tools, fresh, execution_id, call_id="resume-fresh"))
    assert finished["status"] == "COMMITTED"
    assert stale_grants.subject == REQUESTER
    assert read_state(fixture.business) == (
        ("GRANTED", 90, "ROUTINE", 2),
        ("OPEN", 2),
        [("1.0.0", "COMMITTED", execution_id)],
        1,
        1,
        1,
        1,
        0,
        0,
    )


@pytest.mark.parametrize("revoke", ["requester", "approver"])
def test_membership_revocation_after_decision_blocks_business_commit(
    root: Path, revoke: str
) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    fingerprint = cast(
        str, read_pending(approval_tools, approver, execution_id)["intent_fingerprint"]
    )
    reply_body(decide(approval_tools, approver, execution_id, fingerprint))
    stale_grants = requester.grants
    subject = REQUESTER if revoke == "requester" else APPROVER
    fixture.authority.revoke_membership(subject, TENANT, actor="operator")
    reply = request_resume(request_tools, requester, execution_id)
    if revoke == "requester":
        expect_refused(reply, "break-glass refused")
    else:
        assert reply_body(reply)["status"] in ("AWAITING_APPROVAL", "DENIED")
    assert stale_grants.subject == REQUESTER
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )
    assert database.count_rows(fixture.business, "approval_resume_outcomes") == 0


def test_authority_store_unavailable_after_decision_blocks_business_commit(
    root: Path,
) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    fingerprint = cast(
        str, read_pending(approval_tools, approver, execution_id)["intent_fingerprint"]
    )
    reply_body(decide(approval_tools, approver, execution_id, fingerprint))
    authority_path = fixture.root / "authority.sqlite3"
    offline = fixture.root / "authority.offline"
    authority_path.rename(offline)
    try:
        expect_refused(
            request_resume(request_tools, requester, execution_id), "break-glass refused"
        )
    finally:
        authority_path.unlink(missing_ok=True)
        offline.rename(authority_path)
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )
    assert database.count_rows(fixture.business, "approval_resume_outcomes") == 0
