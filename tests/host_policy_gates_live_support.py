"""Break-glass fixture helpers for the live host policy-gates conformance turns."""

from __future__ import annotations

import secrets
import time
from pathlib import Path

from host_operator_support import FAST, ScriptedConsole

from codology import EXECUTION_READ_PERMISSION
from codology.adapters.sqlite.resume import ResumeSQLiteProvider
from codology.host.authority.store import AuthorityStore
from codology.host.break_glass import (
    BreakGlassResumeContract,
    BreakGlassSurface,
    HostBreakGlassInvokeToolset,
    HostBreakGlassResumeToolset,
    HostBreakGlassToolset,
)
from codology.host.business import HostReadToolset, ReadResource
from codology.host.operator import OperatorSession, OperatorSessionRequest
from codology.host.authority.policy import PermissionClaim
from codology.read.query import OrderBy
from examples.break_glass_access import database, wiring
from examples.break_glass_access.access_control import GrantRequest
from examples.break_glass_access.security_audit import AuditSession

TENANT = "tenant-a"
SCOPE = "team-1"
REQUESTER = "live-policy-requester"
APPROVER = "live-policy-approver"
REQUESTER_LOGIN = "policy-requester@example.test"
APPROVER_LOGIN = "policy-approver@example.test"
REQUESTER_PASSWORD: str = secrets.token_urlsafe(24)
APPROVER_PASSWORD: str = secrets.token_urlsafe(24)
REQUEST_KEY = "live-policy-approval-1"

REQUEST_PROMPT = (
    'Call host_read_query exactly once with {"definition":"access_control.grant_request",'
    '"limit":10,"count":true}. Wait for its result. Then call host_read_query exactly '
    'once with {"definition":"security_audit.session","limit":10,"count":true}. Wait '
    "for its result. Then call host_break_glass_invoke exactly once with the AGR-1 "
    'handle as "request_handle", the AS-1 handle as "session_handle", '
    '"reason":"policy revocation evidence" and '
    f'"request_key":"{REQUEST_KEY}". Wait for its result, then stop. Do not call '
    "any other tool."
)


def grant(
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
    for subject, login, password in (
        (REQUESTER, REQUESTER_LOGIN, REQUESTER_PASSWORD),
        (APPROVER, APPROVER_LOGIN, APPROVER_PASSWORD),
    ):
        authority.create_account(
            subject, login, actor="operator", credential_hash=FAST.hash_password(password)
        )
        authority.add_membership(subject, TENANT, actor="operator")
    for operation, definition, action in (
        ("query", wiring.GRANT_KEY.identity, "read"),
        ("query", wiring.AUDIT_KEY.identity, "read"),
        ("invoke", wiring.ROOT_KEY.identity, "approve"),
        ("invoke", wiring.CHILD_KEY.identity, "record"),
        ("record", wiring.ROOT_KEY.identity, "approve"),
    ):
        grant(authority, REQUESTER, operation, definition, action)
    for definition in (wiring.GRANT_KEY, wiring.AUDIT_KEY):
        grant(authority, REQUESTER, "write", definition.identity, "status")
    grant(authority, APPROVER, "approval", wiring.ROOT_KEY.identity, "approve")
    authority.grant_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    provider = ResumeSQLiteProvider(wiring.sqlite_provider(business))
    surface = BreakGlassSurface(
        action=wiring.ROOT_KEY,
        request=wiring.GRANT_KEY,
        session=wiring.AUDIT_KEY,
        linked=wiring.current_graph(),
        bound=wiring.bound_root(),
        provider=provider,
        claims=(
            PermissionClaim(wiring.ROOT_KEY.identity, "approve", wiring.GRANT_PERMISSION),
            PermissionClaim(wiring.CHILD_KEY.identity, "record", wiring.SESSION_PERMISSION),
        ),
        write_claims={
            wiring.GRANT_KEY: (
                PermissionClaim(wiring.GRANT_KEY.identity, "status", "field.write"),
            ),
            wiring.AUDIT_KEY: (
                PermissionClaim(wiring.AUDIT_KEY.identity, "status", "field.write"),
            ),
        },
        read_claims={
            wiring.GRANT_KEY: PermissionClaim(wiring.GRANT_KEY.identity, "read", wiring.GRANT_READ),
            wiring.AUDIT_KEY: PermissionClaim(wiring.AUDIT_KEY.identity, "read", wiring.AUDIT_READ),
        },
        record_claim=PermissionClaim(
            wiring.ROOT_KEY.identity, "approve", EXECUTION_READ_PERMISSION
        ),
        scopes=(SCOPE,),
    )
    return authority, business, surface, provider


def resources() -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            wiring.GRANT_KEY,
            GrantRequest,
            (PermissionClaim(wiring.GRANT_KEY.identity, "read", wiring.GRANT_READ),),
            (SCOPE,),
            ("status", "duration_minutes", "sensitivity"),
            OrderBy("id"),
        ),
        ReadResource(
            wiring.AUDIT_KEY,
            AuditSession,
            (PermissionClaim(wiring.AUDIT_KEY.identity, "read", wiring.AUDIT_READ),),
            (SCOPE,),
            ("status",),
            OrderBy("id"),
        ),
    )


def requester_toolset(
    surface: BreakGlassSurface, authority: AuthorityStore, provider: ResumeSQLiteProvider
) -> HostBreakGlassToolset:
    read = HostReadToolset(provider, resources())
    return HostBreakGlassToolset(
        read,
        HostBreakGlassInvokeToolset(read, surface),
        HostBreakGlassResumeToolset(BreakGlassResumeContract(surface, authority)),
    )


def open_session(
    authority: AuthorityStore,
    root: Path,
    *,
    login: str,
    password: str,
    workspace: str,
    toolset: object,
) -> OperatorSession:
    session = OperatorSession(
        authority,
        ScriptedConsole(secrets=(password,)),
        root / ("guard-" + workspace + ".sqlite3"),
        clock=time.monotonic,
        password_profile=FAST,
        toolset=toolset,  # type: ignore[arg-type]
        call_timeout=120.0,
        dispatch_timeout=60.0,
    )
    session.open(
        OperatorSessionRequest(
            login_name=login,
            tenant_id=TENANT,
            workspace=root / workspace,
            provider_credentials="omp_profile",
        )
    )
    return session


def state(business: Path) -> tuple[object, ...]:
    return (
        database.grant_state(business),
        database.session_state(business),
        database.ledger_state(business),
        len(database.outbox_state(business)),
        database.count_rows(business, "approval_decisions"),
        database.count_rows(business, "approval_audit"),
        database.count_rows(business, "approval_resume_outcomes"),
        database.count_rows(business, "local_notifications"),
        database.count_rows(business, "effect_delivery"),
    )
