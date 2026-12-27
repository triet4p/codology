"""Linked declarations for behavior IR Action exporter tests."""

from __future__ import annotations

from codology.declarations import Action, CommitRequirement, Module, ObjectRef, ObjectType, Value
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey


def build_action_model(
    *,
    call_target: str | None = None,
    duplicate_read: bool = False,
    duplicate_write: bool = False,
    duplicate_call: bool = False,
) -> tuple[tuple[ModuleDeclarations, ...], tuple[DefinitionKey, ...]]:
    class InventoryItem(ObjectType):
        identity = "behavior.inventory_item"
        version = "1.0.0"
        name: str

    class PurchaseOrder(ObjectType):
        identity = "behavior.purchase_order"
        version = "1.0.0"
        quantity: int

    class OrderRequest(Value):
        identity = "behavior.order_request"
        version = "1.0.0"
        quantity: int
        note: str

    read_targets = (InventoryItem, InventoryItem) if duplicate_read else (InventoryItem,)
    write_targets = (PurchaseOrder, PurchaseOrder) if duplicate_write else (PurchaseOrder,)
    target = call_target or "behavior.create_order"
    call_targets = (target, target) if duplicate_call else (target,)

    class CreateOrder(Action):
        identity = "behavior.create_order"
        version = "1.0.0"
        request: OrderRequest
        reads = ()
        writes = write_targets
        calls = ()
        permission = "behavior.orders.create"
        commitRequirement = CommitRequirement.ATOMIC
        approval = None
        effects = ()

        def handler(self, ctx: object, request: OrderRequest) -> None:
            raise AssertionError("Action handler must not execute during export.")

    class PlaceOrder(Action):
        identity = "behavior.place_order"
        version = "1.0.0"
        item: ObjectRef[InventoryItem]
        request: OrderRequest
        reads = read_targets
        writes = ()
        calls = call_targets
        permission = "behavior.orders.place"
        commitRequirement = None
        approval = None
        effects = ()

        def handler(self, ctx: object, item: InventoryItem, request: OrderRequest) -> None:
            raise AssertionError("Action handler must not execute during export.")

    class Inventory(Module):
        identity = "behavior.action_inventory"
        version = "1.0.0"
        exports = (InventoryItem, PurchaseOrder, OrderRequest, CreateOrder, PlaceOrder)

    definitions = (InventoryItem, PurchaseOrder, OrderRequest, CreateOrder, PlaceOrder)
    return (
        (ModuleDeclarations(Inventory, definitions),),
        (DefinitionKey("behavior.inventory_item", "1.0.0"),),
    )
