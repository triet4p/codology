"""Shared harness for the deterministic host break-glass approval tests."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology import EXECUTION_READ_PERMISSION
from codology.decision import ExecutionSnapshot
from codology.engine import invoke
from codology.host_approval import (
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
    ApprovalContract,
    HostApprovalToolset,
)
from codology.host_authority import AuthorityStore
from codology.host_break_glass import (
    INVOKE_TOOL_NAME,
    RESUME_TOOL_NAME,
    BreakGlassResumeContract,
    BreakGlassSurface,
    HostBreakGlassInvokeToolset,
    HostBreakGlassResumeToolset,
    HostBreakGlassToolset,
)
from codology.host_business import HostReadToolset, ReadResource
from codology.host_login import LoginIdentity
from codology.host_policy import HostPolicyAuthority, PermissionClaim
from codology.host_rpc import HostToolCall, ToolReply
from codology.host_session import HostSession, SessionGrantSet, SessionRegistry
from codology.read.query import OrderBy, Principal, ReadGrant, query
from codology.resume_adapter import ResumeSQLiteProvider
from codology.waiting import RequiredApproval, decode_awaiting
from examples.break_glass_access import database, wiring
from examples.break_glass_access.access_control import GrantRequest
from examples.break_glass_access.security_audit import AuditSession

TENANT = "tenant-a"
TENANT_B = "tenant-b"
SCOPE = "team-1"
OTHER_SCOPE = "team-2"
REQUESTER = "requester-alpha"
APPROVER = "approver-dana"
APPROVER_B = "approver-bravo"
OUTSIDER = "outsider-eve"
REQUEST_KEY = "approval-request-1"

GRANT_REQUEST = wiring.GRANT_KEY
AUDIT_SESSION = wiring.AUDIT_KEY
ACTION = wiring.ROOT_KEY
CHILD_ACTION = wiring.CHILD_KEY

ROOT_CLAIM = PermissionClaim(ACTION.identity, "approve", wiring.GRANT_PERMISSION)
CHILD_CLAIM = PermissionClaim(CHILD_ACTION.identity, "record", wiring.SESSION_PERMISSION)
GRANT_CLAIM = PermissionClaim(GRANT_REQUEST.identity, "read", wiring.GRANT_READ)
AUDIT_CLAIM = PermissionClaim(AUDIT_SESSION.identity, "read", wiring.AUDIT_READ)
RECORD_CLAIM = PermissionClaim(ACTION.identity, "approve", EXECUTION_READ_PERMISSION)


@dataclass(slots=True)
class Fixture:
    root: Path
    authority: AuthorityStore
    business: Path
    surface: BreakGlassSurface
    provider: ResumeSQLiteProvider


@dataclass(slots=True)
class Session:
    registry: SessionRegistry
    policy: HostPolicyAuthority
    ticket: HostSession
    grants: SessionGrantSet


def grant_permission(
    authority: AuthorityStore,
    subject: str,
    tenant: str,
    operation: str,
    definition: str,
    action: str,
    scope: str,
) -> None:
    authority.grant_permission(
        subject, tenant, operation, definition, action, scope, actor="operator"
    )


def provision(root: Path, *, approver_rows: str = "full") -> Fixture:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_tenant(TENANT, "Tenant A", actor="operator")
    authority.create_tenant(TENANT_B, "Tenant B", actor="operator")
    for subject in (REQUESTER, APPROVER, APPROVER_B, OUTSIDER):
        authority.create_account(
            subject, subject + "@example.test", actor="operator", credential_hash="hash"
        )
    authority.add_membership(REQUESTER, TENANT, actor="operator")
    authority.add_membership(APPROVER, TENANT, actor="operator")
    authority.add_membership(APPROVER_B, TENANT_B, actor="operator")
    authority.add_membership(OUTSIDER, TENANT, actor="operator")
    for operation, definition, action in (
        ("query", GRANT_REQUEST.identity, "read"),
        ("query", AUDIT_SESSION.identity, "read"),
        ("invoke", ACTION.identity, "approve"),
        ("invoke", CHILD_ACTION.identity, "record"),
        ("record", ACTION.identity, "approve"),
    ):
        grant_permission(authority, REQUESTER, TENANT, operation, definition, action, SCOPE)
    if approver_rows in ("full", "no_role", "no_permission"):
        if approver_rows != "no_permission":
            grant_permission(
                authority,
                APPROVER,
                TENANT,
                "approval",
                ACTION.identity,
                "approve",
                SCOPE,
            )
        if approver_rows != "no_role":
            authority.grant_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    if approver_rows == "wrong_scope":
        grant_permission(
            authority,
            APPROVER,
            TENANT,
            "approval",
            ACTION.identity,
            "approve",
            OTHER_SCOPE,
        )
        authority.grant_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, OTHER_SCOPE, actor="operator")
    grant_permission(
        authority,
        APPROVER_B,
        TENANT_B,
        "approval",
        ACTION.identity,
        "approve",
        SCOPE,
    )
    authority.grant_role(APPROVER_B, TENANT_B, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    business = wiring.install(root / "business.sqlite3", duration_minutes=90)
    base = wiring.sqlite_provider(business)
    provider = ResumeSQLiteProvider(base)
    surface = BreakGlassSurface(
        action=ACTION,
        request=GRANT_REQUEST,
        session=AUDIT_SESSION,
        linked=wiring.current_graph(),
        bound=wiring.bound_root(),
        provider=provider,
        claims=(ROOT_CLAIM, CHILD_CLAIM),
        read_claims={GRANT_REQUEST: GRANT_CLAIM, AUDIT_SESSION: AUDIT_CLAIM},
        record_claim=RECORD_CLAIM,
        scopes=(SCOPE,),
    )
    return Fixture(root, authority, business, surface, provider)


def read_resources() -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            GRANT_REQUEST,
            GrantRequest,
            (GRANT_CLAIM,),
            (SCOPE,),
            ("status", "duration_minutes", "sensitivity"),
            OrderBy("id"),
        ),
        ReadResource(
            AUDIT_SESSION,
            AuditSession,
            (AUDIT_CLAIM,),
            (SCOPE,),
            ("status",),
            OrderBy("id"),
        ),
    )


def open_session(
    fixture: Fixture, subject: str, tenant: str = TENANT, *, suffix: str = "one"
) -> Session:
    registry = SessionRegistry(fixture.authority)
    policy = HostPolicyAuthority(registry)
    ticket = registry.open(
        LoginIdentity(subject, 1),
        tenant=tenant,
        child="child-" + suffix,
        channel="channel-" + suffix,
    )
    grants = registry.authorize(ticket, child="child-" + suffix, channel="channel-" + suffix)
    return Session(registry, policy, ticket, grants)


def requester_toolset(
    fixture: Fixture, session: Session, *, suffix: str = "one"
) -> HostBreakGlassToolset:
    read = HostReadToolset(fixture.provider, read_resources())
    toolset = HostBreakGlassToolset(
        read,
        HostBreakGlassInvokeToolset(read, fixture.surface),
        HostBreakGlassResumeToolset(BreakGlassResumeContract(fixture.surface, fixture.authority)),
    )
    toolset.bind(
        session.ticket,
        child="child-" + suffix,
        channel="channel-" + suffix,
        policy=session.policy,
    )
    return toolset


def approver_toolset(
    fixture: Fixture, session: Session, *, suffix: str = "two"
) -> HostApprovalToolset:
    toolset = HostApprovalToolset(
        ApprovalContract(
            action=ACTION,
            action_name="approve",
            provider=fixture.provider,
            scopes=(SCOPE,),
        )
    )
    toolset.bind(
        session.ticket,
        child="child-" + suffix,
        channel="channel-" + suffix,
        policy=session.policy,
    )
    return toolset


def tool_call(call_id: str, tool: str, arguments: dict[str, object]) -> HostToolCall:
    return HostToolCall(call_id, "toolu-" + call_id, tool, arguments)


def reply_body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False, reply.texts
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def expect_refused(reply: ToolReply, text: str) -> None:
    assert reply.is_error is True
    assert reply.texts == (text,)


def query_handles(toolset: HostBreakGlassToolset, session: Session) -> tuple[str, str]:
    grant = reply_body(
        toolset.dispatch(
            tool_call(
                "query-grant",
                "host_read_query",
                {"definition": GRANT_REQUEST.identity, "limit": 10, "count": True},
            ),
            session.grants,
        )
    )
    audit = reply_body(
        toolset.dispatch(
            tool_call(
                "query-audit",
                "host_read_query",
                {"definition": AUDIT_SESSION.identity, "limit": 10, "count": True},
            ),
            session.grants,
        )
    )
    grant_row = cast(dict[str, object], cast(list[object], grant["rows"])[0])
    audit_row = cast(dict[str, object], cast(list[object], audit["rows"])[0])
    return cast(str, grant_row["handle"]), cast(str, audit_row["handle"])


def enter_pending(
    fixture: Fixture,
    session: Session,
    toolset: HostBreakGlassToolset,
    *,
    request_key: str = REQUEST_KEY,
) -> dict[str, object]:
    request_handle, session_handle = query_handles(toolset, session)
    reply = toolset.dispatch(
        tool_call(
            "invoke",
            INVOKE_TOOL_NAME,
            {
                "request_handle": request_handle,
                "session_handle": session_handle,
                "reason": "break-glass evidence",
                "request_key": request_key,
            },
        ),
        session.grants,
    )
    body = reply_body(reply)
    assert body["status"] == "AWAITING_APPROVAL", body
    return body


def read_pending(
    toolset: HostApprovalToolset, session: Session, execution_id: str
) -> dict[str, object]:
    return reply_body(
        toolset.dispatch(
            tool_call("pending", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            session.grants,
        )
    )


def decide(
    toolset: HostApprovalToolset,
    session: Session,
    execution_id: str,
    fingerprint: str,
    *,
    decision: str = "approve",
    reason: str = "security officer approved",
    call_id: str = "decide",
) -> ToolReply:
    return toolset.dispatch(
        tool_call(
            call_id,
            DECIDE_TOOL_NAME,
            {
                "execution_id": execution_id,
                "intent_fingerprint": fingerprint,
                "decision": decision,
                "reason": reason,
            },
        ),
        session.grants,
    )


def request_resume(
    toolset: HostBreakGlassToolset, session: Session, execution_id: str, *, call_id: str = "resume"
) -> ToolReply:
    return toolset.dispatch(
        tool_call(call_id, RESUME_TOOL_NAME, {"execution_id": execution_id}),
        session.grants,
    )


def read_state(path: Path) -> tuple[object, ...]:
    return (
        database.grant_state(path),
        database.session_state(path),
        database.ledger_state(path),
        len(database.outbox_state(path)),
        database.count_rows(path, "approval_decisions"),
        database.count_rows(path, "approval_audit"),
        database.count_rows(path, "approval_resume_outcomes"),
        database.count_rows(path, "local_notifications"),
        database.count_rows(path, "effect_delivery"),
    )


def read_awaiting_state(path: Path) -> tuple[object, ...]:
    state = read_state(path)
    return (state[0], state[1], state[2], state[3], state[7], state[8])


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-approval" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def seed_waiting(fixture: Fixture, session: Session, *, expiration: str) -> str:
    """Create a pending execution through the engine with a pinned deadline."""
    principal = Principal(
        REQUESTER,
        TENANT,
        frozenset(
            {
                wiring.GRANT_READ,
                wiring.AUDIT_READ,
                wiring.GRANT_PERMISSION,
                wiring.SESSION_PERMISSION,
                EXECUTION_READ_PERMISSION,
            }
        ),
    )
    grants = {
        GRANT_REQUEST: ReadGrant(REQUESTER, GRANT_REQUEST, TENANT, (SCOPE,), wiring.GRANT_READ),
        AUDIT_SESSION: ReadGrant(REQUESTER, AUDIT_SESSION, TENANT, (SCOPE,), wiring.AUDIT_READ),
    }
    grant_page = query(
        provider=fixture.provider,
        principal=principal,
        grant=grants[GRANT_REQUEST],
        from_=GRANT_REQUEST,
        target=GrantRequest,
        order=OrderBy("id"),
        limit=1,
    )
    audit_page = query(
        provider=fixture.provider,
        principal=principal,
        grant=grants[AUDIT_SESSION],
        from_=AUDIT_SESSION,
        target=AuditSession,
        order=OrderBy("id"),
        limit=1,
    )
    result = invoke(
        linked=wiring.current_graph(),
        action=ACTION,
        bound=wiring.bound_root(),
        provider=fixture.provider,
        principal=principal,
        grants=grants,
        parameters={
            "request": grant_page.rows[0].as_ref(),
            "session": audit_page.rows[0].as_ref(),
            "reason": "expired evidence",
        },
        request_key="expired-request-1",
        approval_expires_at=expiration,
    )
    assert result.attempt.code == "AWAITING_APPROVAL"
    assert result.execution is not None
    execution_id = result.execution.execution_id
    snapshot = fixture.provider.find_execution(execution_id)
    assert isinstance(snapshot, ExecutionSnapshot)
    waiting = decode_awaiting(snapshot.payload)
    assert waiting is not None
    approval: RequiredApproval = waiting.required_approval
    assert approval.expires_at == expiration
    return execution_id

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology import EXECUTION_READ_PERMISSION
from codology.decision import ExecutionSnapshot
from codology.engine import invoke
from codology.host_approval import (
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
    ApprovalContract,
    HostApprovalToolset,
)
from codology.host_authority import AuthorityStore
from codology.host_break_glass import (
    INVOKE_TOOL_NAME,
    RESUME_TOOL_NAME,
    BreakGlassResumeContract,
    BreakGlassSurface,
    HostBreakGlassInvokeToolset,
    HostBreakGlassResumeToolset,
    HostBreakGlassToolset,
)
from codology.host_business import HostReadToolset, ReadResource
from codology.host_login import LoginIdentity
from codology.host_policy import HostPolicyAuthority, PermissionClaim
from codology.host_rpc import HostToolCall, ToolReply
from codology.host_session import HostSession, SessionGrantSet, SessionRegistry
from codology.query import OrderBy, Principal, ReadGrant, query
from codology.resume_adapter import ResumeSQLiteProvider
from codology.waiting import RequiredApproval, decode_awaiting
from examples.break_glass_access import database, wiring
from examples.break_glass_access.access_control import GrantRequest
from examples.break_glass_access.security_audit import AuditSession

TENANT = "tenant-a"
TENANT_B = "tenant-b"
SCOPE = "team-1"
OTHER_SCOPE = "team-2"
REQUESTER = "requester-alpha"
APPROVER = "approver-dana"
APPROVER_B = "approver-bravo"
OUTSIDER = "outsider-eve"
REQUEST_KEY = "approval-request-1"

GRANT_REQUEST = wiring.GRANT_KEY
AUDIT_SESSION = wiring.AUDIT_KEY
ACTION = wiring.ROOT_KEY
CHILD_ACTION = wiring.CHILD_KEY

ROOT_CLAIM = PermissionClaim(ACTION.identity, "approve", wiring.GRANT_PERMISSION)
CHILD_CLAIM = PermissionClaim(CHILD_ACTION.identity, "record", wiring.SESSION_PERMISSION)
GRANT_CLAIM = PermissionClaim(GRANT_REQUEST.identity, "read", wiring.GRANT_READ)
AUDIT_CLAIM = PermissionClaim(AUDIT_SESSION.identity, "read", wiring.AUDIT_READ)
RECORD_CLAIM = PermissionClaim(ACTION.identity, "approve", EXECUTION_READ_PERMISSION)


@dataclass(slots=True)
class Fixture:
    root: Path
    authority: AuthorityStore
    business: Path
    surface: BreakGlassSurface
    provider: ResumeSQLiteProvider


@dataclass(slots=True)
class Session:
    registry: SessionRegistry
    policy: HostPolicyAuthority
    ticket: HostSession
    grants: SessionGrantSet


def grant_permission(
    authority: AuthorityStore,
    subject: str,
    tenant: str,
    operation: str,
    definition: str,
    action: str,
    scope: str,
) -> None:
    authority.grant_permission(
        subject, tenant, operation, definition, action, scope, actor="operator"
    )


def provision(root: Path, *, approver_rows: str = "full") -> Fixture:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_tenant(TENANT, "Tenant A", actor="operator")
    authority.create_tenant(TENANT_B, "Tenant B", actor="operator")
    for subject in (REQUESTER, APPROVER, APPROVER_B, OUTSIDER):
        authority.create_account(
            subject, subject + "@example.test", actor="operator", credential_hash="hash"
        )
    authority.add_membership(REQUESTER, TENANT, actor="operator")
    authority.add_membership(APPROVER, TENANT, actor="operator")
    authority.add_membership(APPROVER_B, TENANT_B, actor="operator")
    authority.add_membership(OUTSIDER, TENANT, actor="operator")
    for operation, definition, action in (
        ("query", GRANT_REQUEST.identity, "read"),
        ("query", AUDIT_SESSION.identity, "read"),
        ("invoke", ACTION.identity, "approve"),
        ("invoke", CHILD_ACTION.identity, "record"),
        ("record", ACTION.identity, "approve"),
    ):
        grant_permission(authority, REQUESTER, TENANT, operation, definition, action, SCOPE)
    if approver_rows in ("full", "no_role", "no_permission"):
        if approver_rows != "no_permission":
            grant_permission(
                authority,
                APPROVER,
                TENANT,
                "approval",
                ACTION.identity,
                "approve",
                SCOPE,
            )
        if approver_rows != "no_role":
            authority.grant_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    if approver_rows == "wrong_scope":
        grant_permission(
            authority,
            APPROVER,
            TENANT,
            "approval",
            ACTION.identity,
            "approve",
            OTHER_SCOPE,
        )
        authority.grant_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, OTHER_SCOPE, actor="operator")
    grant_permission(
        authority,
        APPROVER_B,
        TENANT_B,
        "approval",
        ACTION.identity,
        "approve",
        SCOPE,
    )
    authority.grant_role(APPROVER_B, TENANT_B, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    business = wiring.install(root / "business.sqlite3", duration_minutes=90)
    base = wiring.sqlite_provider(business)
    provider = ResumeSQLiteProvider(base)
    surface = BreakGlassSurface(
        action=ACTION,
        request=GRANT_REQUEST,
        session=AUDIT_SESSION,
        linked=wiring.current_graph(),
        bound=wiring.bound_root(),
        provider=provider,
        claims=(ROOT_CLAIM, CHILD_CLAIM),
        read_claims={GRANT_REQUEST: GRANT_CLAIM, AUDIT_SESSION: AUDIT_CLAIM},
        record_claim=RECORD_CLAIM,
        scopes=(SCOPE,),
    )
    return Fixture(root, authority, business, surface, provider)


def read_resources() -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            GRANT_REQUEST,
            GrantRequest,
            (GRANT_CLAIM,),
            (SCOPE,),
            ("status", "duration_minutes", "sensitivity"),
            OrderBy("id"),
        ),
        ReadResource(
            AUDIT_SESSION,
            AuditSession,
            (AUDIT_CLAIM,),
            (SCOPE,),
            ("status",),
            OrderBy("id"),
        ),
    )


def open_session(
    fixture: Fixture, subject: str, tenant: str = TENANT, *, suffix: str = "one"
) -> Session:
    registry = SessionRegistry(fixture.authority)
    policy = HostPolicyAuthority(registry)
    ticket = registry.open(
        LoginIdentity(subject, 1),
        tenant=tenant,
        child="child-" + suffix,
        channel="channel-" + suffix,
    )
    grants = registry.authorize(ticket, child="child-" + suffix, channel="channel-" + suffix)
    return Session(registry, policy, ticket, grants)


def requester_toolset(
    fixture: Fixture, session: Session, *, suffix: str = "one"
) -> HostBreakGlassToolset:
    read = HostReadToolset(fixture.provider, read_resources())
    toolset = HostBreakGlassToolset(
        read,
        HostBreakGlassInvokeToolset(read, fixture.surface),
        HostBreakGlassResumeToolset(BreakGlassResumeContract(fixture.surface, fixture.authority)),
    )
    toolset.bind(
        session.ticket,
        child="child-" + suffix,
        channel="channel-" + suffix,
        policy=session.policy,
    )
    return toolset


def approver_toolset(
    fixture: Fixture, session: Session, *, suffix: str = "two"
) -> HostApprovalToolset:
    toolset = HostApprovalToolset(
        ApprovalContract(
            action=ACTION,
            action_name="approve",
            provider=fixture.provider,
            scopes=(SCOPE,),
        )
    )
    toolset.bind(
        session.ticket,
        child="child-" + suffix,
        channel="channel-" + suffix,
        policy=session.policy,
    )
    return toolset


def tool_call(call_id: str, tool: str, arguments: dict[str, object]) -> HostToolCall:
    return HostToolCall(call_id, "toolu-" + call_id, tool, arguments)


def reply_body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False, reply.texts
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def expect_refused(reply: ToolReply, text: str) -> None:
    assert reply.is_error is True
    assert reply.texts == (text,)


def query_handles(toolset: HostBreakGlassToolset, session: Session) -> tuple[str, str]:
    grant = reply_body(
        toolset.dispatch(
            tool_call(
                "query-grant",
                "host_read_query",
                {"definition": GRANT_REQUEST.identity, "limit": 10, "count": True},
            ),
            session.grants,
        )
    )
    audit = reply_body(
        toolset.dispatch(
            tool_call(
                "query-audit",
                "host_read_query",
                {"definition": AUDIT_SESSION.identity, "limit": 10, "count": True},
            ),
            session.grants,
        )
    )
    grant_row = cast(dict[str, object], cast(list[object], grant["rows"])[0])
    audit_row = cast(dict[str, object], cast(list[object], audit["rows"])[0])
    return cast(str, grant_row["handle"]), cast(str, audit_row["handle"])


def enter_pending(
    fixture: Fixture,
    session: Session,
    toolset: HostBreakGlassToolset,
    *,
    request_key: str = REQUEST_KEY,
) -> dict[str, object]:
    request_handle, session_handle = query_handles(toolset, session)
    reply = toolset.dispatch(
        tool_call(
            "invoke",
            INVOKE_TOOL_NAME,
            {
                "request_handle": request_handle,
                "session_handle": session_handle,
                "reason": "break-glass evidence",
                "request_key": request_key,
            },
        ),
        session.grants,
    )
    body = reply_body(reply)
    assert body["status"] == "AWAITING_APPROVAL", body
    return body


def read_pending(
    toolset: HostApprovalToolset, session: Session, execution_id: str
) -> dict[str, object]:
    return reply_body(
        toolset.dispatch(
            tool_call("pending", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            session.grants,
        )
    )


def decide(
    toolset: HostApprovalToolset,
    session: Session,
    execution_id: str,
    fingerprint: str,
    *,
    decision: str = "approve",
    reason: str = "security officer approved",
    call_id: str = "decide",
) -> ToolReply:
    return toolset.dispatch(
        tool_call(
            call_id,
            DECIDE_TOOL_NAME,
            {
                "execution_id": execution_id,
                "intent_fingerprint": fingerprint,
                "decision": decision,
                "reason": reason,
            },
        ),
        session.grants,
    )


def request_resume(
    toolset: HostBreakGlassToolset, session: Session, execution_id: str, *, call_id: str = "resume"
) -> ToolReply:
    return toolset.dispatch(
        tool_call(call_id, RESUME_TOOL_NAME, {"execution_id": execution_id}),
        session.grants,
    )


def read_state(path: Path) -> tuple[object, ...]:
    return (
        database.grant_state(path),
        database.session_state(path),
        database.ledger_state(path),
        len(database.outbox_state(path)),
        database.count_rows(path, "approval_decisions"),
        database.count_rows(path, "approval_audit"),
        database.count_rows(path, "approval_resume_outcomes"),
        database.count_rows(path, "local_notifications"),
        database.count_rows(path, "effect_delivery"),
    )


def read_awaiting_state(path: Path) -> tuple[object, ...]:
    state = read_state(path)
    return (state[0], state[1], state[2], state[3], state[7], state[8])


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-approval" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def seed_waiting(fixture: Fixture, session: Session, *, expiration: str) -> str:
    """Create a pending execution through the engine with a pinned deadline."""
    principal = Principal(
        REQUESTER,
        TENANT,
        frozenset(
            {
                wiring.GRANT_READ,
                wiring.AUDIT_READ,
                wiring.GRANT_PERMISSION,
                wiring.SESSION_PERMISSION,
                EXECUTION_READ_PERMISSION,
            }
        ),
    )
    grants = {
        GRANT_REQUEST: ReadGrant(REQUESTER, GRANT_REQUEST, TENANT, (SCOPE,), wiring.GRANT_READ),
        AUDIT_SESSION: ReadGrant(REQUESTER, AUDIT_SESSION, TENANT, (SCOPE,), wiring.AUDIT_READ),
    }
    grant_page = query(
        provider=fixture.provider,
        principal=principal,
        grant=grants[GRANT_REQUEST],
        from_=GRANT_REQUEST,
        target=GrantRequest,
        order=OrderBy("id"),
        limit=1,
    )
    audit_page = query(
        provider=fixture.provider,
        principal=principal,
        grant=grants[AUDIT_SESSION],
        from_=AUDIT_SESSION,
        target=AuditSession,
        order=OrderBy("id"),
        limit=1,
    )
    result = invoke(
        linked=wiring.current_graph(),
        action=ACTION,
        bound=wiring.bound_root(),
        provider=fixture.provider,
        principal=principal,
        grants=grants,
        parameters={
            "request": grant_page.rows[0].as_ref(),
            "session": audit_page.rows[0].as_ref(),
            "reason": "expired evidence",
        },
        request_key="expired-request-1",
        approval_expires_at=expiration,
    )
    assert result.attempt.code == "AWAITING_APPROVAL"
    assert result.execution is not None
    execution_id = result.execution.execution_id
    snapshot = fixture.provider.find_execution(execution_id)
    assert isinstance(snapshot, ExecutionSnapshot)
    waiting = decode_awaiting(snapshot.payload)
    assert waiting is not None
    approval: RequiredApproval = waiting.required_approval
    assert approval.expires_at == expiration
    return execution_id
