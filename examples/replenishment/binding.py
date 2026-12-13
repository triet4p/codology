"""Bind the replenishment declarations to a governed lab SQLite file.

The mapping names the physical tables, columns and composite foreign keys the
declared ``Product`` links travel along. Binding only checks and reads: it
never creates, seeds, resets or migrates the source file. ``check_binding``
seals the validated graph to one exact file through the existing SQLite
preflight, and ``bind`` refuses any file whose schema does not match.

The lab tenant, scope, reader principal and read grants below are trusted
fixture/demo wiring owned by this module. Callers receive the assembled
wiring; they do not supply authority, tenants or scopes of their own.

The same declarations also bind to the lab PostgreSQL schema through the
``postgres-lab`` read profile in ``read_profile`` and to the lab
Databricks warehouse through the ``databricks-lab`` read profile in
``databricks_profile``: binding proves the host declaration against the
live catalog, opens a read-only reader session and traverses the
declared Links over it. The profile selects that binding by name — it
is never a credential source; the connection comes from the host
environment or CLI profile and no write capability is selected.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast

from codology import LinkedDeclarations, Snapshot, snapshot
from codology.actions.binding import (
    BoundAction,
    Capability,
    DelegationGrant,
    DelegationPrincipal,
    Deployment,
    Enlistment,
    Provider,
    bind_action,
)
from codology.adapters.sqlite.link_execution import (
    LinkEdgeResult,
    LinkExecutionRejected,
    LinkMappingProof,
    LinkStateCorruption,
    execute_link_edge,
)
from codology.adapters.sqlite.preflight import (
    HostPreflight,
    PreflightReport,
    preflight_binding,
)
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import StorageProfile
from codology.model.snapshot import DefinitionKey
from codology.model.validation import ValidationDiagnostic, validate_modules
from codology.read.link_graph import BoundLink, BoundLinkGraph
from codology.read.link_plan import LinkRoutePlan, plan_link_route
from codology.read.mapping import ResourceBinding
from codology.read.query import (
    Comparison,
    LinkBinding,
    OrderBy,
    Principal,
    QueryPage,
    QueryPolicy,
    QueryPredicate,
    QueryRow,
    ReadGrant,
    issued_provenance,
    query,
)
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    CREATE_PURCHASE_ORDER_PERMISSION,
    ORDER_GROUP,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    link_order_model,
)
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    PURCHASE_ORDER_GROUP,
    REPLENISHMENT_GROUP,
    SUPPLIER,
    WAREHOUSE,
    Product,
    PurchaseOrder,
    Supplier,
    Warehouse,
)

TENANT = "lab"
SCOPE = "lab"
SESSION = "sqlite:replenishment-lab"
PROVIDER_NAME = "replenishment-lab"
READER_IDENTITY = "lab-reader"
ORDERER_IDENTITY = "lab-orderer"

_DEFINITIONS = (WAREHOUSE, SUPPLIER, PRODUCT)
LAB_DEFINITIONS = _DEFINITIONS
_READ_DEFINITIONS = (*_DEFINITIONS, PURCHASE_ORDER)
_PRODUCT_LINKS = ("warehouse", "supplier")
_PURCHASE_ORDER_LINKS = ("product", "warehouse", "supplier")
_PERMITTED_LINKS: tuple[tuple[DefinitionKey, str, DefinitionKey], ...] = (
    (PRODUCT, "warehouse", WAREHOUSE),
    (PRODUCT, "supplier", SUPPLIER),
    (PURCHASE_ORDER, "product", PRODUCT),
    (PURCHASE_ORDER, "warehouse", WAREHOUSE),
    (PURCHASE_ORDER, "supplier", SUPPLIER),
)
_LINK_NAMES: Mapping[DefinitionKey, tuple[str, ...]] = {
    PRODUCT: _PRODUCT_LINKS,
    PURCHASE_ORDER: _PURCHASE_ORDER_LINKS,
}

WAREHOUSE_BINDING = ResourceBinding(
    WAREHOUSE.identity,
    WAREHOUSE.version,
    "warehouses",
    ("name",),
    tenant_column="tenant",
    scope_column="scope",
)
SUPPLIER_BINDING = ResourceBinding(
    SUPPLIER.identity,
    SUPPLIER.version,
    "suppliers",
    ("name",),
    tenant_column="tenant",
    scope_column="scope",
)
PRODUCT_BINDING = ResourceBinding(
    PRODUCT.identity,
    PRODUCT.version,
    "products",
    ("name", "warehouse_id", "supplier_id", "on_hand", "target_stock"),
    tenant_column="tenant",
    scope_column="scope",
    links=(
        LinkBinding("warehouse", WAREHOUSE, "navigable", "warehouse_id"),
        LinkBinding("supplier", SUPPLIER, "navigable", "supplier_id"),
    ),
)
BINDINGS: tuple[ResourceBinding, ...] = (WAREHOUSE_BINDING, SUPPLIER_BINDING, PRODUCT_BINDING)
PURCHASE_ORDER_BINDING = ResourceBinding(
    PURCHASE_ORDER.identity,
    PURCHASE_ORDER.version,
    "purchase_orders",
    ("product_id", "warehouse_id", "supplier_id", "quantity", "request_key"),
    tenant_column="tenant",
    scope_column="scope",
    links=(
        LinkBinding("product", PRODUCT, "navigable", "product_id"),
        LinkBinding("warehouse", WAREHOUSE, "navigable", "warehouse_id"),
        LinkBinding("supplier", SUPPLIER, "navigable", "supplier_id"),
    ),
)
ORDER_BINDINGS: tuple[ResourceBinding, ...] = BINDINGS + (PURCHASE_ORDER_BINDING,)


class BindingRefused(ValueError):
    """A database file does not carry the schema this binding claims."""

    diagnostics: tuple[ValidationDiagnostic, ...]

    def __init__(self, diagnostics: Sequence[ValidationDiagnostic]) -> None:
        self.diagnostics = tuple(diagnostics)
        detail = "; ".join(
            f"{diagnostic.code}: {diagnostic.message}" for diagnostic in self.diagnostics
        )
        super().__init__(f"binding refused: {detail}" if detail else "binding refused.")


class ProfileRefused(ValueError):
    """A named read profile cannot be resolved or bound.

    Refusal is final for the command: no other backend is tried silently.
    """


def read_permission(definition: DefinitionKey) -> str:
    """The exact permission string a lab read grant carries."""
    return f"{definition.identity}.read"


def check_binding(database: Path) -> PreflightReport:
    """Preflight the lab mapping against one exact file without touching it."""
    return preflight_binding(
        validate_modules(REPLENISHMENT_GROUP),
        HostPreflight(
            StorageProfile.SQLITE,
            Path(database),
            BINDINGS,
            Provider(PROVIDER_NAME, "sqlite"),
        ),
    )


class _LabAuthority:
    """Route authority limited to the lab definitions and their links."""

    def permits_definition(self, definition: DefinitionKey) -> bool:
        return definition in _READ_DEFINITIONS

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return (source, name, target) in _PERMITTED_LINKS


LabAuthority = _LabAuthority


class _LabCapabilities:
    """Capability claim limited to one governed link hop from a lab source."""

    def supports_route(self, plan: LinkRoutePlan) -> bool:
        names = _LINK_NAMES.get(plan.source, ())
        return plan.hops == 1 and bool(plan.edges) and plan.edges[0].name in names


_LINK_EDGE_REJECTED = "the link edge cannot be executed."
_LINK_EDGE_CORRUPT = "the link edge state is inconsistent."


def _plan_link_edge(
    graph: BoundLinkGraph,
    source_definition: DefinitionKey,
    link_name: str,
    target: DefinitionKey,
) -> tuple[BoundLink, LinkRoutePlan]:
    """Resolve one declared edge by name and plan its single governed hop."""
    edge = next(
        (item for item in graph.outgoing(source_definition) if item.name == link_name),
        None,
    )
    if edge is None or edge.target != target:
        raise ValueError(f"link {link_name!r} is not mapped for {source_definition.identity!r}.")
    plan = plan_link_route(
        graph,
        source_definition,
        (edge,),
        authority=_LabAuthority(),
        capabilities=_LabCapabilities(),
        max_hops=1,
    )
    return plan.edges[0], plan


def _execute_bound_link[S, T](
    proof: LinkMappingProof,
    provider: SQLiteProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    source_definition: DefinitionKey,
    source: QueryRow[S],
    plan: LinkRoutePlan,
    target_type: type[T],
    target: DefinitionKey,
) -> LinkEdgeResult[T]:
    """Execute one planned edge; every gate is rechecked before any read."""
    return execute_link_edge(
        provider=provider,
        plan=plan,
        proof=proof,
        source=cast(QueryRow[object], source),
        principal=principal,
        source_grant=grants[source_definition],
        target_grant=grants[target],
        target_type=target_type,
        authority=_LabAuthority(),
        capabilities=_LabCapabilities(),
    )


def _traverse_link[S, T](
    graph: BoundLinkGraph,
    proof: LinkMappingProof,
    provider: SQLiteProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    source_definition: DefinitionKey,
    source: QueryRow[S],
    link_name: str,
    target_type: type[T],
    target: DefinitionKey,
) -> QueryRow[T]:
    """Traverse one bound link from ``source`` to its single readable target."""
    _, plan = _plan_link_edge(graph, source_definition, link_name, target)
    result = _execute_bound_link(
        proof, provider, principal, grants, source_definition, source, plan, target_type, target
    )
    if not result.present or len(result.targets) != 1:
        raise LookupError(f"link {link_name!r} has no readable target in this fixture.")
    return result.targets[0]


@dataclass(frozen=True, slots=True)
class ProductLinkSet[T]:
    """Distinct targets of one declared Product link over a whole source set.

    ``by_product`` maps each source product key, in source order, to its one
    target row (the same shared row object when several products reach the
    same target). ``targets`` holds those rows deduplicated by exact identity
    (definition, tenant, key) in first-seen order.
    """

    by_product: Mapping[str, QueryRow[T]]
    targets: tuple[QueryRow[T], ...]


def _traverse_link_set[S, T](
    graph: BoundLinkGraph,
    proof: LinkMappingProof,
    provider: SQLiteProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    source_definition: DefinitionKey,
    sources: Sequence[QueryRow[S]],
    link_name: str,
    target_type: type[T],
    target: DefinitionKey,
) -> ProductLinkSet[T]:
    """Traverse one declared ``one`` link from a whole source set atomically.

    Each source goes through the same governed edge execution as a single
    traversal, so authority, grants, mapping proof and cardinality are
    rechecked at every step. The result is built locally and returned only
    when every source has a readable target: a blocked edge or target, or a
    broken required link, raises and no partial mapping escapes. A
    legitimate optional absence contributes no entry; a duplicate source key
    refuses the whole set before its second traversal.
    """
    edge, plan = _plan_link_edge(graph, source_definition, link_name, target)
    if edge.cardinality != "one":
        raise LinkExecutionRejected(_LINK_EDGE_REJECTED)
    by_product: dict[str, QueryRow[T]] = {}
    distinct: dict[tuple[DefinitionKey, str, str], QueryRow[T]] = {}
    seen_sources: set[str] = set()
    for source in sources:
        if source.key in seen_sources:
            raise ValueError(f"duplicate source product {source.key!r} in traversal set.")
        seen_sources.add(source.key)
        result = _execute_bound_link(
            proof,
            provider,
            principal,
            grants,
            source_definition,
            source,
            plan,
            target_type,
            target,
        )
        if not result.present:
            if edge.optionality == "required":
                raise LinkStateCorruption(_LINK_EDGE_CORRUPT)
            continue
        if len(result.targets) != 1:
            raise LinkStateCorruption(_LINK_EDGE_CORRUPT)
        target_row = result.targets[0]
        provenance = issued_provenance(target_row)
        if provenance is None:
            raise LinkStateCorruption(_LINK_EDGE_CORRUPT)
        identity = (target_row.definition, provenance.tenant, target_row.key)
        by_product[source.key] = distinct.setdefault(identity, target_row)
    return ProductLinkSet(MappingProxyType(by_product), tuple(distinct.values()))


@dataclass(frozen=True, slots=True)
class FixtureWiring:
    """Assembled lab authority over one preflighted file.

    ``bind`` is the only constructor callers should need: it refuses files
    that fail preflight before any provider is created.
    """

    database: Path
    provider: SQLiteProvider
    principal: Principal
    grants: Mapping[DefinitionKey, ReadGrant]
    graph: BoundLinkGraph
    proof: LinkMappingProof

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

    def read_product(self, key: str) -> QueryRow[Product]:
        """Read the one product with ``key`` under the lab grants."""
        page = query(
            provider=self.provider,
            principal=self.principal,
            grant=self.grants[PRODUCT],
            from_=PRODUCT,
            target=Product,
            order=OrderBy("id"),
            predicate=Comparison("id", "==", key),
        )
        if len(page.rows) != 1:
            raise LookupError(f"product {key!r} is not readable in this fixture.")
        return page.rows[0]

    def query_products(
        self,
        *,
        predicate: QueryPredicate | None = None,
        order: OrderBy | None = None,
        cursor: str | None = None,
        limit: int = 20,
        count_requested: bool = False,
        policy: QueryPolicy | None = None,
    ) -> QueryPage[Product]:
        """Read one composed product set through the governed typed query.

        Conjunction/disjunction predicates, order, keyset cursor, limit and
        the filtered count travel on the same authorized request, so the
        issued cursor stays bound to this exact predicate, order, grant and
        policy revision. A refused shape raises before any row is returned;
        no traversal is reachable from this entry.
        """
        return query(
            provider=self.provider,
            principal=self.principal,
            grant=self.grants[PRODUCT],
            from_=PRODUCT,
            target=Product,
            order=OrderBy("id") if order is None else order,
            predicate=predicate,
            cursor=cursor,
            limit=limit,
            count_requested=count_requested,
            policy=policy,
        )

    def warehouse_of(self, source: QueryRow[Product]) -> QueryRow[Warehouse]:
        """Traverse the product ``warehouse`` link to its warehouse row."""
        return self._traverse_product_link(source, "warehouse", Warehouse, WAREHOUSE)

    def supplier_of(self, source: QueryRow[Product]) -> QueryRow[Supplier]:
        """Traverse the product ``supplier`` link to its supplier row."""
        return self._traverse_product_link(source, "supplier", Supplier, SUPPLIER)

    def warehouses_of(self, sources: Sequence[QueryRow[Product]]) -> ProductLinkSet[Warehouse]:
        """Traverse ``warehouse`` from every source product as one whole set.

        ``sources`` are issued rows of one filtered product set (for example
        a ``query_products`` page). The mapping and the distinct targets are
        returned only when every step is authorized and every required link
        resolves; any refusal raises without a partial result.
        """
        return self._traverse_product_link_set(sources, "warehouse", Warehouse, WAREHOUSE)

    def suppliers_of(self, sources: Sequence[QueryRow[Product]]) -> ProductLinkSet[Supplier]:
        """Traverse ``supplier`` from every source product as one whole set.

        Same whole-set contract as ``warehouses_of`` for the ``supplier``
        link: per-product mapping kept, targets distinct by identity, and a
        blocked or broken step refuses the entire traversal.
        """
        return self._traverse_product_link_set(sources, "supplier", Supplier, SUPPLIER)

    def _traverse_product_link_set[T](
        self,
        sources: Sequence[QueryRow[Product]],
        link_name: str,
        target_type: type[T],
        target: DefinitionKey,
    ) -> ProductLinkSet[T]:
        return _traverse_link_set(
            self.graph,
            self.proof,
            self.provider,
            self.principal,
            self.grants,
            PRODUCT,
            sources,
            link_name,
            target_type,
            target,
        )

    def _traverse_product_link[T](
        self,
        source: QueryRow[Product],
        link_name: str,
        target_type: type[T],
        target: DefinitionKey,
    ) -> QueryRow[T]:
        return _traverse_link(
            self.graph,
            self.proof,
            self.provider,
            self.principal,
            self.grants,
            PRODUCT,
            source,
            link_name,
            target_type,
            target,
        )


def bind(database: Path) -> FixtureWiring:
    """Preflight ``database`` and assemble the lab wiring over it.

    Raises:
        BindingRefused: If preflight reports any diagnostic; the file is
            left exactly as found — never seeded, reset or migrated.
    """
    report = check_binding(database)
    if not report.ok or report.graph is None or report.proof is None:
        raise BindingRefused(report.diagnostics)
    principal = Principal(
        READER_IDENTITY,
        TENANT,
        frozenset(read_permission(definition) for definition in _DEFINITIONS),
    )
    grants = MappingProxyType(
        {
            definition: ReadGrant(
                READER_IDENTITY,
                definition,
                TENANT,
                (SCOPE,),
                read_permission(definition),
            )
            for definition in _DEFINITIONS
        }
    )
    return FixtureWiring(
        database=Path(database),
        provider=SQLiteProvider(database, SESSION, BINDINGS),
        principal=principal,
        grants=grants,
        graph=report.graph,
        proof=report.proof,
    )


def check_purchase_order_binding(database: Path) -> PreflightReport:
    """Preflight the purchase-order read mapping against one exact file."""
    return preflight_binding(
        validate_modules(REPLENISHMENT_GROUP, PURCHASE_ORDER_GROUP),
        HostPreflight(
            StorageProfile.SQLITE,
            Path(database),
            ORDER_BINDINGS,
            Provider(PROVIDER_NAME, "sqlite"),
        ),
    )


@dataclass(frozen=True, slots=True)
class PurchaseOrderWiring:
    """Assembled lab read authority over one preflighted file for orders.

    ``bind_purchase_order`` is the only constructor callers should need: it
    refuses files that fail preflight before any provider is created. A fresh
    wiring over a file reads only the rows already committed to that file.
    """

    database: Path
    provider: SQLiteProvider
    principal: Principal
    grants: Mapping[DefinitionKey, ReadGrant]
    graph: BoundLinkGraph
    proof: LinkMappingProof

    def read_order(self, key: str) -> QueryRow[PurchaseOrder]:
        """Read the one purchase order with ``key`` under the lab grants."""
        page = query(
            provider=self.provider,
            principal=self.principal,
            grant=self.grants[PURCHASE_ORDER],
            from_=PURCHASE_ORDER,
            target=PurchaseOrder,
            order=OrderBy("id"),
            predicate=Comparison("id", "==", key),
        )
        if len(page.rows) != 1:
            raise LookupError(f"purchase order {key!r} is not readable in this fixture.")
        return page.rows[0]

    def product_of(self, source: QueryRow[PurchaseOrder]) -> QueryRow[Product]:
        """Traverse the order ``product`` link to its product row."""
        return self._traverse_order_link(source, "product", Product, PRODUCT)

    def warehouse_of(self, source: QueryRow[PurchaseOrder]) -> QueryRow[Warehouse]:
        """Traverse the order ``warehouse`` link to its warehouse row."""
        return self._traverse_order_link(source, "warehouse", Warehouse, WAREHOUSE)

    def supplier_of(self, source: QueryRow[PurchaseOrder]) -> QueryRow[Supplier]:
        """Traverse the order ``supplier`` link to its supplier row."""
        return self._traverse_order_link(source, "supplier", Supplier, SUPPLIER)

    def _traverse_order_link[T](
        self,
        source: QueryRow[PurchaseOrder],
        link_name: str,
        target_type: type[T],
        target: DefinitionKey,
    ) -> QueryRow[T]:
        return _traverse_link(
            self.graph,
            self.proof,
            self.provider,
            self.principal,
            self.grants,
            PURCHASE_ORDER,
            source,
            link_name,
            target_type,
            target,
        )


def bind_purchase_order(database: Path) -> PurchaseOrderWiring:
    """Preflight ``database`` and assemble its purchase-order read wiring.

    Raises:
        BindingRefused: If preflight reports any diagnostic; the file is
            left exactly as found — never seeded, reset or migrated.
    """
    report = check_purchase_order_binding(database)
    if not report.ok or report.graph is None or report.proof is None:
        raise BindingRefused(report.diagnostics)
    principal = Principal(
        READER_IDENTITY,
        TENANT,
        frozenset(read_permission(definition) for definition in _READ_DEFINITIONS),
    )
    grants = MappingProxyType(
        {
            definition: ReadGrant(
                READER_IDENTITY,
                definition,
                TENANT,
                (SCOPE,),
                read_permission(definition),
            )
            for definition in _READ_DEFINITIONS
        }
    )
    return PurchaseOrderWiring(
        database=Path(database),
        provider=SQLiteProvider(database, SESSION, ORDER_BINDINGS),
        principal=principal,
        grants=grants,
        graph=report.graph,
        proof=report.proof,
    )


def check_order_binding(database: Path) -> PreflightReport:
    """Preflight the order mapping, including the purchase-order write target."""
    return preflight_binding(
        validate_modules(REPLENISHMENT_GROUP, PURCHASE_ORDER_GROUP, ORDER_GROUP),
        HostPreflight(
            StorageProfile.SQLITE,
            Path(database),
            ORDER_BINDINGS,
            Provider(PROVIDER_NAME, "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),
        ),
    )


def order_deployment() -> Deployment:
    """The demo deployment enlisting the purchase-order write in one session."""
    return Deployment(
        providers=(Provider(PROVIDER_NAME, "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),),
        enlistments=(Enlistment(PURCHASE_ORDER.identity, PROVIDER_NAME, SESSION),),
    )


def composed_order_deployment() -> Deployment:
    """The composed-root deployment: one ATOMIC session plus a checked delegation.

    The child's purchase-order write (reached transitively through the
    root's declared call) is enlisted in the same session the provider
    serves, and the sole delegation grant repeats the child's declared
    permission exactly under the requester principal. No capability is
    claimed beyond the atomic transaction the plan requires.
    """
    return Deployment(
        providers=(Provider(PROVIDER_NAME, "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),),
        enlistments=(Enlistment(PURCHASE_ORDER.identity, PROVIDER_NAME, SESSION),),
        delegations=(
            DelegationGrant(
                PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
                CREATE_PURCHASE_ORDER.identity,
                CREATE_PURCHASE_ORDER_PERMISSION,
                DelegationPrincipal.REQUESTER,
            ),
        ),
    )


@dataclass(frozen=True, slots=True)
class OrderWiring:
    """Assembled write authority over one preflighted file for ``order``.

    ``bind_order`` is the only constructor callers should need: it refuses
    files that fail preflight before any provider is created, and binds the
    declared order Action to the demo deployment over the same file.
    """

    database: Path
    provider: SQLiteProvider
    linked: LinkedDeclarations
    published: Snapshot
    bound: BoundAction


def bind_order(database: Path) -> OrderWiring:
    """Preflight ``database`` and assemble the order wiring over it.

    Raises:
        BindingRefused: If preflight reports any diagnostic; the file is
            left exactly as found — never seeded, reset or migrated.
    """
    report = check_order_binding(database)
    if not report.ok or report.graph is None or report.proof is None:
        raise BindingRefused(report.diagnostics)
    linked = link_order_model()
    published = snapshot(linked)
    return OrderWiring(
        database=Path(database),
        provider=SQLiteProvider(database, SESSION, ORDER_BINDINGS),
        linked=linked,
        published=published,
        bound=bind_action(published, order_deployment(), CREATE_PURCHASE_ORDER),
    )


def bind_composed_order(database: Path) -> OrderWiring:
    """Preflight ``database`` and bind the composed root over the same file.

    The wiring shape is the order wiring's; only the bound action differs —
    the root, whose deployment carries the checked delegation to the child.
    """
    report = check_order_binding(database)
    if not report.ok or report.graph is None or report.proof is None:
        raise BindingRefused(report.diagnostics)
    linked = link_order_model()
    published = snapshot(linked)
    return OrderWiring(
        database=Path(database),
        provider=SQLiteProvider(database, SESSION, ORDER_BINDINGS),
        linked=linked,
        published=published,
        bound=bind_action(
            published, composed_order_deployment(), PLACE_PURCHASE_ORDER_FROM_PROPOSAL
        ),
    )


__all__ = [
    "BINDINGS",
    "LAB_DEFINITIONS",
    "ORDER_BINDINGS",
    "ORDERER_IDENTITY",
    "OrderWiring",
    "PRODUCT_BINDING",
    "PURCHASE_ORDER_BINDING",
    "PROVIDER_NAME",
    "READER_IDENTITY",
    "SCOPE",
    "SESSION",
    "SUPPLIER_BINDING",
    "TENANT",
    "WAREHOUSE_BINDING",
    "BindingRefused",
    "FixtureWiring",
    "LabAuthority",
    "ProductLinkSet",
    "PurchaseOrderWiring",
    "bind",
    "bind_composed_order",
    "bind_order",
    "bind_purchase_order",
    "check_binding",
    "check_order_binding",
    "check_purchase_order_binding",
    "composed_order_deployment",
    "order_deployment",
    "read_permission",
]
