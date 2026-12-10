"""Exact contract descriptor for the baseline and extended queue bundles.

This module is the staged expectation an admission check compares a loaded
graph against: every published definition with its kind, owner, fields,
composition members and Function dependency, plus the physical table and
column binding of every member on both layouts. It also pins the retained
approval definitions that live outside this load set, and the one logical
query shape both bundles share. The two new fields appear only as concrete
fields and physical columns; they are absent from the query shape.
"""

from __future__ import annotations

from typing import cast

STATUS_FIELD = ("status", "str", True, False, None)
SUBMITTED_FIELD = ("submitted_at", "datetime", True, False, "utc")
REVIEW_NOTE_FIELD = ("review_note", "str", False, True, None)
HOLD_NOTE_FIELD = ("hold_note", "str", False, True, None)
INTERFACE_FIELDS = (STATUS_FIELD, SUBMITTED_FIELD)

RETAINED_DEFINITIONS = (
    ("procurement.approve_purchase_order", "1.2.0"),
    ("guide.library_return_loan", "1.0.0"),
)

QUERY_SHAPE = {
    "projection": ("status", "submitted_at"),
    "predicate_field": "status",
    "predicate_operator": "==",
    "predicate_value": "PENDING_REVIEW",
    "order_field": "submitted_at",
    "order_direction": "asc",
    "count_requested": True,
    "limit": 2,
}


def _definition(
    kind: str,
    owner: str,
    fields: tuple[tuple[str, str, bool, bool, str | None], ...] = (),
    members: tuple[str, ...] = (),
    dependency: str | None = None,
    permission: str | None = None,
) -> dict[str, object]:
    return {
        "kind": kind,
        "owner": owner,
        "exported": True,
        "permission": permission,
        "fields": fields,
        "members": members,
        "dependency": dependency,
    }


def _interface() -> dict[str, object]:
    return _definition("Interface", "queue.contract", INTERFACE_FIELDS)


def _object(
    owner: str, fields: tuple[tuple[str, str, bool, bool, str | None], ...]
) -> dict[str, object]:
    return _definition("ObjectType", owner, fields)


def _composition(owner: str, members: tuple[str, ...]) -> dict[str, object]:
    return _definition("Composition", owner, (), members)


def _view(owner: str, dependency: str, permission: str) -> dict[str, object]:
    return _definition("Function", owner, (), (), dependency, permission)


PO_ID = "procurement_fixture.purchase_order"
EX_ID = "finance_fixture.expense_request"
SI_ID = "finance_fixture.supplier_invoice"
BR_ID = "library_fixture.book_reservation"
ILL_ID = "library_fixture.interlibrary_loan"
BAR_ID = "library_fixture.book_acquisition_request"

