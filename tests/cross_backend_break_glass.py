"""One break-glass host surface on SQLite FIELD and PostgreSQL FIELD.

The authority source, membership, grants, verifier-bound sessions, live policy,
tool schemas and shipped declarations/handlers are the same on both backends.
Only the resume provider and the physical fixture change. Deterministic module
calls are unit checks; the closing evidence is the real-OMP companion module.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from uuid import uuid4

from host_approval_support import (
    ACTION,
    APPROVER,
    AUDIT_CLAIM,
    AUDIT_SESSION,
    CHILD_CLAIM,
    GRANT_CLAIM,
    GRANT_REQUEST,
    RECORD_CLAIM,
    REQUESTER,
    ROOT_CLAIM,
    SCOPE,
    TENANT,
    grant_permission,
    read_resources,
)

from codology.actions.binding import BoundAction
from codology.adapters.sqlite.resume import ResumeSQLiteProvider
from codology.host.approval import ApprovalContract, HostApprovalToolset
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.break_glass import (
    BreakGlassResumeContract,
    BreakGlassSurface,
    HostBreakGlassInvokeToolset,
    HostBreakGlassResumeToolset,
    HostBreakGlassToolset,
)
from codology.host.business import HostReadToolset
from conformance.guarded_writes import WriteStatementLog
from conformance.postgres import load_config
from conformance.postgres_break_glass import (
    PostgresBreakGlassResumeProvider,
    bound_root,
    build_fixture,
    independent_state,
)
from examples.break_glass_access import wiring

SQLITE = "sqlite-field"
POSTGRES = "postgres-field"


@dataclass(slots=True)
class BGSession:
    registry: SessionRegistry
    policy: HostPolicyAuthority
    ticket: HostSession
    grants: SessionGrantSet


@dataclass(slots=True)
class BGCase:
    backend: str
    root: Path
    authority: AuthorityStore
    surface: BreakGlassSurface
    provider: ResumeSQLiteProvider | PostgresBreakGlassResumeProvider
    writes: WriteStatementLog
    state: Callable[[], object]
    environment: Mapping[str, str]
    business: Path | None = None


def provision(
    root: Path, backend: str, credential_hashes: Mapping[str, str] | None = None
) -> BGCase:
    root.mkdir(parents=True, exist_ok=True)
    writes = WriteStatementLog()
    if backend == SQLITE:
        if credential_hashes is None:
            from host_approval_support import provision as sqlite_provision

            fixture = sqlite_provision(root)
            return BGCase(
                backend,
                root,
                fixture.authority,
                fixture.surface,
                fixture.provider,
                writes,
                lambda: database_state(fixture.business),
                {"backend": SQLITE, "driver": "sqlite3"},
                fixture.business,
            )
        business = wiring.install(root / "business.sqlite3", duration_minutes=90)
        provider = ResumeSQLiteProvider(wiring.sqlite_provider(business))
        authority = _authority(root, credential_hashes)
        surface = BreakGlassSurface(
            action=ACTION,
            request=GRANT_REQUEST,
            session=AUDIT_SESSION,
            linked=wiring.current_graph(),
            bound=wiring.bound_root(),
            provider=provider,
            claims=(ROOT_CLAIM, CHILD_CLAIM),
            read_claims={GRANT_REQUEST: GRANT_CLAIM, AUDIT_SESSION: AUDIT_CLAIM},
            write_claims={
                GRANT_REQUEST: (PermissionClaim(GRANT_REQUEST.identity, "status", "field.write"),),
                AUDIT_SESSION: (PermissionClaim(AUDIT_SESSION.identity, "status", "field.write"),),
            },
            record_claim=RECORD_CLAIM,
            scopes=(SCOPE,),
        )
        return BGCase(
            backend,
            root,
            authority,
            surface,
            provider,
            writes,
            lambda: database_state(business),
            {"backend": SQLITE, "driver": "sqlite3"},
            business,
        )
    if backend == POSTGRES:
        config = load_config()
        case_id = Path("t14-bg-" + uuid4().hex[:16])
        info = build_fixture(config, case_id)
        provider = PostgresBreakGlassResumeProvider(config, case_id, statement_log=writes)
        authority = _authority(root, credential_hashes)
        surface = BreakGlassSurface(
            action=ACTION,
            request=GRANT_REQUEST,
            session=AUDIT_SESSION,
            linked=wiring.current_graph(),
            bound=cast(BoundAction, bound_root()),
            provider=provider,
            claims=(ROOT_CLAIM, CHILD_CLAIM),
            write_claims={
                GRANT_REQUEST: (PermissionClaim(GRANT_REQUEST.identity, "status", "field.write"),),
                AUDIT_SESSION: (PermissionClaim(AUDIT_SESSION.identity, "status", "field.write"),),
            },
            read_claims={GRANT_REQUEST: GRANT_CLAIM, AUDIT_SESSION: AUDIT_CLAIM},
            record_claim=RECORD_CLAIM,
            scopes=(SCOPE,),
        )
        return BGCase(
            backend,
            root,
            authority,
            surface,
            provider,
            writes,
            lambda: independent_state(config, case_id),
            {
                "backend": POSTGRES,
                "driver": "psycopg 3.3.9",
                "schema": info["schema"],
                "ddl_sha256": info["ddl_sha256"],
                "seed_sha256": info["seed_sha256"],
            },
        )
    raise ValueError(f"unknown backend {backend!r}")


def _authority(root: Path, credential_hashes: Mapping[str, str] | None) -> AuthorityStore:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_tenant(TENANT, "Tenant A", actor="operator")
    for subject in (REQUESTER, APPROVER):
        authority.create_account(
            subject,
            subject + "@example.test",
            actor="operator",
            credential_hash="hash" if credential_hashes is None else credential_hashes[subject],
        )
        authority.add_membership(subject, TENANT, actor="operator")
    for operation, definition, action in (
        ("query", GRANT_REQUEST.identity, "read"),
        ("query", AUDIT_SESSION.identity, "read"),
        ("invoke", ACTION.identity, "approve"),
        ("invoke", wiring.CHILD_KEY.identity, "record"),
        ("record", ACTION.identity, "approve"),
    ):
        grant_permission(authority, REQUESTER, TENANT, operation, definition, action, SCOPE)
    for definition in (GRANT_REQUEST, AUDIT_SESSION):
        grant_permission(
            authority, REQUESTER, TENANT, "write", definition.identity, "status", SCOPE
        )
    grant_permission(authority, APPROVER, TENANT, "approval", ACTION.identity, "approve", SCOPE)
    authority.grant_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    return authority


def database_state(business: Path) -> tuple[object, ...]:
    from examples.break_glass_access import database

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


def open_session(case: BGCase, subject: str, suffix: str) -> BGSession:
    registry = SessionRegistry(case.authority)
    policy = HostPolicyAuthority(registry)
    ticket = registry.open(
        LoginIdentity(subject, 1),
        tenant=TENANT,
        child="child-" + suffix,
        channel="channel-" + suffix,
    )
    return BGSession(
        registry,
        policy,
        ticket,
        registry.authorize(ticket, child="child-" + suffix, channel="channel-" + suffix),
    )


def requester_toolset(case: BGCase, session: BGSession, suffix: str) -> HostBreakGlassToolset:
    toolset = unbound_requester_toolset(case)
    toolset.bind(
        session.ticket, child="child-" + suffix, channel="channel-" + suffix, policy=session.policy
    )
    return toolset


def approver_toolset(case: BGCase, session: BGSession, suffix: str) -> HostApprovalToolset:
    toolset = unbound_approver_toolset(case)
    toolset.bind(
        session.ticket, child="child-" + suffix, channel="channel-" + suffix, policy=session.policy
    )
    return toolset


def unbound_requester_toolset(case: BGCase) -> HostBreakGlassToolset:
    read = HostReadToolset(case.provider, read_resources())
    return HostBreakGlassToolset(
        read,
        HostBreakGlassInvokeToolset(read, case.surface),
        HostBreakGlassResumeToolset(BreakGlassResumeContract(case.surface, case.authority)),
    )


def unbound_approver_toolset(case: BGCase) -> HostApprovalToolset:
    return HostApprovalToolset(
        ApprovalContract(
            action=ACTION, action_name="approve", provider=case.provider, scopes=(SCOPE,)
        )
    )
