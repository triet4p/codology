"""Author declarations for two independent governed queue-read domains.

Both domains implement the same versioned structural ``QueueEntry`` interface
with the same queue-entry meaning. Membership is declared explicitly per
domain: a field-for-field shape twin without ``implements`` never joins a
composition, and a conforming type outside the pinned member set stays out.
"""

from __future__ import annotations

from datetime import datetime

from codology import DefinitionKey, ModuleDeclarations
from codology.declarations import (
    Composition,
    Field,
    Function,
    Interface,
    Module,
    ObjectType,
)
from codology.host.read.function_call import FunctionContext
from codology.host.read.function_set_read import FunctionSetPage
from examples.domain_read.request import read_declared_queue

ENTRY = DefinitionKey("queue.reviewable", "1.0.0")
STATUS = Field(str, required=True, nullable=False)
SUBMITTED_AT = Field(datetime, required=True, nullable=False, unit="utc")

PO = DefinitionKey("procurement_fixture.purchase_order", "1.0.0")
EX = DefinitionKey("finance_fixture.expense_request", "1.0.0")
FINANCE_QUEUE = DefinitionKey("finance_fixture.review_queue", "1.0.0")
FINANCE_VIEW = DefinitionKey("finance_fixture.review_queue_view", "1.0.0")
FINANCE_INVOKE = "finance_fixture.review_queue_view.invoke"

BR = DefinitionKey("library_fixture.book_reservation", "1.0.0")
ILL = DefinitionKey("library_fixture.interlibrary_loan", "1.0.0")
LIBRARY_QUEUE = DefinitionKey("library_fixture.loan_queue", "1.0.0")
LIBRARY_VIEW = DefinitionKey("library_fixture.loan_queue_view", "1.0.0")
LIBRARY_INVOKE = "library_fixture.loan_queue_view.invoke"


class QueueEntry(Interface):
    identity = ENTRY.identity
    version = ENTRY.version
    status = STATUS
    submitted_at = SUBMITTED_AT


class QueueContract(Module):
    identity = "queue.contract"
    version = "1.0.0"
    exports = (QueueEntry,)


class PurchaseOrder(ObjectType):
    identity = PO.identity
    version = PO.version
    implements = (QueueEntry,)
    status = STATUS
    submitted_at = SUBMITTED_AT


class ShapeOnlyPurchase(ObjectType):
    """Same fields as a member, but no declaration of conformance."""

    identity = "procurement_fixture.shape_only_purchase"
    version = "1.0.0"
    status = STATUS
    submitted_at = SUBMITTED_AT


class Procurement(Module):
    identity = "procurement_fixture.catalog"
    version = "1.0.0"
    exports = (PurchaseOrder, ShapeOnlyPurchase)


class ExpenseRequest(ObjectType):
    identity = EX.identity
    version = EX.version
    implements = ("queue.reviewable@1.0.0",)
    status = STATUS
    submitted_at = SUBMITTED_AT


class Finance(Module):
    identity = "finance_fixture.catalog"
    version = "1.0.0"
    exports = (ExpenseRequest,)


class FinanceReviewQueue(Composition):
    identity = FINANCE_QUEUE.identity
    version = FINANCE_QUEUE.version
    contract = QueueEntry
    members = (PurchaseOrder, ExpenseRequest)


class FinanceQueueView(Function):
    identity = FINANCE_VIEW.identity
    version = FINANCE_VIEW.version
    permission = FINANCE_INVOKE
    dependency = FinanceReviewQueue
    cursor: str
    result = FunctionSetPage

    def handler(self, ctx: FunctionContext, cursor: str) -> FunctionSetPage:
        return read_declared_queue(ctx, cursor)


class FinanceApi(Module):
    identity = "finance_fixture.api"
    version = "1.0.0"
    exports = (FinanceReviewQueue, FinanceQueueView)


class ShapeOnlyReviewQueue(Composition):
    """Refused at Link: field shape is not a membership declaration."""

    identity = "finance_fixture.shape_only_queue"
    version = "1.0.0"
    contract = QueueEntry
    members = (PurchaseOrder, ShapeOnlyPurchase)


class FinanceShapeApi(Module):
    identity = "finance_fixture.shape_api"
    version = "1.0.0"
    exports = (ShapeOnlyReviewQueue,)


class BookReservation(ObjectType):
    identity = BR.identity
    version = BR.version
    implements = (QueueEntry,)
    status = STATUS
    submitted_at = SUBMITTED_AT


