"""PostgreSQL fixture for the governed-read declarations and public consumer.

The authored declarations, Function handler, consumer and host authority are
the same objects the SQLite example uses. Only the physical schema, field map,
provider and route executor differ, so a cross-backend comparison exercises the
declaration/public-call contract rather than a second implementation.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import LiteralString, cast

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from codology import (
    DefinitionKey,
    LinkRouteDiscoveryLimits,
    LinkTraversalLimits,
    LogicalType,
    OrderBy,
    snapshot,
)
from codology.adapters.value_codec import FieldCodec, StorageProfile
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.read.authority import (
    HostFunctionGrant,
    HostLinkGrant,
    HostReadAuthority,
    HostReadResource,
)
from codology.host.read.function import HostFunctionReadContract, HostFunctionToolset
from codology.host.read.function_call import bind_function, bind_function_contract
from codology.host.read.governed_read import GovernedReader
from codology.host.read.link import HostLinkReadToolset, LinkReadContract, LinkReadResource
from codology.model.snapshot import DefinitionKey as _DefinitionKey
from codology.read.link_graph import BoundLinkGraph, bind_link_graph
from codology.read.query import (
    ACTIVE_SET_DEFINITION_COLUMN,
    ACTIVE_SET_KEY_COLUMN,
    ACTIVE_SET_KNOWN_STATES,
    ACTIVE_SET_STATE_COLUMN,
    ACTIVE_SET_TABLE,
    ACTIVE_SET_TENANT_COLUMN,
    ActiveSetFilter,
)
from conformance.fieldmap import FieldMap
from conformance.postgres import PostgresConfig, PostgresReadProvider, schema_for
from conformance.postgres_link_routes import PostgresLinkRouteAdapter
from examples.governed_read import model, wiring
from examples.governed_read.mapping import SCOPE, TENANT, library_bindings
from examples.governed_read.wiring import (
    CHANNEL,
    CHILD,
    SUBJECT,
    ExampleHost,
    read_permission,
)

LAYOUT = "postgres-remapped"
TABLES = (
    "member_record_v2",
    "loan_record_v2",
    "reservation_record_v2",
    "book_record_v2",
)
OTHER_TENANT = "tenant-other"

_LIBRARY_SCHEMA = """
CREATE TABLE member_record_v2 (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE book_record_v2 (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    rank INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE loan_record_v2 (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    owner_ref TEXT NOT NULL,
    title_ref TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, owner_ref) REFERENCES member_record_v2 (tenant, id),
    FOREIGN KEY (tenant, title_ref) REFERENCES book_record_v2 (tenant, id)
);
CREATE TABLE reservation_record_v2 (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    owner_ref TEXT NOT NULL,
    title_ref TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, owner_ref) REFERENCES member_record_v2 (tenant, id),
    FOREIGN KEY (tenant, title_ref) REFERENCES book_record_v2 (tenant, id)
);
"""

_MEMBERS = (
    ("M-1", TENANT, SCOPE, "member-M-1", 1),
    ("M-2", TENANT, SCOPE, "member-M-2", 1),
    ("M-9", OTHER_TENANT, SCOPE, "member-M-9", 1),
)
_BOOKS = (
    ("B-1", TENANT, SCOPE, "atlas", 2, 1),
    ("B-2", TENANT, SCOPE, "manual", 1, 1),
    ("B-3", TENANT, SCOPE, "unused", 3, 1),
    ("B-9", OTHER_TENANT, SCOPE, "other-tenant-book", 9, 1),
)
_LOANS = (
    ("L-1", TENANT, SCOPE, "loan-one", 1, "M-1", "B-1"),
    ("L-2", TENANT, SCOPE, "loan-two", 1, "M-1", "B-1"),
    ("L-3", TENANT, SCOPE, "loan-three", 1, "M-1", "B-2"),
    ("L-4", TENANT, SCOPE, "loan-open", 1, "M-1", None),
    ("L-9", OTHER_TENANT, SCOPE, "loan-other", 1, "M-9", "B-9"),
)
_RESERVATIONS = (
    ("R-1", TENANT, SCOPE, "reservation-one", 1, "M-1", "B-3"),
    ("R-2", TENANT, SCOPE, "reservation-two", 1, "M-2", None),
    ("R-9", OTHER_TENANT, SCOPE, "reservation-other", 1, "M-9", "B-9"),
)

_TYPES: dict[str, type] = {
    model.MEMBER.identity: model.Member,
    model.LOAN.identity: model.Loan,
    model.RESERVATION.identity: model.Reservation,
    model.BOOK.identity: model.Book,
}


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    raw = psycopg.connect(dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
    return cast(psycopg.Connection[DictRow], raw)


def _insert(
    connection: psycopg.Connection[DictRow], table: str, columns: Sequence[str], rows: object
) -> None:
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(table),
        sql.SQL(", ").join(sql.Identifier(name) for name in columns),
        sql.SQL(", ").join(sql.Placeholder() for _ in columns),
    )
    with connection.cursor() as cursor:
        cursor.executemany(statement, cast(Sequence[tuple[object, ...]], rows))


def build_database(config: PostgresConfig, case: Path) -> str:
    """Create and seed one private schema with FK constraints and observer access."""
    schema = schema_for(case, config)
    with closing(_connect(config.writer_dsn)) as connection:
        connection.autocommit = True
        connection.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
        )
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL(cast(LiteralString, _LIBRARY_SCHEMA)))
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO {}, {}").format(
                sql.Identifier(schema),
                sql.Identifier(config.reader_role),
                sql.Identifier(config.observer_role),
            )
        )
        connection.execute(
            sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}, {}").format(
                sql.Identifier(schema),
                sql.Identifier(config.reader_role),
                sql.Identifier(config.observer_role),
            )
        )
        _insert(
            connection,
            "member_record_v2",
            ("id", "tenant", "scope", "label", "version"),
            _MEMBERS,
        )
        _insert(
            connection,
            "book_record_v2",
            ("id", "tenant", "scope", "label", "rank", "version"),
            _BOOKS,
        )
        _insert(
            connection,
            "loan_record_v2",
            ("id", "tenant", "scope", "label", "version", "owner_ref", "title_ref"),
            _LOANS,
        )
        _insert(
            connection,
            "reservation_record_v2",
            ("id", "tenant", "scope", "label", "version", "owner_ref", "title_ref"),
            _RESERVATIONS,
        )
    return schema


def library_field_maps() -> tuple[FieldMap, ...]:
    """Map declared names onto this fixture's renamed physical columns."""
    common = {
        "id": "id",
        "version": "version",
        "tenant": "tenant",
        "scope": "scope",
        "label": "label",
    }
    return (
        FieldMap(
            model.MEMBER.identity,
            model.MEMBER.version,
            "member_record_v2",
            common,
            {"label": str},
        ),
        FieldMap(
            model.LOAN.identity,
            model.LOAN.version,
            "loan_record_v2",
            common,
            {"label": str},
        ),
        FieldMap(
            model.RESERVATION.identity,
            model.RESERVATION.version,
            "reservation_record_v2",
            common,
            {"label": str},
        ),
        FieldMap(
            model.BOOK.identity,
            model.BOOK.version,
            "book_record_v2",
            {**common, "rank": "rank"},
            {"label": str, "rank": int},
        ),
    )


