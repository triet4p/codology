"""Extended declarations for the two governed queue-read domains.

Each domain carries two exact contracts in one bundle: an additive contract
whose only member change is a minor bump of the concrete type that gained
one optional nullable field, and a breaking contract that adds one
conforming member. The two contracts load separately, because two versions
of one identity never share a load set. The shared interface stays at its
baseline version; the new fields live only on the concrete types.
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
from examples.inbox_contract.request import read_declared_queue

ENTRY = DefinitionKey("queue.reviewable", "1.0.0")
STATUS = Field(str, required=True, nullable=False)
SUBMITTED_AT = Field(datetime, required=True, nullable=False, unit="utc")
REVIEW_NOTE = Field(str, required=False, nullable=True)
HOLD_NOTE = Field(str, required=False, nullable=True)

PO = DefinitionKey("procurement_fixture.purchase_order", "1.1.0")
EX = DefinitionKey("finance_fixture.expense_request", "1.0.0")
SUPPLIER_INVOICE = DefinitionKey("finance_fixture.supplier_invoice", "1.0.0")
FINANCE_QUEUE = DefinitionKey("finance_fixture.review_queue", "1.1.0")
FINANCE_QUEUE_V2 = DefinitionKey("finance_fixture.review_queue", "2.0.0")
FINANCE_VIEW = DefinitionKey("finance_fixture.review_queue_view", "1.1.0")
FINANCE_VIEW_V2 = DefinitionKey("finance_fixture.review_queue_view", "2.0.0")
FINANCE_INVOKE = "finance_fixture.review_queue_view.invoke"
FINANCE_INVOKE_V2 = "finance_fixture.review_queue_view.invoke"

BR = DefinitionKey("library_fixture.book_reservation", "1.1.0")
ILL = DefinitionKey("library_fixture.interlibrary_loan", "1.0.0")
BOOK_ACQUISITION = DefinitionKey("library_fixture.book_acquisition_request", "1.0.0")
LIBRARY_QUEUE = DefinitionKey("library_fixture.loan_queue", "1.1.0")
LIBRARY_QUEUE_V2 = DefinitionKey("library_fixture.loan_queue", "2.0.0")
LIBRARY_VIEW = DefinitionKey("library_fixture.loan_queue_view", "1.1.0")
LIBRARY_VIEW_V2 = DefinitionKey("library_fixture.loan_queue_view", "2.0.0")
LIBRARY_INVOKE = "library_fixture.loan_queue_view.invoke"
LIBRARY_INVOKE_V2 = "library_fixture.loan_queue_view.invoke"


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
    review_note = REVIEW_NOTE


class ShapeOnlyPurchase(ObjectType):
    """Same fields as a member, but no declaration of conformance."""

    identity = "procurement_fixture.shape_only_purchase"
    version = "1.0.0"
    status = STATUS
    submitted_at = SUBMITTED_AT


class ProcurementCatalog(Module):
    identity = "procurement_fixture.catalog"
    version = "1.0.0"
    exports = (PurchaseOrder, ShapeOnlyPurchase)


class ExpenseRequest(ObjectType):
    identity = EX.identity
    version = EX.version
    implements = ("queue.reviewable@1.0.0",)
    status = STATUS
    submitted_at = SUBMITTED_AT


class FinanceCatalog(Module):
    identity = "finance_fixture.catalog"
    version = "1.0.0"
    exports = (ExpenseRequest,)


class SupplierInvoice(ObjectType):
    identity = SUPPLIER_INVOICE.identity
    version = SUPPLIER_INVOICE.version
    implements = (QueueEntry,)
    status = STATUS
    submitted_at = SUBMITTED_AT


class InvoiceCatalog(Module):
    identity = "finance_fixture.invoice_catalog"
    version = "1.0.0"
    exports = (SupplierInvoice,)


class FinanceReviewQueue(Composition):
    identity = FINANCE_QUEUE.identity
    version = FINANCE_QUEUE.version
    contract = QueueEntry
    members = (PurchaseOrder, ExpenseRequest)


class FinanceReviewQueueV2(Composition):
    identity = FINANCE_QUEUE_V2.identity
    version = FINANCE_QUEUE_V2.version
    contract = QueueEntry
    members = (PurchaseOrder, ExpenseRequest, SupplierInvoice)


class FinanceQueueView(Function):
    identity = FINANCE_VIEW.identity
    version = FINANCE_VIEW.version
    permission = FINANCE_INVOKE
    dependency = FinanceReviewQueue
    cursor: str
    result = FunctionSetPage

    def handler(self, ctx: FunctionContext, cursor: str) -> FunctionSetPage:
        return read_declared_queue(ctx, cursor)


class FinanceQueueViewV2(Function):
    identity = FINANCE_VIEW_V2.identity
    version = FINANCE_VIEW_V2.version
    permission = FINANCE_INVOKE_V2
    dependency = FinanceReviewQueueV2
    cursor: str
    result = FunctionSetPage

    def handler(self, ctx: FunctionContext, cursor: str) -> FunctionSetPage:
        return read_declared_queue(ctx, cursor)


class FinanceApi(Module):
    identity = "finance_fixture.api"
    version = "1.0.0"
    exports = (FinanceReviewQueue, FinanceQueueView)


class FinanceBreakingApi(Module):
    identity = "finance_fixture.api"
    version = "1.0.0"
    exports = (FinanceReviewQueueV2, FinanceQueueViewV2)


class BookReservation(ObjectType):
    identity = BR.identity
    version = BR.version
    implements = (QueueEntry,)
    status = STATUS
    submitted_at = SUBMITTED_AT
    hold_note = HOLD_NOTE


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


class BookAcquisitionRequest(ObjectType):
    identity = BOOK_ACQUISITION.identity
    version = BOOK_ACQUISITION.version
    implements = (QueueEntry,)
    status = STATUS
    submitted_at = SUBMITTED_AT


class AcquisitionCatalog(Module):
    identity = "library_fixture.acquisition_catalog"
    version = "1.0.0"
    exports = (BookAcquisitionRequest,)


class LibraryLoanQueue(Composition):
    identity = LIBRARY_QUEUE.identity
    version = LIBRARY_QUEUE.version
    contract = QueueEntry
    members = (BookReservation, InterlibraryLoan)


class LibraryLoanQueueV2(Composition):
    identity = LIBRARY_QUEUE_V2.identity
    version = LIBRARY_QUEUE_V2.version
    contract = QueueEntry
    members = (BookReservation, InterlibraryLoan, BookAcquisitionRequest)


class LibraryQueueView(Function):
    identity = LIBRARY_VIEW.identity
    version = LIBRARY_VIEW.version
    permission = LIBRARY_INVOKE
    dependency = LibraryLoanQueue
    cursor: str
    result = FunctionSetPage

    def handler(self, ctx: FunctionContext, cursor: str) -> FunctionSetPage:
        return read_declared_queue(ctx, cursor)


class LibraryQueueViewV2(Function):
    identity = LIBRARY_VIEW_V2.identity
    version = LIBRARY_VIEW_V2.version
    permission = LIBRARY_INVOKE_V2
    dependency = LibraryLoanQueueV2
    cursor: str
    result = FunctionSetPage

    def handler(self, ctx: FunctionContext, cursor: str) -> FunctionSetPage:
        return read_declared_queue(ctx, cursor)


class LibraryApi(Module):
    identity = "library_fixture.api"
    version = "1.0.0"
    exports = (LibraryLoanQueue, LibraryQueueView)


class LibraryBreakingApi(Module):
    identity = "library_fixture.api"
    version = "1.0.0"
    exports = (LibraryLoanQueueV2, LibraryQueueViewV2)


_CONTRACTS: dict[str, dict[str, tuple[ModuleDeclarations, ...]]] = {
    "procurement_finance": {
        "additive": (
            ModuleDeclarations(QueueContract, (QueueEntry,)),
            ModuleDeclarations(ProcurementCatalog, (PurchaseOrder, ShapeOnlyPurchase)),
            ModuleDeclarations(FinanceCatalog, (ExpenseRequest,)),
            ModuleDeclarations(FinanceApi, (FinanceReviewQueue, FinanceQueueView)),
        ),
        "breaking": (
            ModuleDeclarations(QueueContract, (QueueEntry,)),
            ModuleDeclarations(ProcurementCatalog, (PurchaseOrder, ShapeOnlyPurchase)),
            ModuleDeclarations(FinanceCatalog, (ExpenseRequest,)),
            ModuleDeclarations(InvoiceCatalog, (SupplierInvoice,)),
            ModuleDeclarations(FinanceBreakingApi, (FinanceReviewQueueV2, FinanceQueueViewV2)),
        ),
    },
    "library": {
        "additive": (
            ModuleDeclarations(QueueContract, (QueueEntry,)),
            ModuleDeclarations(ReservationCatalog, (BookReservation, ShapeOnlyReservation)),
            ModuleDeclarations(LoanCatalog, (InterlibraryLoan,)),
            ModuleDeclarations(LibraryApi, (LibraryLoanQueue, LibraryQueueView)),
        ),
        "breaking": (
            ModuleDeclarations(QueueContract, (QueueEntry,)),
            ModuleDeclarations(ReservationCatalog, (BookReservation, ShapeOnlyReservation)),
            ModuleDeclarations(LoanCatalog, (InterlibraryLoan,)),
            ModuleDeclarations(AcquisitionCatalog, (BookAcquisitionRequest,)),
            ModuleDeclarations(LibraryBreakingApi, (LibraryLoanQueueV2, LibraryQueueViewV2)),
        ),
    },
}


def contracts(domain: str) -> dict[str, tuple[ModuleDeclarations, ...]]:
    """Return the domain's additive and breaking load sets, kept apart.

    Two versions of one identity never share a load set, so the additive
    ``1.1.0`` contract and the breaking ``2.0.0`` contract load separately
    even though they live in one bundle.
    """
    try:
        return _CONTRACTS[domain]
    except KeyError:
        raise ValueError(f"unknown domain: {domain}") from None


__all__ = [
    "BOOK_ACQUISITION",
    "BR",
    "ENTRY",
    "EX",
    "FINANCE_INVOKE",
    "FINANCE_INVOKE_V2",
    "FINANCE_QUEUE",
    "FINANCE_QUEUE_V2",
    "FINANCE_VIEW",
    "FINANCE_VIEW_V2",
    "ILL",
    "LIBRARY_INVOKE",
    "LIBRARY_INVOKE_V2",
    "LIBRARY_QUEUE",
    "LIBRARY_QUEUE_V2",
    "LIBRARY_VIEW",
    "LIBRARY_VIEW_V2",
    "PO",
    "SUPPLIER_INVOICE",
    "contracts",
]
