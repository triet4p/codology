"""Host-owned wiring: declarations to live authority, toolsets and contracts.

Everything here runs in the trusted host. A consumer receives only the two
allowlisted toolsets and the session-bound grant set; it never sees SQL,
provider objects, principals or grant records.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from codology import (
    BoundFunction,
    DefinitionKey,
    FieldCodec,
    FunctionContract,
    LinkRouteDiscoveryLimits,
    LinkTraversalLimits,
    LogicalType,
    OrderBy,
    Snapshot,
    bind_function,
    bind_function_contract,
    snapshot,
)
from codology.adapter import SQLiteProvider
from codology.governed_read import GovernedReader
from codology.host_authority import AuthorityStore
from codology.host_durable_locator import HostDurableLocatorIssuer
from codology.host_function_read import HostFunctionReadContract, HostFunctionToolset
from codology.host_link_read import (
    HostLinkReadToolset,
    LinkReadContract,
    LinkReadResource,
)
from codology.host_login import LoginIdentity
from codology.host_policy import HostPolicyAuthority
from codology.host_read_authority import (
    HostFunctionGrant,
    HostLinkGrant,
    HostReadAuthority,
    HostReadResource,
)
from codology.host_session import HostSession, SessionGrantSet, SessionRegistry
from codology.sqlite_link_adapter import SQLiteLinkRouteAdapter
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
    FINDING,
    LIBRARY,
    LOAN,
    MEMBER,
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


def _grant(authority: AuthorityStore, operation: str, definition: str, action: str) -> None:
    authority.grant_permission(
        SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
    )


def provision(authority: AuthorityStore, spec: DomainSpec, *, alternate: bool = False) -> None:
    """Grant only the exact read, edge and Function tuples this host declares."""
    authority.initialize()
    authority.create_account(
        SUBJECT, ACCOUNT_EMAIL, actor="operator", credential_hash="local-test-hash"
    )
    authority.create_tenant(TENANT, "Guide tenant", actor="operator")
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    for definition in spec.definitions:
        _grant(authority, "query", definition.identity, "read")
        _grant(authority, "projection", definition.identity, "projection")
        for field in spec.projection[definition.identity]:
            _grant(authority, "projection", definition.identity, field)
    target = spec.target.identity
    _grant(authority, "predicate", target, "predicate")
    _grant(authority, "order", target, "order")
    _grant(authority, "order", target, spec.order)
    _grant(authority, "count", target, "count")
    _grant(authority, "cursor", target, "cursor")
    for source, name in ((spec.source, spec.links[0]), (spec.middle, spec.links[1])):
        _grant(authority, "edge", source.identity, name)
    if alternate and spec.alternate is not None and spec.alternate_middle is not None:
        _grant(authority, "edge", spec.source.identity, spec.alternate[0])
        _grant(authority, "edge", spec.alternate_middle.identity, spec.alternate[1])
    if spec.function is not None and spec.function_permission is not None:
        _grant(authority, "function", spec.function.identity, "invoke")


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


def build(
    root: Path,
    spec: DomainSpec = LIBRARY,
    *,
    layout: str = "primary",
    alternate: bool = False,
    durable_issuer: HostDurableLocatorIssuer | None = None,
) -> ExampleHost:
    """Build a file-backed host with live authority and optional durable issuance."""
    if spec is CLINIC and layout != "primary":
        raise ValueError("the clinic domain has one physical layout")
    root.mkdir(parents=True, exist_ok=True)
    authority = AuthorityStore(root / f"{spec.name}-{layout}-authority.sqlite3")
    provision(authority, spec, alternate=alternate)
    database = build_database(root, spec, layout)
    bindings = bindings_for(spec, layout)
    proof = prove_link_mapping(spec.declarations, bindings, database)
    provider = SQLiteProvider(database, model.SESSION, bindings)
    adapter = SQLiteLinkRouteAdapter(provider, proof)

    resources = tuple(
        HostReadResource(
            definition,
            read_permission(definition),
            (SCOPE,),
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
    links = tuple(
        HostLinkGrant(source, name, target, (SCOPE,))
        for source, name, target in (
            (spec.source, spec.links[0], spec.middle),
            (spec.middle, spec.links[1], spec.target),
        )
    )
    if spec.alternate is not None and spec.alternate_middle is not None:
        links += (
            HostLinkGrant(spec.source, spec.alternate[0], spec.alternate_middle, (SCOPE,)),
            HostLinkGrant(spec.alternate_middle, spec.alternate[1], spec.target, (SCOPE,)),
        )
    functions = (
        (HostFunctionGrant(spec.function, spec.function_permission, (SCOPE,)),)
        if spec.function is not None and spec.function_permission is not None
        else ()
    )
    read_authority = HostReadAuthority(resources, links, functions)

    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(SUBJECT, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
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
        provider=provider,
        graph=proof.graph,
        adapter=adapter,
        resources=link_resources,
        limits=limits,
        discovery_limits=discovery_limits,
        order=OrderBy(spec.order),
        mapping_fingerprint=proof.ddl_digest,
    )
    link_tools = HostLinkReadToolset(link_contract, durable_issuer=durable_issuer)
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
        )
        function_tools = HostFunctionToolset(function_contract)
        function_tools.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)

    return ExampleHost(
        spec=spec,
        layout=layout,
        database=database,
        authority=authority,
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
