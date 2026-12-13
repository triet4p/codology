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
    payload_of,
    snapshot,
)
from codology.actions.engine import HandlerCtx, ResolvedObject
from codology.declarations import Action, CommitRequirement, Effect, Module, ObjectRef, Value
from examples.replenishment.model import (
    PURCHASE_ORDER,
    PURCHASE_ORDER_GROUP,
    REPLENISHMENT_GROUP,
    Product,
    PurchaseOrder,
    Supplier,
    Warehouse,
    shortage_quantity,
)

CREATE_PURCHASE_ORDER = DefinitionKey("replenishment.create_purchase_order", "1.0.0")
CREATE_PURCHASE_ORDER_PERMISSION = f"{CREATE_PURCHASE_ORDER.identity}.invoke"
PLACE_PURCHASE_ORDER_FROM_PROPOSAL = DefinitionKey(
    "replenishment.place_purchase_order_from_proposal", "1.0.0"
)
PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION = (
    f"{PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity}.invoke"
)
PURCHASE_ORDER_SUBMISSION = DefinitionKey("replenishment.purchase_order_submission", "1.0.0")
PURCHASE_ORDER_SUBMISSION_PAYLOAD = DefinitionKey(
    "replenishment.purchase_order_submission_payload", "1.0.0"
)


class PurchaseOrderSubmissionPayload(Value):
    """Typed snapshot of one created order, carried by the submission effect.

    Every field is a plain durable value: the identity of the local order
    row the child created, the exact product, warehouse and supplier keys
    that row was registered with, the registered quantity, and the scoped
    request key of the attempt as provenance. No live resolved handle ever
    travels in the snapshot.
    """

    identity = PURCHASE_ORDER_SUBMISSION_PAYLOAD.identity
    version = PURCHASE_ORDER_SUBMISSION_PAYLOAD.version

    local_order_key: str
    product_id: str
    warehouse_id: str
    supplier_id: str
    quantity: int
    request_key: str


class PurchaseOrderSubmission(Effect):
    """Outbox intent shape for submitting the created order; it sends nothing."""

    identity = PURCHASE_ORDER_SUBMISSION.identity
    version = PURCHASE_ORDER_SUBMISSION.version
    payload = PurchaseOrderSubmissionPayload
    dedupKey = ("local_order_key",)


class CreatePurchaseOrder(Action):
    """Create one purchase order from a typed replenishment proposal.

    The product, warehouse and supplier the proposal covers are referenced
    exactly; the handler pins the three proposal rows with freshness guards
    and registers the new order — product, warehouse, supplier, quantity and
    the attempt's ``request_key`` — as one guarded create through the
    supplied context, without naming a key: the engine derives the row
    identity from the scoped request, so resubmitting the same attempt
    derives the same identity, and the handler returns that identity to
    its caller. Only a positive quantity may create an order:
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
    ) -> str:
        resolved_product = cast(ResolvedObject[Product], product)
        resolved_warehouse = cast(ResolvedObject[Warehouse], warehouse)
        resolved_supplier = cast(ResolvedObject[Supplier], supplier)
        ctx.require(quantity > 0, reason="quantity_must_be_positive")
        ctx.uow.register_guard(resolved_product)
        ctx.uow.register_guard(resolved_warehouse)
        ctx.uow.register_guard(resolved_supplier)
        return ctx.uow.register_create(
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

    Before dispatching, the root checks the proposal against the rows the
    engine resolved for this execution: the quantity must be positive, the
    stock inputs it was decided from must be present and in invariant, the
    product's warehouse and supplier links must still name the resolved
    warehouse and supplier, and the quantity must still be the shortage
    over the derived available stock of the resolved product row. A
    reservation, target or link change landed after the proposal was
    planned therefore refuses here, before the child registers anything;
    the child's own guards then pin the resolved rows to the commit.

    After the child registers its create, the root takes the created row
    identity the child returns through the call and enqueues the one
    declared submission effect with that key and the exact registered
    product, warehouse, supplier, quantity and request key. Enqueueing
    only registers the intent inside this execution: the engine writes it
    in the same transaction as the child's row and the ledger entry, and
    nothing is sent from the handler.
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
    effects = (PurchaseOrderSubmission,)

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
        on_hand = resolved_product.values.get("on_hand")
        reserved_stock = resolved_product.values.get("reserved_stock")
        target_stock = resolved_product.values.get("target_stock")
        stock_inputs_valid = (
            type(on_hand) is int
            and type(reserved_stock) is int
            and type(target_stock) is int
            and on_hand >= 0
            and reserved_stock >= 0
            and reserved_stock <= on_hand
            and target_stock >= 0
        )
        ctx.require(stock_inputs_valid, reason="proposal_inputs_invalid")
        ctx.require(
            resolved_product.values.get("warehouse_id") == resolved_warehouse.key
            and resolved_product.values.get("supplier_id") == resolved_supplier.key,
            reason="proposal_links_changed",
        )
        ctx.require(
            quantity
            == shortage_quantity(
                cast(int, on_hand) - cast(int, reserved_stock), cast(int, target_stock)
            ),
            reason="proposal_quantity_stale",
        )
        local_order_key = cast(
            str,
            ctx.call(
                CREATE_PURCHASE_ORDER.identity,
                product=product,
                warehouse=warehouse,
                supplier=supplier,
                quantity=quantity,
                reason=reason,
                request_key=request_key,
            ),
        )
        ctx.uow.enqueue_effect(
            PurchaseOrderSubmission,
            payload=payload_of(
                PurchaseOrderSubmissionPayload,
                local_order_key=local_order_key,
                product_id=resolved_product.key,
                warehouse_id=resolved_warehouse.key,
                supplier_id=resolved_supplier.key,
                quantity=quantity,
                request_key=request_key,
            ),
        )


class ReplenishmentOrder(Module):
    """Ownership boundary for the purchase-order creation Action."""

    identity = "replenishment.order_actions"
    version = "1.0.0"
    exports = (
        CreatePurchaseOrder,
        PlacePurchaseOrderFromProposal,
        PurchaseOrderSubmissionPayload,
        PurchaseOrderSubmission,
    )


ORDER_GROUP = ModuleDeclarations(
    ReplenishmentOrder,
    (
        CreatePurchaseOrder,
        PlacePurchaseOrderFromProposal,
        PurchaseOrderSubmissionPayload,
        PurchaseOrderSubmission,
    ),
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
    "PURCHASE_ORDER_SUBMISSION",
    "PURCHASE_ORDER_SUBMISSION_PAYLOAD",
    "CreatePurchaseOrder",
    "PlacePurchaseOrderFromProposal",
    "PurchaseOrderSubmission",
    "PurchaseOrderSubmissionPayload",
    "ReplenishmentOrder",
    "build_order_snapshot",
    "link_order_model",
    "load_order_model",
]
