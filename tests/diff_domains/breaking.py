"""Breaking surface: type/nullability, key, Link, policy and export changes."""

from __future__ import annotations

from codology.declarations import (
    Action,
    Approval,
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


class Reserve(ObjectType):
    identity = "compat.reserve"
    version = "1.0.0"
    ceiling: int


class Order(ObjectType):
    identity = "compat.order"
    version = "2.0.0"
    keyType = "tenant-string-v2"
    status: int
    approved_amount: Amount
    note: str
    budget = Link["compat.reserve", "many", "internal", "optional"]


class ApproveOrder(Action):
    identity = "compat.approve_order"
    version = "2.0.0"
    permission = "compat.approve.v2"
    reason: str
    order: ObjectRef[Order]
    reads = (Order, Budget)
    writes = (Order, Budget)
    approval = Approval.conditional(when=Param("reason") != "", role="treasury", self_approval=True)

    def handler(self, ctx: object, reason: str, order: Order) -> None:
        raise AssertionError("static fixtures never execute a handler")


class CompatDomain(Module):
    identity = "compat.domain"
    version = "1.0.0"
    exports = (Amount, Order, Reserve, ApproveOrder)


GROUPS = (ModuleDeclarations(CompatDomain, (Amount, Budget, Reserve, Order, ApproveOrder)),)
