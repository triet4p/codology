"""Real file-backed fixture for public Link traversal refusal evidence.

The declarations include an internal Link, an unexported target, a self-loop,
two navigable branches to one destination and an undeclared inverse direction.
The host wiring uses the real authority store, SQLite provider and route
adapter; only the negative graph shapes are conformance test support.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from codology import (
    LinkRouteDiscoveryLimits,
    LinkTraversalLimits,
    OrderBy,
)
from codology.adapters.sqlite.link_routes import SQLiteLinkRouteAdapter
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.declarations import Link, Module, ObjectType
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.read.authority import HostLinkGrant, HostReadAuthority, HostReadResource
from codology.host.read.link import HostLinkReadToolset, LinkReadContract, LinkReadResource
from codology.model.linking import LinkedDeclarations, link
from codology.model.loading import ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLinkGraph
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding
from codology.read.typed_object import KeyEntry
from conformance.links import prove_link_mapping

SOURCE = DefinitionKey("conformance.negative_source", "1.0.0")
BRANCH_B = DefinitionKey("conformance.negative_branch_b", "1.0.0")
BRANCH_C = DefinitionKey("conformance.negative_branch_c", "1.0.0")
PRIVATE = DefinitionKey("conformance.negative_private", "1.0.0")
TARGET = DefinitionKey("conformance.negative_target", "1.0.0")

TENANT = "tenant-negative"
SCOPE = "scope-negative"
OTHER_TENANT = "tenant-negative-other"
SESSION = "sqlite:link-negatives"
SUBJECT = "negative-reader"
CHILD = "negative-child"
CHANNEL = "negative-channel"

_SCHEMA = """
CREATE TABLE targets (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE branch_b (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    to_target_id TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, to_target_id) REFERENCES targets (tenant, id)
);
CREATE TABLE branch_c (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    to_target_id TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, to_target_id) REFERENCES targets (tenant, id)
);
CREATE TABLE private_objects (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    to_target_id TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, to_target_id) REFERENCES targets (tenant, id)
);
CREATE TABLE sources (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    via_b_id TEXT,
    via_c_id TEXT,
    via_private_id TEXT,
    internal_id TEXT,
    self_id TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, via_b_id) REFERENCES branch_b (tenant, id),
    FOREIGN KEY (tenant, via_c_id) REFERENCES branch_c (tenant, id),
    FOREIGN KEY (tenant, via_private_id) REFERENCES private_objects (tenant, id),
    FOREIGN KEY (tenant, internal_id) REFERENCES targets (tenant, id),
    FOREIGN KEY (tenant, self_id) REFERENCES sources (tenant, id)
);
"""


class NegativeSource(ObjectType):
    identity = SOURCE.identity
    version = SOURCE.version
    label: str
    via_b = Link["conformance.negative_branch_b", "one", "navigable", "optional"]
    via_c = Link["conformance.negative_branch_c", "one", "navigable", "optional"]
    via_private = Link["conformance.negative_private", "one", "navigable", "optional"]
    internal_direct = Link["conformance.negative_target", "one", "internal", "optional"]
    self_loop = Link["conformance.negative_source", "one", "navigable", "optional"]


class NegativeBranchB(ObjectType):
    identity = BRANCH_B.identity
    version = BRANCH_B.version
    label: str
    to_target = Link["conformance.negative_target", "one", "navigable", "optional"]


class NegativeBranchC(ObjectType):
    identity = BRANCH_C.identity
    version = BRANCH_C.version
    label: str
    to_target = Link["conformance.negative_target", "one", "navigable", "optional"]


class NegativePrivate(ObjectType):
    identity = PRIVATE.identity
    version = PRIVATE.version
    label: str
    to_target = Link["conformance.negative_target", "one", "navigable", "optional"]


class NegativeTarget(ObjectType):
    identity = TARGET.identity
    version = TARGET.version
    label: str


class NegativeModule(Module):
    identity = "conformance.negative_module"
    version = "1.0.0"
    exports = (NegativeSource, NegativeBranchB, NegativeBranchC, NegativeTarget)


DECLARATIONS: LinkedDeclarations = link(
    load(
        ModuleDeclarations(
            NegativeModule,
            (NegativeSource, NegativeBranchB, NegativeBranchC, NegativePrivate, NegativeTarget),
        )
    )
)

BINDINGS: tuple[ResourceBinding, ...] = (
    ResourceBinding(
        SOURCE.identity,
        SOURCE.version,
        "sources",
        ("via_b_id", "via_c_id", "via_private_id", "internal_id", "self_id"),
        tenant_column="tenant",
        scope_column="scope",
        links=(
            LinkBinding("via_b", BRANCH_B, "navigable", "via_b_id"),
            LinkBinding("via_c", BRANCH_C, "navigable", "via_c_id"),
            LinkBinding("via_private", PRIVATE, "navigable", "via_private_id"),
            LinkBinding("internal_direct", TARGET, "internal", "internal_id"),
            LinkBinding("self_loop", SOURCE, "navigable", "self_id"),
        ),
    ),
    ResourceBinding(
        BRANCH_B.identity,
        BRANCH_B.version,
        "branch_b",
        ("to_target_id",),
        tenant_column="tenant",
        scope_column="scope",
        links=(LinkBinding("to_target", TARGET, "navigable", "to_target_id"),),
    ),
    ResourceBinding(
        BRANCH_C.identity,
        BRANCH_C.version,
        "branch_c",
        ("to_target_id",),
        tenant_column="tenant",
        scope_column="scope",
        links=(LinkBinding("to_target", TARGET, "navigable", "to_target_id"),),
    ),
    ResourceBinding(
        PRIVATE.identity,
        PRIVATE.version,
        "private_objects",
        ("to_target_id",),
        tenant_column="tenant",
        scope_column="scope",
        links=(LinkBinding("to_target", TARGET, "navigable", "to_target_id"),),
    ),
    ResourceBinding(
        TARGET.identity,
        TARGET.version,
        "targets",
        ("label",),
        tenant_column="tenant",
        scope_column="scope",
    ),
)

_TYPES = {
    SOURCE.identity: NegativeSource,
    BRANCH_B.identity: NegativeBranchB,
    BRANCH_C.identity: NegativeBranchC,
    TARGET.identity: NegativeTarget,
}


def build_database(path: Path) -> Path:
    database = Path(path)
    database.parent.mkdir(parents=True, exist_ok=True)
    if database.exists():
        raise FileExistsError("the negative-link fixture destination must be new.")
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(_SCHEMA)
        connection.execute(
            "INSERT INTO targets VALUES (?, ?, ?, ?, 1)", ("T-1", TENANT, SCOPE, "the-target")
        )
        connection.execute(
            "INSERT INTO targets VALUES (?, ?, ?, ?, 1)",
            ("T-9", OTHER_TENANT, SCOPE, "other-target"),
        )
        connection.execute(
            "INSERT INTO branch_b VALUES (?, ?, ?, ?, 1, ?)",
            ("B-1", TENANT, SCOPE, "branch-b", "T-1"),
        )
        connection.execute(
            "INSERT INTO branch_c VALUES (?, ?, ?, ?, 1, ?)",
            ("C-1", TENANT, SCOPE, "branch-c", "T-1"),
        )
        connection.execute(
            "INSERT INTO private_objects VALUES (?, ?, ?, ?, 1, ?)",
            ("P-1", TENANT, SCOPE, "private-object", "T-1"),
        )
        connection.execute(
            "INSERT INTO sources VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, NULL)",
            ("S-1", TENANT, SCOPE, "source", "B-1", "C-1", "P-1", "T-1"),
        )
        connection.commit()
    return database


def _grant(authority: AuthorityStore, operation: str, definition: str, action: str) -> None:
    authority.grant_permission(
        SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
    )


def provision(authority: AuthorityStore) -> None:
    authority.initialize()
    authority.create_account(
        SUBJECT, SUBJECT + "@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_tenant(TENANT, "Negative tenant", actor="operator")
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    for definition in (SOURCE, BRANCH_B, BRANCH_C, TARGET):
        _grant(authority, "query", definition.identity, "read")
        _grant(authority, "projection", definition.identity, "projection")
        _grant(authority, "projection", definition.identity, "label")
    _grant(authority, "predicate", TARGET.identity, "predicate")
    _grant(authority, "order", TARGET.identity, "order")
    _grant(authority, "order", TARGET.identity, "label")
    _grant(authority, "count", TARGET.identity, "count")
    _grant(authority, "cursor", TARGET.identity, "cursor")
    for source, name in (
        (SOURCE, "via_b"),
        (SOURCE, "via_c"),
        (BRANCH_B, "to_target"),
        (BRANCH_C, "to_target"),
    ):
        _grant(authority, "edge", source.identity, name)


def revoke(
    authority: AuthorityStore, operation: str, definition: DefinitionKey, action: str
) -> None:
    authority.revoke_permission(
        SUBJECT, TENANT, operation, definition.identity, action, SCOPE, actor="operator"
    )


def grant(
    authority: AuthorityStore, operation: str, definition: DefinitionKey, action: str
) -> None:
    _grant(authority, operation, definition.identity, action)


def _resources() -> tuple[HostReadResource, ...]:
    return tuple(
        HostReadResource(
            definition,
            f"{definition.identity}.read",
            (SCOPE,),
            frozenset({"projection", "predicate", "order", "count", "cursor"})
            if definition == TARGET
            else frozenset({"projection"}),
            {"projection": ("label",), "order": ("label",)}
            if definition == TARGET
            else {"projection": ("label",)},
        )
        for definition in (SOURCE, BRANCH_B, BRANCH_C, TARGET)
    )


def _links() -> tuple[HostLinkGrant, ...]:
    return (
        HostLinkGrant(SOURCE, "via_b", BRANCH_B, (SCOPE,)),
        HostLinkGrant(SOURCE, "via_c", BRANCH_C, (SCOPE,)),
        HostLinkGrant(BRANCH_B, "to_target", TARGET, (SCOPE,)),
        HostLinkGrant(BRANCH_C, "to_target", TARGET, (SCOPE,)),
    )


def link_resources() -> tuple[LinkReadResource, ...]:
    return tuple(
        LinkReadResource(definition, _TYPES[definition.identity], ("label",))
        for definition in (SOURCE, BRANCH_B, BRANCH_C, TARGET)
    )


@dataclass(frozen=True, slots=True)
class Fixture:
    root: Path
    authority: AuthorityStore
    database: Path
    graph: BoundLinkGraph
    provider: SQLiteProvider
    adapter: SQLiteLinkRouteAdapter
    read_authority: HostReadAuthority
    contract: LinkReadContract
    toolset: HostLinkReadToolset
    registry: SessionRegistry
    session: HostSession
    grants: SessionGrantSet
    policy: HostPolicyAuthority


def _seed_keys(keys: HostKeyRegistry, database: Path) -> None:
    """Register every mapped tenant/type/key row with the host lifecycle registry."""
    with closing(sqlite3.connect(database)) as connection:
        for binding in BINDINGS:
            definition = DefinitionKey(binding.identity, binding.version)
            rows = connection.execute(
                f'SELECT DISTINCT "{binding.tenant_column}", "{binding.key_column}" '
                f'FROM "{binding.table}" ORDER BY "{binding.key_column}"'
            ).fetchall()
            for tenant, key in rows:
                keys.issue(KeyEntry(definition, str(tenant), str(key)))


def build(
    root: Path,
    *,
    limits: LinkTraversalLimits | None = None,
    discovery_limits: LinkRouteDiscoveryLimits | None = None,
) -> Fixture:
    root.mkdir(parents=True, exist_ok=True)
    authority = AuthorityStore(root / "authority.sqlite3")
    provision(authority)
    database = build_database(root / "negatives.sqlite3")
    proof = prove_link_mapping(DECLARATIONS, BINDINGS, database)
    provider = SQLiteProvider(database, SESSION, BINDINGS)
    adapter = SQLiteLinkRouteAdapter(provider, proof)
    key_registry = HostKeyRegistry(
        provider, tuple(DefinitionKey(binding.identity, binding.version) for binding in BINDINGS)
    )
    _seed_keys(key_registry, database)
    read_authority = HostReadAuthority(_resources(), _links(), ())
    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(SUBJECT, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
    grants = registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    contract = LinkReadContract(
        keys=key_registry,
        authority=read_authority,
        provider=provider,
        graph=proof.graph,
        adapter=adapter,
        resources=link_resources(),
        limits=limits if limits is not None else LinkTraversalLimits(2, 64, 16, 100_000, 10.0),
        discovery_limits=(
            discovery_limits
            if discovery_limits is not None
            else LinkRouteDiscoveryLimits(3, 64, 100_000, 10.0)
        ),
        order=OrderBy("label"),
        mapping_fingerprint=proof.ddl_digest,
    )
    toolset = HostLinkReadToolset(contract)
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return Fixture(
        root=root,
        authority=authority,
        database=database,
        graph=proof.graph,
        provider=provider,
        adapter=adapter,
        read_authority=read_authority,
        contract=contract,
        toolset=toolset,
        registry=registry,
        session=ticket,
        grants=grants,
        policy=policy,
    )


def open_other_tenant(fixture: Fixture) -> tuple[HostLinkReadToolset, SessionGrantSet]:
    """Open a second real session in another tenant with the same exact grants."""
    authority = fixture.authority
    authority.create_tenant(OTHER_TENANT, "Other tenant", actor="operator")
    authority.add_membership(SUBJECT, OTHER_TENANT, actor="operator")
    for definition in (SOURCE, BRANCH_B, BRANCH_C, TARGET):
        authority.grant_permission(
            SUBJECT, OTHER_TENANT, "query", definition.identity, "read", SCOPE, actor="operator"
        )
        authority.grant_permission(
            SUBJECT,
            OTHER_TENANT,
            "projection",
            definition.identity,
            "projection",
            SCOPE,
            actor="operator",
        )
        authority.grant_permission(
            SUBJECT,
            OTHER_TENANT,
            "projection",
            definition.identity,
            "label",
            SCOPE,
            actor="operator",
        )
    for operation, action in (
        ("predicate", "predicate"),
        ("order", "order"),
        ("order", "label"),
        ("count", "count"),
        ("cursor", "cursor"),
    ):
        authority.grant_permission(
            SUBJECT, OTHER_TENANT, operation, TARGET.identity, action, SCOPE, actor="operator"
        )
    for source, name in (
        (SOURCE, "via_b"),
        (SOURCE, "via_c"),
        (BRANCH_B, "to_target"),
        (BRANCH_C, "to_target"),
    ):
        authority.grant_permission(
            SUBJECT, OTHER_TENANT, "edge", source.identity, name, SCOPE, actor="operator"
        )
    ticket = fixture.registry.open(
        LoginIdentity(SUBJECT, 1), tenant=OTHER_TENANT, child=CHILD, channel=CHANNEL
    )
    grants = fixture.registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(fixture.registry)
    toolset = HostLinkReadToolset(fixture.contract)
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return toolset, grants


def snapshot(database: Path) -> Mapping[str, tuple[tuple[object, ...], ...]]:
    result: dict[str, tuple[tuple[object, ...], ...]] = {}
    with closing(sqlite3.connect(database)) as connection:
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
        ]
        for table in tables:
            result[table] = tuple(
                tuple(row)
                for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
            )
    return result


__all__ = [
    "BINDINGS",
    "BRANCH_B",
    "BRANCH_C",
    "CHANNEL",
    "CHILD",
    "DECLARATIONS",
    "Fixture",
    "OTHER_TENANT",
    "PRIVATE",
    "SCOPE",
    "SESSION",
    "SOURCE",
    "SUBJECT",
    "TARGET",
    "TENANT",
    "build",
    "open_other_tenant",
    "revoke",
    "grant",
    "snapshot",
]