EXPECTED: dict[str, dict[str, dict[str, dict[str, object]]]] = {
    "baseline": {
        "procurement_finance": {
            "compositions": {
                "finance_fixture.review_queue@1.0.0": (
                    f"{PO_ID}@1.0.0",
                    f"{EX_ID}@1.0.0",
                ),
            },
            "functions": {
                "finance_fixture.review_queue_view@1.0.0": {
                    "dependency": "finance_fixture.review_queue@1.0.0",
                    "permission": "finance_fixture.review_queue_view.invoke",
                },
            },
            "definitions": {
                "queue.reviewable@1.0.0": _interface(),
                f"{PO_ID}@1.0.0": _object("procurement_fixture.catalog", INTERFACE_FIELDS),
                "procurement_fixture.shape_only_purchase@1.0.0": _object(
                    "procurement_fixture.catalog", INTERFACE_FIELDS
                ),
                f"{EX_ID}@1.0.0": _object("finance_fixture.catalog", INTERFACE_FIELDS),
                "finance_fixture.review_queue@1.0.0": _composition(
                    "finance_fixture.api",
                    (f"{PO_ID}@1.0.0", f"{EX_ID}@1.0.0"),
                ),
                "finance_fixture.review_queue_view@1.0.0": _view(
                    "finance_fixture.api",
                    "finance_fixture.review_queue@1.0.0",
                    "finance_fixture.review_queue_view.invoke",
                ),
            },
        },
        "library": {
            "compositions": {
                "library_fixture.loan_queue@1.0.0": (
                    f"{BR_ID}@1.0.0",
                    f"{ILL_ID}@1.0.0",
                ),
            },
            "functions": {
                "library_fixture.loan_queue_view@1.0.0": {
                    "dependency": "library_fixture.loan_queue@1.0.0",
                    "permission": "library_fixture.loan_queue_view.invoke",
                },
            },
            "definitions": {
                "queue.reviewable@1.0.0": _interface(),
                f"{BR_ID}@1.0.0": _object("library_fixture.reservation_catalog", INTERFACE_FIELDS),
                "library_fixture.shape_only_reservation@1.0.0": _object(
                    "library_fixture.reservation_catalog", INTERFACE_FIELDS
                ),
                f"{ILL_ID}@1.0.0": _object("library_fixture.loan_catalog", INTERFACE_FIELDS),
                "library_fixture.loan_queue@1.0.0": _composition(
                    "library_fixture.api",
                    (f"{BR_ID}@1.0.0", f"{ILL_ID}@1.0.0"),
                ),
                "library_fixture.loan_queue_view@1.0.0": _view(
                    "library_fixture.api",
                    "library_fixture.loan_queue@1.0.0",
                    "library_fixture.loan_queue_view.invoke",
                ),
            },
        },
    },
    "extended": {
        "procurement_finance": {
            "compositions": {
                "finance_fixture.review_queue@1.1.0": (
                    f"{PO_ID}@1.1.0",
                    f"{EX_ID}@1.0.0",
                ),
                "finance_fixture.review_queue@2.0.0": (
                    f"{PO_ID}@1.1.0",
                    f"{EX_ID}@1.0.0",
                    f"{SI_ID}@1.0.0",
                ),
            },
            "functions": {
                "finance_fixture.review_queue_view@1.1.0": {
                    "dependency": "finance_fixture.review_queue@1.1.0",
                    "permission": "finance_fixture.review_queue_view.invoke",
                },
                "finance_fixture.review_queue_view@2.0.0": {
                    "dependency": "finance_fixture.review_queue@2.0.0",
                    "permission": "finance_fixture.review_queue_view.invoke",
                },
            },
            "definitions": {
                "queue.reviewable@1.0.0": _interface(),
                f"{PO_ID}@1.1.0": _object(
                    "procurement_fixture.catalog", (*INTERFACE_FIELDS, REVIEW_NOTE_FIELD)
                ),
                "procurement_fixture.shape_only_purchase@1.0.0": _object(
                    "procurement_fixture.catalog", INTERFACE_FIELDS
                ),
                f"{EX_ID}@1.0.0": _object("finance_fixture.catalog", INTERFACE_FIELDS),
                f"{SI_ID}@1.0.0": _object("finance_fixture.invoice_catalog", INTERFACE_FIELDS),
                "finance_fixture.review_queue@1.1.0": _composition(
                    "finance_fixture.api",
                    (f"{PO_ID}@1.1.0", f"{EX_ID}@1.0.0"),
                ),
                "finance_fixture.review_queue@2.0.0": _composition(
                    "finance_fixture.api",
                    (f"{PO_ID}@1.1.0", f"{EX_ID}@1.0.0", f"{SI_ID}@1.0.0"),
                ),
                "finance_fixture.review_queue_view@1.1.0": _view(
                    "finance_fixture.api",
                    "finance_fixture.review_queue@1.1.0",
                    "finance_fixture.review_queue_view.invoke",
                ),
                "finance_fixture.review_queue_view@2.0.0": _view(
                    "finance_fixture.api",
                    "finance_fixture.review_queue@2.0.0",
                    "finance_fixture.review_queue_view.invoke",
                ),
            },
        },
        "library": {
            "compositions": {
                "library_fixture.loan_queue@1.1.0": (
                    f"{BR_ID}@1.1.0",
                    f"{ILL_ID}@1.0.0",
                ),
                "library_fixture.loan_queue@2.0.0": (
                    f"{BR_ID}@1.1.0",
                    f"{ILL_ID}@1.0.0",
                    f"{BAR_ID}@1.0.0",
                ),
            },
            "functions": {
                "library_fixture.loan_queue_view@1.1.0": {
                    "dependency": "library_fixture.loan_queue@1.1.0",
                    "permission": "library_fixture.loan_queue_view.invoke",
                },
                "library_fixture.loan_queue_view@2.0.0": {
                    "dependency": "library_fixture.loan_queue@2.0.0",
                    "permission": "library_fixture.loan_queue_view.invoke",
                },
            },
            "definitions": {
                "queue.reviewable@1.0.0": _interface(),
                f"{BR_ID}@1.1.0": _object(
                    "library_fixture.reservation_catalog", (*INTERFACE_FIELDS, HOLD_NOTE_FIELD)
                ),
                "library_fixture.shape_only_reservation@1.0.0": _object(
                    "library_fixture.reservation_catalog", INTERFACE_FIELDS
                ),
                f"{ILL_ID}@1.0.0": _object("library_fixture.loan_catalog", INTERFACE_FIELDS),
                f"{BAR_ID}@1.0.0": _object("library_fixture.acquisition_catalog", INTERFACE_FIELDS),
                "library_fixture.loan_queue@1.1.0": _composition(
                    "library_fixture.api",
                    (f"{BR_ID}@1.1.0", f"{ILL_ID}@1.0.0"),
                ),
                "library_fixture.loan_queue@2.0.0": _composition(
                    "library_fixture.api",
                    (f"{BR_ID}@1.1.0", f"{ILL_ID}@1.0.0", f"{BAR_ID}@1.0.0"),
                ),
                "library_fixture.loan_queue_view@1.1.0": _view(
                    "library_fixture.api",
                    "library_fixture.loan_queue@1.1.0",
                    "library_fixture.loan_queue_view.invoke",
                ),
                "library_fixture.loan_queue_view@2.0.0": _view(
                    "library_fixture.api",
                    "library_fixture.loan_queue@2.0.0",
                    "library_fixture.loan_queue_view.invoke",
                ),
            },
        },
    },
}


