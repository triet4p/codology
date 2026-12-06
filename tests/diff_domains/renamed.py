"""The baseline contract with host class/file names changed only."""

from __future__ import annotations

from codology.declarations import (
    Action,
    Approval,
    CommitRequirement,
    Link,
    Module,
    ObjectRef,
    ObjectType,
    Param,
    Value,
)
from codology.model.loading import ModuleDeclarations


class MoneyAmount(Value):
    identity = "compat.amount"
    version = "1.0.0"
    minor: int
    currency: str


class BudgetLine(ObjectType):
    identity = "compat.budget"
    version = "1.0.0"
    ceiling: int


class OrderRecord(ObjectType):
    identity = "compat.order"
    version = "1.0.0"
    keyType = "tenant-string"
    status: str
    approved_amount: MoneyAmount
    budget = Link["compat.budget", "one", "navigable", "optional"]


class ApprovePurchase(Action):
    identity = "compat.approve_order"
    version = "1.0.0"
    permission = "compat.approve"
    reason: str
    order: ObjectRef[OrderRecord]
    reads = (OrderRecord, BudgetLine)
    writes = (OrderRecord,)
    approval = Approval.conditional(when=Param("reason") != "", role="finance", self_approval=False)
    commitRequirement = CommitRequirement.ATOMIC

    def handler(self, ctx: object, reason: str, order: OrderRecord) -> None:
        raise AssertionError("static fixtures never execute a handler")


class CompatDomain(Module):
    identity = "compat.domain"
    version = "1.0.0"
    exports = (MoneyAmount, BudgetLine, OrderRecord, ApprovePurchase)


GROUPS = (
    ModuleDeclarations(CompatDomain, (MoneyAmount, BudgetLine, OrderRecord, ApprovePurchase)),
)
