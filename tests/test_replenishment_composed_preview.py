"""Composed replenishment preview: planned create plus an effect outline.

The coordinating root declares a submission effect, so its preview runs
the same planning core as a separate invoke of the same inputs and
returns the child's planned create together with the intended effect as
an outline only: the effect type (its logical destination) and the
visible payload part, excluding the effect's dedup field. The outline
carries no transaction, outbox intent, receipt or delivery token and
promises no delivery — no order row, ledger entry or outbox intent
appears, and the file digest is unchanged. A separate invoke with the
same request key then commits the trio, and its intent document matches
the outline on every visible field. Denials — a missing child
permission, a business rejection, or an outbox binding that does not
suit the declared effect — carry no plan and no outline. An independent
read-only observer sees orders, ledger and outbox before and after.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from codology.actions.planning import PlannedEffect, preview_result
from codology.actions.ports import Assignment, GuardedCreate, GuardedWrite
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PURCHASE_ORDER_SUBMISSION,
)
from examples.replenishment.binding import SCOPE, TENANT
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.runtime import (
    _ReadOnlyOrderProvider,  # pyright: ignore[reportPrivateUsage]
    place_composed_order,
    preview_composed_order,
)
from tests.test_replenishment_parent_child_bind import (
    _observed,  # pyright: ignore[reportPrivateUsage]
    _parameters,  # pyright: ignore[reportPrivateUsage]
    _principal,  # pyright: ignore[reportPrivateUsage]
    _setup,  # pyright: ignore[reportPrivateUsage]
)

_REQUEST_KEY = "composed-preview-1"
_PRODUCT_ID = "product-1"
_VISIBLE_PAYLOAD = {
    "product_id": _PRODUCT_ID,
    "warehouse_id": "warehouse-1",
    "supplier_id": "supplier-1",
    "quantity": 7,
    "request_key": _REQUEST_KEY,
}

AuthorizePlan = Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]


def _journey_database(tmp_path: Path) -> Path:
    return create_fixture_database(tmp_path / "composed-preview.sqlite3")


def _digest(database: Path) -> str:
    return hashlib.sha256(database.read_bytes()).hexdigest()


def _outbox_rows(database: Path) -> tuple[tuple[object, ...], ...]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        return tuple(
            connection.execute("SELECT id, dedup_id, payload, status FROM outbox").fetchall()
        )


def _fields(assignments: tuple[Assignment, ...]) -> dict[str, object]:
    return {assignment.column: assignment.value for assignment in assignments}


def _recorder() -> tuple[
    list[tuple[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]]], AuthorizePlan
]:
    seen: list[tuple[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]]] = []

    def record_plan(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        seen.append((writes, creates))

    return seen, record_plan


def test_composed_preview_outlines_create_and_effect_then_invoke_matches_it(
    tmp_path: Path,
) -> None:
    database = _journey_database(tmp_path)
    before = _observed(database)
    digest_before = _digest(database)
    seen, record_plan = _recorder()

    result = preview_composed_order(database, _REQUEST_KEY, authorize_plan=record_plan)
    preview_repr = repr(result)

    assert result.kind == "planned"
    assert result.would_create
    assert result.detail is None
    assert result.writes == ()
    assert result.children == (CREATE_PURCHASE_ORDER,)
    assert len(result.creates) == 1
    # The plan authority judged the one pinned child create exactly once,
    # and the planned create carries the same business values a commit
    # of these inputs would insert.
    assert len(seen) == 1
    seen_writes, seen_creates = seen[0]
    assert seen_writes == () and len(seen_creates) == 1
    assert (
        _fields(seen_creates[0].values)
        == _fields(result.creates[0].values)
        == {
            "product_id": _PRODUCT_ID,
            "warehouse_id": "warehouse-1",
            "supplier_id": "supplier-1",
            "quantity": 7,
            "request_key": _REQUEST_KEY,
        }
    )
    # The effect outline names the declared type — the logical
    # destination an invoke would enqueue to — and the visible payload
    # part. The dedup field is the identity only a commit can mint, so
    # it is not part of the outline.
    assert len(result.effects) == 1
    outline = result.effects[0]
    assert isinstance(outline, PlannedEffect)
    assert outline.effect == PURCHASE_ORDER_SUBMISSION
    assert _fields(outline.payload) == _VISIBLE_PAYLOAD
    assert "local_order_key" not in preview_repr
    # Nothing durable changed: no row, no ledger claim, no intent that a
    # relay could ever reach, and the file itself is untouched.
    assert _observed(database) == before == ((), ())
    assert _outbox_rows(database) == ()
    assert _digest(database) == digest_before

    # A separate invoke with the same key commits the trio; the intent
    # it writes matches the preview outline on every visible field,
    # while the token-bearing fields (execution, dedup, committed local
    # order identity) exist only in the committed document.
    report = place_composed_order(database, _REQUEST_KEY)

    assert (report.product_id, report.quantity, report.request_key) == (
        _PRODUCT_ID,
        7,
        _REQUEST_KEY,
    )
    orders, ledger = _observed(database)
    assert orders == (
        (TENANT, SCOPE, _PRODUCT_ID, "warehouse-1", "supplier-1", 7, _REQUEST_KEY, 1),
    )
    assert len(ledger) == 1
    assert ledger[0][2] == PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity
    outbox = _outbox_rows(database)
    assert len(outbox) == 1
    intent_id, dedup_id, raw_document, intent_status = outbox[0]
    document = cast(dict[str, object], json.loads(cast(str, raw_document)))
    execution_id = document["execution_id"]
    assert intent_status == "PENDING"
    assert intent_id == f"{execution_id}:{PURCHASE_ORDER_SUBMISSION.identity}"
    assert document["effect"] == {
        "identity": PURCHASE_ORDER_SUBMISSION.identity,
        "version": PURCHASE_ORDER_SUBMISSION.version,
    }
    payload = cast(dict[str, object], document["payload"])
    assert payload["local_order_key"] == report.order_id
    assert {name: payload[name] for name in _VISIBLE_PAYLOAD} == _VISIBLE_PAYLOAD
    assert str(dedup_id) not in preview_repr
    assert str(execution_id) not in preview_repr
    assert report.order_id not in preview_repr


def test_composed_preview_denied_without_child_permission_and_no_outline(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path)
    before = _observed(database)
    seen, record_plan = _recorder()

    result = preview_result(
        linked=wiring.linked,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        bound=wiring.bound,
        provider=_ReadOnlyOrderProvider(wiring.provider),
        principal=_principal(context, child_permission=False),
        grants=context.grants,
        parameters=_parameters(context),
        authorize_plan=record_plan,
    )

    assert result.kind == "denied"
    assert result.creates == () and result.writes == () and result.children == ()
    assert result.effects == ()
    assert not result.would_create
    assert _PRODUCT_ID not in repr(result)
    # The child dispatch refused before the plan authority was consulted.
    assert seen == []
    assert _observed(database) == before
    assert _outbox_rows(database) == ()


def test_composed_preview_denied_when_outbox_binding_does_not_suit_the_effect(
    tmp_path: Path,
) -> None:
    database, context, wiring = _setup(tmp_path)
    before = _observed(database)
    seen, record_plan = _recorder()
    # A bound handed to preview without the effect's outbox binding:
    # bind-time checks refuse such a deployment, and preview must fail
    # closed the same way instead of outlining an effect nothing could
    # publish.
    unsuitable = replace(wiring.bound, effects=())

    result = preview_result(
        linked=wiring.linked,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        bound=unsuitable,
        provider=_ReadOnlyOrderProvider(wiring.provider),
        principal=_principal(context),
        grants=context.grants,
        parameters=_parameters(context),
        authorize_plan=record_plan,
    )

    assert result.kind == "denied"
    assert result.detail == "the declared effect integration is not bound for this preview."
    assert result.creates == () and result.writes == () and result.children == ()
    assert result.effects == ()
    assert _PRODUCT_ID not in repr(result)
    assert seen == []
    assert _observed(database) == before
    assert _outbox_rows(database) == ()


@pytest.mark.parametrize(
    ("quantity", "detail"),
    [(0, "quantity_must_be_positive"), (5, "proposal_quantity_stale")],
)
def test_composed_preview_rejected_without_plan_or_effect_outline(
    tmp_path: Path, quantity: int, detail: str
) -> None:
    database, context, wiring = _setup(tmp_path)
    before = _observed(database)
    seen, record_plan = _recorder()

    result = preview_result(
        linked=wiring.linked,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        bound=wiring.bound,
        provider=_ReadOnlyOrderProvider(wiring.provider),
        principal=_principal(context),
        grants=context.grants,
        parameters=_parameters(context, quantity=quantity),
        authorize_plan=record_plan,
    )

    assert result.kind == "rejected"
    assert result.detail == detail
    assert result.creates == () and result.writes == () and result.children == ()
    assert result.effects == ()
    assert seen == []
    assert _observed(database) == before
    assert _outbox_rows(database) == ()


@pytest.mark.parametrize("request_key", ["", "   "])
def test_composed_preview_rejects_empty_request_key(tmp_path: Path, request_key: str) -> None:
    database = _journey_database(tmp_path)

    with pytest.raises(ValueError, match="request_key must be a non-empty string"):
        preview_composed_order(database, request_key)

    assert _observed(database) == ((), ())
    assert _outbox_rows(database) == ()
