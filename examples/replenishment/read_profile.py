"""Bind the replenishment read declarations to a named lab read profile.

The ``postgres-lab`` profile is the host-facing selection the common
``read``/``decide`` commands use instead of a SQLite file: binding proves
the explicit host declaration (schema, mapping version, writer/reader
roles, exact per-resource columns, composite tenant-scoped Links and read
capabilities only) against the live catalog, opens one read-only reader
session and executes the governed Link routes over it. The owner
connection named by env ``REPL_LAB_PG_URL`` stays inside this module: it
only resets the generated lab role passwords in-process — never printed,
persisted or written to a file — and the binding itself runs on the
separate writer/reader role sessions. No write capability is selected,
nothing is seeded or migrated, and an unknown profile, a missing
environment entry or a refused declaration fails closed with no fallback
to another backend.

The ``databricks-lab`` profile selects the same declarations over a
Databricks SQL warehouse instead. Its host declaration names one
three-part Unity Catalog source per definition, the warehouse and a
mapping version; binding proves that declaration against the live
catalog, opens one read-only session and traverses the two declared
Links one at a time. The host transport is the Databricks CLI profile
``codology-lab``: authentication stays inside that CLI profile and is
never read, printed or stored here, and no SDK is imported unless a
Databricks session is opened through that transport. The CLI profile's
physical caller is discovered and pinned for the binding; the logical
reader principal and grants are the same demo wiring the other
profiles use. No write capability is selected on either profile.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING
from urllib.parse import quote, urlparse, urlunparse

from codology.adapters.value_codec import CODEC_REVISION, FieldCodec, StorageProfile, ValueCodec
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType
from codology.read.link_graph import BoundLinkGraph, bind_link_graph
from codology.read.link_plan import plan_link_route
from codology.read.link_traversal import (
    LinkTraversalAdapter,
    LinkTraversalLimits,
    execute_link_route,
)
from codology.read.query import (
    OrderBy,
    Principal,
    QueryPage,
    QueryPolicy,
    QueryRow,
    ReadGrant,
    query,
)
from examples.replenishment.binding import (
    BINDINGS,
    LAB_DEFINITIONS,
    READER_IDENTITY,
    SCOPE,
    TENANT,
    LabAuthority,
    ProfileRefused,
    read_permission,
)
from examples.replenishment.databricks_profile import (
    DATABRICKS_LAB_PROFILE,
    DatabricksReadWiring,
    bind_databricks_lab_read,
)
from examples.replenishment.model import (
    PRODUCT,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
    link_model,
)

if TYPE_CHECKING:
    from codology.adapters.postgres.adapter import (
        BoundPostgres,
        PostgresReadProvider,
        PostgresSession,
    )

POSTGRES_LAB_PROFILE = "postgres-lab"
_POSTGRES_ENV = "REPL_LAB_PG_URL"
_POSTGRES_SCHEMA = "repl_lab"
_POSTGRES_MAPPING_VERSION = "repl-lab-read-v1"
_POSTGRES_WRITER_ROLE = "repl_writer"
_POSTGRES_READER_ROLE = "repl_reader"


def _route_target[T](
    targets: Mapping[str, QueryRow[T]],
    source: QueryRow[Product],
    link_name: str,
    field: str,
) -> QueryRow[T]:
    """The one route target the typed foreign key on ``source`` names."""
    foreign_key = source.values.get(field)
    target = targets.get(foreign_key) if isinstance(foreign_key, str) else None
    if target is None:
        raise LookupError(f"link {link_name!r} has no readable target in this fixture.")
    return target


@dataclass(frozen=True, slots=True)
class PostgresReadWiring:
    """Assembled lab authority over one bound PostgreSQL read session.

    ``bind_postgres_lab_read`` is the only constructor callers should need:
    it proves the host declaration against the live catalog, opens a
    read-only reader session and executes the two governed Link routes
    once, so each product's warehouse and supplier are the targets those
    routes reached for the granted product set, attributed by the typed
    foreign-key column on the product row. The session holds no write
    capability; ``close`` releases the one physical connection.
    """

    bound: BoundPostgres
    session: PostgresSession
    provider: PostgresReadProvider
    principal: Principal
    grants: Mapping[DefinitionKey, ReadGrant]
    graph: BoundLinkGraph
    warehouse_targets: Mapping[str, QueryRow[Warehouse]]
    supplier_targets: Mapping[str, QueryRow[Supplier]]

    def read_products(self) -> QueryPage[Product]:
        """Read every product row the lab grants expose, ordered by key."""
        return query(
            provider=self.provider,
            principal=self.principal,
            grant=self.grants[PRODUCT],
            from_=PRODUCT,
            target=Product,
            order=OrderBy("id"),
        )

    def warehouse_of(self, source: QueryRow[Product]) -> QueryRow[Warehouse]:
        """Traverse the product ``warehouse`` link to its warehouse row."""
        return _route_target(self.warehouse_targets, source, "warehouse", "warehouse_id")

    def supplier_of(self, source: QueryRow[Product]) -> QueryRow[Supplier]:
        """Traverse the product ``supplier`` link to its supplier row."""
        return _route_target(self.supplier_targets, source, "supplier", "supplier_id")

    def close(self) -> None:
        """Release the one physical reader session."""
        self.session.close()


def _postgres_route_targets[T](
    routes: LinkTraversalAdapter,
    graph: BoundLinkGraph,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    link_name: str,
    target: DefinitionKey,
    target_type: type[T],
) -> dict[str, QueryRow[T]]:
    """Execute one governed Link route and index its targets by identity.

    The route executor returns the distinct targets reachable from the
    granted product set; per-product attribution uses the typed foreign-key
    column whose value the route itself travelled along.
    """
    authority = LabAuthority()
    edge = next(
        (item for item in graph.outgoing(PRODUCT) if item.name == link_name),
        None,
    )
    if edge is None:
        raise LookupError(f"link {link_name!r} has no readable target in this fixture.")
    plan = plan_link_route(
        graph,
        PRODUCT,
        (edge,),
        authority=authority,
        capabilities=routes,
        max_hops=1,
    )
    policies = {
        PRODUCT: QueryPolicy(
            definition=PRODUCT,
            principal=principal.identity,
            tenant=principal.tenant,
            operations=frozenset({"projection"}),
            fields={"projection": frozenset()},
            revision=f"lab-read-{PRODUCT.identity}",
        ),
        target: QueryPolicy(
            definition=target,
            principal=principal.identity,
            tenant=principal.tenant,
            operations=frozenset({"projection"}),
            fields={"projection": frozenset({"name"})},
            revision=f"lab-read-{target.identity}",
        ),
    }
    result = execute_link_route(
        adapter=routes,
        plan=plan,
        principal=principal,
        grants={PRODUCT: grants[PRODUCT], target: grants[target]},
        policies=policies,
        target_type=target_type,
        authority=authority,
        limits=LinkTraversalLimits(
            max_depth=1,
            max_expansions=64,
            max_rows=16,
            max_work_units=100_000,
            timeout_seconds=120,
        ),
    )
    return {row.key: row for row in result.rows}


def _text_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.TEXT, lambda value: isinstance(value, str), True, False)


def _int_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def _postgres_role_dsn(owner_url: str, role: str, password: str) -> str:
    """Derive one lab role connection string from the owner URL in-process."""
    parsed = urlparse(owner_url)
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    netloc = f"{quote(role, safe='')}:{quote(password, safe='')}@{host}{port}"
    return urlunparse(parsed._replace(netloc=netloc))


def bind_postgres_lab_read(*, tenant: str = TENANT, scope: str = SCOPE) -> PostgresReadWiring:
    """Bind the ``postgres-lab`` read profile over one read-only session.

    The owner connection named by env ``REPL_LAB_PG_URL`` stays in this
    process: it only resets the lab reader/writer role passwords (generated
    here, never printed or persisted), and the binding itself runs on the
    separate writer/reader role sessions with read capabilities only.
    ``tenant``/``scope`` are host wiring choices of this lab binding, never
    command input.

    Raises:
        ProfileRefused: If the driver is unavailable, the catalog proof
            refuses the declaration, or a governed Link route cannot be
            prepared. No fallback backend is tried.
    """
    owner_url = os.environ.get(_POSTGRES_ENV)
    if not owner_url:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} needs env {_POSTGRES_ENV} "
            "with the lab owner connection; no fallback backend is configured."
        )
    try:
        import psycopg
        from psycopg import sql as postgres_sql

        from codology.adapters.postgres.adapter import bind_postgres
        from codology.adapters.postgres.binding import (
            PostgresBindingError,
            PostgresBindingRequest,
            PostgresCapability,
            PostgresHost,
            PostgresLink,
            PostgresResource,
        )
    except ImportError as exc:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} needs the postgres extra; "
            "no fallback backend is configured."
        ) from exc
    passwords = {
        role: secrets.token_urlsafe(24) for role in (_POSTGRES_WRITER_ROLE, _POSTGRES_READER_ROLE)
    }
    try:
        with psycopg.connect(owner_url) as owner:
            for role, password in passwords.items():
                owner.execute(
                    postgres_sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                        postgres_sql.Identifier(role), postgres_sql.Literal(password)
                    )
                )
            owner.commit()
    except Exception as exc:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} could not prepare the lab reader session."
        ) from exc
    writer_dsn = _postgres_role_dsn(
        owner_url, _POSTGRES_WRITER_ROLE, passwords[_POSTGRES_WRITER_ROLE]
    )
    reader_dsn = _postgres_role_dsn(
        owner_url, _POSTGRES_READER_ROLE, passwords[_POSTGRES_READER_ROLE]
    )
    warehouse = PostgresResource(
        ValueCodec(
            WAREHOUSE,
            CODEC_REVISION,
            StorageProfile.POSTGRESQL,
            "warehouses",
            {"name": _text_field("name")},
            {"name": "name"},
        ),
        "id",
        "tenant",
        "scope",
        "version",
    )
    supplier = PostgresResource(
        ValueCodec(
            SUPPLIER,
            CODEC_REVISION,
            StorageProfile.POSTGRESQL,
            "suppliers",
            {"name": _text_field("name")},
            {"name": "name"},
        ),
        "id",
        "tenant",
        "scope",
        "version",
    )
    product = PostgresResource(
        ValueCodec(
            PRODUCT,
            CODEC_REVISION,
            StorageProfile.POSTGRESQL,
            "products",
            {
                "name": _text_field("name"),
                "on_hand": _int_field("on_hand"),
                "target_stock": _int_field("target_stock"),
                "warehouse_id": _text_field("warehouse_id"),
                "supplier_id": _text_field("supplier_id"),
            },
            {
                "name": "name",
                "on_hand": "on_hand",
                "target_stock": "target_stock",
                "warehouse_id": "warehouse_id",
                "supplier_id": "supplier_id",
            },
        ),
        "id",
        "tenant",
        "scope",
        "version",
        (
            PostgresLink(
                "warehouse",
                WAREHOUSE,
                "one",
                False,
                "source",
                ("tenant", "warehouse_id"),
                ("tenant", "id"),
                False,
            ),
            PostgresLink(
                "supplier",
                SUPPLIER,
                "one",
                False,
                "source",
                ("tenant", "supplier_id"),
                ("tenant", "id"),
                False,
            ),
        ),
    )
    request = PostgresBindingRequest(
        PostgresHost(
            _POSTGRES_SCHEMA,
            writer_dsn,
            _POSTGRES_MAPPING_VERSION,
            _POSTGRES_WRITER_ROLE,
            _POSTGRES_READER_ROLE,
            reader_dsn,
        ),
        (warehouse, supplier, product),
        frozenset({PostgresCapability.READ_REF, PostgresCapability.LINK}),
    )
    try:
        bound = bind_postgres(request)
        session = bound.open_session(writable=False)
    except PostgresBindingError as exc:
        raise ProfileRefused(f"profile {POSTGRES_LAB_PROFILE!r} binding refused: {exc}") from exc
    except Exception as exc:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} could not reach the lab database."
        ) from exc
    principal = Principal(
        READER_IDENTITY,
        tenant,
        frozenset(read_permission(definition) for definition in LAB_DEFINITIONS),
    )
    grants = MappingProxyType(
        {
            definition: ReadGrant(
                READER_IDENTITY,
                definition,
                tenant,
                (scope,),
                read_permission(definition),
            )
            for definition in LAB_DEFINITIONS
        }
    )
    try:
        graph = bind_link_graph(link_model(), BINDINGS)
        routes = bound.link_routes(graph)
        provider = session.reader()
        warehouse_targets = _postgres_route_targets(
            routes, graph, principal, grants, "warehouse", WAREHOUSE, Warehouse
        )
        supplier_targets = _postgres_route_targets(
            routes, graph, principal, grants, "supplier", SUPPLIER, Supplier
        )
    except Exception as exc:
        session.close()
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} refused while preparing governed "
            f"reads ({type(exc).__name__})."
        ) from exc
    return PostgresReadWiring(
        bound=bound,
        session=session,
        provider=provider,
        principal=principal,
        grants=grants,
        graph=graph,
        warehouse_targets=MappingProxyType(warehouse_targets),
        supplier_targets=MappingProxyType(supplier_targets),
    )


ReadProfileWiring = PostgresReadWiring | DatabricksReadWiring


def bind_read_profile(
    profile: str, *, tenant: str = TENANT, scope: str = SCOPE
) -> ReadProfileWiring:
    """Resolve one named read profile to its wiring, or refuse exactly.

    ``tenant``/``scope`` are host wiring choices of the lab binding, never
    command input; the command line selects only the profile name.
    """
    if profile == POSTGRES_LAB_PROFILE:
        return bind_postgres_lab_read(tenant=tenant, scope=scope)
    if profile == DATABRICKS_LAB_PROFILE:
        return bind_databricks_lab_read(tenant=tenant, scope=scope)
    raise ProfileRefused(
        f"unknown read profile {profile!r}; available profiles: "
        f"{POSTGRES_LAB_PROFILE!r}, {DATABRICKS_LAB_PROFILE!r}."
    )


__all__ = [
    "DATABRICKS_LAB_PROFILE",
    "POSTGRES_LAB_PROFILE",
    "DatabricksReadWiring",
    "PostgresReadWiring",
    "ProfileRefused",
    "ReadProfileWiring",
    "bind_databricks_lab_read",
    "bind_postgres_lab_read",
    "bind_read_profile",
]
