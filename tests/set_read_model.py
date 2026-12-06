"""Declarative fixture for whole-set read admission tests.

The Interface is the exact shared contract; the Composition pins exactly the
two concrete members. Every declaration lives in a real source module so a
read manifest can pin and verify its actual bytes.
"""

from __future__ import annotations

from datetime import datetime

from codology.declarations import (
    Composition,
    Field,
    Interface,
    Module,
    ObjectType,
)
from codology.model.loading import ModuleDeclarations

STATUS = Field(str, required=True, nullable=False)
SUBMITTED_AT = Field(datetime, required=True, nullable=False, unit="utc")


class Reviewable(Interface):
    identity = "workflow.reviewable"
    version = "1.0.0"
    status = STATUS
    submitted_at = SUBMITTED_AT


class Workflow(Module):
    identity = "workflow"
    version = "1.0.0"
    exports = (Reviewable,)


class PurchaseOrder(ObjectType):
    identity = "procurement.purchase_order"
    version = "1.0.0"
    keyType = "PO"
    implements = (Reviewable,)
    status = STATUS
    submitted_at = SUBMITTED_AT


class ExpenseRequest(ObjectType):
    identity = "finance.expense_request"
    version = "1.0.0"
    keyType = "EX"
    implements = ("workflow.reviewable@1.0.0",)
    status = STATUS
    submitted_at = SUBMITTED_AT


class Procurement(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (PurchaseOrder,)


class Finance(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (ExpenseRequest,)


class Inbox(Composition):
    identity = "approval.inbox"
    version = "1.0.0"
    contract = Reviewable
    members = (PurchaseOrder, ExpenseRequest)


class Approval(Module):
    identity = "approval"
    version = "1.0.0"
    exports = (Inbox,)


def groups() -> tuple[ModuleDeclarations, ...]:
    """Ownership groups loaded by the fixture, in stable declaration order."""
    return (
        ModuleDeclarations(Workflow, (Reviewable,)),
        ModuleDeclarations(Procurement, (PurchaseOrder,)),
        ModuleDeclarations(Finance, (ExpenseRequest,)),
        ModuleDeclarations(Approval, (Inbox,)),
    )


__all__ = [
    "Approval",
    "ExpenseRequest",
    "Finance",
    "Inbox",
    "Procurement",
    "PurchaseOrder",
    "Reviewable",
    "Workflow",
    "groups",
]