class PostgresLibraryProvider(PostgresReadProvider):
    """The real PostgreSQL read port with a mapping-bound cursor scope."""

    def __init__(self, *, config: PostgresConfig, case: Path, maps: Sequence[FieldMap]) -> None:
        super().__init__(config=config, case=case, maps=maps)
        self._field_maps = {mapping.identity: mapping for mapping in maps}

    def query_binding_fingerprint(self, definition: DefinitionKey) -> str | None:
        if type(definition) is not _DefinitionKey:
            return None
        mapping = self._field_maps.get(definition.identity)
        if mapping is None or mapping.definition_version != definition.version:
            return None
        payload = json.dumps(
            [
                [definition.identity, definition.version],
                mapping.table,
                sorted(mapping.fields.items()),
                mapping.key_column,
                mapping.version_column,
                mapping.tenant_column,
                mapping.scope_column,
                sorted(mapping.nullable),
            ],
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class PostgresLibraryObserver:
    """Independent committed-state reader on the observer role."""

    config: PostgresConfig
    case: Path

    def snapshot(self) -> Mapping[str, tuple[Mapping[str, object], ...]]:
        schema = schema_for(self.case, self.config)
        result: dict[str, tuple[Mapping[str, object], ...]] = {}
        with closing(_connect(self.config.observer_dsn)) as connection:
            connection.execute(
                sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema))
            )
            for table in TABLES:
                rows = connection.execute(
                    sql.SQL("SELECT * FROM {} ORDER BY id").format(sql.Identifier(table))
                ).fetchall()
                result[table] = tuple(cast(Mapping[str, object], row) for row in rows)
        return {name: tuple(dict(row) for row in rows) for name, rows in result.items()}

    def counts(self) -> Mapping[str, int]:
        return {name: len(rows) for name, rows in self.snapshot().items()}


