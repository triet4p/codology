"""Order-creation Action contract for the replenishment example.

``CreatePurchaseOrder`` receives one typed replenishment proposal — the exact
product, warehouse and supplier it covers, the quantity to order, the reason
the quantity was proposed and the scoped ``request_key`` of the attempt — and
registers the resulting purchase order as a new row through the handler
context the engine supplies. The handler performs no I/O and opens no
database: the only quantity it accepts is a positive one, and a non-positive
quantity is rejected before any guard or create is registered, so no order
can be created from it. The reason travels with the proposal as provenance;
the purchase order itself stores only its product, warehouse, supplier,
quantity and the attempt's request key.
"""

from __future__ import annotations

from typing import cast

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
from codology.actions.engine import HandlerCtx, ResolvedObject
from codology.declarations import Action, CommitRequirement, Module, ObjectRef
from examples.replenishment.model import (
    PURCHASE_ORDER,
    PURCHASE_ORDER_GROUP,
    REPLENISHMENT_GROUP,
    Product,
    PurchaseOrder,
    Supplier,
    Warehouse,
)

CREATE_PURCHASE_ORDER = DefinitionKey("replenishment.create_purchase_order", "1.0.0")
CREATE_PURCHASE_ORDER_PERMISSION = f"{CREATE_PURCHASE_ORDER.identity}.invoke"
PLACE_PURCHASE_ORDER_FROM_PROPOSAL = DefinitionKey(
    "replenishment.place_purchase_order_from_proposal", "1.0.0"
)
PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION = (
    f"{PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity}.invoke"
)


class CreatePurchaseOrder(Action):
    """Create one purchase order from a typed replenishment proposal.

    The product, warehouse and supplier the proposal covers are referenced
    exactly; the handler pins the three proposal rows with freshness guards
    and registers the new order — product, warehouse, supplier, quantity and
    the attempt's ``request_key`` — as one guarded create through the
    supplied context, without naming a key: the engine derives the row
    identity from the scoped request, so resubmitting the same attempt
    derives the same identity. Only a positive quantity may create an order:
    any other quantity is rejected by contract before registration, and the
    proposal's reason is provenance, never a stored order field.
    """

    identity = CREATE_PURCHASE_ORDER.identity
    version = CREATE_PURCHASE_ORDER.version
    product: ObjectRef[Product]
    warehouse: ObjectRef[Warehouse]
    supplier: ObjectRef[Supplier]
    quantity: int
    reason: str
    request_key: str

    reads = (Product, Warehouse, Supplier)
    writes = (PurchaseOrder,)
    permission = CREATE_PURCHASE_ORDER_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC

    def handler(
        self,
        ctx: HandlerCtx,
        product: Product,
        warehouse: Warehouse,
        supplier: Supplier,
        quantity: int,
        reason: str,
        request_key: str,
    ) -> None:
        resolved_product = cast(ResolvedObject[Product], product)
        resolved_warehouse = cast(ResolvedObject[Warehouse], warehouse)
        resolved_supplier = cast(ResolvedObject[Supplier], supplier)
        ctx.require(quantity > 0, reason="quantity_must_be_positive")
        ctx.uow.register_guard(resolved_product)
        ctx.uow.register_guard(resolved_warehouse)
        ctx.uow.register_guard(resolved_supplier)
        ctx.uow.register_create(
            PURCHASE_ORDER,
            product_id=resolved_product.key,
            warehouse_id=resolved_warehouse.key,
            supplier_id=resolved_supplier.key,
            quantity=quantity,
            request_key=request_key,
        )


class PlacePurchaseOrderFromProposal(Action):
    """Coordinate one typed proposal into the declared child order creation.

    The root receives the same proposal the child consumes and dispatches
    the exact linked ``CreatePurchaseOrder`` revision through the handler
    context — never a direct handler call and never a nested invoke, so the
    child's guarded create is planned, authorized and committed inside the
    root's single unit of work. The root declares no write of its own: the
    child is the only writer of ``PurchaseOrder``, and binding reaches that
    write transitively through this declared call.
    """

    identity = PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity
    version = PLACE_PURCHASE_ORDER_FROM_PROPOSAL.version
    product: ObjectRef[Product]
    warehouse: ObjectRef[Warehouse]
    supplier: ObjectRef[Supplier]
    quantity: int
    reason: str
    request_key: str

    reads = (Product, Warehouse, Supplier)
    writes = ()
    calls = (CREATE_PURCHASE_ORDER.identity,)
    permission = PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC

    def handler(
        self,
        ctx: HandlerCtx,
        product: Product,
        warehouse: Warehouse,
        supplier: Supplier,
        quantity: int,
        reason: str,
        request_key: str,
    ) -> None:
        ctx.call(
            CREATE_PURCHASE_ORDER.identity,
            product=product,
            warehouse=warehouse,
            supplier=supplier,
            quantity=quantity,
            reason=reason,
            request_key=request_key,
        )


class ReplenishmentOrder(Module):
    """Ownership boundary for the purchase-order creation Action."""

    identity = "replenishment.order_actions"
    version = "1.0.0"
    exports = (CreatePurchaseOrder, PlacePurchaseOrderFromProposal)


ORDER_GROUP = ModuleDeclarations(
    ReplenishmentOrder, (CreatePurchaseOrder, PlacePurchaseOrderFromProposal)
)


def load_order_model() -> LoadedDeclarations:
    """Load the inventory, purchase-order and Action definitions together."""
    return load(REPLENISHMENT_GROUP, PURCHASE_ORDER_GROUP, ORDER_GROUP)


def link_order_model() -> LinkedDeclarations:
    """Resolve the order graph, including the Action and its write target."""
    return link(load_order_model())


def build_order_snapshot() -> Snapshot:
    """Publish the linked order graph as an immutable snapshot."""
    return snapshot(link_order_model())


__all__ = [
    "CREATE_PURCHASE_ORDER",
    "CREATE_PURCHASE_ORDER_PERMISSION",
    "ORDER_GROUP",
    "PLACE_PURCHASE_ORDER_FROM_PROPOSAL",
    "PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION",
    "CreatePurchaseOrder",
    "PlacePurchaseOrderFromProposal",
    "ReplenishmentOrder",
    "build_order_snapshot",
    "link_order_model",
    "load_order_model",
]
