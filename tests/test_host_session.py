"""Tests for in-memory host sessions and their live authority bindings."""

from __future__ import annotations

import json
import pickle
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pytest

from codology.host.authority.store import AuthorityStore
from codology.host.authority.schema import AuthorityStoreError
from codology.host.authority.login import HostLogin, LoginIdentity, PasswordProfile
from codology.host.authority.recovery import (
    RESET_CONFIRMATION,
    HostRecovery,
    ResetCredentialRequest,
)
from codology.host.authority.recovery_anchor import RestoreAnchor
from codology.host.authority.session import (
    ABSOLUTE_TIMEOUT_SECONDS,
    IDLE_TIMEOUT_SECONDS,
    HostSession,
    SessionRefused,
    SessionRegistry,
)

PASSWORD = "correct horse battery staple"
SECOND_PASSWORD = "another long passphrase for this test"
LOGIN_NAME = "alice@example.test"
CHILD = "child-1"
CHANNEL = "pipe-1"
FAST = PasswordProfile(time_cost=2, memory_cost=19_456, parallelism=1)


@dataclass
class FakeClock:
    seconds: float = 1_000_000.0

    def __call__(self) -> float:
        return self.seconds

    def advance(self, delta: float) -> None:
        self.seconds += delta


@dataclass
class FlippableGuard:
    blocked: bool = False
    calls: int = 0

    def assert_restore_clean(self, authority: AuthorityStore) -> None:
        self.calls += 1
        if self.blocked:
            raise AuthorityStoreError("stale authority store")


class ScriptedConsole:
    """Test console with the operator console's prompt and secret surface."""

    trusted = True

    def __init__(self, *, answers: tuple[str, ...], secrets: tuple[str, ...]) -> None:
        self.answers = list(answers)
        self.secrets = list(secrets)

    def prompt(self, prompt: str) -> str:
        return self.answers.pop(0)

    def read_secret(self, prompt: str) -> str:
        return self.secrets.pop(0)


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-session" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def build_authority(root: Path) -> AuthorityStore:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        "subject-1",
        LOGIN_NAME,
        actor="operator",
        credential_hash=FAST.hash_password(PASSWORD),
    )
    authority.create_tenant("tenant-a", "Tenant A", actor="operator")
    authority.add_membership("subject-1", "tenant-a", actor="operator")
    return authority


def login_identity(authority: AuthorityStore, root: Path, clock: FakeClock) -> LoginIdentity:
    boundary = HostLogin(authority, root / "guard.sqlite3", profile=FAST, clock=clock)
    return boundary.login(LOGIN_NAME, PASSWORD)


def opened(
    registry: SessionRegistry,
    identity: LoginIdentity,
    *,
    child: str = CHILD,
    channel: str = CHANNEL,
) -> HostSession:
    return registry.open(identity, tenant="tenant-a", child=child, channel=channel)


def denied(operation: Callable[[], object]) -> SessionRefused:
    with pytest.raises(SessionRefused) as caught:
        operation()
    return caught.value


def test_open_binds_verified_subject_tenant_and_child_and_returns_live_grants(root: Path) -> None:
    authority = build_authority(root)
    authority.grant_role("subject-1", "tenant-a", "approver", "scope-a", actor="operator")
    authority.grant_permission(
        "subject-1", "tenant-a", "orders", "purchase-order", "read", "scope-a", actor="operator"
    )
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    registry = SessionRegistry(authority, clock=clock)

    ticket = opened(registry, identity)
    grants = registry.authorize(ticket, child=CHILD, channel=CHANNEL)

    assert (grants.subject, grants.tenant) == ("subject-1", "tenant-a")
    assert grants.membership_incarnation == 1
    assert [role.role_code for role in grants.roles] == ["approver"]
    assert [permission.operation for permission in grants.permissions] == ["orders"]
    assert not hasattr(grants, "credential_hash")
    assert registry.active_count == 1


