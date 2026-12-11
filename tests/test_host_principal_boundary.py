"""Focused evidence for the host principal boundary (no policy gate).

Deterministic cases use the real verifier, session and policy with fresh
synthetic identities; the launcher/channel are faked only for unit checks and
are never closing evidence. The positive OMP-turn evidence is the existing opt-in
live read test, which exercises the same boundary through the real entry point.
"""

from __future__ import annotations

import secrets
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pytest
from host_operator_support import FAST, FakeClock, ScriptedConsole, install_fakes

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.login import HostLogin
from codology.host.authority.policy import HostPolicyAuthority, OperationTarget, PermissionClaim
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.business import QUERY_TOOL_NAME, HostReadToolset, ReadResource
from codology.host.operator import OperatorSession, OperatorSessionRefused, OperatorSessionRequest
from codology.host.rpc import HostToolCall
from codology.read.query import OrderBy, QueryPage, QueryRequest, QueryRow, ReadGrant, VersionedRef
from examples.atomic_approval.wiring import ORDER_KEY, READ_ORDER, sqlite_provider
from examples.procurement_finance.runtime import PurchaseOrder

TENANT_A = "tenant-a"
TENANT_B = "tenant-b"
SCOPE = "team-1"
CHILD = "child-boundary"
CHANNEL = "channel-boundary"
SUBJECT_A = "principal-subject-a"
SUBJECT_B = "principal-subject-b"


@dataclass(frozen=True, slots=True)
class Synthetic:
    """Fresh identities and the non-secret facts needed to observe them."""

    authority: AuthorityStore
    root: Path
    password_a: str
    password_b: str
    login_a: str
    login_b: str

    def live_membership(self, subject: str, tenant: str) -> bool:
        record = self.authority.authority_for(subject, tenant)
        return record is not None and record.membership.status == "active"


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-principal" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def provision(root: Path) -> Synthetic:
    """Provision two tenants with conflicting keys through the authority store."""
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    password_a = secrets.token_urlsafe(24)
    password_b = secrets.token_urlsafe(24)
    login_a = "principal-a@example.test"
    login_b = "principal-b@example.test"
    authority.create_account(
        SUBJECT_A, login_a, actor="operator", credential_hash=FAST.hash_password(password_a)
    )
    authority.create_account(
        SUBJECT_B, login_b, actor="operator", credential_hash=FAST.hash_password(password_b)
    )
    authority.create_tenant(TENANT_A, "Tenant A", actor="operator")
    authority.create_tenant(TENANT_B, "Tenant B", actor="operator")
    authority.add_membership(SUBJECT_A, TENANT_A, actor="operator")
    authority.add_membership(SUBJECT_B, TENANT_B, actor="operator")
    authority.grant_permission(
        SUBJECT_A, TENANT_A, "query", ORDER_KEY.identity, "read", SCOPE, actor="operator"
    )
    return Synthetic(authority, root, password_a, password_b, login_a, login_b)


class ObserverProvider:
    """Independent observer: counts every provider call a refusal could hide."""

    def __init__(self, inner: SQLiteProvider) -> None:
        self._inner = inner
        self.fetches = 0
        self.resolves = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.fetches += 1
        return self._inner.fetch(request)

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        self.resolves += 1
        return self._inner.resolve(ref, grant)


@dataclass(frozen=True, slots=True)
class Verified:
    boundary: PrincipalBoundary
    registry: SessionRegistry
    ticket: HostSession
    grants: SessionGrantSet
    target: OperationTarget
    observer: ObserverProvider


def verified(synthetic: Synthetic, clock: FakeClock, *, password: str | None = None) -> Verified:
    from conformance.fixtures import build_database

    login = HostLogin(synthetic.authority, synthetic.root / "guard.sqlite3", profile=FAST)
    identity = login.login(synthetic.login_a, password or synthetic.password_a)
    registry = SessionRegistry(synthetic.authority, clock=clock)
    ticket = registry.open(identity, tenant=TENANT_A, child=CHILD, channel=CHANNEL)
    grants = registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    business = build_database(synthetic.root / "business.sqlite3")
    observer = ObserverProvider(sqlite_provider(business))
    return Verified(
        boundary=PrincipalBoundary(HostPolicyAuthority(registry)),
        registry=registry,
        ticket=ticket,
        grants=grants,
        target=OperationTarget(
            operation="query",
            definition=ORDER_KEY,
            claims=(PermissionClaim(ORDER_KEY.identity, "read", READ_ORDER),),
            scopes=(SCOPE,),
        ),
        observer=observer,
    )


def test_verified_credential_maps_host_subject_and_tenant(root: Path) -> None:
    synthetic = provision(root)
    state = verified(synthetic, FakeClock())
    decision = state.boundary.decide(
        state.ticket,  # type: ignore[arg-type]
        child=CHILD,
        channel=CHANNEL,
        target=state.target,
        declared={},
        grants=state.grants,
    )
    assert decision.authority.principal.identity == SUBJECT_A
    assert decision.authority.principal.tenant == TENANT_A
    assert decision.tenant == TENANT_A
    assert synthetic.live_membership(SUBJECT_A, TENANT_A) is True
    assert state.observer.fetches == 0 and state.observer.resolves == 0


