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

Ordering ``postgres-lab`` goes through a separate fail-closed selection
in the same module, ``bind_postgres_lab_order``: it may bind only when
the live catalog proves the guarded-create prerequisites (atomicity, the
scoped request ledger beside the purchase-order table, and the writer
role's grants), and the resulting binding actually selected the create
capability. Any missing prerequisite or unselected capability refuses at
bind with a diagnostic — before any Action handler or write unit can
run — and read/decide on the read profile remain available. There is no
fallback backend and no direct-SQL write path around the engine.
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
    ORDERER_IDENTITY,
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
    PURCHASE_ORDER,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
    link_model,
)

if TYPE_CHECKING:
    from codology import LinkedDeclarations
    from codology.actions.binding import BoundAction
    from codology.adapters.postgres.adapter import (
        BoundPostgres,
        PostgresReadProvider,
        PostgresSession,
    )
    from codology.adapters.postgres.binding import PostgresCapability, PostgresResource

POSTGRES_LAB_PROFILE = "postgres-lab"
_POSTGRES_ENV = "REPL_LAB_PG_URL"
_POSTGRES_SCHEMA = "repl_lab"
_POSTGRES_MAPPING_VERSION = "repl-lab-read-v1"
_POSTGRES_WRITER_ROLE = "repl_writer"
_POSTGRES_READER_ROLE = "repl_reader"
_POSTGRES_ORDER_MAPPING_VERSION = "repl-lab-order-v1"
_POSTGRES_ORDER_SESSION = "replenishment-write"
_POSTGRES_PROVIDER = "codology.postgres"
_ORDER_DEFINITIONS = (WAREHOUSE, SUPPLIER, PRODUCT, PURCHASE_ORDER)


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


def _lab_owner_url() -> str:
    """The lab owner connection from the host environment, or refuse exactly."""
    owner_url = os.environ.get(_POSTGRES_ENV)
    if not owner_url:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} needs env {_POSTGRES_ENV} "
            "with the lab owner connection; no fallback backend is configured."
        )
    return owner_url


def _prepare_lab_role_dsns(owner_url: str) -> tuple[str, str]:
    """Rotate the lab role passwords owner-side and derive both role DSNs.

    The generated passwords live only in this process: they are never
    printed, persisted or written to a file. The binding itself always
    runs on the separate writer/reader role sessions.
    """
    try:
        import psycopg
        from psycopg import sql as postgres_sql
    except ImportError as exc:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} needs the postgres extra; "
            "no fallback backend is configured."
        ) from exc
    passwords = {
        role: secrets.token_urlsafe(24) for role in (_POSTGRES_WRITER_ROLE, _POSTGRES_READER_ROLE)
    }
    try:
        owner_connection = psycopg.connect(owner_url)
    except Exception as exc:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} could not prepare the lab role sessions "
            "(the owner connection itself failed)."
        ) from exc
    with owner_connection:
        for role, password in passwords.items():
            try:
                owner_connection.execute(
                    postgres_sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                        postgres_sql.Identifier(role), postgres_sql.Literal(password)
                    )
                )
                owner_connection.commit()
            except Exception as exc:
                raise ProfileRefused(
                    f"profile {POSTGRES_LAB_PROFILE!r} could not prepare the lab role "
                    f"session for {role!r}."
                ) from exc
    return (
        _postgres_role_dsn(owner_url, _POSTGRES_WRITER_ROLE, passwords[_POSTGRES_WRITER_ROLE]),
        _postgres_role_dsn(owner_url, _POSTGRES_READER_ROLE, passwords[_POSTGRES_READER_ROLE]),
    )


