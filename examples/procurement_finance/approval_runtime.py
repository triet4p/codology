"""Approval-bearing revision of the Procurement approval action.

The tier-2 graph in ``runtime`` approves an order immediately: its handler
delegates the reservation to Finance, whose freshness guard pins the
independently revisioned ``BudgetLimit`` inside the committing transaction.
This module is the same graph with one declared difference: the approval
action carries a conditional finance approval, so a request at or above the
threshold waits for a separate approver instead of committing at once. The
handler, the delegated reservation and its private derived result are
inherited unchanged, so the fast path and the resumed path enforce the same
Finance freshness contract. Requests below the threshold commit immediately.
"""

from __future__ import annotations

from typing import cast

from codology import link, load, snapshot
from codology.actions.binding import BoundAction, bind_action
from codology.actions.engine import HandlerCtx
from codology.declarations import Approval, Module, ObjectRef, Param, all_of
from codology.model.linking import LinkedDeclarations
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey, Snapshot
from codology.money import MinorMoney
from examples.atomic_approval import wiring
from examples.procurement_finance import runtime

APPROVE_KEY = DefinitionKey("procurement.approve_purchase_order", "1.2.0")
ORDER_KEY = wiring.ORDER_KEY
BUDGET_KEY = wiring.BUDGET_KEY
LIMIT_KEY = wiring.LIMIT_KEY
RESERVE_KEY = wiring.RESERVE_KEY
APPROVAL_THRESHOLD_MINOR = 100_000
APPROVAL_ROLE = "finance_director"


class ApprovePurchaseOrder(runtime.ApprovePurchaseOrder):
    """The approval-bearing root: the waiting revision of the tier-2 action.

    Only the declaration changes: a finance-director approval is required
    when the reserved amount reaches the threshold and a reason is given.
    The inherited handler still delegates to ``ReserveBudget`` first, so a
    resumed execution recomputes the derived result from the current limit
    and re-enters the wait when that source changed materially.
    """

    version = "1.2.0"
    identity = "procurement.approve_purchase_order"
    order: ObjectRef[runtime.PurchaseOrder]
    budget: ObjectRef[runtime.Budget]
    limit: ObjectRef[runtime.BudgetLimit]
    reason: str
    amount: MinorMoney
    approval = Approval.conditional(
        when=all_of(
            Param("amount").minor >= APPROVAL_THRESHOLD_MINOR,
            Param("reason") != "",
        ),
        role=APPROVAL_ROLE,
        self_approval=False,
    )

    def handler(
        self,
        ctx: HandlerCtx,
        order: runtime.PurchaseOrder,
        budget: runtime.Budget,
        limit: runtime.BudgetLimit,
        reason: str,
        amount: MinorMoney,
    ) -> None:
        runtime.ApprovePurchaseOrder.handler(
            cast(runtime.ApprovePurchaseOrder, self), ctx, order, budget, limit, reason, amount
        )


class Procurement(Module):
    """Ownership boundary for the approval-bearing Procurement revision."""

    identity = "procurement"
    version = "1.0.0"
    exports = (runtime.PurchaseOrder, ApprovePurchaseOrder)


def declarations() -> tuple[ModuleDeclarations, ModuleDeclarations]:
    """The two ownership groups of the unified graph."""
    return (
        ModuleDeclarations(Procurement, (runtime.PurchaseOrder, ApprovePurchaseOrder)),
        ModuleDeclarations(
            runtime.Finance,
            (
                runtime.Budget,
                runtime.BudgetLimit,
                runtime.ReserveBudget,
                runtime.SetBudgetLimit,
            ),
        ),
    )


def linked_graph() -> LinkedDeclarations:
    """Load and link the unified graph; no static tier-3 class participates."""
    return link(load(*declarations()))


def published_snapshot() -> Snapshot:
    """Publish the unified graph; binding looks the action up at its version."""
    return snapshot(linked_graph())


def bound_approval() -> BoundAction:
    """Bind the approval-bearing action against the shared-session deployment."""
    return bind_action(published_snapshot(), wiring.deployment(), APPROVE_KEY)


__all__ = [
    "APPROVAL_ROLE",
    "APPROVAL_THRESHOLD_MINOR",
    "APPROVE_KEY",
    "ApprovePurchaseOrder",
    "BUDGET_KEY",
    "LIMIT_KEY",
    "ORDER_KEY",
    "Procurement",
    "RESERVE_KEY",
    "bound_approval",
    "declarations",
    "linked_graph",
    "published_snapshot",
]