def test_missing_or_invalid_credential_never_reaches_the_boundary(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synthetic = provision(root)

    def refuse(secrets_scripted: tuple[str, ...]) -> OperatorSessionRefused:
        launch, _channels = install_fakes(monkeypatch)
        session = OperatorSession(
            synthetic.authority,
            ScriptedConsole(secrets=secrets_scripted),
            synthetic.root / "guard-operator.sqlite3",
            password_profile=FAST,
        )
        with pytest.raises(OperatorSessionRefused) as caught:
            session.open(
                OperatorSessionRequest(
                    login_name=synthetic.login_a,
                    tenant_id=TENANT_A,
                    workspace=synthetic.root / "workspace-empty",
                )
            )
        assert launch.child is None
        return caught.value

    missing = refuse(())
    assert missing.stage == "secret" and missing.reason == "terminal"
    invalid = refuse(("not-the-synthetic-passphrase",))
    assert invalid.stage == "login" and invalid.reason == "credentials"


def test_expired_session_refuses_before_provider(root: Path) -> None:
    synthetic = provision(root)
    clock = FakeClock()
    state = verified(synthetic, clock)
    clock.seconds += 901.0
    with pytest.raises(BoundaryRefused) as caught:
        state.boundary.decide(
            state.ticket,  # type: ignore[arg-type]
            child=CHILD,
            channel=CHANNEL,
            target=state.target,
            declared={},
            grants=state.grants,
        )
    assert caught.value.reason == "expired"
    assert state.observer.fetches == 0 and state.observer.resolves == 0


def test_revoked_credential_refuses_before_provider(root: Path) -> None:
    synthetic = provision(root)
    state = verified(synthetic, FakeClock())
    synthetic.authority.set_account_status(SUBJECT_A, "disabled", actor="operator")
    with pytest.raises(BoundaryRefused) as caught:
        state.boundary.decide(
            state.ticket,  # type: ignore[arg-type]
            child=CHILD,
            channel=CHANNEL,
            target=state.target,
            declared={},
            grants=state.grants,
        )
    assert caught.value.reason in ("revoked", "unavailable")
    assert state.observer.fetches == 0 and state.observer.resolves == 0


def test_self_declared_identity_refused_before_decision(root: Path) -> None:
    synthetic = provision(root)
    state = verified(synthetic, FakeClock())
    for field in ("subject", "tenant", "permissions", "tenantId", "grants"):
        with pytest.raises(BoundaryRefused) as caught:
            state.boundary.decide(
                state.ticket,  # type: ignore[arg-type]
                child=CHILD,
                channel=CHANNEL,
                target=state.target,
                declared={field: SUBJECT_B},
                grants=state.grants,
            )
        assert caught.value.reason == "self_declared"
    assert state.observer.fetches == 0 and state.observer.resolves == 0


def test_missing_grant_refuses_before_provider(root: Path) -> None:
    synthetic = provision(root)
    state = verified(synthetic, FakeClock())
    other = OperationTarget(
        operation="query",
        definition=ORDER_KEY,
        claims=(PermissionClaim(ORDER_KEY.identity, "approve", READ_ORDER),),
        scopes=(SCOPE,),
    )
    with pytest.raises(BoundaryRefused) as caught:
        state.boundary.decide(
            state.ticket,  # type: ignore[arg-type]
            child=CHILD,
            channel=CHANNEL,
            target=other,
            declared={},
            grants=state.grants,
        )
    assert caught.value.reason == "denied"
    assert state.observer.fetches == 0 and state.observer.resolves == 0


def test_read_toolset_reports_one_refusal_without_provider_call(root: Path) -> None:
    """The live boundary is wired into the toolset; no extra identity is accepted."""
    synthetic = provision(root)
    clock = FakeClock()
    state = verified(synthetic, clock)
    registry = SessionRegistry(synthetic.authority, clock=clock)
    toolset = HostReadToolset(
        state.observer,
        (
            ReadResource(
                ORDER_KEY,
                PurchaseOrder,
                (PermissionClaim(ORDER_KEY.identity, "read", READ_ORDER),),
                (SCOPE,),
                ("status",),
                OrderBy("id"),
            ),
        ),
    )

    toolset.bind(
        state.ticket,  # type: ignore[arg-type]
        child=CHILD,
        channel=CHANNEL,
        policy=HostPolicyAuthority(registry),
    )
    reply = toolset.dispatch(
        HostToolCall(
            "call-self-declared",
            "toolu-self-declared",
            QUERY_TOOL_NAME,
            {
                "definition": ORDER_KEY.identity,
                "limit": 10,
                "count": True,
                "tenant": TENANT_B,
            },
        ),
        state.grants,
    )
    assert reply.is_error is True
    assert reply.texts == ("read refused",)
    assert state.observer.fetches == 0 and state.observer.resolves == 0
    assert synthetic.live_membership(SUBJECT_A, TENANT_A) is True
