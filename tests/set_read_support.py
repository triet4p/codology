"""Real host fixture for whole-set read admission tests."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import cast

from set_read_model import groups

from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import HostSession, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.read.authority import HostReadAuthority, HostReadResource
from codology.host.read.set_read_gate import SetReadHost
from codology.model.linking import LinkedDeclarations, link
from codology.model.loading import load
from codology.model.read_manifest import (
    PinnedReadManifest,
    ResolvedReadClosure,
    pin_read_manifest,
    resolve_read_manifest,
)
from codology.model.snapshot import DefinitionKey
from codology.read.query import Comparison, OrderBy, QueryPage, QueryPredicate
from codology.read.set_read_contract import (
    AdmittedSetRead,
    SetBounds,
    SetFieldBinding,
    SetMemberBinding,
    SetReadCapability,
    SetReadDeployment,
    SetReadRequest,
)

SUBJECT = "set-reader"
STRANGER = "set-stranger"
TENANT = "set-tenant"
OTHER_TENANT = "set-other-tenant"
SCOPE = "review"
OTHER_SCOPE = "audit"
CHILD = "child-set-read"
CHANNEL = "pipe-set-read"
PIN_REFERENCE = "inbox-pin"

CONTRACT_KEY = DefinitionKey("workflow.reviewable", "1.0.0")
INBOX_KEY = DefinitionKey("approval.inbox", "1.0.0")
PURCHASE_KEY = DefinitionKey("procurement.purchase_order", "1.0.0")
EXPENSE_KEY = DefinitionKey("finance.expense_request", "1.0.0")
MEMBERS = (PURCHASE_KEY, EXPENSE_KEY)

QUERY_OPERATIONS = frozenset({"projection", "predicate", "order", "count", "cursor"})
ALL_CAPABILITIES = frozenset(SetReadCapability)
READ_POLICY = {
    "projection": ("status", "submitted_at"),
    "predicate": ("status", "submitted_at"),
    "order": ("submitted_at",),
}


class TextComparator:
    """Exact string ordering, declared by revision and logical type."""

    revision = "text/utf8-binary"
    logical_type: type[object] = str

    def compare(self, left: object, right: object) -> int:
        if left == right:
            return 0
        return -1 if cast(str, left) < cast(str, right) else 1


class InstantComparator:
    """Exact UTC instant ordering over timezone-aware datetimes."""

    revision = "instant/utc"
    logical_type: type[object] = datetime

    def compare(self, left: object, right: object) -> int:
        if left == right:
            return 0
        return -1 if cast(datetime, left) < cast(datetime, right) else 1


TEXT_COMPARATOR = TextComparator()
INSTANT_COMPARATOR = InstantComparator()


def default_fields() -> dict[str, SetFieldBinding]:
    """The exact contract field mapping shared by the fixture members."""
    return {
        "status": SetFieldBinding("status_text", str, None, TEXT_COMPARATOR),
        "submitted_at": SetFieldBinding("submitted_at", datetime, "utc", INSTANT_COMPARATOR),
    }


_UNSET = object()


def make_binding(
    definition: DefinitionKey,
    *,
    contract: DefinitionKey = CONTRACT_KEY,
    fields: Mapping[str, SetFieldBinding] | None = None,
    bounds: object = _UNSET,
    capabilities: frozenset[SetReadCapability] = ALL_CAPABILITIES,
) -> SetMemberBinding:
    """Seal one member binding; pass ``bounds=None`` to model an absent bound."""
    actual_bounds: SetBounds | None
    if bounds is _UNSET:
        actual_bounds = SetBounds(50)
    elif bounds is None:
        actual_bounds = None
    elif type(bounds) is SetBounds:
        actual_bounds = bounds
    else:
        raise TypeError("bounds must be SetBounds, None or omitted.")
    return SetMemberBinding.seal(
        definition=definition,
        contract=contract,
        fields=default_fields() if fields is None else fields,
        bounds=actual_bounds,
        capabilities=tuple(sorted(capabilities, key=lambda item: item.value)),
    )


def default_deployment() -> SetReadDeployment:
    return SetReadDeployment(
        CONTRACT_KEY,
        (make_binding(PURCHASE_KEY), make_binding(EXPENSE_KEY)),
    )


def default_request(
    *,
    projection: tuple[str, ...] = ("status", "submitted_at"),
    predicate: QueryPredicate | None = None,
    limit: int = 10,
    count_requested: bool = True,
    cursor: str | None = None,
) -> SetReadRequest:
    actual_predicate: QueryPredicate = (
        Comparison("status", "==", "PENDING_REVIEW") if predicate is None else predicate
    )
    return SetReadRequest(
        projection=projection,
        order=OrderBy("submitted_at", "asc"),
        predicate=actual_predicate,
        limit=limit,
        count_requested=count_requested,
        cursor=cursor,
    )


def read_resources(
    *,
    scopes: tuple[str, ...] = (SCOPE,),
    omit: frozenset[DefinitionKey] = frozenset(),
) -> tuple[HostReadResource, ...]:
    return tuple(
        HostReadResource(
            definition,
            f"{definition.identity}.read",
            scopes,
            QUERY_OPERATIONS,
            READ_POLICY,
        )
        for definition in MEMBERS
        if definition not in omit
    )


@dataclass(slots=True)
class Clock:
    """A controllable monotonic clock for session-expiry cases."""

    now: float = 0.0

    def __call__(self) -> float:
        return self.now


@dataclass(frozen=True, slots=True)
class Fixture:
    root: Path
    authority: AuthorityStore
    authority_path: Path
    registry: SessionRegistry
    registry_policy: HostPolicyAuthority
    ticket: HostSession
    config: HostReadAuthority
    host: SetReadHost
    linked: LinkedDeclarations
    manifest: PinnedReadManifest
    closure: ResolvedReadClosure
    deployment: SetReadDeployment

    def host_for(
        self,
        *,
        ticket: HostSession | None = None,
        config: HostReadAuthority | None = None,
    ) -> SetReadHost:
        return SetReadHost.bind(
            self.config if config is None else config,
            self.registry_policy,
            self.ticket if ticket is None else ticket,
            child=CHILD,
            channel=CHANNEL,
        )


def grant(authority: AuthorityStore, operation: str, definition: str, action: str) -> None:
    authority.grant_permission(
        SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
    )


def revoke(authority: AuthorityStore, operation: str, definition: str, action: str) -> None:
    authority.revoke_permission(
        SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
    )


def grant_default(authority: AuthorityStore) -> None:
    for definition in MEMBERS:
        grant(authority, "query", definition.identity, "read")
        for operation in ("projection", "predicate", "order"):
            grant(authority, operation, definition.identity, operation)
            for name in READ_POLICY[operation]:
                grant(authority, operation, definition.identity, name)
        grant(authority, "count", definition.identity, "count")
        grant(authority, "cursor", definition.identity, "cursor")


def build_fixture(root: Path, *, clock: Callable[[], float] | None = None) -> Fixture:
    """Provision the authority store, session, closure and default deployment."""
    authority_path = root / "authority.sqlite3"
    authority = AuthorityStore(authority_path)
    authority.initialize()
    authority.create_account(
        SUBJECT, SUBJECT + "@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_tenant(TENANT, "Set tenant", actor="operator")
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    grant_default(authority)

    registry = (
        SessionRegistry(authority) if clock is None else SessionRegistry(authority, clock=clock)
    )
    ticket = registry.open(LoginIdentity(SUBJECT, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    config = HostReadAuthority(read_resources(), ())
    host = SetReadHost.bind(config, policy, ticket, child=CHILD, channel=CHANNEL)
    linked = link(load(*groups()))
    manifest = pin_read_manifest(linked, INBOX_KEY)
    closure = resolve_read_manifest(manifest, linked)
    return Fixture(
        root=root,
        authority=authority,
        authority_path=authority_path,
        registry=registry,
        registry_policy=policy,
        ticket=ticket,
        config=config,
        host=host,
        linked=linked,
        manifest=manifest,
        closure=closure,
        deployment=default_deployment(),
    )


def open_stranger(fixture: Fixture) -> HostSession:
    """Open a session for an account that holds no read grant."""
    fixture.authority.create_account(
        STRANGER, STRANGER + "@example.test", actor="operator", credential_hash="hash"
    )
    fixture.authority.add_membership(STRANGER, TENANT, actor="operator")
    return fixture.registry.open(
        LoginIdentity(STRANGER, 1), tenant=TENANT, child=CHILD, channel=CHANNEL
    )


def open_other_tenant(fixture: Fixture) -> HostSession:
    """Open a session for the fixture subject in a tenant with no grants."""
    fixture.authority.create_tenant(OTHER_TENANT, "Other tenant", actor="operator")
    fixture.authority.add_membership(SUBJECT, OTHER_TENANT, actor="operator")
    return fixture.registry.open(
        LoginIdentity(SUBJECT, 1), tenant=OTHER_TENANT, child=CHILD, channel=CHANNEL
    )


class Catalog:
    """A trusted catalog with zero or one exact read manifest."""

    def __init__(self, manifest: PinnedReadManifest | None) -> None:
        self._manifest = manifest

    def find(self, reference: str) -> PinnedReadManifest | None:
        if reference != PIN_REFERENCE:
            return None
        return self._manifest


class SpyProvider:
    """A provider port that records business fetches and never fetches on refusal."""

    def __init__(self, pages: list[QueryPage[object]] | None = None) -> None:
        self.pages: list[QueryPage[object]] = [] if pages is None else pages
        self.requests: list[AdmittedSetRead] = []
        self.calls = 0

    def fetch(self, request: AdmittedSetRead) -> QueryPage[object]:
        self.calls += 1
        self.requests.append(request)
        if not self.pages:
            raise AssertionError("a provider fetch must not happen for this case")
        return self.pages.pop(0)


__all__ = [
    "ALL_CAPABILITIES",
    "CHANNEL",
    "CHILD",
    "CONTRACT_KEY",
    "Catalog",
    "Clock",
    "EXPENSE_KEY",
    "Fixture",
    "INBOX_KEY",
    "INSTANT_COMPARATOR",
    "MEMBERS",
    "OTHER_SCOPE",
    "OTHER_TENANT",
    "PIN_REFERENCE",
    "PURCHASE_KEY",
    "SCOPE",
    "STRANGER",
    "SUBJECT",
    "SpyProvider",
    "TENANT",
    "TEXT_COMPARATOR",
    "build_fixture",
    "default_deployment",
    "default_fields",
    "default_request",
    "grant",
    "grant_default",
    "make_binding",
    "open_other_tenant",
    "open_stranger",
    "read_resources",
    "revoke",
]
