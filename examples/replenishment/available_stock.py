"""Project the read-only derived ``available_stock`` for reserved products.

``available_stock`` is declared here, once, as a derived attribute of
``Product``: an integer in the stock unit, computed as ``on_hand`` minus
``reserved_stock`` from the same product row. It is never a stored field:
no binding maps an ``available_stock`` column, no fixture table carries
one, and no write set names it, so there is no update path that could
assign it. The two source fields are ordinary persisted fields bound
explicitly by the reserved binding below; profiles whose mapping carries
no reservation source keep the pre-existing binding and simply have no
derived value to project — a missing source refuses instead of being
synthesized or defaulted to zero.

Projection consumes a ``ReadProjection`` over an already-authorized
governed row (see ``read_available_stock``): the field authority decides
which sources are visible, the schema contract decides their type, and
this module rechecks the declared unit and the stock invariant before
issuing a value. A missing or denied source, a wrong unit or type, or
``reserved_stock`` outside ``0..on_hand`` refuses as a whole; no partial
set and no substitute zero is ever returned. A legitimately fully
reserved row (``reserved_stock == on_hand``) does project to ``0`` by
subtraction, which stays distinct from every refusal above.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast

from codology.actions.binding import Provider
from codology.adapters.sqlite.preflight import HostPreflight, PreflightReport, preflight_binding
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import StorageProfile
from codology.model.snapshot import DefinitionKey
from codology.model.validation import validate_modules
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding, Principal, QueryRow, ReadGrant
from codology.read.schema import (
    FieldAuthority,
    LogicalSchema,
    ReadProjection,
    ReadRequest,
    project_row,
)
from codology.read.schema import (
    FieldSpec as SchemaFieldSpec,
)
from examples.replenishment.binding import (
    LAB_DEFINITIONS,
    PROVIDER_NAME,
    READER_IDENTITY,
    SCOPE,
    SESSION,
    SUPPLIER_BINDING,
    TENANT,
    WAREHOUSE_BINDING,
    BindingRefused,
    FixtureWiring,
    read_permission,
)
from examples.replenishment.model import (
    PRODUCT,
    REPLENISHMENT_GROUP,
    SUPPLIER,
    WAREHOUSE,
    Product,
)

STOCK_UNIT = "stock_unit"
AVAILABLE_STOCK_NAME = "available_stock"


class AvailableStockRefused(ValueError):
    """The derived available stock cannot be projected for this row.

    Refusal is distinct from a projected ``0``: no value is issued, and
    callers must not substitute a default or a partial result.
    """


@dataclass(frozen=True, slots=True)
class AvailableStockDeclaration:
    """The one derived-attribute contract for a product's available stock."""

    definition: DefinitionKey = PRODUCT
    name: str = AVAILABLE_STOCK_NAME
    unit: str = STOCK_UNIT
    on_hand_field: str = "on_hand"
    reserved_field: str = "reserved_stock"

    def __post_init__(self) -> None:
        if self.definition != PRODUCT:
            raise ValueError("available stock is declared only for replenishment.product@1.0.0.")
        for label, value in (
            ("name", self.name),
            ("unit", self.unit),
            ("on_hand_field", self.on_hand_field),
            ("reserved_field", self.reserved_field),
        ):
            if not value.strip():
                raise ValueError(f"available stock {label} must be a non-empty string.")
        if self.on_hand_field == self.reserved_field:
            raise ValueError("available stock sources must be two distinct fields.")


AVAILABLE_STOCK = AvailableStockDeclaration()


def _is_int(value: object) -> bool:
    return type(value) is int


def product_stock_schema() -> LogicalSchema:
    """The typed source schema the derived projection reads from.

    Only the three stock quantities of ``Product`` are declared, each a
    required non-nullable integer in the stock unit; descriptive unit
    metadata grants nothing and is checked again at derivation time.
    """
    spec = SchemaFieldSpec(_is_int, True, False, descriptive={"unit": STOCK_UNIT})
    return LogicalSchema(
        PRODUCT,
        Product,
        {"on_hand": spec, "reserved_stock": spec, "target_stock": spec},
    )


PRODUCT_RESERVED_BINDING = ResourceBinding(
    PRODUCT.identity,
    PRODUCT.version,
    "products",
    ("name", "warehouse_id", "supplier_id", "on_hand", "reserved_stock", "target_stock"),
    tenant_column="tenant",
    scope_column="scope",
    links=(
        LinkBinding("warehouse", WAREHOUSE, "navigable", "warehouse_id"),
        LinkBinding("supplier", SUPPLIER, "navigable", "supplier_id"),
    ),
)
RESERVED_BINDINGS: tuple[ResourceBinding, ...] = (
    WAREHOUSE_BINDING,
    SUPPLIER_BINDING,
    PRODUCT_RESERVED_BINDING,
)


