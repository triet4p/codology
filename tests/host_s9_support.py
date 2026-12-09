"""Shared real-host fixtures for S9 host read, Link and Function policy gates."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from codology.adapters.sqlite.link_routes import SQLiteLinkRouteAdapter
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import FieldCodec
from codology.declarations import Function, Module
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.read.authority import (
    HostFunctionGrant,
    HostLinkGrant,
    HostReadAuthority,
    HostReadResource,
)
from codology.host.read.function import HostFunctionReadContract
from codology.host.read.function_call import (
    BoundFunction,
    FunctionContext,
    FunctionContract,
    bind_function,
    bind_function_contract,
)
from codology.host.read.link import LinkReadContract, LinkReadResource
from codology.model.linking import LinkedDeclarations, link
from codology.model.loading import ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey, Snapshot, snapshot
from codology.model.value_types import LogicalType
from codology.read.link_discovery import LinkRouteDiscoveryLimits
from codology.read.link_graph import BoundLinkGraph
from codology.read.link_traversal import LinkTraversalAdapter, LinkTraversalLimits
from codology.read.query import OrderBy
from codology.read.typed_object import KeyEntry
from conformance.link_routes import (
    ROUTE_BINDINGS,
    ROUTE_MIDDLE_KEY,
    ROUTE_SCOPE,
    ROUTE_SESSION,
    ROUTE_SOURCE_KEY,
    ROUTE_TARGET_KEY,
    ROUTE_TENANT,
    RouteMiddle,
    RouteMiddleModule,
    RouteObserver,
    RouteSource,
    RouteSourceModule,
    RouteTarget,
    RouteTargetModule,
    build_route_database,
    route_declarations,
)
from conformance.links import prove_link_mapping

CHILD = "child-s9"
CHANNEL = "pipe-s9"
SUBJECT = "s9-reader"
TENANT = ROUTE_TENANT
SCOPE = ROUTE_SCOPE
FUNCTION_KEY = DefinitionKey("conformance.host_route_summary", "1.0.0")
FUNCTION_PERMISSION = "conformance.host_route_summary.invoke"


def read_permission(definition: DefinitionKey) -> str:
    """The permission string a definition read grant carries."""
    return f"{definition.identity}.read"


class HostRouteSummary(Function):
    """Derived result from one query, one issued-ref resolve and one route."""

    identity = FUNCTION_KEY.identity
    version = FUNCTION_KEY.version
    permission = FUNCTION_PERMISSION
    reads = (RouteSource, RouteMiddle, RouteTarget)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        page = ctx.query(RouteTarget, order=OrderBy("rank"))
        ranks = sum(cast(int, row.values["rank"]) for row in page.rows)
        resolved = ctx.resolve(page.rows[0].as_ref())
        assert resolved is not None
        route = ctx.traverse(
            source=ROUTE_SOURCE_KEY,
            links=("children", "target"),
            target_type=RouteTarget,
        )
        return ranks + cast(int, resolved.values["rank"]) + len(route.rows)


class HostRouteSummaryModule(Module):
    identity = "conformance.host_route_summary_module"
    version = "1.0.0"
    exports = (HostRouteSummary,)


def host_declarations() -> LinkedDeclarations:
    """Link the conformance route objects plus the host Function probe."""
    return link(
        load(
            ModuleDeclarations(RouteSourceModule, (RouteSource,)),
            ModuleDeclarations(RouteMiddleModule, (RouteMiddle,)),
            ModuleDeclarations(RouteTargetModule, (RouteTarget,)),
            ModuleDeclarations(HostRouteSummaryModule, (HostRouteSummary,)),
        )
    )


def _int_codec(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


@dataclass(slots=True)
class Fixture:
    """One file-backed route database with its host authority wiring."""

    root: Path
    authority: AuthorityStore
    authority_path: Path
    database: Path
    graph: BoundLinkGraph
    provider: SQLiteProvider
    adapter: LinkTraversalAdapter
    key_registry: HostKeyRegistry
    linked: LinkedDeclarations
    published: Snapshot
    resources: tuple[LinkReadResource, ...]
    read_authority: HostReadAuthority
    link_contract: LinkReadContract
    function_contract: HostFunctionReadContract
    observer: RouteObserver
    bound: BoundFunction
    contract: FunctionContract


def provision(root: Path) -> AuthorityStore:
    """Create the real authority store with the S9 grant matrix."""
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        SUBJECT, SUBJECT + "@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_tenant(TENANT, "Route tenant", actor="operator")
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    grant_default(authority)
    return authority


def grant(authority: AuthorityStore, operation: str, definition: str, action: str) -> None:
    """Grant one exact tuple for the fixture subject and scope."""
    authority.grant_permission(
        SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
    )


def revoke(authority: AuthorityStore, operation: str, definition: str, action: str) -> None:
    """Revoke one exact tuple for the fixture subject and scope."""
    authority.revoke_permission(
        SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
    )


def grant_default(authority: AuthorityStore) -> None:
    """Grant the route, field, edge and Function tuples used by the gates."""
    for definition in (ROUTE_SOURCE_KEY, ROUTE_MIDDLE_KEY, ROUTE_TARGET_KEY):
        grant(authority, "query", definition.identity, "read")
        grant(authority, "projection", definition.identity, "projection")
    grant(authority, "projection", ROUTE_SOURCE_KEY.identity, "label")
    grant(authority, "projection", ROUTE_MIDDLE_KEY.identity, "label")
    grant(authority, "projection", ROUTE_TARGET_KEY.identity, "label")
    grant(authority, "projection", ROUTE_TARGET_KEY.identity, "rank")
    grant(authority, "predicate", ROUTE_TARGET_KEY.identity, "predicate")
    grant(authority, "order", ROUTE_TARGET_KEY.identity, "order")
    grant(authority, "order", ROUTE_TARGET_KEY.identity, "rank")
    grant(authority, "count", ROUTE_TARGET_KEY.identity, "count")
    grant(authority, "cursor", ROUTE_TARGET_KEY.identity, "cursor")
    grant(authority, "edge", ROUTE_SOURCE_KEY.identity, "children")
    grant(authority, "edge", ROUTE_MIDDLE_KEY.identity, "target")
    grant(authority, "function", FUNCTION_KEY.identity, "invoke")


def _seed_keys(keys: HostKeyRegistry, database: Path) -> None:
    """Register every mapped route row as a real host lifecycle key."""
    with closing(sqlite3.connect(database)) as connection:
        for binding in ROUTE_BINDINGS:
            definition = DefinitionKey(binding.identity, binding.version)
            rows = connection.execute(
                f'SELECT DISTINCT "{binding.tenant_column}", "{binding.key_column}" '
                f'FROM "{binding.table}" ORDER BY "{binding.key_column}"'
            ).fetchall()
            for tenant, key in rows:
                keys.issue(KeyEntry(definition, str(tenant), str(key)))


def build(root: Path, *, create: bool = True) -> Fixture:
    """Build a host fixture or reopen an already provisioned file-backed host."""
    if create:
        authority = provision(root)
        database = build_route_database(root / "routes.sqlite3")
    else:
        authority = AuthorityStore(root / "authority.sqlite3")
        database = root / "routes.sqlite3"
        if not database.is_file():
            raise FileNotFoundError("the host route database has not been provisioned")
    proof = prove_link_mapping(route_declarations(), ROUTE_BINDINGS, database)
    provider = SQLiteProvider(database, ROUTE_SESSION, ROUTE_BINDINGS)
    key_registry = HostKeyRegistry(
        provider, (ROUTE_SOURCE_KEY, ROUTE_MIDDLE_KEY, ROUTE_TARGET_KEY)
    )
    if create:
        _seed_keys(key_registry, database)
    adapter = SQLiteLinkRouteAdapter(provider, proof)
    linked = host_declarations()
    published = snapshot(linked)
    resources = (
        HostReadResource(
            ROUTE_SOURCE_KEY,
            read_permission(ROUTE_SOURCE_KEY),
            (SCOPE,),
            frozenset({"projection"}),
            {"projection": ("label",)},
        ),
        HostReadResource(
            ROUTE_MIDDLE_KEY,
            read_permission(ROUTE_MIDDLE_KEY),
            (SCOPE,),
            frozenset({"projection"}),
            {"projection": ("label",)},
        ),
        HostReadResource(
            ROUTE_TARGET_KEY,
            read_permission(ROUTE_TARGET_KEY),
            (SCOPE,),
            frozenset({"projection", "predicate", "order", "count", "cursor"}),
            {"projection": ("label", "rank"), "order": ("rank",)},
        ),
    )
    read_authority = HostReadAuthority(
        resources,
        (
            HostLinkGrant(ROUTE_SOURCE_KEY, "children", ROUTE_MIDDLE_KEY, (SCOPE,)),
            HostLinkGrant(ROUTE_MIDDLE_KEY, "target", ROUTE_TARGET_KEY, (SCOPE,)),
        ),
        (HostFunctionGrant(FUNCTION_KEY, FUNCTION_PERMISSION, (SCOPE,)),),
    )
    link_resources = (
        LinkReadResource(ROUTE_SOURCE_KEY, RouteSource, ("label",)),
        LinkReadResource(ROUTE_MIDDLE_KEY, RouteMiddle, ("label",)),
        LinkReadResource(ROUTE_TARGET_KEY, RouteTarget, ("label", "rank")),
    )
    observer = RouteObserver(database)
    link_contract = LinkReadContract(
        authority=read_authority,
        keys=key_registry,
        provider=provider,
        graph=proof.graph,
        adapter=adapter,
        resources=link_resources,
        limits=LinkTraversalLimits(2, 64, 16, 100_000, 10),
        discovery_limits=LinkRouteDiscoveryLimits(3, 64, 100_000, 10),
        order=OrderBy("rank"),
        mapping_fingerprint=proof.ddl_digest,
    )
    bound = bind_function(published, FUNCTION_KEY)
    contract = bind_function_contract(linked, bound, {}, _int_codec("result"))
    function_contract = HostFunctionReadContract(
        published=published,
        linked=linked,
        bound=bound,
        contract=contract,
        authority=read_authority,
        provider=provider,
        graph=proof.graph,
        adapter=adapter,
        limits=LinkTraversalLimits(2, 64, 16, 100_000, 10),
    )
    return Fixture(
        root=root,
        authority=authority,
        authority_path=root / "authority.sqlite3",
        database=database,
        graph=proof.graph,
        provider=provider,
        key_registry=key_registry,
        adapter=adapter,
        linked=linked,
        published=published,
        resources=link_resources,
        read_authority=read_authority,
        link_contract=link_contract,
        function_contract=function_contract,
        observer=observer,
        bound=bound,
        contract=contract,
    )


@dataclass(frozen=True, slots=True)
class LiveSession:
    """One real host session and its grant snapshot."""

    registry: SessionRegistry
    ticket: HostSession
    grants: SessionGrantSet
    policy: HostPolicyAuthority


def open_session(
    authority: AuthorityStore, *, subject: str = SUBJECT, tenant: str = TENANT
) -> LiveSession:
    """Open the real session registry path; no principal is constructed by a test."""
    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(subject, 1), tenant=tenant, child=CHILD, channel=CHANNEL)
    grants = registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    return LiveSession(registry, ticket, grants, HostPolicyAuthority(registry))


__all__ = [
    "CHANNEL",
    "CHILD",
    "FUNCTION_KEY",
    "FUNCTION_PERMISSION",
    "Fixture",
    "HostRouteSummary",
    "LiveSession",
    "SCOPE",
    "SUBJECT",
    "TENANT",
    "build",
    "grant",
    "grant_default",
    "host_declarations",
    "open_session",
    "provision",
    "read_permission",
    "revoke",
]
