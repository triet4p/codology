"""Author declarations for two independent governed-read domains.

A domain descriptor carries only public definitions, so one consumer can serve
several businesses without naming a purchase order, a budget or a table.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from codology import DefinitionKey, LinkedDeclarations, ModuleDeclarations, OrderBy, link, load
from codology.actions.engine import HandlerCtx, ResolvedObject
from codology.declarations import (
    Action,
    CommitRequirement,
    Function,
    Link,
    Module,
    ObjectRef,
    ObjectType,
)
from codology.host.read.function_call import FunctionContext
from examples.procurement_finance import runtime as procurement_finance

SESSION = "sqlite:governed-read"

MEMBER = DefinitionKey("guide.library_member", "1.0.0")
LOAN = DefinitionKey("guide.library_loan", "1.0.0")
RESERVATION = DefinitionKey("guide.library_reservation", "1.0.0")
BOOK = DefinitionKey("guide.library_book", "1.0.0")
LEND = DefinitionKey("guide.library_lend_book", "1.0.0")
LEND_PERMISSION = "guide.library_loan.lend"
LOAN_DRAFT_STATUS = "DRAFT"
LOAN_LENT_STATUS = "LENT"
LOAN_RETURNED_STATUS = "RETURNED"
RETURN = DefinitionKey("guide.library_return_loan", "1.0.0")
RETURN_PERMISSION = "guide.library_loan.return"
SUMMARY = DefinitionKey("guide.library_summary", "1.0.0")
SUMMARY_PERMISSION = "guide.library_summary.invoke"

SAMPLE = DefinitionKey("guide.clinic_sample", "1.0.0")
ALIQUOT = DefinitionKey("guide.clinic_aliquot", "1.0.0")
FINDING = DefinitionKey("guide.clinic_finding", "1.0.0")
PURCHASE_ORDER = DefinitionKey(cast(str, procurement_finance.PurchaseOrder.identity), "2.0.0")
FINANCE_BUDGET = DefinitionKey(cast(str, procurement_finance.Budget.identity), "2.0.0")
FINANCE_POOL = DefinitionKey("finance.budget_pool", "1.0.0")
FINANCE_ROUTE_SUMMARY = DefinitionKey("finance.budget_capacity_summary", "1.0.0")


class PurchaseOrderRoute(procurement_finance.PurchaseOrder):
    identity = PURCHASE_ORDER.identity
    version = PURCHASE_ORDER.version
    budget = Link["finance.budget", "one", "navigable", "optional"]


class FinanceBudgetRoute(procurement_finance.Budget):
    identity = FINANCE_BUDGET.identity
    version = FINANCE_BUDGET.version
    pool = Link["finance.budget_pool", "one", "navigable", "optional"]


class FinanceBudgetPool(ObjectType):
    identity = FINANCE_POOL.identity
    version = FINANCE_POOL.version
    label: str
    capacity: int


class FinanceRouteSummary(Function):
    identity = FINANCE_ROUTE_SUMMARY.identity
    version = FINANCE_ROUTE_SUMMARY.version
    permission = "finance.budget_capacity_summary.invoke"
    reads = (FinanceBudgetPool,)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        page = ctx.query(FinanceBudgetPool, order=OrderBy("capacity"))
        return sum(cast(int, row.values["capacity"]) for row in page.rows)


class _ProcurementRouteModule(Module):
    identity = "procurement.governed_route_module"
    version = "1.0.0"
    exports = (PurchaseOrderRoute,)


class _FinanceRouteModule(Module):
    identity = "finance.governed_route_module"
    version = "1.0.0"
    exports = (FinanceBudgetRoute, FinanceBudgetPool, FinanceRouteSummary)


class Member(ObjectType):
    identity = MEMBER.identity
    version = MEMBER.version
    label: str
    loans = Link["guide.library_loan", "many", "navigable", "optional"]
    reservations = Link["guide.library_reservation", "many", "navigable", "optional"]


class Loan(ObjectType):
    identity = LOAN.identity
    version = LOAN.version
    label: str
    status: str
    book = Link["guide.library_book", "one", "navigable", "optional"]


class Reservation(ObjectType):
    identity = RESERVATION.identity
    version = RESERVATION.version
    label: str
    book = Link["guide.library_book", "one", "navigable", "optional"]


class Book(ObjectType):
    identity = BOOK.identity
    version = BOOK.version
    label: str
    rank: int


class LendBook(Action):
    """Lend one exact active ``Book`` on one exact draft ``Loan``.

    The only transition of the loan lifecycle: a stored ``DRAFT`` with no
    book attached becomes ``LENT`` with exactly that book, in one guarded
    commit beside the request ledger. A null book is a legitimate draft
    absence but never a lending outcome: both refs are required, the book
    ref must resolve under the caller's live grants, and the engine checks
    the loan's checked revision before anything is staged.
    """

    identity = LEND.identity
    version = LEND.version
    loan: ObjectRef[Loan]
    book: ObjectRef[Book]

    reads = (Member, Loan, Book)
    writes = (Loan,)
    permission = LEND_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC

    def handler(self, ctx: HandlerCtx, loan: Loan, book: Book) -> None:
        resolved_loan = cast(ResolvedObject[Loan], loan)
        resolved_book = cast(ResolvedObject[Book], book)
        ctx.require(
            resolved_loan.values.get("status") == LOAN_DRAFT_STATUS,
            reason="loan_not_draft",
        )
        ctx.require(
            resolved_loan.values.get("book") is None,
            reason="loan_already_linked",
        )
        ctx.uow.register_mutation(
            resolved_loan,
            status=LOAN_LENT_STATUS,
            book=resolved_book.key,
            expectedVersion=resolved_loan.version,
        )


class ReturnLoan(Action):
    """Return one exact lent ``Loan``, keeping its book and member history.

    The loan alone is read and written: a stored ``LENT`` loan with its book
    still attached becomes ``RETURNED`` in one guarded commit beside the
    request ledger. The ``book``/``member`` references are history and stay
    put — nothing is purged, retargeted or retired, and the action declares
    no effect.
    """

    identity = RETURN.identity
    version = RETURN.version
    loan: ObjectRef[Loan]

    reads = (Loan,)
    writes = (Loan,)
    permission = RETURN_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC

    def handler(self, ctx: HandlerCtx, loan: Loan) -> None:
        resolved_loan = cast(ResolvedObject[Loan], loan)
        ctx.require(
            resolved_loan.values.get("status") == LOAN_LENT_STATUS,
            reason="loan_not_lent",
        )
        ctx.require(
            resolved_loan.values.get("book") is not None,
            reason="loan_book_missing",
        )
        ctx.uow.register_mutation(
            resolved_loan,
            status=LOAN_RETURNED_STATUS,
            expectedVersion=resolved_loan.version,
        )


class Sample(ObjectType):
    identity = SAMPLE.identity
    version = SAMPLE.version
    label: str
    aliquots = Link["guide.clinic_aliquot", "many", "navigable", "optional"]


class Aliquot(ObjectType):
    identity = ALIQUOT.identity
    version = ALIQUOT.version
    label: str
    finding = Link["guide.clinic_finding", "one", "navigable", "optional"]


class Finding(ObjectType):
    identity = FINDING.identity
    version = FINDING.version
    label: str
    rank: int


class LibrarySummary(Function):
    identity = SUMMARY.identity
    version = SUMMARY.version
    permission = SUMMARY_PERMISSION
    reads = (Member, Loan, Reservation, Book)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        page = ctx.query(Book, order=OrderBy("rank"))
        first = ctx.resolve(page.rows[0].as_ref())
        assert first is not None
        route = ctx.traverse(source=MEMBER, links=("loans", "book"), target_type=Book)
        return (
            sum(cast(int, row.values["rank"]) for row in page.rows)
            + cast(int, first.values["rank"])
            + len(route.rows)
        )


class _MemberModule(Module):
    identity = "guide.library_member_module"
    version = "1.0.0"
    exports = (Member,)


class _LoanModule(Module):
    identity = "guide.library_loan_module"
    version = "1.0.0"
    exports = (Loan, LendBook, ReturnLoan)


class _ReservationModule(Module):
    identity = "guide.library_reservation_module"
    version = "1.0.0"
    exports = (Reservation,)


class _BookModule(Module):
    identity = "guide.library_book_module"
    version = "1.0.0"
    exports = (Book,)


class _SummaryModule(Module):
    identity = "guide.library_summary_module"
    version = "1.0.0"
    exports = (LibrarySummary,)


class _SampleModule(Module):
    identity = "guide.clinic_sample_module"
    version = "1.0.0"
    exports = (Sample,)


class _AliquotModule(Module):
    identity = "guide.clinic_aliquot_module"
    version = "1.0.0"
    exports = (Aliquot,)


class _FindingModule(Module):
    identity = "guide.clinic_finding_module"
    version = "1.0.0"
    exports = (Finding,)


@dataclass(frozen=True, slots=True)
class DomainSpec:
    """The public nouns and links one domain exposes to a consumer."""

    name: str
    declarations: LinkedDeclarations
    definitions: tuple[DefinitionKey, ...]
    source: DefinitionKey
    middle: DefinitionKey
    target: DefinitionKey
    links: tuple[str, ...]
    alternate: tuple[str, str] | None
    alternate_middle: DefinitionKey | None
    no_path_source: DefinitionKey
    no_path_target: DefinitionKey
    projection: Mapping[str, tuple[str, ...]]
    order: str
    function: DefinitionKey | None = None
    function_permission: str | None = None


LIBRARY = DomainSpec(
    name="library",
    declarations=link(
        load(
            ModuleDeclarations(_MemberModule, (Member,)),
            ModuleDeclarations(_LoanModule, (Loan, LendBook, ReturnLoan)),
            ModuleDeclarations(_ReservationModule, (Reservation,)),
            ModuleDeclarations(_BookModule, (Book,)),
            ModuleDeclarations(_SummaryModule, (LibrarySummary,)),
        )
    ),
    definitions=(MEMBER, LOAN, RESERVATION, BOOK),
    source=MEMBER,
    middle=LOAN,
    target=BOOK,
    links=("loans", "book"),
    alternate=("reservations", "book"),
    alternate_middle=RESERVATION,
    no_path_source=RESERVATION,
    no_path_target=MEMBER,
    projection={
        MEMBER.identity: ("label",),
        LOAN.identity: ("label", "status"),
        RESERVATION.identity: ("label",),
        BOOK.identity: ("label", "rank"),
    },
    order="rank",
    function=SUMMARY,
    function_permission=SUMMARY_PERMISSION,
)

CLINIC = DomainSpec(
    name="clinic",
    declarations=link(
        load(
            ModuleDeclarations(_SampleModule, (Sample,)),
            ModuleDeclarations(_AliquotModule, (Aliquot,)),
            ModuleDeclarations(_FindingModule, (Finding,)),
        )
    ),
    definitions=(SAMPLE, ALIQUOT, FINDING),
    source=SAMPLE,
    middle=ALIQUOT,
    target=FINDING,
    links=("aliquots", "finding"),
    alternate=None,
    alternate_middle=None,
    no_path_source=FINDING,
    no_path_target=SAMPLE,
    projection={
        SAMPLE.identity: ("label",),
        ALIQUOT.identity: ("label",),
        FINDING.identity: ("label", "rank"),
    },
    order="rank",
)
PROCUREMENT_FINANCE = DomainSpec(
    name="procurement-finance",
    declarations=link(
        load(
            ModuleDeclarations(_ProcurementRouteModule, (PurchaseOrderRoute,)),
            ModuleDeclarations(
                _FinanceRouteModule,
                (FinanceBudgetRoute, FinanceBudgetPool, FinanceRouteSummary),
            ),
        )
    ),
    definitions=(PURCHASE_ORDER, FINANCE_BUDGET, FINANCE_POOL),
    source=PURCHASE_ORDER,
    middle=FINANCE_BUDGET,
    target=FINANCE_POOL,
    links=("budget", "pool"),
    alternate=None,
    alternate_middle=None,
    no_path_source=FINANCE_POOL,
    no_path_target=PURCHASE_ORDER,
    projection={
        PURCHASE_ORDER.identity: ("status",),
        FINANCE_BUDGET.identity: ("ceiling", "reserved"),
        FINANCE_POOL.identity: ("label", "capacity"),
    },
    order="capacity",
    function=FINANCE_ROUTE_SUMMARY,
    function_permission="finance.budget_capacity_summary.invoke",
)

DOMAINS: Mapping[str, DomainSpec] = {
    spec.name: spec for spec in (LIBRARY, CLINIC, PROCUREMENT_FINANCE)
}

__all__ = [
    "ALIQUOT",
    "BOOK",
    "CLINIC",
    "DOMAINS",
    "FINDING",
    "LIBRARY",
    "LOAN",
    "LEND",
    "LEND_PERMISSION",
    "LOAN_DRAFT_STATUS",
    "LOAN_LENT_STATUS",
    "LOAN_RETURNED_STATUS",
    "RETURN",
    "RETURN_PERMISSION",
    "ReturnLoan",
    "LendBook",
    "MEMBER",
    "RESERVATION",
    "SAMPLE",
    "SUMMARY",
    "SUMMARY_PERMISSION",
    "DomainSpec",
    "FINANCE_BUDGET",
    "PROCUREMENT_FINANCE",
    "FINANCE_ROUTE_SUMMARY",
    "FinanceRouteSummary",
    "PURCHASE_ORDER",
    "FINANCE_POOL",
    "FinanceBudgetPool",
    "FinanceBudgetRoute",
    "PurchaseOrderRoute",
]
