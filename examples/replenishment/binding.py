"""Bind the replenishment declarations to a governed lab SQLite file.

The mapping names the physical tables, columns and composite foreign keys the
declared ``Product`` links travel along. Binding only checks and reads: it
never creates, seeds, resets or migrates the source file. ``check_binding``
seals the validated graph to one exact file through the existing SQLite
preflight, and ``bind`` refuses any file whose schema does not match.

The lab tenant, scope, reader principal and read grants below are trusted
fixture/demo wiring owned by this module. Callers receive the assembled
wiring; they do not supply authority, tenants or scopes of their own.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast

from codology.actions.binding import Provider
from codology.adapters.sqlite.link_execution import LinkMappingProof, execute_link_edge
from codology.adapters.sqlite.preflight import (
    HostPreflight,
    PreflightReport,
    preflight_binding,
)
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import StorageProfile
from codology.model.snapshot import DefinitionKey
from codology.model.validation import ValidationDiagnostic, validate_modules
from codology.read.link_graph import BoundLinkGraph
from codology.read.link_plan import LinkRoutePlan, plan_link_route
from codology.read.mapping import ResourceBinding
from codology.read.query import (
    Comparison,
    LinkBinding,
    OrderBy,
    Principal,
    QueryPage,
    QueryRow,
    ReadGrant,
    query,
)
from examples.replenishment.model import (
    PRODUCT,
    REPLENISHMENT_GROUP,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
)

TENANT = "lab"
SCOPE = "lab"
SESSION = "sqlite:replenishment-lab"
PROVIDER_NAME = "replenishment-lab"
READER_IDENTITY = "lab-reader"

_DEFINITIONS = (WAREHOUSE, SUPPLIER, PRODUCT)
_PRODUCT_LINKS = ("warehouse", "supplier")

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


class BindingRefused(ValueError):
    """A database file does not carry the schema this binding claims."""

    diagnostics: tuple[ValidationDiagnostic, ...]

    def __init__(self, diagnostics: Sequence[ValidationDiagnostic]) -> None:
        self.diagnostics = tuple(diagnostics)
        detail = "; ".join(
            f"{diagnostic.code}: {diagnostic.message}" for diagnostic in self.diagnostics
        )
        super().__init__(f"binding refused: {detail}" if detail else "binding refused.")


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
    """Route authority limited to the lab definitions and product links."""

    def permits_definition(self, definition: DefinitionKey) -> bool:
        return definition in _DEFINITIONS

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return (source, name, target) in (
            (PRODUCT, "warehouse", WAREHOUSE),
            (PRODUCT, "supplier", SUPPLIER),
        )


class _LabCapabilities:
    """Capability claim limited to one governed product-link hop."""

    def supports_route(self, plan: LinkRoutePlan) -> bool:
        return plan.source == PRODUCT and plan.hops == 1 and plan.edges[0].name in _PRODUCT_LINKS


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

    def warehouse_of(self, source: QueryRow[Product]) -> QueryRow[Warehouse]:
        """Traverse the product ``warehouse`` link to its warehouse row."""
        return self._traverse_product_link(source, "warehouse", Warehouse, WAREHOUSE)

    def supplier_of(self, source: QueryRow[Product]) -> QueryRow[Supplier]:
        """Traverse the product ``supplier`` link to its supplier row."""
        return self._traverse_product_link(source, "supplier", Supplier, SUPPLIER)

    def _traverse_product_link[T](
        self,
        source: QueryRow[Product],
        link_name: str,
        target_type: type[T],
        target: DefinitionKey,
    ) -> QueryRow[T]:
        edge = next(
            (item for item in self.graph.outgoing(PRODUCT) if item.name == link_name),
            None,
        )
        if edge is None or edge.target != target:
            raise ValueError(f"link {link_name!r} is not mapped for {PRODUCT.identity!r}.")
        authority = _LabAuthority()
        capabilities = _LabCapabilities()
        plan = plan_link_route(
            self.graph,
            PRODUCT,
            (edge,),
            authority=authority,
            capabilities=capabilities,
            max_hops=1,
        )
        result = execute_link_edge(
            provider=self.provider,
            plan=plan,
            proof=self.proof,
            source=cast(QueryRow[object], source),
            principal=self.principal,
            source_grant=self.grants[PRODUCT],
            target_grant=self.grants[target],
            target_type=target_type,
            authority=authority,
            capabilities=capabilities,
        )
        if not result.present or len(result.targets) != 1:
            raise LookupError(f"link {link_name!r} has no readable target in this fixture.")
        return result.targets[0]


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


__all__ = [
    "BINDINGS",
    "PRODUCT_BINDING",
    "PROVIDER_NAME",
    "READER_IDENTITY",
    "SCOPE",
    "SESSION",
    "SUPPLIER_BINDING",
    "TENANT",
    "WAREHOUSE_BINDING",
    "BindingRefused",
    "FixtureWiring",
    "bind",
    "check_binding",
    "read_permission",
]
