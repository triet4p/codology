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
from typing import cast

from codology.actions.engine import HandlerCtx, ResolvedObject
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
    """A budget owned by Finance, holding integer minor units of one currency.

    ``available_after_reservation`` and its provenance group are the persisted
    result of the latest ``ReserveBudget`` decision: which Finance limit
    record supplied the ceiling, at which revision, and what ceiling and
    reserved-after values the formula used. The group is absent (null)
    before the first reservation on this row; ``Budget.ceiling`` stays a
    legacy column and never feeds the reserve decision.
    """

    identity = "finance.budget"
    version = "1.0.0"
    keyType = "B"

    ceiling: int
    reserved: int
    commitment_limit: MinorMoney
    available_after_reservation: MinorMoney
    available_source_key: str
    available_source_revision: int
    available_source_ceiling_minor: int
    available_reserved_after_minor: int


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
    """The Finance-owned child action: the only writer of ``Budget``.

    The decision reads the ceiling from the independently versioned
    ``BudgetLimit`` resolved for this budget, never from the legacy
    ``Budget.ceiling`` column. The requester supplies the amount and the
    refs only; the derived value and its provenance are computed here and
    staged in the same guarded mutation as ``reserved``, so the row either
    carries the whole result or none of it. The limit read is also pinned
    as a freshness guard: its key, revision, tenant, scopes and ceiling
    values are rechecked inside the committing transaction, so a Finance
    change landed after this decision refuses the whole commit instead of
    persisting a stale derived result. Every refusal is raised before
    registration: nothing is coerced and no partial write is planned."""

    identity = "finance.reserve_budget"
    version = "1.0.0"

    budget: ObjectRef[Budget]
    limit: ObjectRef[BudgetLimit]
    amount: MinorMoney
    expectedVersion: int

    reads = (Budget, BudgetLimit)
    writes = (Budget,)
    permission = "budget.reserve"

    def handler(
        self,
        ctx: HandlerCtx,
        budget: Budget,
        limit: BudgetLimit,
        amount: MinorMoney,
        expectedVersion: int,
    ) -> None:
        ctx.require(amount.minor > 0, reason="amount_not_positive")
        ctx.require(amount.currency == "USD", reason="currency_mismatch")
        # The raw provider delivers the ceiling as int minor units while the
        # typed provider delivers MinorMoney; accept exactly those two shapes.
        ceiling_value = cast(object, limit.ceiling)
        ceiling_valid = (
            isinstance(ceiling_value, MinorMoney) and ceiling_value.currency == "USD"
        ) or (type(ceiling_value) is int)
        ctx.require(ceiling_valid, reason="limit_ceiling_invalid")
        ceiling_minor = (
            ceiling_value.minor
            if isinstance(ceiling_value, MinorMoney)
            else cast(int, ceiling_value)
        )
        budget_key = cast(ResolvedObject[Budget], budget).key
        limit_key = cast(ResolvedObject[BudgetLimit], limit).key
        limit_version = cast(ResolvedObject[BudgetLimit], limit).version
        ctx.require(limit.budget_key == budget_key, reason="limit_source_mismatch")
        reserved_value = cast(object, budget.reserved)
        reserved_valid = isinstance(reserved_value, int) and not isinstance(reserved_value, bool)
        ctx.require(reserved_valid, reason="reserved_invalid")
        reserved_before = cast(int, reserved_value)
        ctx.require(reserved_before >= 0, reason="reserved_invalid")
        ctx.require(
            0 <= ceiling_minor <= 9_223_372_036_854_775_807,
            reason="limit_ceiling_out_of_range",
        )
        ctx.require(
            amount.minor <= 9_223_372_036_854_775_807
            and reserved_before <= 9_223_372_036_854_775_807,
            reason="amount_out_of_range",
        )
        reserved_after = reserved_before + amount.minor
        ctx.require(
            reserved_after <= 9_223_372_036_854_775_807,
            reason="amount_out_of_range",
        )
        ctx.require(reserved_after <= ceiling_minor, reason="budget_insufficient")
        ctx.uow.register_guard(limit)
        ctx.uow.register_mutation(
            budget,
            reserved=reserved_after,
            available_after_reservation=MinorMoney("USD", ceiling_minor - reserved_after),
            available_source_key=limit_key,
            available_source_revision=limit_version,
            available_source_ceiling_minor=ceiling_minor,
            available_reserved_after_minor=reserved_after,
            expectedVersion=expectedVersion,
        )


class ApprovePurchaseOrder(Action):
    """The tier-2 root: approves the order and delegates the reservation."""

    identity = "procurement.approve_purchase_order"
    version = "1.1.0"

    order: ObjectRef[PurchaseOrder]
    budget: ObjectRef[Budget]
    limit: ObjectRef[BudgetLimit]
    reason: str
    amount: MinorMoney

    reads = (PurchaseOrder, Budget, BudgetLimit)
    writes = (PurchaseOrder,)
    calls = ("finance.reserve_budget",)
    permission = "purchase_order.approve"
    commitRequirement = CommitRequirement.ATOMIC

    def handler(
        self,
        ctx: HandlerCtx,
        order: PurchaseOrder,
        budget: Budget,
        limit: BudgetLimit,
        reason: str,
        amount: MinorMoney,
    ) -> None:
        ctx.require(order.status == "PENDING_APPROVAL", reason="order_not_pending")
        ctx.require(bool(reason.strip()), reason="reason_required")
        ctx.call(
            "finance.reserve_budget",
            budget=budget,
            limit=limit,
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
