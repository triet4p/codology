"""Declarations for one combined Library traversal and queue read.

One load set carries the library ``Member`` together with both exact
``LibraryLoanQueue`` members. The member declares a directed navigable edge
to each queue member, and both queue members implement the shared
``queue.reviewable`` contract, so a single host can serve a governed Link
traversal out of ``Member`` and a whole-set queue read over the same rows.
"""

from __future__ import annotations

from datetime import datetime

from codology import DefinitionKey, ModuleDeclarations, link, load
from codology.declarations import Composition, Field, Function, Interface, Link, Module, ObjectType
from codology.host.read.function_call import FunctionContext
from codology.host.read.function_set_read import FunctionSetPage
from codology.model.linking import LinkedDeclarations
from examples.domain_read.request import read_declared_queue

ENTRY = DefinitionKey("queue.reviewable", "1.0.0")
STATUS = Field(str, required=True, nullable=False)
SUBMITTED_AT = Field(datetime, required=True, nullable=False, unit="utc")

MEMBER = DefinitionKey("guide.library_member", "1.0.0")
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


class Member(ObjectType):
    """Library member reaching each queue member through one declared edge."""

    identity = MEMBER.identity
    version = MEMBER.version
    label: str
    book_reservations = Link["library_fixture.book_reservation", "many", "navigable", "optional"]
    interlibrary_loans = Link["library_fixture.interlibrary_loan", "many", "navigable", "optional"]


class MemberCatalog(Module):
    identity = "guide.library_member_module"
    version = "1.0.0"
    exports = (Member,)


class BookReservation(ObjectType):
    identity = BR.identity
    version = BR.version
    implements = (QueueEntry,)
    status = STATUS
    submitted_at = SUBMITTED_AT


class ReservationCatalog(Module):
    identity = "library_fixture.reservation_catalog"
    version = "1.0.0"
    exports = (BookReservation,)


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


def linked_declarations() -> LinkedDeclarations:
    """Link the one combined load set for this package."""
    return link(
        load(
            ModuleDeclarations(QueueContract, (QueueEntry,)),
            ModuleDeclarations(MemberCatalog, (Member,)),
            ModuleDeclarations(ReservationCatalog, (BookReservation,)),
            ModuleDeclarations(LoanCatalog, (InterlibraryLoan,)),
            ModuleDeclarations(LibraryApi, (LibraryLoanQueue, LibraryQueueView)),
        )
    )


__all__ = [
    "BR",
    "ENTRY",
    "ILL",
    "LIBRARY_INVOKE",
    "LIBRARY_QUEUE",
    "LIBRARY_VIEW",
    "MEMBER",
    "BookReservation",
    "InterlibraryLoan",
    "LibraryLoanQueue",
    "LibraryQueueView",
    "Member",
    "QueueEntry",
    "linked_declarations",
]