def _postgres_resources(*, include_purchase_order: bool) -> tuple[PostgresResource, ...]:
    """The lab PostgreSQL resources, optionally with the purchase-order write target."""
    from codology.adapters.postgres.binding import PostgresLink, PostgresResource

    def link(name: str, target: DefinitionKey) -> PostgresLink:
        return PostgresLink(
            name,
            target,
            "one",
            False,
            "source",
            ("tenant", f"{name}_id"),
            ("tenant", "id"),
            False,
        )

    def resource(
        definition: DefinitionKey,
        table: str,
        fields: Mapping[str, FieldCodec],
        links: tuple[PostgresLink, ...] = (),
    ) -> PostgresResource:
        return PostgresResource(
            ValueCodec(
                definition,
                CODEC_REVISION,
                StorageProfile.POSTGRESQL,
                table,
                dict(fields),
                {name: name for name in fields},
            ),
            "id",
            "tenant",
            "scope",
            "version",
            links,
        )

    resources = [
        resource(WAREHOUSE, "warehouses", {"name": _text_field("name")}),
        resource(SUPPLIER, "suppliers", {"name": _text_field("name")}),
        resource(
            PRODUCT,
            "products",
            {
                "name": _text_field("name"),
                "on_hand": _int_field("on_hand"),
                "target_stock": _int_field("target_stock"),
                "warehouse_id": _text_field("warehouse_id"),
                "supplier_id": _text_field("supplier_id"),
            },
            (link("warehouse", WAREHOUSE), link("supplier", SUPPLIER)),
        ),
    ]
    if include_purchase_order:
        resources.append(
            resource(
                PURCHASE_ORDER,
                "purchase_orders",
                {
                    "product_id": _text_field("product_id"),
                    "warehouse_id": _text_field("warehouse_id"),
                    "supplier_id": _text_field("supplier_id"),
                    "quantity": _int_field("quantity"),
                    "request_key": _text_field("request_key"),
                },
                (
                    link("product", PRODUCT),
                    link("warehouse", WAREHOUSE),
                    link("supplier", SUPPLIER),
                ),
            )
        )
    return tuple(resources)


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
    owner_url = _lab_owner_url()
    try:
        from codology.adapters.postgres.adapter import bind_postgres
        from codology.adapters.postgres.binding import (
            PostgresBindingError,
            PostgresBindingRequest,
            PostgresCapability,
            PostgresHost,
        )
    except ImportError as exc:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} needs the postgres extra; "
            "no fallback backend is configured."
        ) from exc
    writer_dsn, reader_dsn = _prepare_lab_role_dsns(owner_url)
    request = PostgresBindingRequest(
        PostgresHost(
            _POSTGRES_SCHEMA,
            writer_dsn,
            _POSTGRES_MAPPING_VERSION,
            _POSTGRES_WRITER_ROLE,
            _POSTGRES_READER_ROLE,
            reader_dsn,
        ),
        _postgres_resources(include_purchase_order=False),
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


@dataclass(frozen=True, slots=True)
class PostgresOrderWiring:
    """Assembled lab authority for one governed order attempt on PostgreSQL.

    ``bind_postgres_lab_order`` is the only constructor callers should need:
    it proves the full order declaration (read, atomicity, guarded create
    and the scoped request ledger) against the live catalog before any
    session is handed out, so a wiring that exists is one whose binding
    selected the create capability. The owned reader session serves the
    guarded decision reads; the transaction provider opens its own writer
    sessions per unit, and ``open_fresh_reader`` mints a new read-only
    session for readback after a commit.
    """

    bound: BoundPostgres
    session: PostgresSession
    provider: PostgresReadProvider
    principal: Principal
    grants: Mapping[DefinitionKey, ReadGrant]
    linked: LinkedDeclarations
    bound_action: BoundAction
    session_name: str

    def open_fresh_reader(self) -> tuple[PostgresSession, PostgresReadProvider]:
        """Open a new read-only reader session over the same proven binding."""
        session = self.bound.open_session(writable=False)
        return session, session.reader()

    def close(self) -> None:
        """Release the owned reader session."""
        self.session.close()


def _prove_lab_role_privileges(writer_dsn: str, reader_dsn: str) -> None:
    """Prove both lab roles still hold the privileges the publish path uses.

    The catalog proof behind ``bind_postgres`` establishes schema, mapping
    and session facts, but not that the writer role may insert the order
    and ledger rows or that the reader role may select the rows the
    guarded snapshot and the fresh-reader readback consume. Without this
    check a revoked grant would surface only after invoke — as an
    unconfirmed outcome or a committed order that cannot be read back —
    instead of the bind refusal the profile promises. Each role is asked
    about its own session via ``has_table_privilege``; any missing
    privilege refuses the whole binding before a wiring exists.

    Raises:
        ProfileRefused: If a role session cannot be opened or any
            required privilege is absent.
    """
    try:
        import psycopg
    except ImportError as exc:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} needs the postgres extra; "
            "no fallback backend is configured."
        ) from exc
    required: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
        (
            writer_dsn,
            _POSTGRES_WRITER_ROLE,
            (
                ("purchase_orders", "INSERT"),
                ("request_ledger", "INSERT"),
                ("products", "SELECT"),
                ("warehouses", "SELECT"),
                ("suppliers", "SELECT"),
                ("purchase_orders", "SELECT"),
                ("request_ledger", "SELECT"),
            ),
        ),
        (
            reader_dsn,
            _POSTGRES_READER_ROLE,
            (
                ("products", "SELECT"),
                ("warehouses", "SELECT"),
                ("suppliers", "SELECT"),
                ("purchase_orders", "SELECT"),
            ),
        ),
    )
    missing: list[str] = []
    for dsn, role, wanted in required:
        try:
            with psycopg.connect(dsn) as connection:
                for table, privilege in wanted:
                    row = connection.execute(
                        "SELECT has_table_privilege(%s, %s, %s)",
                        (role, f"{_POSTGRES_SCHEMA}.{table}", privilege),
                    ).fetchone()
                    if row is None or not bool(row[0]):
                        missing.append(f"{role} lacks {privilege} on {_POSTGRES_SCHEMA}.{table}")
        except ProfileRefused:
            raise
        except Exception as exc:
            raise ProfileRefused(
                f"profile {POSTGRES_LAB_PROFILE!r} binding refused for order: "
                f"could not prove table privileges on the {role!r} role session."
            ) from exc
    if missing:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} binding refused for order: "
            f"lab role privileges are not proven ({'; '.join(missing)}). "
            "No order was attempted and no fallback backend is configured."
        )


