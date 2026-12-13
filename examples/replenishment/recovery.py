"""Recovery dispositions for a composed order attempt at the local commit boundary.

An invoke outcome is not yet a durable fact: the caller may learn that the
engine committed, that it refused before any commit, that the provider
confirmed no commit was attempted, or that the commit acknowledgement was
lost after the transaction may already have landed. This module keeps those
dispositions separate and never collapses them into an early success.

``disposition_for_attempt`` classifies the outcome the engine already
returned. Only ``UNKNOWN`` without the provider's ``NOT_COMMITTED`` reason
is ambiguous, and only reconciliation against the scoped ledger can resolve
it. ``reconcile_composed_order`` performs that reconciliation from a fresh
context over the same file (the state a restarted process sees): it
recomputes the guarded intent from the current rows, looks the original
request key up under the exact tenant, principal and action scope, and
presents a committed report only when the stored intent fingerprint, the
stored execution, the order row and the one submission intent all agree.
A missing record is ``UNKNOWN``, never a claimed rollback: absence under
one scope proves nothing about another, and a new request key is never
minted here as a retry. A stored record under the same key whose intent
no longer matches is an ``INTENT_CONFLICT``, reported without an order.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from codology.actions.ledger import EXECUTION_READ_PERMISSION, intent_fingerprint
from codology.actions.results import ActionResult, reconcile
from codology.read.query import Principal
from examples.replenishment.action import (
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PURCHASE_ORDER_SUBMISSION,
)
from examples.replenishment.model import PURCHASE_ORDER, PurchaseOrder
from examples.replenishment.order_context import create_composed_order_context
from examples.replenishment.runtime import (
    OrderReport,
    _guarded_shortage,  # pyright: ignore[reportPrivateUsage]
)

RecoveryState = Literal[
    "COMMITTED",
    "CONFIRMED_NOT_COMMITTED",
    "REFUSED",
    "UNKNOWN",
    "INTENT_CONFLICT",
]

_NOT_COMMITTED_REASON = "NOT_COMMITTED"
_KEY_MISUSE_REASON = "KEY_MISUSE"


@dataclass(frozen=True, slots=True)
class AttemptDisposition:
    """What one returned invoke outcome may, and may not, be taken to mean."""

    state: RecoveryState
    code: str
    reason: str | None
    request_key: str | None


@dataclass(frozen=True, slots=True)
class ComposedOrderRecovery:
    """The reconciled disposition of one composed attempt under its original key.

    ``report`` is present only for ``COMMITTED``, and only after the scoped
    ledger record, the order row and the submission intent were all read
    back and found to agree. Every other state carries no order identity.
    """

    state: RecoveryState
    request_key: str
    report: OrderReport | None
    detail: str


def disposition_for_attempt(result: ActionResult) -> AttemptDisposition:
    """Classify a returned outcome without inventing a durable fact.

    ``COMMITTED`` is the only state that may present an order. An
    ``UNKNOWN`` carrying the provider's ``NOT_COMMITTED`` reason is
    confirmed to have committed nothing, so the same key and intent may be
    retried explicitly. Any other ``UNKNOWN`` stays ambiguous until the
    scoped ledger is reconciled. A refusal is confirmed to have committed
    nothing from this attempt, except that a key-misuse refusal means the
    key already belongs to a different intent.
    """
    attempt = result.attempt
    if attempt.code == "COMMITTED" and result.execution is not None:
        state: RecoveryState = "COMMITTED"
    elif attempt.code == "UNKNOWN":
        state = "CONFIRMED_NOT_COMMITTED" if attempt.reason == _NOT_COMMITTED_REASON else "UNKNOWN"
    elif attempt.reason == _KEY_MISUSE_REASON:
        state = "INTENT_CONFLICT"
    elif attempt.code == "COMMITTED":
        # A committed code with no execution must never render as success.
        state = "UNKNOWN"
    else:
        state = "REFUSED"
    return AttemptDisposition(state, attempt.code, attempt.reason, attempt.request_key)


def _intent_agrees(database: Path, execution_id: str, order_id: str, request_key: str) -> bool:
    """Whether the one submission intent on file names this execution and order."""
    intent_id = f"{execution_id}:{PURCHASE_ORDER_SUBMISSION.identity}"
    try:
        with closing(
            sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
        ) as connection:
            row = connection.execute(
                "SELECT payload FROM outbox WHERE id = ?", (intent_id,)
            ).fetchone()
    except sqlite3.Error:
        return False
    if row is None:
        return False
    try:
        document = cast(dict[str, object], json.loads(cast(str, row[0])))
    except (TypeError, ValueError):
        return False
    action_value = document.get("action")
    payload_value = document.get("payload")
    dedup_id = document.get("dedup_id")
    if not isinstance(action_value, dict) or not isinstance(payload_value, dict):
        return False
    action = cast(dict[str, object], action_value)
    payload = cast(dict[str, object], payload_value)
    return (
        document.get("execution_id") == execution_id
        and action.get("identity") == PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity
        and action.get("version") == PLACE_PURCHASE_ORDER_FROM_PROPOSAL.version
        and isinstance(dedup_id, str)
        and bool(dedup_id)
        and payload.get("local_order_key") == order_id
        and payload.get("request_key") == request_key
        and payload.get("product_id") is not None
        and payload.get("quantity") is not None
    )


def reconcile_composed_order(database: Path, request_key: str) -> ComposedOrderRecovery:
    """Reconcile one composed attempt under its original key and scope.

    A fresh composed context is assembled over the file, so this is the
    lookup a restarted process can perform: no in-memory outcome from the
    failed attempt is trusted. The guarded intent is recomputed from the
    current rows exactly as the committing invoke computed it, and the
    stored record must match its fingerprint before anything is presented
    as committed. Raises ``ValueError`` for a blank key and ``LookupError``
    when no proposal can be re-read to recompute the intent.
    """
    if not request_key.strip():
        raise ValueError("request_key must be a non-empty string.")
    target = Path(database)
    context, _product, product_ref, warehouse_ref, supplier_ref, guarded = _guarded_shortage(
        target, create_composed_order_context(target)
    )
    expected_fingerprint = intent_fingerprint(
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        {
            "product": product_ref,
            "warehouse": warehouse_ref,
            "supplier": supplier_ref,
            "quantity": guarded.quantity,
            "reason": guarded.reason,
            "request_key": request_key,
        },
    )
    principal = Principal(
        context.principal.identity,
        context.principal.tenant,
        frozenset({*context.principal.permissions, EXECUTION_READ_PERMISSION}),
    )
    result = reconcile(
        provider=context.wiring.provider,
        principal=principal,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        request_key=request_key,
    )
    if result.attempt.code == "UNKNOWN" or result.execution is None:
        if result.attempt.code == "DENIED" and result.attempt.reason == _KEY_MISUSE_REASON:
            return ComposedOrderRecovery(
                "INTENT_CONFLICT",
                request_key,
                None,
                "the stored record under this key does not match the recomputed intent.",
            )
        return ComposedOrderRecovery(
            "UNKNOWN",
            request_key,
            None,
            "no authoritative record was found under this tenant, principal, action "
            "and key; neither a commit nor a rollback is claimed. Reconcile or retry "
            "only with this same key and intent.",
        )
    if result.attempt.code != "COMMITTED":
        return ComposedOrderRecovery(
            "UNKNOWN",
            request_key,
            None,
            f"the stored record reports {result.attempt.code}, not a committed order.",
        )
    if result.attempt.intent_fingerprint != expected_fingerprint:
        return ComposedOrderRecovery(
            "INTENT_CONFLICT",
            request_key,
            None,
            "the request key is stored with a different intent; no order is "
            "presented and no new key is minted to bypass it.",
        )
    created = [
        change.key
        for change in result.execution.committed
        if change.resource == PURCHASE_ORDER.identity
    ]
    if len(created) != 1:
        return ComposedOrderRecovery(
            "UNKNOWN",
            request_key,
            None,
            "the stored execution does not name exactly one purchase order.",
        )
    order_id = created[0]
    try:
        context.read_row(PURCHASE_ORDER, PurchaseOrder, order_id)
    except LookupError:
        return ComposedOrderRecovery(
            "UNKNOWN",
            request_key,
            None,
            "the stored execution names an order that cannot be read back under "
            "this context's grants.",
        )
    if not _intent_agrees(target, result.execution.execution_id, order_id, request_key):
        return ComposedOrderRecovery(
            "UNKNOWN",
            request_key,
            None,
            "the submission intent on file does not agree with the stored execution.",
        )
    return ComposedOrderRecovery(
        "COMMITTED",
        request_key,
        OrderReport(
            order_id=order_id,
            request_key=request_key,
            product_id=guarded.product.id,
            quantity=guarded.quantity,
        ),
        "the scoped ledger, the order row and the one submission intent agree.",
    )


__all__ = [
    "AttemptDisposition",
    "ComposedOrderRecovery",
    "RecoveryState",
    "disposition_for_attempt",
    "reconcile_composed_order",
]
