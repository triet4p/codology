"""Tests for the durable live policy authority read at host operation gates."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from codology.actions.decision import authority_verdict, live_authority
from codology.actions.waiting import RequiredApproval
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import (
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.schema import AuthorityStoreError
from codology.host.authority.session import SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, authorize_read

CHILD = "child-1"
CHANNEL = "pipe-1"
DEFINITION = DefinitionKey("purchase_order", "1.0.0")
READ_CLAIM = PermissionClaim("purchase_order", "read", "purchase_order.read")
APPROVAL_CLAIM = PermissionClaim("purchase_order", "approve", "purchase_order.approve")


class RecordingGuard:
    """Operator restore guard stand-in; the real anchor lives in
    codology.host.authority.recovery_anchor."""

    def __init__(self) -> None:
        self.blocked = False
        self.calls = 0

    def assert_restore_clean(self, authority: AuthorityStore) -> None:
        self.calls += 1
        if self.blocked:
            raise AuthorityStoreError("stale authority store")


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-policy" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def provision(path: Path) -> AuthorityStore:
    authority = AuthorityStore(path)
    authority.initialize()
    authority.create_account(
        "subject-1", "alice@example.test", actor="operator", credential_hash="hash-v1"
    )
    authority.create_tenant("tenant-a", "Tenant A", actor="operator")
    authority.add_membership("subject-1", "tenant-a", actor="operator")
    return authority


def read_target(*scopes: str) -> OperationTarget:
    return OperationTarget(
        operation="query", definition=DEFINITION, claims=(READ_CLAIM,), scopes=scopes or ("team1",)
    )


def refusal(operation: Callable[[], object]) -> PolicyRefused:
    with pytest.raises(PolicyRefused) as caught:
        operation()
    return caught.value


def test_authorize_builds_a_narrow_principal_from_live_grants(root: Path) -> None:
    authority = provision(root / "authority.sqlite3")
    authority.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    authority.grant_role("subject-1", "tenant-a", "approver", "team1", actor="operator")
    authority.grant_permission(
        "subject-1", "tenant-a", "invoke", "budget", "reserve", "team1", actor="operator"
    )
    guard = RecordingGuard()
    sessions = SessionRegistry(authority, restore_guard=guard)
    ticket = sessions.open(
        LoginIdentity("subject-1", 1), tenant="tenant-a", child=CHILD, channel=CHANNEL
    )
    policy = HostPolicyAuthority(sessions)

    decision = policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=read_target())

    assert decision.principal == Principal(
        "subject-1", "tenant-a", frozenset({"purchase_order.read"})
    )
    assert decision.read_grant.permission == "purchase_order.read"
    assert decision.read_grant.scopes == ("team1",)
    assert decision.read_grant.definition == DEFINITION
    assert decision.roles == frozenset({"approver"})
    assert decision.revision == "1"
    assert guard.calls == 2  # open() plus one live authorize()
    authorize_read(decision.principal, decision.read_grant, DEFINITION)


def test_committed_revocation_and_regrant_are_visible_on_the_next_read(root: Path) -> None:
    path = root / "authority.sqlite3"
    authority = provision(path)
    authority.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    sessions = SessionRegistry(authority)
    ticket = sessions.open(
        LoginIdentity("subject-1", 1), tenant="tenant-a", child=CHILD, channel=CHANNEL
    )
    policy = HostPolicyAuthority(sessions)
    assert policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=read_target())

    operator = AuthorityStore(path)
    operator.revoke_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    assert (
        refusal(
            lambda: policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=read_target())
        ).reason
        == "denied"
    )

    operator.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    assert policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=read_target())


def test_membership_revocation_denies_the_old_session_after_reactivation(root: Path) -> None:
    path = root / "authority.sqlite3"
    authority = provision(path)
    authority.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    sessions = SessionRegistry(authority)
    identity = LoginIdentity("subject-1", 1)
    ticket = sessions.open(identity, tenant="tenant-a", child=CHILD, channel=CHANNEL)
    second = sessions.open(identity, tenant="tenant-a", child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(sessions)

    operator = AuthorityStore(path)
    operator.revoke_membership("subject-1", "tenant-a", actor="operator")
    assert (
        refusal(
            lambda: policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=read_target())
        ).reason
        == "revoked"
    )

    operator.add_membership("subject-1", "tenant-a", actor="operator")
    operator.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    assert (
        refusal(
            lambda: policy.authorize(second, child=CHILD, channel=CHANNEL, target=read_target())
        ).reason
        == "revoked"
    )

    fresh = sessions.open(identity, tenant="tenant-a", child=CHILD, channel=CHANNEL)
    assert policy.authorize(fresh, child=CHILD, channel=CHANNEL, target=read_target())


def test_every_requested_scope_and_claim_needs_a_current_grant(root: Path) -> None:
    authority = provision(root / "authority.sqlite3")
    authority.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    sessions = SessionRegistry(authority)
    ticket = sessions.open(
        LoginIdentity("subject-1", 1), tenant="tenant-a", child=CHILD, channel=CHANNEL
    )
    policy = HostPolicyAuthority(sessions)

    assert (
        refusal(
            lambda: policy.authorize(
                ticket, child=CHILD, channel=CHANNEL, target=read_target("team1", "team2")
            )
        ).reason
        == "denied"
    )

    authority.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team2", actor="operator"
    )
    decision = policy.authorize(
        ticket, child=CHILD, channel=CHANNEL, target=read_target("team2", "team1")
    )
    assert decision.scopes == ("team1", "team2")

    authority.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "write", "team1", actor="operator"
    )
    ambiguous = OperationTarget(
        operation="query",
        definition=DEFINITION,
        claims=(
            READ_CLAIM,
            PermissionClaim("purchase_order", "write", "purchase_order.write"),
        ),
        scopes=("team1",),
    )
    assert (
        refusal(
            lambda: policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=ambiguous)
        ).reason
        == "ambiguous"
    )

    with pytest.raises(ValueError):
        OperationTarget(
            operation="sql", definition=DEFINITION, claims=(READ_CLAIM,), scopes=("team1",)
        )


def test_schema_failure_never_reuses_an_earlier_successful_grant(root: Path) -> None:
    path = root / "authority.sqlite3"
    authority = provision(path)
    authority.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    sessions = SessionRegistry(authority)
    ticket = sessions.open(
        LoginIdentity("subject-1", 1), tenant="tenant-a", child=CHILD, channel=CHANNEL
    )
    policy = HostPolicyAuthority(sessions)
    assert policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=read_target())

    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 99")
    assert (
        refusal(
            lambda: policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=read_target())
        ).reason
        == "authority"
    )

    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 1")
    assert refusal(
        lambda: policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=read_target())
    ).reason in {"unknown", "revoked", "authority"}


def test_restore_guard_refusal_blocks_policy_without_caching_grants(root: Path) -> None:
    authority = provision(root / "authority.sqlite3")
    authority.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    guard = RecordingGuard()
    sessions = SessionRegistry(authority, restore_guard=guard)
    ticket = sessions.open(
        LoginIdentity("subject-1", 1), tenant="tenant-a", child=CHILD, channel=CHANNEL
    )
    policy = HostPolicyAuthority(sessions)
    assert policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=read_target())

    guard.blocked = True
    assert (
        refusal(
            lambda: policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=read_target())
        ).reason
        == "authority"
    )
    assert guard.calls == 3


def test_approval_provider_rereads_live_authority_on_every_callback(root: Path) -> None:
    path = root / "authority.sqlite3"
    authority = provision(path)
    authority.grant_permission(
        "subject-1", "tenant-a", "approval", "purchase_order", "approve", "team1", actor="operator"
    )
    authority.grant_role("subject-1", "tenant-a", "approver", "team1", actor="operator")
    sessions = SessionRegistry(authority)
    ticket = sessions.open(
        LoginIdentity("subject-1", 1), tenant="tenant-a", child=CHILD, channel=CHANNEL
    )
    policy = HostPolicyAuthority(sessions)
    provider = policy.approval_provider(
        ticket, child=CHILD, channel=CHANNEL, definition=DEFINITION, action="approve"
    )
    approval = RequiredApproval(
        approval_id="approval-1",
        role="approver",
        tenant="tenant-a",
        scope=("team1",),
        requester=Principal("requester-1", "tenant-a", frozenset()),
        expires_at="2099-01-01T00:00:00Z",
        self_approval=False,
        intent_fingerprint="fingerprint-1",
        callback_key="execution-1:approval-1",
        permission="purchase_order.approve",
    )
    principal = Principal("subject-1", "tenant-a", frozenset({"purchase_order.approve"}))

    authority_value = live_authority(provider, principal, approval)
    verdict = authority_verdict(
        authority_value, principal, approval, now=datetime(2026, 1, 1, tzinfo=UTC)
    )
    assert verdict.detail is None
    assert verdict.revoked is False
    assert authority_value.roles == frozenset({"approver"})
    assert authority_value.permissions == frozenset({"purchase_order.approve"})

    operator = AuthorityStore(path)
    operator.revoke_permission(
        "subject-1", "tenant-a", "approval", "purchase_order", "approve", "team1", actor="operator"
    )
    revoked = live_authority(provider, principal, approval)
    assert revoked.revoked is True
    assert (
        authority_verdict(revoked, principal, approval, now=datetime(2026, 1, 1, tzinfo=UTC)).detail
        is not None
    )

    operator.grant_permission(
        "subject-1", "tenant-a", "approval", "purchase_order", "approve", "team1", actor="operator"
    )
    wrong_identity = Principal("other-subject", "tenant-a", principal.permissions)
    assert live_authority(provider, wrong_identity, approval).revoked is True