def test_wrong_child_or_channel_denies_and_destroys_the_binding(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    registry = SessionRegistry(authority, clock=clock)
    ticket = opened(registry, login_identity(authority, root, clock))

    wrong_child = denied(lambda: registry.authorize(ticket, child="child-2", channel=CHANNEL))
    assert wrong_child.reason == "binding"
    assert (
        denied(lambda: registry.authorize(ticket, child=CHILD, channel=CHANNEL)).reason == "unknown"
    )

    other = opened(registry, login_identity(authority, root, clock), channel="pipe-2")
    assert (
        denied(lambda: registry.authorize(other, child=CHILD, channel=CHANNEL)).reason == "binding"
    )
    assert registry.active_count == 0


def test_background_checks_do_not_refresh_idle_but_launcher_activity_does(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    registry = SessionRegistry(authority, clock=clock)

    background = opened(registry, identity)
    clock.advance(IDLE_TIMEOUT_SECONDS - 1)
    registry.authorize(background, child=CHILD, channel=CHANNEL)
    clock.advance(1)
    assert (
        denied(lambda: registry.authorize(background, child=CHILD, channel=CHANNEL)).reason
        == "expired"
    )
    assert (
        denied(lambda: registry.record_activity(background, child=CHILD, channel=CHANNEL)).reason
        == "unknown"
    )

    active = opened(registry, identity)
    clock.advance(IDLE_TIMEOUT_SECONDS - 1)
    registry.record_activity(active, child=CHILD, channel=CHANNEL)
    clock.advance(IDLE_TIMEOUT_SECONDS - 1)
    registry.authorize(active, child=CHILD, channel=CHANNEL)
    clock.advance(1)
    assert (
        denied(lambda: registry.authorize(active, child=CHILD, channel=CHANNEL)).reason == "expired"
    )


def test_absolute_lifetime_expires_even_when_idle_was_just_refreshed(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    registry = SessionRegistry(authority, clock=clock)
    ticket = opened(registry, identity)

    for _ in range(32):
        clock.advance(IDLE_TIMEOUT_SECONDS - 1)
        registry.record_activity(ticket, child=CHILD, channel=CHANNEL)
    clock.advance(ABSOLUTE_TIMEOUT_SECONDS - 32 * (IDLE_TIMEOUT_SECONDS - 1))

    assert (
        denied(lambda: registry.authorize(ticket, child=CHILD, channel=CHANNEL)).reason == "expired"
    )
    assert registry.active_count == 0


def test_logout_close_and_a_new_runtime_all_fail_closed(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    registry = SessionRegistry(authority, clock=clock)
    first = opened(registry, identity, child="child-1")
    second = opened(registry, identity, child="child-2")

    assert registry.logout(first) is True
    assert registry.logout(first) is False
    assert (
        denied(lambda: registry.authorize(first, child="child-1", channel=CHANNEL)).reason
        == "unknown"
    )
    assert registry.authorize(second, child="child-2", channel=CHANNEL).subject == "subject-1"
    assert registry.close() == 1
    assert registry.active_count == 0

    restarted = SessionRegistry(authority, clock=clock)
    assert (
        denied(lambda: restarted.authorize(second, child="child-2", channel=CHANNEL)).reason
        == "unknown"
    )


def test_credential_epoch_change_denies_an_open_session(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    registry = SessionRegistry(authority, clock=clock)
    ticket = opened(registry, identity)

    authority.reset_credential("subject-1", FAST.hash_password(SECOND_PASSWORD), actor="operator")
    assert (
        denied(lambda: registry.authorize(ticket, child=CHILD, channel=CHANNEL)).reason == "revoked"
    )
    assert (
        denied(lambda: registry.authorize(ticket, child=CHILD, channel=CHANNEL)).reason == "unknown"
    )

    boundary = HostLogin(authority, root / "guard-2.sqlite3", profile=FAST, clock=clock)
    renewed = boundary.login(LOGIN_NAME, SECOND_PASSWORD)
    assert renewed.credential_epoch == 2
    fresh = opened(registry, renewed)
    assert registry.authorize(fresh, child=CHILD, channel=CHANNEL).subject == "subject-1"


def test_membership_revocation_and_regrant_do_not_revive_the_old_session(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    registry = SessionRegistry(authority, clock=clock)
    revoked_ticket = opened(registry, identity, child="child-1")
    stale_incarnation = opened(registry, identity, child="child-2")

    authority.revoke_membership("subject-1", "tenant-a", actor="operator")
    assert (
        denied(lambda: registry.authorize(revoked_ticket, child="child-1", channel=CHANNEL)).reason
        == "revoked"
    )

    authority.add_membership("subject-1", "tenant-a", actor="operator")
    assert (
        denied(
            lambda: registry.authorize(stale_incarnation, child="child-2", channel=CHANNEL)
        ).reason
        == "revoked"
    )
    assert (
        denied(lambda: registry.authorize(revoked_ticket, child="child-1", channel=CHANNEL)).reason
        == "unknown"
    )

    fresh = opened(registry, identity)
    assert registry.authorize(fresh, child=CHILD, channel=CHANNEL).membership_incarnation == 3


def test_grants_are_read_on_every_check_and_never_stored_in_the_session(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    registry = SessionRegistry(authority, clock=clock)
    ticket = opened(registry, login_identity(authority, root, clock))

    assert registry.authorize(ticket, child=CHILD, channel=CHANNEL).roles == ()
    authority.grant_role("subject-1", "tenant-a", "approver", "scope-a", actor="operator")
    assert [
        grant.role_code for grant in registry.authorize(ticket, child=CHILD, channel=CHANNEL).roles
    ] == ["approver"]
    authority.revoke_role("subject-1", "tenant-a", "approver", "scope-a", actor="operator")
    assert registry.authorize(ticket, child=CHILD, channel=CHANNEL).roles == ()


def test_unavailable_authority_denies_open_and_check_without_cached_grants(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    registry = SessionRegistry(authority, clock=clock)
    ticket = opened(registry, identity)

    authority.path.write_bytes(b"not a versioned authority store")
    assert (
        denied(lambda: registry.authorize(ticket, child=CHILD, channel=CHANNEL)).reason
        == "authority"
    )
    assert registry.active_count == 0

    broken = SessionRegistry(AuthorityStore(root / "authority.sqlite3"), clock=clock)
    assert denied(lambda: opened(broken, identity)).reason == "authority"


def test_restore_guard_is_checked_at_open_and_on_each_session_check(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    guard = FlippableGuard()
    registry = SessionRegistry(authority, clock=clock, restore_guard=guard)

    ticket = opened(registry, identity)
    registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    assert guard.calls == 2

    guard.blocked = True
    assert (
        denied(lambda: registry.authorize(ticket, child=CHILD, channel=CHANNEL)).reason
        == "authority"
    )
    assert guard.calls == 3
    guard.blocked = False
    assert (
        denied(lambda: registry.authorize(ticket, child=CHILD, channel=CHANNEL)).reason == "unknown"
    )

    blocked_registry = SessionRegistry(
        authority, clock=clock, restore_guard=FlippableGuard(blocked=True)
    )
    assert denied(lambda: opened(blocked_registry, identity)).reason == "authority"
    assert blocked_registry.active_count == 0


def test_open_session_is_denied_after_a_rolled_back_authority_file(root: Path) -> None:
    authority = build_authority(root)
    anchor = RestoreAnchor(root / "recovery.sqlite3")
    anchor.initialize(authority, authority_admin="subject-1", actor="operator")
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    registry = SessionRegistry(authority, clock=clock, restore_guard=anchor)
    ticket = opened(registry, identity)

    backup = root / "authority-backup.sqlite3"
    shutil.copyfile(authority.path, backup)
    recovery = HostRecovery(
        authority.path,
        anchor.path,
        ScriptedConsole(answers=(RESET_CONFIRMATION,), secrets=(SECOND_PASSWORD, SECOND_PASSWORD)),
    )
    recovery.reset_credential(
        ResetCredentialRequest(account_id="subject-1", operator_label="operator-console")
    )
    shutil.copyfile(backup, authority.path)

    assert (
        denied(lambda: registry.authorize(ticket, child=CHILD, channel=CHANNEL)).reason
        == "authority"
    )
    assert registry.active_count == 0


def test_session_ticket_has_no_serializable_identifier_or_public_fields(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    registry = SessionRegistry(authority, clock=clock)
    ticket = opened(registry, login_identity(authority, root, clock))

    assert not hasattr(ticket, "__dict__")
    assert [name for name in dir(ticket) if not name.startswith("_")] == []
    with pytest.raises(TypeError):
        pickle.dumps(ticket)
    with pytest.raises(TypeError):
        json.dumps(ticket)
    assert (
        denied(lambda: registry.authorize(HostSession(), child=CHILD, channel=CHANNEL)).reason
        == "unknown"
    )


def test_open_refuses_fabricated_epoch_unknown_tenant_and_invalid_binding(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    registry = SessionRegistry(authority, clock=clock)

    assert denied(lambda: opened(registry, LoginIdentity("subject-1", 2))).reason == "revoked"
    assert denied(lambda: opened(registry, LoginIdentity("other", 1))).reason == "revoked"
    assert (
        denied(
            lambda: registry.open(identity, tenant="tenant-b", child=CHILD, channel=CHANNEL)
        ).reason
        == "revoked"
    )
    assert (
        denied(
            lambda: registry.open("subject-1", tenant="tenant-a", child=CHILD, channel=CHANNEL)
        ).reason
        == "identity"
    )
    assert (
        denied(lambda: registry.open(identity, tenant="tenant-a", child="", channel=CHANNEL)).reason
        == "binding"
    )


def test_non_monotonic_or_broken_clock_fails_closed(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    registry = SessionRegistry(authority, clock=clock)
    ticket = opened(registry, identity)

    clock.seconds = float("nan")
    assert (
        denied(lambda: registry.authorize(ticket, child=CHILD, channel=CHANNEL)).reason
        == "authority"
    )

    going_backwards = FakeClock()
    backward_registry = SessionRegistry(authority, clock=going_backwards)
    backward = opened(backward_registry, identity)
    going_backwards.advance(-1)
    assert (
        denied(lambda: backward_registry.authorize(backward, child=CHILD, channel=CHANNEL)).reason
        == "expired"
    )


def test_separate_registry_instances_do_not_share_runtime_binding(root: Path) -> None:
    authority = build_authority(root)
    clock = FakeClock()
    identity = login_identity(authority, root, clock)
    first = SessionRegistry(authority, clock=clock)
    second = SessionRegistry(authority, clock=clock)
    ticket = opened(first, identity)

    assert (
        denied(lambda: second.authorize(ticket, child=CHILD, channel=CHANNEL)).reason == "unknown"
    )
    assert first.authorize(ticket, child=CHILD, channel=CHANNEL).subject == "subject-1"
