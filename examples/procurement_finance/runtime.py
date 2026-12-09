"""Tier-2 runtime contract for Procurement and Finance.

This is deliberately separate from the static tier-3 declarations in
``procurement.py``: no ``approval`` and no ``effects``, and handlers that run
inside a scoped unit of work. Integer amount columns stay unchanged; the
host-pinned codec exposes money as ``MinorMoney``, a percent-point rate as
``Decimal`` and temporal properties as an aware UTC instant, a calendar date
and an elapsed duration on the read boundary. Storage keeps integer minor
units and epoch integers, and rejects any other currency at the write boundary.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

from codology.actions.engine import HandlerCtx
from codology.declarations import Action, CommitRequirement, Link, Module, ObjectRef, ObjectType
from codology.money import MinorMoney


class PurchaseOrder(ObjectType):
    """An order owned by Procurement, linked to the Finance-owned budget."""

    identity = "procurement.purchase_order"
    version = "1.0.0"
    keyType = "PO"

    status: str
    active: bool
    approved_amount: int
    created_at: datetime
    effective_on: date
    settlement_window: timedelta
    settlement_amount: MinorMoney
    discount_rate: Decimal
    budget = Link["finance.budget", "one", "navigable", "optional"]


class Budget(ObjectType):
    """A budget owned by Finance, holding integer minor units of one currency."""

    identity = "finance.budget"
    version = "1.0.0"
    keyType = "B"

    ceiling: int
    reserved: int
    commitment_limit: MinorMoney


class BudgetLimit(ObjectType):
    """A Finance-owned budget ceiling source with its own row revision.

    One row serves one budget in the same tenant and scope, named by
    ``budget_key``. Its ``version`` advances independently of the budget it
    serves, so a ceiling change is observable without touching the budget.
    """

    identity = "finance.budget_limit"
    version = "1.0.0"
    keyType = "BL"

    budget_key: str
    ceiling: MinorMoney


class SetBudgetLimit(Action):
    """The authorized Finance writer of ``BudgetLimit.ceiling``.

    Only a principal holding the live ``budget.limit.write`` permission may
    invoke it; a read grant on the limit never implies this write.
    """

    identity = "finance.set_budget_limit"
    version = "1.0.0"

    limit: ObjectRef[BudgetLimit]
    ceiling: MinorMoney
    expectedVersion: int

    reads = (BudgetLimit,)
    writes = (BudgetLimit,)
    permission = "budget.limit.write"

    def handler(
        self,
        ctx: HandlerCtx,
        limit: BudgetLimit,
        ceiling: MinorMoney,
        expectedVersion: int,
    ) -> None:
        ctx.require(ceiling.minor >= 0, reason="ceiling_negative")
        ctx.require(ceiling.minor <= 9_223_372_036_854_775_807, reason="ceiling_out_of_range")
        ctx.uow.register_mutation(
            limit,
            ceiling=ceiling,
            expectedVersion=expectedVersion,
        )


class ReserveBudget(Action):
    """The Finance-owned child action: the only writer of ``Budget``."""

    identity = "finance.reserve_budget"
    version = "1.0.0"

    budget: ObjectRef[Budget]
    amount: MinorMoney
    expectedVersion: int

    reads = (Budget,)
    writes = (Budget,)
    permission = "budget.reserve"

    def handler(
        self,
        ctx: HandlerCtx,
        budget: Budget,
        amount: MinorMoney,
        expectedVersion: int,
    ) -> None:
        ctx.require(amount.minor > 0, reason="amount_not_positive")
        available = budget.ceiling - budget.reserved
        ctx.require(available >= amount.minor, reason="budget_insufficient")
        ctx.uow.register_mutation(
            budget,
            reserved=budget.reserved + amount.minor,
            expectedVersion=expectedVersion,
        )


class ApprovePurchaseOrder(Action):
    """The tier-2 root: approves the order and delegates the reservation."""

    identity = "procurement.approve_purchase_order"
    version = "1.1.0"

    order: ObjectRef[PurchaseOrder]
    budget: ObjectRef[Budget]
    reason: str
    amount: MinorMoney

    reads = (PurchaseOrder, Budget)
    writes = (PurchaseOrder,)
    calls = ("finance.reserve_budget",)
    permission = "purchase_order.approve"
    commitRequirement = CommitRequirement.ATOMIC

    def handler(
        self,
        ctx: HandlerCtx,
        order: PurchaseOrder,
        budget: Budget,
        reason: str,
        amount: MinorMoney,
    ) -> None:
        ctx.require(order.status == "PENDING_APPROVAL", reason="order_not_pending")
        ctx.require(bool(reason.strip()), reason="reason_required")
        ctx.call(
            "finance.reserve_budget",
            budget=budget,
            amount=amount,
            expectedVersion=budget.version,
        )
        ctx.uow.register_mutation(
            order,
            status="APPROVED",
            approved_amount=amount.minor,
            expectedVersion=order.version,
        )


class Procurement(Module):
    """Ownership boundary for the Procurement declarations above."""

    identity = "procurement"
    version = "1.0.0"
    exports = (PurchaseOrder, ApprovePurchaseOrder)


class Finance(Module):
    """Ownership boundary for the Finance declarations above."""

    identity = "finance"
    version = "1.0.0"
    exports = (Budget, BudgetLimit, ReserveBudget, SetBudgetLimit)


__all__ = [
    "ApprovePurchaseOrder",
    "Budget",
    "BudgetLimit",
    "Finance",
    "Procurement",
    "PurchaseOrder",
    "ReserveBudget",
    "SetBudgetLimit",
]