def sqlite_snapshot(database: Path) -> Mapping[str, tuple[tuple[object, ...], ...]]:
    """Independent committed-state reader for the SQLite example file."""
    result: dict[str, tuple[tuple[object, ...], ...]] = {}
    with closing(sqlite3.connect(database)) as connection:
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
        ]
        for table in tables:
            rows = connection.execute(f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
            result[table] = tuple(tuple(row) for row in rows)
    return result


def _resources(spec: model.DomainSpec) -> tuple[HostReadResource, ...]:
    return tuple(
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


def _links(spec: model.DomainSpec) -> tuple[HostLinkGrant, ...]:
    links = [
        HostLinkGrant(spec.source, spec.links[0], spec.middle, (SCOPE,)),
        HostLinkGrant(spec.middle, spec.links[1], spec.target, (SCOPE,)),
    ]
    if spec.alternate is not None and spec.alternate_middle is not None:
        links.extend(
            (
                HostLinkGrant(spec.source, spec.alternate[0], spec.alternate_middle, (SCOPE,)),
                HostLinkGrant(spec.alternate_middle, spec.alternate[1], spec.target, (SCOPE,)),
            )
        )
    return tuple(links)


@dataclass(frozen=True, slots=True)
class PostgresHost:
    """One PostgreSQL-backed governed-read host plus its independent observer."""

    host: ExampleHost
    observer: PostgresLibraryObserver
    schema: str
    adapter: PostgresLinkRouteAdapter
    graph: BoundLinkGraph
    provider: PostgresLibraryProvider
    link_contract: LinkReadContract


def provision_tenant(authority: AuthorityStore, tenant: str) -> None:
    """Grant the same exact read, edge and Function tuples to another tenant."""
    authority.create_tenant(tenant, f"Tenant {tenant}", actor="operator")
    authority.add_membership(SUBJECT, tenant, actor="operator")
    spec = model.LIBRARY
    for definition in spec.definitions:
        authority.grant_permission(
            SUBJECT, tenant, "query", definition.identity, "read", SCOPE, actor="operator"
        )
        authority.grant_permission(
            SUBJECT,
            tenant,
            "projection",
            definition.identity,
            "projection",
            SCOPE,
            actor="operator",
        )
        for field in spec.projection[definition.identity]:
            authority.grant_permission(
                SUBJECT, tenant, "projection", definition.identity, field, SCOPE, actor="operator"
            )
    target = spec.target.identity
    for operation, action in (
        ("predicate", "predicate"),
        ("order", "order"),
        ("order", spec.order),
        ("count", "count"),
        ("cursor", "cursor"),
    ):
        authority.grant_permission(
            SUBJECT, tenant, operation, target, action, SCOPE, actor="operator"
        )
    for source, name in ((spec.source, spec.links[0]), (spec.middle, spec.links[1])):
        authority.grant_permission(
            SUBJECT, tenant, "edge", source.identity, name, SCOPE, actor="operator"
        )
    if spec.function is not None and spec.function_permission is not None:
        authority.grant_permission(
            SUBJECT, tenant, "function", spec.function.identity, "invoke", SCOPE, actor="operator"
        )


class _ActiveKeys:
    """This cross-backend fixture has no SQLite lifecycle registry to bind."""

    def permits(self, definition: DefinitionKey, tenant: str, key: str) -> bool:
        return True

    def active_set(self, definition: DefinitionKey) -> ActiveSetFilter:
        """Carry a stable host claim; the PostgreSQL adapter does not bind it."""
        return ActiveSetFilter(
            definition_identity=definition.identity,
            state_table=ACTIVE_SET_TABLE,
            definition_column=ACTIVE_SET_DEFINITION_COLUMN,
            tenant_column=ACTIVE_SET_TENANT_COLUMN,
            key_column=ACTIVE_SET_KEY_COLUMN,
            state_column=ACTIVE_SET_STATE_COLUMN,
            active_state="active",
            known_states=ACTIVE_SET_KNOWN_STATES,
            storage="postgres-lab",
        )


def build(root: Path, config: PostgresConfig) -> PostgresHost:
    """Build the PostgreSQL host from the same declarations and authority wiring."""
    spec = model.LIBRARY
    root.mkdir(parents=True, exist_ok=True)
    case = root / f"governed-read-postgres-{root.name}"
    schema = build_database(config, case)
    maps = library_field_maps()
    provider = PostgresLibraryProvider(config=config, case=case, maps=maps)
    bindings = library_bindings("remapped")
    graph = bind_link_graph(spec.declarations, bindings)
    adapter = PostgresLinkRouteAdapter(config=config, case=case, bindings=bindings, graph=graph)

    authority = AuthorityStore(root / "postgres-authority.sqlite3")
    wiring.provision(authority, spec)
    read_authority = HostReadAuthority(
        _resources(spec),
        _links(spec),
        (HostFunctionGrant(spec.function, spec.function_permission, (SCOPE,)),)
        if spec.function is not None and spec.function_permission is not None
        else (),
    )
    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(SUBJECT, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
    grants: SessionGrantSet = registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    link_resources = tuple(
        LinkReadResource(
            definition, _TYPES[definition.identity], spec.projection[definition.identity]
        )
        for definition in spec.definitions
    )
    limits = LinkTraversalLimits(4, 64, 16, 100_000, 10.0)
    discovery_limits = LinkRouteDiscoveryLimits(4, 64, 100_000, 10.0)
    keys = _ActiveKeys()
    link_contract = LinkReadContract(
        authority=read_authority,
        keys=keys,
        provider=provider,
        graph=graph,
        adapter=adapter,
        resources=link_resources,
        limits=limits,
        discovery_limits=discovery_limits,
        order=OrderBy(spec.order),
        mapping_fingerprint=adapter.mapping_fingerprint,
    )
    link_tools = HostLinkReadToolset(link_contract)
    link_tools.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)

    published = snapshot(spec.declarations)
    assert spec.function is not None
    bound = bind_function(published, spec.function)
    codec = FieldCodec("result", LogicalType.INTEGER, lambda value: type(value) is int, True, False)
    contract = bind_function_contract(
        spec.declarations, bound, {}, codec, storage=StorageProfile.POSTGRESQL
    )
    function_contract = HostFunctionReadContract(
        published=published,
        linked=spec.declarations,
        bound=bound,
        contract=contract,
        authority=read_authority,
        provider=provider,
        graph=graph,
        adapter=adapter,
        limits=limits,
    )
    function_tools = HostFunctionToolset(function_contract)
    function_tools.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)

    host = ExampleHost(
        spec=spec,
        layout=LAYOUT,
        database=case,
        authority=authority,
        key_registry=keys,
        registry=registry,
        policy=policy,
        session=ticket,
        grants=grants,
        read_authority=read_authority,
        link_tools=link_tools,
        reader=GovernedReader(link_tools, grants),
        function_tools=function_tools,
        limits=limits,
        discovery_limits=discovery_limits,
        fingerprint=adapter.mapping_fingerprint,
        bound=bound,
        contract=contract,
        published=published,
    )
    return PostgresHost(
        host=host,
        observer=PostgresLibraryObserver(config, case),
        schema=schema,
        adapter=adapter,
        graph=graph,
        provider=provider,
        link_contract=link_contract,
    )


__all__ = [
    "LAYOUT",
    "OTHER_TENANT",
    "PostgresHost",
    "PostgresLibraryObserver",
    "PostgresLibraryProvider",
    "provision_tenant",
    "TABLES",
    "build",
    "build_database",
    "library_field_maps",
    "sqlite_snapshot",
]
