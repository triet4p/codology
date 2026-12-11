"""Deterministic checks for the host break-glass request and resume gates."""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import CodeType, FrameType
from typing import cast
from uuid import uuid4

import pytest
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
    query_handles,
    read_awaiting_state,
    read_pending,
    read_state,
    reply_body,
    request_resume,
    requester_toolset,
    tool_call,
)

from codology.actions.binding import SessionPlan
from codology.actions.ledger import EXECUTION_READ_PERMISSION
from codology.actions.ports import (
    ApplyResult,
    CommitOutcomeUnknown,
    GuardedWrite,
    TransactionUnavailable,
    UnitOfWork,
)
from codology.actions.waiting import decode_awaiting, encode_awaiting
from codology.adapters.sqlite.provider import SQLiteUnitOfWork
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit
from codology.host.approval import PENDING_TOOL_NAME
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.session import SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.break_glass import INVOKE_TOOL_NAME, RESUME_TOOL_NAME
from codology.host.records import RECORD_TOOL_NAME, HostRecordToolset, RecordContract
from codology.host.rpc import HostToolCall
from codology.model.snapshot import DefinitionKey
from codology.read.mapping import ResourceBinding
from examples.break_glass_access import database, wiring
from examples.break_glass_access.access_control import GrantAccess
from examples.break_glass_access.security_audit import RecordSession


@contextmanager
def observed_handler_counts() -> Generator[dict[str, int]]:
    counts = {"root": 0, "child": 0}
    tracked: dict[CodeType, str] = {
        GrantAccess.handler.__code__: "root",
        RecordSession.handler.__code__: "child",
    }
    previous = sys.getprofile()

    def observe(frame: FrameType, event: str, arg: object) -> None:
        del arg
        if event == "call":
            name = tracked.get(frame.f_code)
            if name is not None:
                counts[name] += 1

    sys.setprofile(observe)
    try:
        yield counts
    finally:
        sys.setprofile(previous)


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
            connection,
            resources,
            ledger_table,
            decision_table,
            resume_table,
            outbox_table,
            effect_dedup,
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
        str,
        enter_pending(fixture, requester, requester_toolset(fixture, requester))["execution_id"],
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
        request_resume(
            requester_toolset(fixture, reopened, suffix="reopened"), reopened, execution_id
        )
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
        str,
        enter_pending(fixture, requester, requester_toolset(fixture, requester))["execution_id"],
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
        str,
        enter_pending(fixture, requester, requester_toolset(fixture, requester))["execution_id"],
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


