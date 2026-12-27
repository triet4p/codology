"""Small declaration graph used to exercise the complete structural IR exporter."""

from __future__ import annotations

from codology.declarations import Composition, Field, Interface, Link, Module, ObjectType, Value
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey


def _anonymous_label(required: bool, nullable: bool) -> type[Value]:
    class Label(Value):
        code = Field(str, required=required, nullable=nullable)

    return Label


def _catalog_warehouse() -> type[ObjectType]:
    class Warehouse(ObjectType):
        identity = "inventory.catalog_warehouse"
        version = "1.0.0"
        keyType = "LOCAL-WH"
        name = Field(str, required=True, nullable=False)

    return Warehouse


def build_model(
    *, rename_supply_warehouse: bool = False
) -> tuple[tuple[ModuleDeclarations, ...], tuple[DefinitionKey, ...]]:
    """Build identical pinned metadata with an optionally renamed host class."""
    ReceiptLabelType = _anonymous_label(required=True, nullable=False)
    ShippingLabelType = _anonymous_label(required=False, nullable=True)
    catalog_warehouse = _catalog_warehouse()

    class SupplyHead(Interface):
        identity = "inventory.supply_head"
        version = "1.0.0"
        name = Field(str, required=True, nullable=False)

    class Supplier(ObjectType):
        identity = "inventory.supplier"
        version = "1.0.0"
        implements = (SupplyHead,)
        name = Field(str, required=True, nullable=False)

    class Money(Value):
        identity = "inventory.money"
        version = "1.0.0"
        amount = Field(int, required=True, nullable=False, unit="cents")
        currency = Field(str, required=True, nullable=False)

    class MoneyAlt(Value):
        identity = "inventory.money_alt"
        version = "1.0.0"
        amount = Field(int, required=True, nullable=False)
        currency = Field(str, required=True, nullable=False)

    class TreeNode(Value):
        identity = "inventory.tree_node"
        version = "1.0.0"
        label = Field(str, required=True, nullable=False)
        next: TreeNode

    class PrivateNote(ObjectType):
        identity = "inventory.private_note"
        version = "1.0.0"
        note: str

    if rename_supply_warehouse:

        class Depot(ObjectType):
            identity = "inventory.warehouse"
            version = "1.0.0"
            keyType = "WH"
            implements = (SupplyHead,)
            name = Field(str, required=True, nullable=False)

        supply_warehouse: type[ObjectType] = Depot
    else:

        class Warehouse(ObjectType):
            identity = "inventory.warehouse"
            version = "1.0.0"
            keyType = "WH"
            implements = (SupplyHead,)
            name = Field(str, required=True, nullable=False)

        supply_warehouse = Warehouse

    class AlternateSupplier(ObjectType):
        identity = "inventory.alternate_supplier"
        version = "1.0.0"
        implements = (SupplyHead,)
        name = Field(str, required=True, nullable=False)

    class Lookalike(ObjectType):
        identity = "inventory.lookalike"
        version = "1.0.0"
        name = Field(str, required=True, nullable=False)

    class SupplyHeads(Composition):
        identity = "inventory.supply_heads"
        version = "1.0.0"
        contract = SupplyHead
        members = (Supplier, supply_warehouse)

    class Product(ObjectType):
        identity = "inventory.product"
        version = "1.0.0"
        keyType = "SKU"
        backup_limit = Field(MoneyAlt, required=True, nullable=False)
        credit_limit = Field(Money, required=True, nullable=False)
        receipt_label = Field(ReceiptLabelType, required=False, nullable=True)
        reserve_limit = Field(Money, required=True, nullable=False)
        shipping_label = Field(ShippingLabelType, required=False, nullable=True)
        tree = Field(TreeNode, required=True, nullable=False)
        audit = Link[PrivateNote, "many", "internal", "optional"]
        supplier = Link[Supplier, "one", "navigable", "required"]
        warehouse = Link[supply_warehouse, "one", "navigable", "required"]

    class Catalog(Module):
        identity = "inventory.catalog"
        version = "1.0.0"
        exports = (Product, Supplier, catalog_warehouse, Money, MoneyAlt, TreeNode)

    class Supply(Module):
        identity = "inventory.supply"
        version = "1.0.0"
        exports = (supply_warehouse, SupplyHead, SupplyHeads, AlternateSupplier, Lookalike)

    catalog_group = ModuleDeclarations(
        Catalog,
        (
            Product,
            Supplier,
            catalog_warehouse,
            Money,
            MoneyAlt,
            TreeNode,
            PrivateNote,
            ReceiptLabelType,
            ShippingLabelType,
        ),
    )
    supply_group = ModuleDeclarations(
        Supply,
        (supply_warehouse, SupplyHead, SupplyHeads, AlternateSupplier, Lookalike),
    )
    roots = (
        DefinitionKey("inventory.product", "1.0.0"),
        DefinitionKey("inventory.catalog_warehouse", "1.0.0"),
        DefinitionKey("inventory.alternate_supplier", "1.0.0"),
        DefinitionKey("inventory.lookalike", "1.0.0"),
    )
    return (catalog_group, supply_group), roots


GROUPS, ROOTS = build_model()
CATALOG_GROUP, SUPPLY_GROUP = GROUPS