class ShapeOnlyReservation(ObjectType):
    identity = "library_fixture.shape_only_reservation"
    version = "1.0.0"
    status = STATUS
    submitted_at = SUBMITTED_AT


class ReservationCatalog(Module):
    identity = "library_fixture.reservation_catalog"
    version = "1.0.0"
    exports = (BookReservation, ShapeOnlyReservation)


class InterlibraryLoan(ObjectType):
    identity = ILL.identity
    version = ILL.version
    implements = ("queue.reviewable@1.0.0",)
    status = STATUS
    submitted_at = SUBMITTED_AT


class LoanCatalog(Module):
    identity = "library_fixture.loan_catalog"
    version = "1.0.0"
    exports = (InterlibraryLoan,)


class LibraryLoanQueue(Composition):
    identity = LIBRARY_QUEUE.identity
    version = LIBRARY_QUEUE.version
    contract = QueueEntry
    members = (BookReservation, InterlibraryLoan)


class LibraryQueueView(Function):
    identity = LIBRARY_VIEW.identity
    version = LIBRARY_VIEW.version
    permission = LIBRARY_INVOKE
    dependency = LibraryLoanQueue
    cursor: str
    result = FunctionSetPage

    def handler(self, ctx: FunctionContext, cursor: str) -> FunctionSetPage:
        return read_declared_queue(ctx, cursor)


class LibraryApi(Module):
    identity = "library_fixture.api"
    version = "1.0.0"
    exports = (LibraryLoanQueue, LibraryQueueView)


class ShapeOnlyLoanQueue(Composition):
    identity = "library_fixture.shape_only_queue"
    version = "1.0.0"
    contract = QueueEntry
    members = (BookReservation, ShapeOnlyReservation)


class LibraryShapeApi(Module):
    identity = "library_fixture.shape_api"
    version = "1.0.0"
    exports = (ShapeOnlyLoanQueue,)


MEMBER_TYPES: dict[str, type[ObjectType]] = {
    PO.identity: PurchaseOrder,
    EX.identity: ExpenseRequest,
    BR.identity: BookReservation,
    ILL.identity: InterlibraryLoan,
}
COMPOSITIONS: dict[str, DefinitionKey] = {
    "procurement_finance": FINANCE_QUEUE,
    "library": LIBRARY_QUEUE,
}
FUNCTIONS: dict[str, DefinitionKey] = {
    "procurement_finance": FINANCE_VIEW,
    "library": LIBRARY_VIEW,
}
SHAPE_TWINS: dict[str, DefinitionKey] = {
    "procurement_finance": DefinitionKey("procurement_fixture.shape_only_purchase", "1.0.0"),
    "library": DefinitionKey("library_fixture.shape_only_reservation", "1.0.0"),
}

_GROUPS: dict[str, tuple[ModuleDeclarations, ...]] = {
    "procurement_finance": (
        ModuleDeclarations(QueueContract, (QueueEntry,)),
        ModuleDeclarations(Procurement, (PurchaseOrder, ShapeOnlyPurchase)),
        ModuleDeclarations(Finance, (ExpenseRequest,)),
        ModuleDeclarations(FinanceApi, (FinanceReviewQueue, FinanceQueueView)),
    ),
    "library": (
        ModuleDeclarations(QueueContract, (QueueEntry,)),
        ModuleDeclarations(ReservationCatalog, (BookReservation, ShapeOnlyReservation)),
        ModuleDeclarations(LoanCatalog, (InterlibraryLoan,)),
        ModuleDeclarations(LibraryApi, (LibraryLoanQueue, LibraryQueueView)),
    ),
}

_SHAPE_GROUPS: dict[str, ModuleDeclarations] = {
    "procurement_finance": ModuleDeclarations(FinanceShapeApi, (ShapeOnlyReviewQueue,)),
    "library": ModuleDeclarations(LibraryShapeApi, (ShapeOnlyLoanQueue,)),
}


def groups(domain: str) -> tuple[ModuleDeclarations, ...]:
    """Return one domain's independent ownership groups."""
    try:
        return _GROUPS[domain]
    except KeyError:
        raise ValueError(f"unknown domain: {domain}") from None


def shape_twin_groups(domain: str) -> tuple[ModuleDeclarations, ...]:
    """Return the same declarations plus a composition with a shape twin."""
    return (*groups(domain), _SHAPE_GROUPS[domain])


__all__ = [
    "COMPOSITIONS",
    "ENTRY",
    "FUNCTIONS",
    "MEMBER_TYPES",
    "SHAPE_TWINS",
    "groups",
    "shape_twin_groups",
]
