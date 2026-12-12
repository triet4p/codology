"""Portable inventory declarations for the replenishment example.

A product is stocked in one warehouse and supplied by one supplier, and
carries the quantities a replenishment decision needs: how much is on hand
and how much should be on hand. A read-only Function derives how many units
are still needed from those two quantities. A purchase order records the
product, warehouse and supplier one replenishment covers, and the quantity
ordered. These declarations are pure metadata; how they map onto any stored
schema is a separate binding concern.
"""

from __future__ import annotations

from codology import (
    DefinitionKey,
    LinkedDeclarations,
    LoadedDeclarations,
    ModuleDeclarations,
    Snapshot,
    link,
    load,
    snapshot,
)
from codology.declarations import Declaration, Function, Link, Module, ObjectType
from codology.host.read.function_call import FunctionContext

WAREHOUSE = DefinitionKey("replenishment.warehouse", "1.0.0")
SUPPLIER = DefinitionKey("replenishment.supplier", "1.0.0")
PRODUCT = DefinitionKey("replenishment.product", "1.0.0")
PURCHASE_ORDER = DefinitionKey("replenishment.purchase_order", "1.0.0")
REPLENISHMENT_QUANTITY = DefinitionKey("replenishment.replenishment_quantity", "1.0.0")
REPLENISHMENT_QUANTITY_PERMISSION = f"{REPLENISHMENT_QUANTITY.identity}.invoke"


class Warehouse(ObjectType):
    """A place where products are stocked."""

    identity = WAREHOUSE.identity
    version = WAREHOUSE.version
    name: str


class Supplier(ObjectType):
    """A party that supplies products."""

    identity = SUPPLIER.identity
    version = SUPPLIER.version
    name: str


class Product(ObjectType):
    """An item stocked at a warehouse, supplied by a supplier."""

    identity = PRODUCT.identity
    version = PRODUCT.version
    name: str
    on_hand: int
    target_stock: int
    warehouse = Link[Warehouse, "one", "navigable", "required"]
    supplier = Link[Supplier, "one", "navigable", "required"]


class PurchaseOrder(ObjectType):
    """A replenishment order read back by its product, warehouse, supplier and quantity."""

    identity = PURCHASE_ORDER.identity
    version = PURCHASE_ORDER.version
    quantity: int
    product = Link[Product, "one", "navigable", "required"]
    warehouse = Link[Warehouse, "one", "navigable", "required"]
    supplier = Link[Supplier, "one", "navigable", "required"]


class ReplenishmentQuantity(Function):
    """Units still needed to reach the target stock, never below zero."""

    identity = REPLENISHMENT_QUANTITY.identity
    version = REPLENISHMENT_QUANTITY.version
    permission = REPLENISHMENT_QUANTITY_PERMISSION
    on_hand: int
    target_stock: int
    result = int

    def handler(self, ctx: FunctionContext, on_hand: int, target_stock: int) -> int:
        return max(0, target_stock - on_hand)


class Replenishment(Module):
    """Ownership boundary for the replenishment inventory definitions."""

    identity = "replenishment.catalog"
    version = "1.0.0"
    exports = (Warehouse, Supplier, Product, ReplenishmentQuantity)


DEFINITIONS: tuple[type[Declaration], ...] = (
    Warehouse,
    Supplier,
    Product,
    ReplenishmentQuantity,
)
REPLENISHMENT_GROUP = ModuleDeclarations(Replenishment, DEFINITIONS)


class PurchaseOrderCatalog(Module):
    """Ownership boundary for the purchase-order read-back definition."""

    identity = "replenishment.purchase_order_catalog"
    version = "1.0.0"
    exports = (PurchaseOrder,)


PURCHASE_ORDER_GROUP = ModuleDeclarations(PurchaseOrderCatalog, (PurchaseOrder,))


def load_model() -> LoadedDeclarations:
    """Load the inventory definitions; no reference is resolved yet."""
    return load(REPLENISHMENT_GROUP)


def link_model() -> LinkedDeclarations:
    """Resolve the product links against the loaded definitions."""
    return link(load_model())


def build_snapshot() -> Snapshot:
    """Publish the linked inventory graph as an immutable snapshot."""
    return snapshot(link_model())


__all__ = [
    "DEFINITIONS",
    "PRODUCT",
    "PURCHASE_ORDER",
    "PURCHASE_ORDER_GROUP",
    "REPLENISHMENT_GROUP",
    "REPLENISHMENT_QUANTITY",
    "REPLENISHMENT_QUANTITY_PERMISSION",
    "SUPPLIER",
    "WAREHOUSE",
    "Product",
    "PurchaseOrder",
    "PurchaseOrderCatalog",
    "Replenishment",
    "ReplenishmentQuantity",
    "Supplier",
    "Warehouse",
    "build_snapshot",
    "link_model",
    "load_model",
]
