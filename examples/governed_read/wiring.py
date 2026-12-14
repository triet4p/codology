"""Host-owned wiring: declarations to live authority, toolsets and contracts.

Everything here runs in the trusted host. A consumer receives only the two
allowlisted toolsets and the session-bound grant set; it never sees SQL,
provider objects, principals or grant records.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from codology import (
    DefinitionKey,
    LinkRouteDiscoveryLimits,
    LinkTraversalLimits,
    LogicalType,
    OrderBy,
    Snapshot,
    snapshot,
)
from codology.adapters.sqlite.audit import recorder_for_provider
from codology.adapters.sqlite.link_routes import SQLiteLinkRouteAdapter
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import FieldCodec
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
from codology.host.read.durable_issuer import HostDurableLocatorIssuer
from codology.host.read.durable_resolver import HostDurableLocatorResolver
from codology.host.read.function import HostFunctionReadContract, HostFunctionToolset
from codology.host.read.function_call import (
    BoundFunction,
    FunctionContract,
    bind_function,
    bind_function_contract,
)
from codology.host.read.governed_read import GovernedReader
from codology.host.read.link import (
    HostLinkReadToolset,
    LinkReadContract,
    LinkReadResource,
)
from codology.read.mapping import ResourceBinding
from codology.read.typed_object import KeyAuthority, KeyEntry
from conformance.links import prove_link_mapping
from examples.governed_read import model
from examples.governed_read.mapping import (
    SCOPE,
    TENANT,
    bindings_for,
    build_database,
)
from examples.governed_read.model import (
    ALIQUOT,
    BOOK,
    CLINIC,
    FINANCE_BUDGET,
    FINANCE_POOL,
    FINDING,
    LIBRARY,
    LOAN,
    MEMBER,
    PURCHASE_ORDER,
    RESERVATION,
    SAMPLE,
    DomainSpec,
)

CHILD = "guide-child"
CHANNEL = "guide-channel"
SUBJECT = "guide-reader"
ACCOUNT_EMAIL = "guide-reader@example.test"

_TYPES: dict[str, type] = {
    MEMBER.identity: model.Member,
    LOAN.identity: model.Loan,
    RESERVATION.identity: model.Reservation,
    BOOK.identity: model.Book,
    SAMPLE.identity: model.Sample,
    ALIQUOT.identity: model.Aliquot,
    FINDING.identity: model.Finding,
    PURCHASE_ORDER.identity: model.PurchaseOrderRoute,
    FINANCE_BUDGET.identity: model.FinanceBudgetRoute,
    FINANCE_POOL.identity: model.FinanceBudgetPool,
}


def read_permission(definition: DefinitionKey) -> str:
    """The exact permission string a definition read grant carries."""
    return f"{definition.identity}.read"


@dataclass(frozen=True, slots=True)
class ExampleHost:
    """One reproducible host: authority, file-backed database and toolsets."""

    spec: DomainSpec
    layout: str
    database: Path
    authority: AuthorityStore
    key_registry: KeyAuthority
    registry: SessionRegistry
    policy: HostPolicyAuthority
    session: HostSession
    grants: SessionGrantSet
    read_authority: HostReadAuthority
    link_tools: HostLinkReadToolset
    reader: GovernedReader
    function_tools: HostFunctionToolset | None
    limits: LinkTraversalLimits
    discovery_limits: LinkRouteDiscoveryLimits
    fingerprint: str
    bound: BoundFunction | None = None
    contract: FunctionContract | None = None
    published: Snapshot | None = None

    @property
    def lifecycle_registry(self) -> HostKeyRegistry:
        """The SQLite key lifecycle registry, when this host carries one."""
        if not isinstance(self.key_registry, HostKeyRegistry):
            raise TypeError("this host carries no SQLite key lifecycle registry.")
        return self.key_registry


def _grant(
    authority: AuthorityStore,
    operation: str,
    definition: str,
    action: str,
    *,
    tenant: str = TENANT,
    scope: str = SCOPE,
) -> None:
    authority.grant_permission(
        SUBJECT, tenant, operation, definition, action, scope, actor="operator"
    )


def provision(
    authority: AuthorityStore,
    spec: DomainSpec,
    *,
    alternate: bool = False,
    tenant: str = TENANT,
    scope: str = SCOPE,
) -> None:
    """Grant only the exact read, edge and Function tuples this host declares."""
    authority.initialize()
    authority.create_account(
        SUBJECT, ACCOUNT_EMAIL, actor="operator", credential_hash="local-test-hash"
    )
    authority.create_tenant(tenant, "Guide tenant", actor="operator")
    authority.add_membership(SUBJECT, tenant, actor="operator")
    for definition in spec.definitions:
        _grant(authority, "query", definition.identity, "read", tenant=tenant, scope=scope)
        _grant(
            authority, "projection", definition.identity, "projection", tenant=tenant, scope=scope
        )
        for field in spec.projection[definition.identity]:
            _grant(authority, "projection", definition.identity, field, tenant=tenant, scope=scope)
    target = spec.target.identity
    _grant(authority, "predicate", target, "predicate", tenant=tenant, scope=scope)
    _grant(authority, "order", target, "order", tenant=tenant, scope=scope)
    _grant(authority, "order", target, spec.order, tenant=tenant, scope=scope)
    _grant(authority, "count", target, "count", tenant=tenant, scope=scope)
    _grant(authority, "cursor", target, "cursor", tenant=tenant, scope=scope)
    for source, name in ((spec.source, spec.links[0]), (spec.middle, spec.links[1])):
        _grant(authority, "edge", source.identity, name, tenant=tenant, scope=scope)
    if alternate and spec.alternate is not None and spec.alternate_middle is not None:
        _grant(
            authority, "edge", spec.source.identity, spec.alternate[0], tenant=tenant, scope=scope
        )
        _grant(
            authority,
            "edge",
            spec.alternate_middle.identity,
            spec.alternate[1],
            tenant=tenant,
            scope=scope,
        )
    if spec.function is not None and spec.function_permission is not None:
        _grant(
            authority,
            "function",
            spec.function.identity,
            "invoke",
            tenant=tenant,
            scope=scope,
        )


def grant_alternate(host: ExampleHost) -> None:
    """Make a second declared route visible to discovery, using live authority."""
    if host.spec.alternate is None or host.spec.alternate_middle is None:
        raise ValueError("this domain declares no alternate route")
    _grant(host.authority, "edge", host.spec.source.identity, host.spec.alternate[0])
    _grant(host.authority, "edge", host.spec.alternate_middle.identity, host.spec.alternate[1])


def revoke_alternate(host: ExampleHost) -> None:
    """Restore the single-route authority without rebuilding the host."""
    if host.spec.alternate is None or host.spec.alternate_middle is None:
        raise ValueError("this domain declares no alternate route")
    for definition, name in (
        (host.spec.source, host.spec.alternate[0]),
        (host.spec.alternate_middle, host.spec.alternate[1]),
    ):
        host.authority.revoke_permission(
            SUBJECT, TENANT, "edge", definition.identity, name, SCOPE, actor="operator"
        )


def _seed_key_registry(
    keys: HostKeyRegistry, database: Path, bindings: tuple[ResourceBinding, ...]
) -> None:
    """Register the real mapped tenant/type/key values before host readers open."""
    with closing(sqlite3.connect(database)) as connection:
        for binding in bindings:
            table = str(binding.table).replace('"', '""')
            tenant_column = str(binding.tenant_column).replace('"', '""')
            key_column = str(binding.key_column).replace('"', '""')
            definition = DefinitionKey(
                binding.identity,
                binding.version,
            )
            rows = connection.execute(
                f'SELECT DISTINCT "{tenant_column}", "{key_column}" '
                f'FROM "{table}" ORDER BY "{tenant_column}", "{key_column}"'
            ).fetchall()
            for tenant_value, key_value in rows:
                keys.issue(KeyEntry(definition, str(tenant_value), str(key_value)))


def build(
    root: Path,
    spec: DomainSpec = LIBRARY,
    *,
    layout: str = "primary",
    alternate: bool = False,
    durable_issuer: HostDurableLocatorIssuer | None = None,
    durable_resolver_factory: Callable[
        [
            HostReadAuthority,
            SQLiteProvider,
            tuple[LinkReadResource, ...],
            HostKeyRegistry,
        ],
        HostDurableLocatorResolver,
    ]
    | None = None,
    create: bool = True,
    tenant: str = TENANT,
    scope: str = SCOPE,
) -> ExampleHost:
    """Build a host or reopen its files with optional durable read wiring."""
    if spec is CLINIC and layout != "primary":
        raise ValueError("the clinic domain has one physical layout")
    root.mkdir(parents=True, exist_ok=True)
    authority_path = root / f"{spec.name}-{layout}-authority.sqlite3"
    database_path = root / f"{spec.name}-{layout}.sqlite3"
    if create:
        authority = AuthorityStore(authority_path)
        provision(authority, spec, alternate=alternate, tenant=tenant, scope=scope)
        database = build_database(root, spec, layout, tenant=tenant, scope=scope)
    else:
        authority = AuthorityStore(authority_path)
        database = database_path
        if not database.is_file():
            raise FileNotFoundError("the host database has not been provisioned")
    bindings = bindings_for(spec, layout)
    proof = prove_link_mapping(spec.declarations, bindings, database)
    provider = SQLiteProvider(database, model.SESSION, bindings)
    key_registry = HostKeyRegistry(provider, spec.definitions)
    if create:
        _seed_key_registry(key_registry, database, bindings)
    adapter = SQLiteLinkRouteAdapter(provider, proof)

    resources = tuple(
        HostReadResource(
            definition,
            read_permission(definition),
            (scope,),
            frozenset(
                {"projection", "predicate", "order", "count", "cursor"}
                if definition == spec.target
                else {"projection"}
            ),
            {
                "projection": spec.projection[definition.identity],
                "order": (spec.order,),
            }
            if definition == spec.target
            else {"projection": spec.projection[definition.identity]},
        )
        for definition in spec.definitions
    )
    if len(spec.links) == 1:
        route_nodes = (spec.source, spec.target)
    elif len(spec.links) == 2:
        route_nodes = (spec.source, spec.middle, spec.target)
    else:
        raise ValueError("a governed route must declare one or two Links")
    links = tuple(
        HostLinkGrant(source, name, target, (scope,))
        for source, name, target in zip(route_nodes[:-1], spec.links, route_nodes[1:], strict=True)
    )
    if spec.alternate is not None and spec.alternate_middle is not None:
        links += (
            HostLinkGrant(spec.source, spec.alternate[0], spec.alternate_middle, (scope,)),
            HostLinkGrant(spec.alternate_middle, spec.alternate[1], spec.target, (scope,)),
        )
    functions = (
        (HostFunctionGrant(spec.function, spec.function_permission, (scope,)),)
        if spec.function is not None and spec.function_permission is not None
        else ()
    )
    read_authority = HostReadAuthority(resources, links, functions)

    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(SUBJECT, 1), tenant=tenant, child=CHILD, channel=CHANNEL)
    grants = registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)

    link_resources = tuple(
        LinkReadResource(
            definition, _TYPES[definition.identity], spec.projection[definition.identity]
        )
        for definition in spec.definitions
    )
    limits = LinkTraversalLimits(4, 64, 16, 100_000, 10.0)
    discovery_limits = LinkRouteDiscoveryLimits(4, 64, 100_000, 10.0)
    link_contract = LinkReadContract(
        authority=read_authority,
        keys=key_registry,
        provider=provider,
        graph=proof.graph,
        adapter=adapter,
        resources=link_resources,
        limits=limits,
        discovery_limits=discovery_limits,
        order=OrderBy(spec.order),
        mapping_fingerprint=proof.ddl_digest,
    )
    durable_resolver = (
        durable_resolver_factory(read_authority, provider, link_resources, key_registry)
        if durable_resolver_factory is not None
        else None
    )
    link_tools = HostLinkReadToolset(
        link_contract,
        durable_issuer=durable_issuer,
        durable_resolver=durable_resolver,
    )
    link_tools.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    reader = GovernedReader(link_tools, grants)

    function_tools: HostFunctionToolset | None = None
    bound: BoundFunction | None = None
    contract: FunctionContract | None = None
    published: Snapshot | None = None
    if spec.function is not None:
        published = snapshot(spec.declarations)
        bound = bind_function(published, spec.function)
        codec = FieldCodec(
            "result", LogicalType.INTEGER, lambda value: type(value) is int, True, False
        )
        contract = bind_function_contract(spec.declarations, bound, {}, codec)
        function_contract = HostFunctionReadContract(
            published=published,
            linked=spec.declarations,
            bound=bound,
            contract=contract,
            authority=read_authority,
            provider=provider,
            graph=proof.graph,
            adapter=adapter,
            limits=limits,
            keys=key_registry,
            audit_recorder=recorder_for_provider(provider),
        )
        function_tools = HostFunctionToolset(function_contract)
        function_tools.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)

    return ExampleHost(
        spec=spec,
        layout=layout,
        database=database,
        authority=authority,
        key_registry=key_registry,
        registry=registry,
        policy=policy,
        session=ticket,
        grants=grants,
        read_authority=read_authority,
        link_tools=link_tools,
        reader=reader,
        function_tools=function_tools,
        limits=limits,
        discovery_limits=discovery_limits,
        fingerprint=proof.ddl_digest,
        bound=bound,
        contract=contract,
        published=published,
    )


__all__ = [
    "CHANNEL",
    "CHILD",
    "SUBJECT",
    "ExampleHost",
    "build",
    "grant_alternate",
    "provision",
    "read_permission",
    "revoke_alternate",
]
