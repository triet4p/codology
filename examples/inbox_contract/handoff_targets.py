"""Typed row shapes bound by the handoff exact-read surface.

One annotation-only row class per exact member definition (identity and
version pinned), so a materialized ref resolves against the exact type it
was issued under. The additive row shapes carry the optional concrete note
field; the handoff projection itself stays on the shared interface fields.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime

from codology import DefinitionKey
from codology.declarations import ObjectType
from examples.inbox_contract import baseline, extended


def is_instant(value: object) -> bool:
    return (
        isinstance(value, datetime)
        and value.tzinfo is not None
        and value.utcoffset() == UTC.utcoffset(None)
    )


class TypedPurchaseOrder10(ObjectType):
    identity = baseline.PO.identity
    version = baseline.PO.version
    status: str
    submitted_at: datetime


class TypedPurchaseOrder11(ObjectType):
    identity = extended.PO.identity
    version = extended.PO.version
    status: str
    submitted_at: datetime
    review_note: str | None


class TypedExpenseRequest(ObjectType):
    identity = extended.EX.identity
    version = extended.EX.version
    status: str
    submitted_at: datetime


class TypedSupplierInvoice(ObjectType):
    identity = extended.SUPPLIER_INVOICE.identity
    version = extended.SUPPLIER_INVOICE.version
    status: str
    submitted_at: datetime


class TypedBookReservation10(ObjectType):
    identity = baseline.BR.identity
    version = baseline.BR.version
    status: str
    submitted_at: datetime


class TypedBookReservation11(ObjectType):
    identity = extended.BR.identity
    version = extended.BR.version
    status: str
    submitted_at: datetime
    hold_note: str | None


class TypedInterlibraryLoan(ObjectType):
    identity = extended.ILL.identity
    version = extended.ILL.version
    status: str
    submitted_at: datetime


class TypedBookAcquisitionRequest(ObjectType):
    identity = extended.BOOK_ACQUISITION.identity
    version = extended.BOOK_ACQUISITION.version
    status: str
    submitted_at: datetime


TARGETS: Mapping[DefinitionKey, type[ObjectType]] = {
    baseline.PO: TypedPurchaseOrder10,
    extended.PO: TypedPurchaseOrder11,
    extended.EX: TypedExpenseRequest,
    extended.SUPPLIER_INVOICE: TypedSupplierInvoice,
    baseline.BR: TypedBookReservation10,
    extended.BR: TypedBookReservation11,
    extended.ILL: TypedInterlibraryLoan,
    extended.BOOK_ACQUISITION: TypedBookAcquisitionRequest,
}

__all__ = ["TARGETS", "is_instant"]