def check_reserved_binding(database: Path) -> PreflightReport:
    """Preflight the reserved mapping against one exact file without touching it."""
    return preflight_binding(
        validate_modules(REPLENISHMENT_GROUP),
        HostPreflight(
            StorageProfile.SQLITE,
            Path(database),
            RESERVED_BINDINGS,
            Provider(PROVIDER_NAME, "sqlite"),
        ),
    )


def bind_reserved(database: Path) -> FixtureWiring:
    """Preflight the reserved mapping and assemble lab read wiring over it.

    Raises:
        BindingRefused: If preflight reports any diagnostic; the file is
            left exactly as found — never seeded, reset or migrated.
    """
    report = check_reserved_binding(database)
    if not report.ok or report.graph is None or report.proof is None:
        raise BindingRefused(report.diagnostics)
    principal = Principal(
        READER_IDENTITY,
        TENANT,
        frozenset(read_permission(definition) for definition in LAB_DEFINITIONS),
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
            for definition in LAB_DEFINITIONS
        }
    )
    return FixtureWiring(
        database=Path(database),
        provider=SQLiteProvider(Path(database), SESSION, RESERVED_BINDINGS),
        principal=principal,
        grants=grants,
        graph=report.graph,
        proof=report.proof,
    )


def project_available_stock(
    projection: ReadProjection,
    declaration: AvailableStockDeclaration = AVAILABLE_STOCK,
) -> int:
    """Derive ``available_stock`` from one authorized typed projection.

    Raises:
        AvailableStockRefused: The projection is not for the declared
            definition, a source was not selected (missing or denied), a
            source unit does not match the declaration, a source is not
            an exact integer, or the sources violate the stock invariant
            (negative quantities, or reserved exceeding on-hand).
    """
    if type(projection) is not ReadProjection or projection.definition != declaration.definition:
        raise AvailableStockRefused("available stock needs a product projection.")
    described = projection.describe()
    values: Mapping[str, object] = projection.values
    sources: dict[str, int] = {}
    for field in (declaration.on_hand_field, declaration.reserved_field):
        if field not in values:
            raise AvailableStockRefused("available stock source is missing or denied.")
        if described.get(field, {}).get("unit") != declaration.unit:
            raise AvailableStockRefused("available stock source unit does not match.")
        value = values[field]
        if type(value) is not int:
            raise AvailableStockRefused("available stock source is not an integer.")
        sources[field] = value
    on_hand = sources[declaration.on_hand_field]
    reserved = sources[declaration.reserved_field]
    if on_hand < 0 or reserved < 0 or reserved > on_hand:
        raise AvailableStockRefused("available stock sources violate the stock invariant.")
    return on_hand - reserved


def read_available_stock(
    wiring: FixtureWiring,
    authority: FieldAuthority | None,
) -> tuple[tuple[str, int], ...]:
    """Project ``available_stock`` for every readable product over the wiring.

    Products are read through the governed query, each row is projected
    through the typed source schema under the caller's current field
    authority, and only then is the derived value computed. Any refusal
    — denied field, invalid value, wrong unit, broken invariant — aborts
    the whole set: no partial tuple is returned.

    The reserved binding is required: wiring bound without a
    ``reserved_stock`` source cannot serve the projection and the first
    row refuses instead of inventing a reservation.
    """
    schema = product_stock_schema()
    request = ReadRequest(selected=(AVAILABLE_STOCK.on_hand_field, AVAILABLE_STOCK.reserved_field))
    page = wiring.query_products()
    derived: list[tuple[str, int]] = []
    for row in page.rows:
        projection = project_row(
            schema,
            cast(QueryRow[object], row),
            request,
            authority,
        )
        derived.append((row.key, project_available_stock(projection)))
    return tuple(derived)


__all__ = [
    "AVAILABLE_STOCK",
    "AVAILABLE_STOCK_NAME",
    "RESERVED_BINDINGS",
    "STOCK_UNIT",
    "AvailableStockDeclaration",
    "AvailableStockRefused",
    "PRODUCT_RESERVED_BINDING",
    "bind_reserved",
    "check_reserved_binding",
    "product_stock_schema",
    "project_available_stock",
    "read_available_stock",
]
