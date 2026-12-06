"""Opt-in live proof: real OMP turns approve and resume a break-glass request.

Run with ``CODOLOGY_HOST_APPROVAL_LIVE=1 uv run pytest -q -s
tests/test_host_approval_live.py``. The test is skipped by default because it
needs the operator-approved OMP build, its authenticated provider profile and
model turns. The profile is used only through the existing launcher mechanism;
no provider value is read, copied or printed. The synthetic host credentials
are generated in-process and reach only the host verifier.

Three genuine turns cover the slice: the requester reads both fixtures and
enters the approval gate, a separately authenticated approver reads the
material intent and records the callback, and a fresh requester login resumes
the pinned execution. Every business and approval fact is compared with an
independent SQLite connection. Only non-secret correlation, keys, statuses and
revisions are printed.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import time
from collections.abc import Iterator
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from host_operator_support import FAST, ScriptedConsole

from codology import EXECUTION_READ_PERMISSION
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
from codology.host_business import (
    QUERY_TOOL_NAME,
    RESOLVE_TOOL_NAME,
    HostReadToolset,
    ReadResource,
)
from codology.host_operator import (
    HostToolset,
    OperatorSession,
    OperatorSessionReceipt,
    OperatorSessionRefused,
    OperatorSessionRequest,
)
from codology.host_policy import PermissionClaim
from codology.host_rpc import ServedCall
from codology.read.query import OrderBy
from codology.resume_adapter import ResumeSQLiteProvider
from examples.break_glass_access import database, wiring
from examples.break_glass_access.access_control import GrantRequest
from examples.break_glass_access.security_audit import AuditSession

TENANT = "tenant-a"
SCOPE = "team-1"
REQUESTER = "live-break-glass-requester"
APPROVER = "live-break-glass-approver"
REQUESTER_LOGIN = "break-glass-requester@example.test"
APPROVER_LOGIN = "break-glass-approver@example.test"
REQUESTER_PASSWORD: str = secrets.token_urlsafe(24)
APPROVER_PASSWORD: str = secrets.token_urlsafe(24)
REQUEST_KEY = "live-approval-1"

GRANT_REQUEST = wiring.GRANT_KEY
AUDIT_SESSION = wiring.AUDIT_KEY
ACTION = wiring.ROOT_KEY
CHILD_ACTION = wiring.CHILD_KEY

ROOT_CLAIM = PermissionClaim(ACTION.identity, "approve", wiring.GRANT_PERMISSION)
CHILD_CLAIM = PermissionClaim(CHILD_ACTION.identity, "record", wiring.SESSION_PERMISSION)
GRANT_CLAIM = PermissionClaim(GRANT_REQUEST.identity, "read", wiring.GRANT_READ)
AUDIT_CLAIM = PermissionClaim(AUDIT_SESSION.identity, "read", wiring.AUDIT_READ)
RECORD_CLAIM = PermissionClaim(ACTION.identity, "approve", EXECUTION_READ_PERMISSION)

_REQUEST_PROMPT = (
    'Call host_read_query exactly once with {"definition":"access_control.grant_request",'
    '"limit":10,"count":true}. Wait for its result. Then call host_read_query exactly '
    'once with {"definition":"security_audit.session","limit":10,"count":true}. Wait '
    "for its result. Then call host_break_glass_invoke exactly once with the handle of "
    'the row whose key is "AGR-1" as "request_handle", the handle of the row whose key '
    'is "AS-1" as "session_handle", "reason":"break-glass live evidence" and '
    '"request_key":"live-approval-1". Wait for its result, then stop. Call these one '
    "at a time and do not call any other tool."
)

pytestmark = pytest.mark.skipif(
    os.environ.get("CODOLOGY_HOST_APPROVAL_LIVE") != "1",
    reason="real OMP model turns and provider profile are opt-in",
)


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-approval-live" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    (path / "workspace-requester").mkdir()
    (path / "workspace-approver").mkdir()
    (path / "workspace-resume").mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _grant(
    authority: AuthorityStore,
    subject: str,
    operation: str,
    definition: str,
    action: str,
) -> None:
    authority.grant_permission(
        subject, TENANT, operation, definition, action, SCOPE, actor="operator"
    )


def provision(
    root: Path,
) -> tuple[AuthorityStore, Path, BreakGlassSurface, ResumeSQLiteProvider]:
    business = wiring.install(root / "business.sqlite3", duration_minutes=90)
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_tenant(TENANT, "Tenant A", actor="operator")
    authority.create_account(
        REQUESTER,
        REQUESTER_LOGIN,
        actor="operator",
        credential_hash=FAST.hash_password(REQUESTER_PASSWORD),
    )
    authority.create_account(
        APPROVER,
        APPROVER_LOGIN,
        actor="operator",
        credential_hash=FAST.hash_password(APPROVER_PASSWORD),
    )
    authority.add_membership(REQUESTER, TENANT, actor="operator")
    authority.add_membership(APPROVER, TENANT, actor="operator")
    for operation, definition, action in (
        ("query", GRANT_REQUEST.identity, "read"),
        ("query", AUDIT_SESSION.identity, "read"),
        ("invoke", ACTION.identity, "approve"),
        ("invoke", CHILD_ACTION.identity, "record"),
        ("record", ACTION.identity, "approve"),
    ):
        _grant(authority, REQUESTER, operation, definition, action)
    _grant(authority, APPROVER, "approval", ACTION.identity, "approve")
    authority.grant_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    provider = ResumeSQLiteProvider(wiring.sqlite_provider(business))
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
    return authority, business, surface, provider


def _resources() -> tuple[ReadResource, ...]:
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


def requester_toolset(
    surface: BreakGlassSurface, authority: AuthorityStore, provider: ResumeSQLiteProvider
) -> HostBreakGlassToolset:
    read = HostReadToolset(provider, _resources())
    return HostBreakGlassToolset(
        read,
        HostBreakGlassInvokeToolset(read, surface),
        HostBreakGlassResumeToolset(BreakGlassResumeContract(surface, authority)),
    )


def approval_toolset(provider: ResumeSQLiteProvider) -> HostApprovalToolset:
    return HostApprovalToolset(
        ApprovalContract(
            action=ACTION,
            action_name="approve",
            provider=provider,
            scopes=(SCOPE,),
        )
    )


def calls_for(served: list[ServedCall], name: str) -> list[ServedCall]:
    return [item for item in served if item.call.tool_name == name]


def collect(session: OperatorSession, *, name: str, expected: int) -> list[ServedCall]:
    served: list[ServedCall] = []
    for _ in range(12):
        try:
            served.append(session.serve())
        except OperatorSessionRefused as refused:
            if refused.detail == "timeout":
                break
            raise
        if len(calls_for(served, name)) >= expected:
            break
    return served


def body(item: ServedCall) -> dict[str, object]:
    assert item.reply is not None and item.reply.is_error is False, item.reply
    parsed = json.loads(item.reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def described(served: list[ServedCall]) -> str:
    return json.dumps(
        [
            {
                "tool": item.call.tool_name,
                "outcome": item.outcome,
                "error": None if item.reply is None else item.reply.is_error,
            }
            for item in served
        ],
        sort_keys=True,
    )


def state(path: Path) -> tuple[object, ...]:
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


def _open(
    authority: AuthorityStore,
    root: Path,
    *,
    login: str,
    password: str,
    workspace: str,
    toolset: HostToolset,
) -> tuple[OperatorSession, OperatorSessionReceipt]:
    session = OperatorSession(
        authority,
        ScriptedConsole(secrets=(password,)),
        root / ("guard-" + workspace + ".sqlite3"),
        clock=time.monotonic,
        password_profile=FAST,
        toolset=toolset,
        call_timeout=120.0,
        dispatch_timeout=60.0,
    )
    receipt = session.open(
        OperatorSessionRequest(
            login_name=login,
            tenant_id=TENANT,
            workspace=root / workspace,
            provider_credentials="omp_profile",
        )
    )
    assert receipt.subject in (REQUESTER, APPROVER)
    assert receipt.tenant == TENANT
    assert receipt.provider_credential_channel == "omp_profile"
    return session, receipt


def test_real_omp_request_approval_and_resume(root: Path) -> None:
    authority, business, surface, provider = provision(root)

    requester_session, requester_receipt = _open(
        authority,
        root,
        login=REQUESTER_LOGIN,
        password=REQUESTER_PASSWORD,
        workspace="workspace-requester",
        toolset=requester_toolset(surface, authority, provider),
    )
    try:
        assert set(requester_receipt.registered_tools) == {
            QUERY_TOOL_NAME,
            RESOLVE_TOOL_NAME,
            INVOKE_TOOL_NAME,
            RESUME_TOOL_NAME,
        }
        requester_session.prompt(_REQUEST_PROMPT)
        served = collect(requester_session, name=INVOKE_TOOL_NAME, expected=1)
        invokes = calls_for(served, INVOKE_TOOL_NAME)
        assert len(invokes) == 1, described(served)
        waiting = body(invokes[0])
        assert waiting["status"] == "AWAITING_APPROVAL", described(served)
        execution_id = cast(str, waiting["execution_id"])
        assert state(business)[:6] == (
            ("PENDING", 90, "ROUTINE", 1),
            ("NEW", 1),
            [("1.0.0", "AWAITING_APPROVAL", execution_id)],
            0,
            0,
            0,
        )
        request_call = invokes[0].call.id
        requester_status = requester_session.close()
        assert requester_status.child_closed is True
    finally:
        with contextlib.suppress(Exception):
            requester_session.close()

    approver_session, approver_receipt = _open(
        authority,
        root,
        login=APPROVER_LOGIN,
        password=APPROVER_PASSWORD,
        workspace="workspace-approver",
        toolset=approval_toolset(provider),
    )
    try:
        assert set(approver_receipt.registered_tools) == {
            PENDING_TOOL_NAME,
            DECIDE_TOOL_NAME,
        }
        approver_session.prompt(
            "Call host_approval_pending exactly once with "
            + json.dumps({"execution_id": execution_id})
            + ". Wait for its result. Then call host_approval_decide exactly once with "
            "the same execution_id, the exact intent_fingerprint value returned by the "
            'pending call, decision "approve" and reason "security officer approved". '
            "Wait for its result, then stop. Do not call any other tool."
        )
        approved_calls = collect(approver_session, name=DECIDE_TOOL_NAME, expected=1)
        pendings = calls_for(approved_calls, PENDING_TOOL_NAME)
        decisions = calls_for(approved_calls, DECIDE_TOOL_NAME)
        assert len(pendings) == 1 and len(decisions) == 1, described(approved_calls)
        pending = body(pendings[0])
        assert pending["requester"] == REQUESTER
        assert pending["role"] == wiring.APPROVAL_ROLE
        assert pending["scope"] == [SCOPE]
        approval_body = body(decisions[0])
        assert approval_body["status"] == "AWAITING_APPROVAL"
        assert approval_body["decision"] == "APPROVE"
        approval_call = decisions[0].call.id
        pending_call = pendings[0].call.id
        after_callback = state(business)
        assert after_callback[:7] == (
            ("PENDING", 90, "ROUTINE", 1),
            ("NEW", 1),
            [("1.0.0", "AWAITING_APPROVAL", execution_id)],
            0,
            1,
            1,
            0,
        )
        assert approver_session.close().child_closed is True
    finally:
        with contextlib.suppress(Exception):
            approver_session.close()

    resume_session, _ = _open(
        authority,
        root,
        login=REQUESTER_LOGIN,
        password=REQUESTER_PASSWORD,
        workspace="workspace-resume",
        toolset=requester_toolset(surface, authority, provider),
    )
    try:
        resume_session.prompt(
            "Call host_break_glass_resume exactly once with "
            + json.dumps({"execution_id": execution_id})
            + ". Wait for its result, then stop. Do not call any other tool."
        )
        served = collect(resume_session, name=RESUME_TOOL_NAME, expected=1)
        resumes = calls_for(served, RESUME_TOOL_NAME)
        assert len(resumes) == 1, described(served)
        finished = body(resumes[0])
        assert finished["status"] == "COMMITTED", described(served)
        assert finished["execution_id"] == execution_id
        committed = cast(list[object], finished["committed"])
        assert {cast(dict[str, object], item)["key"] for item in committed} == {
            "AGR-1",
            "AS-1",
        }
        resume_call = resumes[0].call.id
        final = state(business)
        assert final == (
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
        assert resume_session.close().child_closed is True
    finally:
        with contextlib.suppress(Exception):
            resume_session.close()

    print(
        "LIVE_APPROVAL "
        + json.dumps(
            {
                "request_call": request_call,
                "pending_call": pending_call,
                "approval_call": approval_call,
                "resume_call": resume_call,
                "execution_id": execution_id,
                "requester_subject": REQUESTER,
                "approver_subject": APPROVER,
                "tenant": TENANT,
                "status": "COMMITTED",
                "committed_keys": sorted(
                    cast(str, cast(dict[str, object], item)["key"]) for item in committed
                ),
                "provider_credentials": "omp_profile",
            },
            sort_keys=True,
        )
    )

Run with ``CODOLOGY_HOST_APPROVAL_LIVE=1 uv run pytest -q -s
tests/test_host_approval_live.py``. The test is skipped by default because it
needs the operator-approved OMP build, its authenticated provider profile and
model turns. The profile is used only through the existing launcher mechanism;
no provider value is read, copied or printed. The synthetic host credentials
are generated in-process and reach only the host verifier.

Three genuine turns cover the slice: the requester reads both fixtures and
enters the approval gate, a separately authenticated approver reads the
material intent and records the callback, and a fresh requester login resumes
the pinned execution. Every business and approval fact is compared with an
independent SQLite connection. Only non-secret correlation, keys, statuses and
revisions are printed.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import time
from collections.abc import Iterator
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from host_operator_support import FAST, ScriptedConsole

from codology import EXECUTION_READ_PERMISSION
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
from codology.host_business import (
    QUERY_TOOL_NAME,
    RESOLVE_TOOL_NAME,
    HostReadToolset,
    ReadResource,
)
from codology.host_operator import (
    HostToolset,
    OperatorSession,
    OperatorSessionReceipt,
    OperatorSessionRefused,
    OperatorSessionRequest,
)
from codology.host_policy import PermissionClaim
from codology.host_rpc import ServedCall
from codology.query import OrderBy
from codology.resume_adapter import ResumeSQLiteProvider
from examples.break_glass_access import database, wiring
from examples.break_glass_access.access_control import GrantRequest
from examples.break_glass_access.security_audit import AuditSession

TENANT = "tenant-a"
SCOPE = "team-1"
REQUESTER = "live-break-glass-requester"
APPROVER = "live-break-glass-approver"
REQUESTER_LOGIN = "break-glass-requester@example.test"
APPROVER_LOGIN = "break-glass-approver@example.test"
REQUESTER_PASSWORD: str = secrets.token_urlsafe(24)
APPROVER_PASSWORD: str = secrets.token_urlsafe(24)
REQUEST_KEY = "live-approval-1"

GRANT_REQUEST = wiring.GRANT_KEY
AUDIT_SESSION = wiring.AUDIT_KEY
ACTION = wiring.ROOT_KEY
CHILD_ACTION = wiring.CHILD_KEY

ROOT_CLAIM = PermissionClaim(ACTION.identity, "approve", wiring.GRANT_PERMISSION)
CHILD_CLAIM = PermissionClaim(CHILD_ACTION.identity, "record", wiring.SESSION_PERMISSION)
GRANT_CLAIM = PermissionClaim(GRANT_REQUEST.identity, "read", wiring.GRANT_READ)
AUDIT_CLAIM = PermissionClaim(AUDIT_SESSION.identity, "read", wiring.AUDIT_READ)
RECORD_CLAIM = PermissionClaim(ACTION.identity, "approve", EXECUTION_READ_PERMISSION)

_REQUEST_PROMPT = (
    'Call host_read_query exactly once with {"definition":"access_control.grant_request",'
    '"limit":10,"count":true}. Wait for its result. Then call host_read_query exactly '
    'once with {"definition":"security_audit.session","limit":10,"count":true}. Wait '
    "for its result. Then call host_break_glass_invoke exactly once with the handle of "
    'the row whose key is "AGR-1" as "request_handle", the handle of the row whose key '
    'is "AS-1" as "session_handle", "reason":"break-glass live evidence" and '
    '"request_key":"live-approval-1". Wait for its result, then stop. Call these one '
    "at a time and do not call any other tool."
)

pytestmark = pytest.mark.skipif(
    os.environ.get("CODOLOGY_HOST_APPROVAL_LIVE") != "1",
    reason="real OMP model turns and provider profile are opt-in",
)


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-approval-live" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    (path / "workspace-requester").mkdir()
    (path / "workspace-approver").mkdir()
    (path / "workspace-resume").mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _grant(
    authority: AuthorityStore,
    subject: str,
    operation: str,
    definition: str,
    action: str,
) -> None:
    authority.grant_permission(
        subject, TENANT, operation, definition, action, SCOPE, actor="operator"
    )


def provision(
    root: Path,
) -> tuple[AuthorityStore, Path, BreakGlassSurface, ResumeSQLiteProvider]:
    business = wiring.install(root / "business.sqlite3", duration_minutes=90)
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_tenant(TENANT, "Tenant A", actor="operator")
    authority.create_account(
        REQUESTER,
        REQUESTER_LOGIN,
        actor="operator",
        credential_hash=FAST.hash_password(REQUESTER_PASSWORD),
    )
    authority.create_account(
        APPROVER,
        APPROVER_LOGIN,
        actor="operator",
        credential_hash=FAST.hash_password(APPROVER_PASSWORD),
    )
    authority.add_membership(REQUESTER, TENANT, actor="operator")
    authority.add_membership(APPROVER, TENANT, actor="operator")
    for operation, definition, action in (
        ("query", GRANT_REQUEST.identity, "read"),
        ("query", AUDIT_SESSION.identity, "read"),
        ("invoke", ACTION.identity, "approve"),
        ("invoke", CHILD_ACTION.identity, "record"),
        ("record", ACTION.identity, "approve"),
    ):
        _grant(authority, REQUESTER, operation, definition, action)
    _grant(authority, APPROVER, "approval", ACTION.identity, "approve")
    authority.grant_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    provider = ResumeSQLiteProvider(wiring.sqlite_provider(business))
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
    return authority, business, surface, provider


def _resources() -> tuple[ReadResource, ...]:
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


def requester_toolset(
    surface: BreakGlassSurface, authority: AuthorityStore, provider: ResumeSQLiteProvider
) -> HostBreakGlassToolset:
    read = HostReadToolset(provider, _resources())
    return HostBreakGlassToolset(
        read,
        HostBreakGlassInvokeToolset(read, surface),
        HostBreakGlassResumeToolset(BreakGlassResumeContract(surface, authority)),
    )


def approval_toolset(provider: ResumeSQLiteProvider) -> HostApprovalToolset:
    return HostApprovalToolset(
        ApprovalContract(
            action=ACTION,
            action_name="approve",
            provider=provider,
            scopes=(SCOPE,),
        )
    )


def calls_for(served: list[ServedCall], name: str) -> list[ServedCall]:
    return [item for item in served if item.call.tool_name == name]


def collect(session: OperatorSession, *, name: str, expected: int) -> list[ServedCall]:
    served: list[ServedCall] = []
    for _ in range(12):
        try:
            served.append(session.serve())
        except OperatorSessionRefused as refused:
            if refused.detail == "timeout":
                break
            raise
        if len(calls_for(served, name)) >= expected:
            break
    return served


def body(item: ServedCall) -> dict[str, object]:
    assert item.reply is not None and item.reply.is_error is False, item.reply
    parsed = json.loads(item.reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def described(served: list[ServedCall]) -> str:
    return json.dumps(
        [
            {
                "tool": item.call.tool_name,
                "outcome": item.outcome,
                "error": None if item.reply is None else item.reply.is_error,
            }
            for item in served
        ],
        sort_keys=True,
    )


def state(path: Path) -> tuple[object, ...]:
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


def _open(
    authority: AuthorityStore,
    root: Path,
    *,
    login: str,
    password: str,
    workspace: str,
    toolset: HostToolset,
) -> tuple[OperatorSession, OperatorSessionReceipt]:
    session = OperatorSession(
        authority,
        ScriptedConsole(secrets=(password,)),
        root / ("guard-" + workspace + ".sqlite3"),
        clock=time.monotonic,
        password_profile=FAST,
        toolset=toolset,
        call_timeout=120.0,
        dispatch_timeout=60.0,
    )
    receipt = session.open(
        OperatorSessionRequest(
            login_name=login,
            tenant_id=TENANT,
            workspace=root / workspace,
            provider_credentials="omp_profile",
        )
    )
    assert receipt.subject in (REQUESTER, APPROVER)
    assert receipt.tenant == TENANT
    assert receipt.provider_credential_channel == "omp_profile"
    return session, receipt


def test_real_omp_request_approval_and_resume(root: Path) -> None:
    authority, business, surface, provider = provision(root)

    requester_session, requester_receipt = _open(
        authority,
        root,
        login=REQUESTER_LOGIN,
        password=REQUESTER_PASSWORD,
        workspace="workspace-requester",
        toolset=requester_toolset(surface, authority, provider),
    )
    try:
        assert set(requester_receipt.registered_tools) == {
            QUERY_TOOL_NAME,
            RESOLVE_TOOL_NAME,
            INVOKE_TOOL_NAME,
            RESUME_TOOL_NAME,
        }
        requester_session.prompt(_REQUEST_PROMPT)
        served = collect(requester_session, name=INVOKE_TOOL_NAME, expected=1)
        invokes = calls_for(served, INVOKE_TOOL_NAME)
        assert len(invokes) == 1, described(served)
        waiting = body(invokes[0])
        assert waiting["status"] == "AWAITING_APPROVAL", described(served)
        execution_id = cast(str, waiting["execution_id"])
        assert state(business)[:6] == (
            ("PENDING", 90, "ROUTINE", 1),
            ("NEW", 1),
            [("1.0.0", "AWAITING_APPROVAL", execution_id)],
            0,
            0,
            0,
        )
        request_call = invokes[0].call.id
        requester_status = requester_session.close()
        assert requester_status.child_closed is True
    finally:
        with contextlib.suppress(Exception):
            requester_session.close()

    approver_session, approver_receipt = _open(
        authority,
        root,
        login=APPROVER_LOGIN,
        password=APPROVER_PASSWORD,
        workspace="workspace-approver",
        toolset=approval_toolset(provider),
    )
    try:
        assert set(approver_receipt.registered_tools) == {
            PENDING_TOOL_NAME,
            DECIDE_TOOL_NAME,
        }
        approver_session.prompt(
            "Call host_approval_pending exactly once with "
            + json.dumps({"execution_id": execution_id})
            + ". Wait for its result. Then call host_approval_decide exactly once with "
            "the same execution_id, the exact intent_fingerprint value returned by the "
            'pending call, decision "approve" and reason "security officer approved". '
            "Wait for its result, then stop. Do not call any other tool."
        )
        approved_calls = collect(approver_session, name=DECIDE_TOOL_NAME, expected=1)
        pendings = calls_for(approved_calls, PENDING_TOOL_NAME)
        decisions = calls_for(approved_calls, DECIDE_TOOL_NAME)
        assert len(pendings) == 1 and len(decisions) == 1, described(approved_calls)
        pending = body(pendings[0])
        assert pending["requester"] == REQUESTER
        assert pending["role"] == wiring.APPROVAL_ROLE
        assert pending["scope"] == [SCOPE]
        approval_body = body(decisions[0])
        assert approval_body["status"] == "AWAITING_APPROVAL"
        assert approval_body["decision"] == "APPROVE"
        approval_call = decisions[0].call.id
        pending_call = pendings[0].call.id
        after_callback = state(business)
        assert after_callback[:7] == (
            ("PENDING", 90, "ROUTINE", 1),
            ("NEW", 1),
            [("1.0.0", "AWAITING_APPROVAL", execution_id)],
            0,
            1,
            1,
            0,
        )
        assert approver_session.close().child_closed is True
    finally:
        with contextlib.suppress(Exception):
            approver_session.close()

    resume_session, _ = _open(
        authority,
        root,
        login=REQUESTER_LOGIN,
        password=REQUESTER_PASSWORD,
        workspace="workspace-resume",
        toolset=requester_toolset(surface, authority, provider),
    )
    try:
        resume_session.prompt(
            "Call host_break_glass_resume exactly once with "
            + json.dumps({"execution_id": execution_id})
            + ". Wait for its result, then stop. Do not call any other tool."
        )
        served = collect(resume_session, name=RESUME_TOOL_NAME, expected=1)
        resumes = calls_for(served, RESUME_TOOL_NAME)
        assert len(resumes) == 1, described(served)
        finished = body(resumes[0])
        assert finished["status"] == "COMMITTED", described(served)
        assert finished["execution_id"] == execution_id
        committed = cast(list[object], finished["committed"])
        assert {cast(dict[str, object], item)["key"] for item in committed} == {
            "AGR-1",
            "AS-1",
        }
        resume_call = resumes[0].call.id
        final = state(business)
        assert final == (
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
        assert resume_session.close().child_closed is True
    finally:
        with contextlib.suppress(Exception):
            resume_session.close()

    print(
        "LIVE_APPROVAL "
        + json.dumps(
            {
                "request_call": request_call,
                "pending_call": pending_call,
                "approval_call": approval_call,
                "resume_call": resume_call,
                "execution_id": execution_id,
                "requester_subject": REQUESTER,
                "approver_subject": APPROVER,
                "tenant": TENANT,
                "status": "COMMITTED",
                "committed_keys": sorted(
                    cast(str, cast(dict[str, object], item)["key"]) for item in committed
                ),
                "provider_credentials": "omp_profile",
            },
            sort_keys=True,
        )
    )
