"""Additive surface: nullable property, one exported and one internal definition."""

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


class Amount(Value):
    identity = "compat.amount"
    version = "1.0.0"
    minor: int
    currency: str


class Budget(ObjectType):
    identity = "compat.budget"
    version = "1.0.0"
    ceiling: int


class Order(ObjectType):
    identity = "compat.order"
    version = "1.0.0"
    keyType = "tenant-string"
    status: str
    approved_amount: Amount
    note: str | None
    budget = Link["compat.budget", "one", "navigable", "optional"]


class Audit(ObjectType):
    identity = "compat.audit"
    version = "1.0.0"
    detail: str


class Draft(ObjectType):
    identity = "compat.draft"
    version = "1.0.0"
    detail: str


class ApproveOrder(Action):
    identity = "compat.approve_order"
    version = "1.0.0"
    permission = "compat.approve"
    reason: str
    order: ObjectRef[Order]
    reads = (Order, Budget)
    writes = (Order,)
    approval = Approval.conditional(when=Param("reason") != "", role="finance", self_approval=False)
    commitRequirement = CommitRequirement.ATOMIC

    def handler(self, ctx: object, reason: str, order: Order) -> None:
        raise AssertionError("static fixtures never execute a handler")


class CompatDomain(Module):
    identity = "compat.domain"
    version = "1.0.0"
    exports = (Amount, Budget, Order, Audit, ApproveOrder)


GROUPS = (ModuleDeclarations(CompatDomain, (Amount, Budget, Order, Audit, Draft, ApproveOrder)),)