def test_lost_resume_commit_ack_replays_after_host_reopen(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    original_commit = ResumeSQLiteUnit.commit

    def commit_without_ack(unit: ResumeSQLiteUnit) -> None:
        original_commit(unit)
        raise CommitOutcomeUnknown("simulated lost acknowledgment after commit")

    with observed_handler_counts() as handler_counts:
        execution_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
        fingerprint = cast(
            str, read_pending(approval_tools, approver, execution_id)["intent_fingerprint"]
        )
        reply_body(decide(approval_tools, approver, execution_id, fingerprint))
        assert handler_counts == {"root": 1, "child": 1}

        monkeypatch.setattr(ResumeSQLiteUnit, "commit", commit_without_ack)
        unknown = reply_body(request_resume(request_tools, requester, execution_id))
        assert unknown == {"status": "UNKNOWN", "execution_id": execution_id}
        committed = read_state(fixture.business)
        assert committed[0] == ("GRANTED", 90, "ROUTINE", 2)
        assert committed[1] == ("OPEN", 2)
        assert committed[2] == [("1.0.0", "COMMITTED", execution_id)]
        assert committed[3] == 1
        assert len(database.outbox_state(fixture.business)) == 1
        assert committed[4:7] == (1, 1, 1)
        assert handler_counts == {"root": 2, "child": 2}

        monkeypatch.setattr(ResumeSQLiteUnit, "commit", original_commit)
        request_tools.close()
        fixture.authority = AuthorityStore(fixture.root / "authority.sqlite3")
        fixture.provider = ResumeSQLiteProvider(wiring.sqlite_provider(fixture.business))
        fixture.surface = replace(fixture.surface, provider=fixture.provider)
        reopened = open_session(fixture, REQUESTER, suffix="reopened")
        reopened_tools = requester_toolset(fixture, reopened, suffix="reopened")
        replay = reply_body(request_resume(reopened_tools, reopened, execution_id))
        assert replay["status"] == "COMMITTED"
        assert replay["execution_id"] == execution_id
        assert replay["deduplicated"] is True
        assert read_state(fixture.business)[:7] == committed[:7]
        assert handler_counts == {"root": 2, "child": 2}


def test_resume_cannot_use_another_execution_approval(root: Path) -> None:
    fixture = provision(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    approved_id = cast(str, enter_pending(fixture, requester, request_tools)["execution_id"])
    other_id = cast(
        str,
        enter_pending(fixture, requester, request_tools, request_key=REQUEST_KEY + "-other")[
            "execution_id"
        ],
    )
    fingerprint = cast(
        str, read_pending(approval_tools, approver, approved_id)["intent_fingerprint"]
    )
    reply_body(decide(approval_tools, approver, approved_id, fingerprint))

    expect_refused(request_resume(request_tools, requester, other_id), "break-glass refused")
    after_mismatch = read_state(fixture.business)
    assert after_mismatch[0] == ("PENDING", 90, "ROUTINE", 1)
    assert after_mismatch[1] == ("NEW", 1)
    assert set(cast(tuple[tuple[object, ...], ...], after_mismatch[2])) == {
        ("1.0.0", "AWAITING_APPROVAL", approved_id),
        ("1.0.0", "AWAITING_APPROVAL", other_id),
    }
    assert after_mismatch[3] == 0
    assert after_mismatch[4] == 1
    assert after_mismatch[6] == 0

    result = reply_body(request_resume(request_tools, requester, approved_id))
    assert result["status"] == "COMMITTED"
    assert result["execution_id"] == approved_id
    assert read_state(fixture.business)[3] == 1


def test_lost_fast_commit_ack_is_unknown_then_record_reconciles_one_outbox_intent(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = provision(root, duration_minutes=30)
    requester = open_session(fixture, REQUESTER)
    request_tools = requester_toolset(fixture, requester)
    original_commit = SQLiteUnitOfWork.commit

    def commit_without_ack(unit: SQLiteUnitOfWork) -> None:
        original_commit(unit)
        raise CommitOutcomeUnknown("simulated lost acknowledgment after commit")

    with observed_handler_counts() as handler_counts:
        request_handle, session_handle = query_handles(request_tools, requester)
        monkeypatch.setattr(SQLiteUnitOfWork, "commit", commit_without_ack)
        unknown = reply_body(
            request_tools.dispatch(
                tool_call(
                    "fast-invoke",
                    INVOKE_TOOL_NAME,
                    {
                        "request_handle": request_handle,
                        "session_handle": session_handle,
                        "reason": "fast-path lost acknowledgment",
                        "request_key": REQUEST_KEY,
                    },
                ),
                requester.grants,
            )
        )
        assert unknown == {"status": "UNKNOWN", "request_key": REQUEST_KEY}
        committed = read_state(fixture.business)
        assert committed[0] == ("GRANTED", 30, "ROUTINE", 2)
        assert committed[1] == ("OPEN", 2)
        ledger_rows = cast(tuple[tuple[object, ...], ...], committed[2])
        assert len(ledger_rows) == 1
        assert ledger_rows[0][1] == "COMMITTED"
        execution_id = ledger_rows[0][2]
        assert isinstance(execution_id, str)
        assert committed[3] == 1
        assert len(database.outbox_state(fixture.business)) == 1
        assert handler_counts == {"root": 1, "child": 1}

        monkeypatch.setattr(SQLiteUnitOfWork, "commit", original_commit)
        request_tools.close()
        fixture.authority = AuthorityStore(fixture.root / "authority.sqlite3")
        fixture.provider = ResumeSQLiteProvider(wiring.sqlite_provider(fixture.business))
        fixture.surface = replace(fixture.surface, provider=fixture.provider)
        registry = SessionRegistry(fixture.authority)
        child = "child-independent-record"
        channel = "channel-independent-record"
        ticket = registry.open(
            LoginIdentity(REQUESTER, 1), tenant=TENANT, child=child, channel=channel
        )
        policy = HostPolicyAuthority(registry)
        record = HostRecordToolset(
            RecordContract(
                action=ACTION,
                provider=fixture.provider,
                claim=PermissionClaim(ACTION.identity, "approve", EXECUTION_READ_PERMISSION),
                scopes=(SCOPE,),
            )
        )
        record.bind(ticket, child=child, channel=channel, policy=policy)
        grants = registry.authorize(ticket, child=child, channel=channel)
        reconciled = reply_body(
            record.dispatch(
                HostToolCall(
                    "reconcile-after-reopen",
                    "toolu-reconcile-after-reopen",
                    RECORD_TOOL_NAME,
                    {"request_key": REQUEST_KEY},
                ),
                grants,
            )
        )
        assert reconciled["status"] == "COMMITTED"
        assert reconciled["execution_id"] == execution_id
        assert reconciled["request_key"] == REQUEST_KEY
        assert read_state(fixture.business)[:4] == committed[:4]
        assert len(database.outbox_state(fixture.business)) == 1
        assert handler_counts == {"root": 1, "child": 1}


def test_resume_refuses_execution_with_unpinned_action_revision(root: Path) -> None:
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

    snapshot = fixture.provider.find_execution(execution_id)
    assert snapshot is not None
    waiting = decode_awaiting(snapshot.payload)
    assert waiting is not None
    tampered = replace(waiting, action=DefinitionKey(ACTION.identity, "9.9.9"))
    with sqlite3.connect(fixture.business) as connection:
        connection.execute(
            "UPDATE request_ledger SET payload = ? WHERE execution_id = ?",
            (encode_awaiting(tampered), execution_id),
        )

    expect_refused(request_resume(request_tools, requester, execution_id), "break-glass refused")
    unchanged = read_state(fixture.business)
    assert unchanged[0] == ("PENDING", 90, "ROUTINE", 1)
    assert unchanged[1] == ("NEW", 1)
    assert unchanged[3] == 0
    assert unchanged[4] == 1
    assert unchanged[6] == 0
