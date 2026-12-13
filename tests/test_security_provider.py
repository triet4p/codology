"""Tests for the host-selected security provider consulted at the policy gate.

The provider is a plugin handle the host activates through its plugin
registry; this authority looks that handle up on every check and requires
an exact ``True`` verdict before minting anything. The observable contract:
a live source flip at the provider, a provider error, a missing or inactive
handle, or a non-boolean verdict all refuse the next operation with the one
uniform policy text, while an allowing provider can never waive the host's
own live claim checks.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology.actions.waiting import RequiredApproval
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import (
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
    SecurityProviderRequest,
)
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.model.snapshot import DefinitionKey
from codology.plugins import PluginDescriptor, PluginRegistry, PluginSelection
from codology.read.query import Principal, ReadGrant

CHILD = "child-1"
CHANNEL = "pipe-1"
DEFINITION = DefinitionKey("purchase_order", "1.0.0")
READ_CLAIM = PermissionClaim("purchase_order", "read", "purchase_order.read")
WRITE_CLAIM = PermissionClaim("purchase_order", "write", "purchase_order.write")
PROVIDER_ID = "security.provider"
UNIFORM_TEXT = "host policy did not authorize this operation"


class LiveProvider:
    """Provider double whose backing source the test flips between calls."""

    def __init__(self) -> None:
        self.allowed = True
        self.allowed_tenants: set[str] | None = None
        self.failure: str | None = None
        self.garbage: object = None
        self.requests: list[SecurityProviderRequest] = []

    def decide(self, request: SecurityProviderRequest) -> bool:
        self.requests.append(request)
        if self.failure == "raise":
            raise RuntimeError("provider backend unavailable: sensitive-detail")
        if self.failure == "garbage":
            return cast(bool, self.garbage)
        if self.allowed_tenants is not None and request.tenant not in self.allowed_tenants:
            return False
        return self.allowed


@dataclass(frozen=True)
class World:
    store_path: Path
    authority: AuthorityStore
    sessions: SessionRegistry
    ticket: HostSession
    provider: LiveProvider
    registry: PluginRegistry
    factory_calls: list[Mapping[str, object]]
    policy: HostPolicyAuthority


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "security-provider" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _read_target(*scopes: str) -> OperationTarget:
    return OperationTarget(
        operation="query", definition=DEFINITION, claims=(READ_CLAIM,), scopes=scopes or ("team1",)
    )


def _refusal(operation: Callable[[], object]) -> PolicyRefused:
    with pytest.raises(PolicyRefused) as caught:
        operation()
    return caught.value


def make_world(root: Path, *, activate: bool = True) -> World:
    store_path = root / "authority.sqlite3"
    authority = AuthorityStore(store_path)
    authority.initialize()
    authority.create_account(
        "subject-1", "alice@example.test", actor="operator", credential_hash="hash-v1"
    )
    authority.create_tenant("tenant-a", "Tenant A", actor="operator")
    authority.add_membership("subject-1", "tenant-a", actor="operator")
    authority.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    sessions = SessionRegistry(authority)
    ticket = sessions.open(
        LoginIdentity("subject-1", 1), tenant="tenant-a", child=CHILD, channel=CHANNEL
    )
    provider = LiveProvider()
    factory_calls: list[Mapping[str, object]] = []

    def factory(config: Mapping[str, object]) -> object:
        factory_calls.append(config)
        return provider

    registry = PluginRegistry(
        supported_api_versions=("1",),
        selections=(PluginSelection(PROVIDER_ID, "1.0.0"),),
    )
    registry.register(
        PluginDescriptor(plugin_id=PROVIDER_ID, version="1.0.0", api_version="1", factory=factory)
    )
    if activate:
        registry.activate(PROVIDER_ID, {})
    policy = HostPolicyAuthority(sessions, provider_registry=registry, provider_id=PROVIDER_ID)
    return World(store_path, authority, sessions, ticket, provider, registry, factory_calls, policy)


def test_active_provider_allows_and_the_host_mints_the_decision(root: Path) -> None:
    world = make_world(root)

    decision = world.policy.authorize(
        world.ticket, child=CHILD, channel=CHANNEL, target=_read_target()
    )

    assert decision.principal == Principal(
        "subject-1", "tenant-a", frozenset({"purchase_order.read"})
    )
    assert decision.read_grant.definition == DEFINITION
    assert decision.read_grant.scopes == ("team1",)
    assert len(world.provider.requests) == 1
    request = world.provider.requests[0]
    assert request.subject == "subject-1"
    assert request.tenant == "tenant-a"
    assert request.revision == "1"
    assert request.operation == "query"
    assert request.definition == DEFINITION
    assert request.claims == (READ_CLAIM,)
    assert request.scopes == ("team1",)
    assert {field.name for field in fields(request)} == {
        "subject",
        "tenant",
        "revision",
        "operation",
        "definition",
        "claims",
        "scopes",
    }


def test_provider_source_change_is_visible_on_the_next_operation(root: Path) -> None:
    world = make_world(root)
    ticket = world.ticket
    assert world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())

    world.provider.allowed = False
    refused = _refusal(
        lambda: world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())
    )
    assert refused.reason == "denied"
    assert str(refused) == UNIFORM_TEXT

    world.provider.allowed = True
    assert world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())
    assert len(world.provider.requests) == 3


def test_provider_error_denies_without_reusing_the_previous_allow(root: Path) -> None:
    world = make_world(root)
    ticket = world.ticket
    assert world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())

    world.provider.failure = "raise"
    refused = _refusal(
        lambda: world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())
    )
    assert refused.reason == "authority"
    assert str(refused) == UNIFORM_TEXT
    assert "sensitive-detail" not in str(refused)

    world.provider.failure = None
    assert world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())
    assert len(world.provider.requests) == 3


@pytest.mark.parametrize(
    "garbage",
    [
        None,
        "yes",
        1,
        Principal("subject-1", "tenant-a", frozenset({"purchase_order.read"})),
        ReadGrant(
            principal="subject-1",
            definition=DEFINITION,
            tenant="tenant-a",
            scopes=("team1",),
            permission="purchase_order.read",
        ),
    ],
    ids=["none", "text", "int", "principal", "read-grant"],
)
def test_non_boolean_verdicts_cannot_substitute_authority(root: Path, garbage: object) -> None:
    world = make_world(root)
    world.provider.failure = "garbage"
    world.provider.garbage = garbage

    refused = _refusal(
        lambda: world.policy.authorize(
            world.ticket, child=CHILD, channel=CHANNEL, target=_read_target()
        )
    )

    assert refused.reason == "authority"
    assert str(refused) == UNIFORM_TEXT


def test_inactive_or_deactivated_provider_denies_until_reactivated(root: Path) -> None:
    world = make_world(root, activate=False)
    ticket = world.ticket

    refused = _refusal(
        lambda: world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())
    )
    assert refused.reason == "authority"
    assert world.factory_calls == []
    assert world.provider.requests == []

    world.registry.activate(PROVIDER_ID, {})
    assert world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())
    assert len(world.factory_calls) == 1

    world.registry.deactivate(PROVIDER_ID)
    refused = _refusal(
        lambda: world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())
    )
    assert refused.reason == "authority"
    assert len(world.provider.requests) == 1

    world.registry.activate(PROVIDER_ID, {})
    assert world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())
    assert len(world.factory_calls) == 2


def test_handle_without_a_decide_method_denies(root: Path) -> None:
    world = make_world(root, activate=False)
    other = PluginRegistry(
        supported_api_versions=("1",),
        selections=(PluginSelection("security.other", "1.0.0"),),
    )
    other.register(
        PluginDescriptor(
            plugin_id="security.other",
            version="1.0.0",
            api_version="1",
            factory=lambda config: object(),
        )
    )
    other.activate("security.other", {})
    policy = HostPolicyAuthority(
        world.sessions, provider_registry=other, provider_id="security.other"
    )

    refused = _refusal(
        lambda: policy.authorize(world.ticket, child=CHILD, channel=CHANNEL, target=_read_target())
    )

    assert refused.reason == "authority"


def test_provider_allow_never_bypasses_mandatory_live_claims(root: Path) -> None:
    world = make_world(root)
    ticket = world.ticket
    world.authority.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "write", "team1", actor="operator"
    )
    assert world.provider.allowed is True

    refused = _refusal(
        lambda: world.policy.authorize(
            ticket, child=CHILD, channel=CHANNEL, target=_read_target("team1", "team2")
        )
    )
    assert refused.reason == "denied"

    ambiguous = OperationTarget(
        operation="query",
        definition=DEFINITION,
        claims=(READ_CLAIM, WRITE_CLAIM),
        scopes=("team1",),
    )
    refused = _refusal(
        lambda: world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=ambiguous)
    )
    assert refused.reason == "ambiguous"

    operator = AuthorityStore(world.store_path)
    operator.revoke_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    refused = _refusal(
        lambda: world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())
    )
    assert refused.reason == "denied"

    operator.grant_permission(
        "subject-1", "tenant-a", "query", "purchase_order", "read", "team1", actor="operator"
    )
    assert world.policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=_read_target())


def test_snapshot_is_gated_by_the_same_live_provider(root: Path) -> None:
    world = make_world(root)
    ticket = world.ticket

    snapshot = world.policy.snapshot(ticket, child=CHILD, channel=CHANNEL)
    assert snapshot.permits("query", "purchase_order", "read", "team1")
    request = world.provider.requests[-1]
    assert request.operation is None
    assert request.definition is None
    assert request.claims == ()
    assert request.scopes == ()

    world.provider.allowed = False
    refused = _refusal(lambda: world.policy.snapshot(ticket, child=CHILD, channel=CHANNEL))
    assert refused.reason == "denied"
    assert str(refused) == UNIFORM_TEXT

    world.provider.failure = "raise"
    refused = _refusal(lambda: world.policy.snapshot(ticket, child=CHILD, channel=CHANNEL))
    assert refused.reason == "authority"

    world.provider.failure = None
    world.provider.allowed = True
    snapshot = world.policy.snapshot(ticket, child=CHILD, channel=CHANNEL)
    assert snapshot.tenant == "tenant-a"


def test_wrong_tenant_is_refused_before_any_authority_or_snapshot(root: Path) -> None:
    world = make_world(root)
    world.authority.create_tenant("tenant-b", "Tenant B", actor="operator")
    world.authority.add_membership("subject-1", "tenant-b", actor="operator")
    world.authority.grant_permission(
        "subject-1", "tenant-b", "query", "purchase_order", "read", "team1", actor="operator"
    )
    other_ticket = world.sessions.open(
        LoginIdentity("subject-1", 1), tenant="tenant-b", child=CHILD, channel=CHANNEL
    )
    world.provider.allowed_tenants = {"tenant-a"}

    refused = _refusal(
        lambda: world.policy.authorize(
            other_ticket, child=CHILD, channel=CHANNEL, target=_read_target()
        )
    )
    assert refused.reason == "denied"
    assert world.provider.requests[-1].tenant == "tenant-b"

    refused = _refusal(lambda: world.policy.snapshot(other_ticket, child=CHILD, channel=CHANNEL))
    assert refused.reason == "denied"
    assert str(refused) == UNIFORM_TEXT

    assert world.policy.authorize(world.ticket, child=CHILD, channel=CHANNEL, target=_read_target())


def test_principal_boundary_applies_the_provider_gate(root: Path) -> None:
    world = make_world(root)
    boundary = PrincipalBoundary(world.policy)
    grants = SessionGrantSet("subject-1", "tenant-a", 1, (), ())

    world.provider.allowed = False
    with pytest.raises(BoundaryRefused) as caught:
        boundary.decide(
            world.ticket,
            child=CHILD,
            channel=CHANNEL,
            target=_read_target(),
            declared={},
            grants=grants,
        )
    assert caught.value.reason == "denied"

    world.provider.allowed = True
    decision = boundary.decide(
        world.ticket,
        child=CHILD,
        channel=CHANNEL,
        target=_read_target(),
        declared={},
        grants=grants,
    )
    assert decision.authority.principal.identity == "subject-1"
    assert decision.tenant == "tenant-a"


def test_approval_callback_is_revoked_when_the_provider_denies(root: Path) -> None:
    world = make_world(root)
    world.authority.grant_permission(
        "subject-1", "tenant-a", "approval", "purchase_order", "approve", "team1", actor="operator"
    )
    world.authority.grant_role("subject-1", "tenant-a", "approver", "team1", actor="operator")
    provider = world.policy.approval_provider(
        world.ticket,
        child=CHILD,
        channel=CHANNEL,
        definition=DEFINITION,
        action="approve",
    )
    principal = Principal("subject-1", "tenant-a", frozenset({"purchase_order.approve"}))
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
    assert provider.authorize(principal, approval).revoked is False

    world.provider.allowed = False
    assert provider.authorize(principal, approval).revoked is True


def test_selection_shape_is_validated_at_construction(root: Path) -> None:
    world = make_world(root)

    with pytest.raises(ValueError):
        HostPolicyAuthority(world.sessions, provider_id=PROVIDER_ID)
    with pytest.raises(ValueError):
        HostPolicyAuthority(world.sessions, provider_registry=world.registry)
    with pytest.raises(TypeError):
        HostPolicyAuthority(world.sessions, provider_registry="nope", provider_id=PROVIDER_ID)
    with pytest.raises(ValueError):
        HostPolicyAuthority(world.sessions, provider_registry=world.registry, provider_id="")
    with pytest.raises(ValueError):
        HostPolicyAuthority(world.sessions, provider_registry=world.registry, provider_id=123)