def bind_postgres_lab_order(
    *,
    tenant: str = TENANT,
    scope: str = SCOPE,
    capabilities: frozenset[PostgresCapability] | None = None,
) -> PostgresOrderWiring:
    """Bind ``postgres-lab`` for ``order``, or refuse at bind before any write.

    The host declaration selects read references and links, atomicity, the
    guarded-create capability and the scoped request-ledger table beside
    the purchase-order mapping; binding proves that declaration against
    the live catalog on the separate writer/reader role sessions, and
    proves via ``has_table_privilege`` on each role's own session that
    the writer may insert/select the order and ledger tables and the
    reader may select every table the guarded reads and readback
    consume — a revoked grant refuses here, at bind, rather than after
    invoke. The owner connection from env ``REPL_LAB_PG_URL`` stays in
    this process and only rotates the lab role passwords.
    ``capabilities`` names the host selection under proof; the published
    selection is the default.
    A selection that does not include the create capability, a catalog
    that cannot prove a prerequisite, or a missing environment entry
    refuses with ``ProfileRefused`` here — before any handler, guard or
    write unit exists — and no fallback backend is tried.

    Raises:
        ProfileRefused: If the driver is unavailable, the binding proof
            refuses the declaration, or the proven binding did not select
            the guarded-create capability.
    """
    owner_url = _lab_owner_url()
    try:
        from codology import Deployment, Enlistment, bind_action, snapshot
        from codology import Provider as DeploymentProvider
        from codology.actions.binding import Capability
        from codology.adapters.postgres.adapter import bind_postgres
        from codology.adapters.postgres.binding import (
            PostgresAuxiliaries,
            PostgresAuxTable,
            PostgresBindingError,
            PostgresBindingRequest,
            PostgresCapability,
            PostgresHost,
        )
        from examples.replenishment.action import (
            CREATE_PURCHASE_ORDER,
            CREATE_PURCHASE_ORDER_PERMISSION,
            link_order_model,
        )
    except ImportError as exc:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} needs the postgres extra; "
            "no fallback backend is configured."
        ) from exc
    selected = (
        frozenset(
            {
                PostgresCapability.READ_REF,
                PostgresCapability.LINK,
                PostgresCapability.ATOMIC,
                PostgresCapability.CREATE,
            }
        )
        if capabilities is None
        else capabilities
    )
    writer_dsn, reader_dsn = _prepare_lab_role_dsns(owner_url)
    request = PostgresBindingRequest(
        PostgresHost(
            _POSTGRES_SCHEMA,
            writer_dsn,
            _POSTGRES_ORDER_MAPPING_VERSION,
            _POSTGRES_WRITER_ROLE,
            _POSTGRES_READER_ROLE,
            reader_dsn,
        ),
        _postgres_resources(include_purchase_order=True),
        selected,
        PostgresAuxiliaries(
            ledger=PostgresAuxTable(
                "request_ledger",
                "tenant",
                (
                    "tenant",
                    "principal",
                    "action",
                    "request_key",
                    "intent_fingerprint",
                    "execution_id",
                    "action_version",
                    "status",
                    "payload",
                ),
                unique_columns=(("tenant", "principal", "action", "request_key"),),
            )
        ),
    )
    try:
        bound = bind_postgres(request)
    except PostgresBindingError as exc:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} binding refused for order: {exc} "
            "No order was attempted and no fallback backend is configured."
        ) from exc
    if PostgresCapability.CREATE not in bound.proof.capabilities:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} binding refused for order: "
            "the guarded-create capability is not selected by this profile; "
            "order is published only on a binding that selects guarded create "
            "with atomicity and the scoped request ledger. No order was "
            "attempted; read/decide on this profile remain available and no "
            "fallback backend is configured."
        )
    _prove_lab_role_privileges(writer_dsn, reader_dsn)
    deployment = Deployment(
        providers=(
            DeploymentProvider(
                _POSTGRES_PROVIDER,
                "codology.postgres",
                frozenset({Capability.ATOMIC_TRANSACTION}),
            ),
        ),
        enlistments=(
            Enlistment(PURCHASE_ORDER.identity, _POSTGRES_PROVIDER, _POSTGRES_ORDER_SESSION),
        ),
    )
    linked = link_order_model()
    bound_action = bind_action(snapshot(linked), deployment, CREATE_PURCHASE_ORDER)
    principal = Principal(
        ORDERER_IDENTITY,
        tenant,
        frozenset(
            {
                *(read_permission(definition) for definition in _ORDER_DEFINITIONS),
                CREATE_PURCHASE_ORDER_PERMISSION,
            }
        ),
    )
    grants = MappingProxyType(
        {
            definition: ReadGrant(
                ORDERER_IDENTITY,
                definition,
                tenant,
                (scope,),
                read_permission(definition),
            )
            for definition in _ORDER_DEFINITIONS
        }
    )
    try:
        session = bound.open_session(writable=False)
    except Exception as exc:
        raise ProfileRefused(
            f"profile {POSTGRES_LAB_PROFILE!r} could not reach the lab database."
        ) from exc
    return PostgresOrderWiring(
        bound=bound,
        session=session,
        provider=session.reader(),
        principal=principal,
        grants=grants,
        linked=linked,
        bound_action=bound_action,
        session_name=_POSTGRES_ORDER_SESSION,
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
    "PostgresOrderWiring",
    "PostgresReadWiring",
    "ProfileRefused",
    "ReadProfileWiring",
    "bind_databricks_lab_read",
    "bind_postgres_lab_order",
    "bind_postgres_lab_read",
    "bind_read_profile",
]