def _binding(
    table: str,
    status: str,
    submitted_at: str,
    key: str,
    revision: str,
    tenant: str,
    scope: str,
    extra: dict[str, str] | None = None,
) -> dict[str, object]:
    return {
        "table": table,
        "status": status,
        "submitted_at": submitted_at,
        "key": key,
        "revision": revision,
        "tenant": tenant,
        "scope": scope,
        "extra": dict(extra or {}),
    }


def _standard(table: str, extra: dict[str, str] | None = None) -> dict[str, object]:
    return _binding(
        table, "status_text", "submitted_at", "id", "revision", "tenant", "scope", extra
    )


def _remap(
    table: str,
    status: str,
    submitted_at: str,
    key: str,
    revision: str,
    tenant: str,
    scope: str,
    extra: dict[str, str] | None = None,
) -> dict[str, object]:
    return _binding(table, status, submitted_at, key, revision, tenant, scope, extra)


_PO_STANDARD = _standard("fixture_purchase_order")
_PO_REMAP = _remap(
    "po_entry_v2",
    "po_state_code",
    "po_submitted_utc",
    "entry_id",
    "entry_revision",
    "tenant_code",
    "scope_code",
)
_EX_STANDARD = _standard("fixture_expense_request")
_EX_REMAP = _remap(
    "ex_entry_v2",
    "ex_status_code",
    "ex_created_utc",
    "entry_id",
    "entry_revision",
    "tenant_code",
    "scope_code",
)
_BR_STANDARD = _standard("fixture_book_reservation")
_BR_REMAP = _remap(
    "reservation_record_v2",
    "res_state_code",
    "res_created_utc",
    "record_no",
    "record_version",
    "tenant_id",
    "scope_id",
)
_ILL_STANDARD = _standard("fixture_interlibrary_loan")
_ILL_REMAP = _remap(
    "loan_record_v2",
    "loan_state_code",
    "loan_submitted_utc",
    "record_no",
    "record_version",
    "tenant_id",
    "scope_id",
)


def _with_extra(binding: dict[str, object], extra: dict[str, str]) -> dict[str, object]:
    merged = dict(binding)
    merged["extra"] = {**_extra_of(binding), **extra}
    return merged


def _extra_of(binding: dict[str, object]) -> dict[str, str]:
    return cast(dict[str, str], binding["extra"])


BINDINGS: dict[str, dict[str, dict[str, dict[str, dict[str, object]]]]] = {
    "baseline": {
        "procurement_finance": {
            "standard": {
                PO_ID: _PO_STANDARD,
                EX_ID: _EX_STANDARD,
            },
            "field_remap": {
                PO_ID: _PO_REMAP,
                EX_ID: _EX_REMAP,
            },
        },
        "library": {
            "standard": {
                BR_ID: _BR_STANDARD,
                ILL_ID: _ILL_STANDARD,
            },
            "field_remap": {
                BR_ID: _BR_REMAP,
                ILL_ID: _ILL_REMAP,
            },
        },
    },
    "extended": {
        "procurement_finance": {
            "standard": {
                PO_ID: _with_extra(_PO_STANDARD, {"review_note": "review_note"}),
                EX_ID: _EX_STANDARD,
                SI_ID: _standard("fixture_supplier_invoice"),
            },
            "field_remap": {
                PO_ID: _with_extra(_PO_REMAP, {"review_note": "po_review_note"}),
                EX_ID: _EX_REMAP,
                SI_ID: _remap(
                    "supplier_invoice_v2",
                    "si_state_code",
                    "si_submitted_utc",
                    "invoice_id",
                    "invoice_revision",
                    "tenant_code",
                    "scope_code",
                ),
            },
        },
        "library": {
            "standard": {
                BR_ID: _with_extra(_BR_STANDARD, {"hold_note": "hold_note"}),
                ILL_ID: _ILL_STANDARD,
                BAR_ID: _standard("fixture_book_acquisition_request"),
            },
            "field_remap": {
                BR_ID: _with_extra(_BR_REMAP, {"hold_note": "res_hold_note"}),
                ILL_ID: _ILL_REMAP,
                BAR_ID: _remap(
                    "acquisition_record_v2",
                    "acq_state_code",
                    "acq_submitted_utc",
                    "request_id",
                    "request_revision",
                    "tenant_code",
                    "scope_code",
                ),
            },
        },
    },
}


__all__ = [
    "BINDINGS",
    "EXPECTED",
    "HOLD_NOTE_FIELD",
    "QUERY_SHAPE",
    "RETAINED_DEFINITIONS",
    "REVIEW_NOTE_FIELD",
]
