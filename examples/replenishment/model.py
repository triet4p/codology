"""Portable inventory declarations for the replenishment example.

A product is stocked in one warehouse and supplied by one supplier, and
carries the quantities a replenishment decision needs: how much is on hand,
how much of that stock is reserved, and how much should be on hand. A
read-only Function derives how many units are still needed from those
quantities. A purchase order records the
product, warehouse and supplier one replenishment covers, and the quantity
ordered. The warehouse and supplier are the two named heads behind a
product: both declare the same pinned name contract, and one exact
composition pins precisely those two concrete types as its members. Neither
head's concrete link becomes the interface, and membership is never inferred
from field shape alone. These declarations are pure metadata; how they map
onto any stored schema is a separate binding concern.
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
from codology.actions.function_call import FunctionContext
from codology.declarations import (
    Composition,
    Declaration,
    Field,
    Function,
    Interface,
    Link,
    Module,
    ObjectType,
)

WAREHOUSE = DefinitionKey("replenishment.warehouse", "1.0.0")
SUPPLIER = DefinitionKey("replenishment.supplier", "1.0.0")
PRODUCT = DefinitionKey("replenishment.product", "1.0.0")
PURCHASE_ORDER = DefinitionKey("replenishment.purchase_order", "1.0.0")
REPLENISHMENT_QUANTITY = DefinitionKey("replenishment.replenishment_quantity", "1.0.0")
REPLENISHMENT_QUANTITY_PERMISSION = f"{REPLENISHMENT_QUANTITY.identity}.invoke"
AVAILABLE_STOCK_SHORTAGE = DefinitionKey("replenishment.available_stock_shortage", "1.0.0")
AVAILABLE_STOCK_SHORTAGE_PERMISSION = f"{AVAILABLE_STOCK_SHORTAGE.identity}.invoke"
SUPPLY_HEAD = DefinitionKey("replenishment.supply_head", "1.0.0")
SUPPLY_HEADS = DefinitionKey("replenishment.supply_heads", "1.0.0")
HEAD_NAME = Field(str, required=True, nullable=False)


class SupplyHead(Interface):
    """The shared name contract of the two heads behind a product."""

    identity = SUPPLY_HEAD.identity
    version = SUPPLY_HEAD.version
    name = HEAD_NAME


class Warehouse(ObjectType):
    """A place where products are stocked."""

    identity = WAREHOUSE.identity
    version = WAREHOUSE.version
    implements = (SupplyHead,)
    name = HEAD_NAME


class Supplier(ObjectType):
    """A party that supplies products."""

    identity = SUPPLIER.identity
    version = SUPPLIER.version
    implements = ("replenishment.supply_head@1.0.0",)
    name = HEAD_NAME


class SupplyHeads(Composition):
    """The exact two concrete heads a replenishment product stocks from."""

    identity = SUPPLY_HEADS.identity
    version = SUPPLY_HEADS.version
    contract = SupplyHead
    members = (Warehouse, Supplier)


class Product(ObjectType):
    """An item stocked at a warehouse, supplied by a supplier."""

    identity = PRODUCT.identity
    version = PRODUCT.version
    name: str
    on_hand: int
    reserved_stock: int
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


def shortage_quantity(stock: int, target_stock: int) -> int:
    """Units still needed for ``stock`` to reach ``target_stock``, never below zero.

    This is the one shortage rule: every Function that reports how much
    stock is missing delegates here, over whichever stock figure its own
    declared inputs name, instead of restating the arithmetic.
    """
    return max(0, target_stock - stock)


class ReplenishmentQuantity(Function):
    """Units still needed to reach the target stock, never below zero."""

    identity = REPLENISHMENT_QUANTITY.identity
    version = REPLENISHMENT_QUANTITY.version
    permission = REPLENISHMENT_QUANTITY_PERMISSION
    on_hand: int
    target_stock: int
    result = int

    def handler(self, ctx: FunctionContext, on_hand: int, target_stock: int) -> int:
        return shortage_quantity(on_hand, target_stock)


class AvailableStockShortage(Function):
    """Units still needed for the derived available stock to reach the target."""

    identity = AVAILABLE_STOCK_SHORTAGE.identity
    version = AVAILABLE_STOCK_SHORTAGE.version
    permission = AVAILABLE_STOCK_SHORTAGE_PERMISSION
    available_stock: int
    target_stock: int
    result = int

    def handler(self, ctx: FunctionContext, available_stock: int, target_stock: int) -> int:
        return shortage_quantity(available_stock, target_stock)


class Replenishment(Module):
    """Ownership boundary for the replenishment inventory definitions."""

    identity = "replenishment.catalog"
    version = "1.0.0"
    exports = (
        Warehouse,
        Supplier,
        Product,
        ReplenishmentQuantity,
        AvailableStockShortage,
        SupplyHead,
        SupplyHeads,
    )


DEFINITIONS: tuple[type[Declaration], ...] = (
    Warehouse,
    Supplier,
    Product,
    ReplenishmentQuantity,
    AvailableStockShortage,
    SupplyHead,
    SupplyHeads,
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
    "AVAILABLE_STOCK_SHORTAGE",
    "AVAILABLE_STOCK_SHORTAGE_PERMISSION",
    "DEFINITIONS",
    "HEAD_NAME",
    "PRODUCT",
    "PURCHASE_ORDER",
    "PURCHASE_ORDER_GROUP",
    "REPLENISHMENT_GROUP",
    "REPLENISHMENT_QUANTITY",
    "REPLENISHMENT_QUANTITY_PERMISSION",
    "SUPPLIER",
    "SUPPLY_HEAD",
    "SUPPLY_HEADS",
    "WAREHOUSE",
    "AvailableStockShortage",
    "Product",
    "PurchaseOrder",
    "PurchaseOrderCatalog",
    "Replenishment",
    "ReplenishmentQuantity",
    "Supplier",
    "SupplyHead",
    "SupplyHeads",
    "Warehouse",
    "build_snapshot",
    "link_model",
    "load_model",
    "shortage_quantity",
]
