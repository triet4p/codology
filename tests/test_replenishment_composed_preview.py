"""Composed replenishment preview: the root preview gathers the child's create.

The composed preview goes through the coordinating root under the same
checked delegation and live child permission an invoke dispatches with,
so the child's planned create appears in the root preview — judged by the
plan authority exactly once — while a child, delegation or plan refusal
returns a typed outcome carrying no child's plan. The preview planner
receives only the read port: no order row, no ledger entry and no file
change appears, and the same request key still commits the predicted
mutation through a separate composed invoke afterwards. An independent
read-only observer sees orders and ledger before and after every case.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest

from codology import bind_action, snapshot
from codology.actions.planning import preview_result
from codology.actions.ports import GuardedCreate, GuardedWrite
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    link_order_model,
)
from examples.replenishment.binding import SCOPE, TENANT
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import PURCHASE_ORDER
from examples.replenishment.runtime import (
    _guarded_shortage,  # pyright: ignore[reportPrivateUsage]
    _ReadOnlyOrderProvider,  # pyright: ignore[reportPrivateUsage]
    create_composed_order_context,
    place_composed_order,
    preview_composed_order,
)
from tests.test_replenishment_parent_child_bind import (
    _deployment,  # pyright: ignore[reportPrivateUsage]
    _observed,  # pyright: ignore[reportPrivateUsage]
    _parameters,  # pyright: ignore[reportPrivateUsage]
    _principal,  # pyright: ignore[reportPrivateUsage]
    _setup,  # pyright: ignore[reportPrivateUsage]
)

_REQUEST_KEY = "composed-preview-1"
_PRODUCT_ID = "product-1"
_PRODUCT_WHERE = "tenant = 'lab' AND id = 'product-1'"

AuthorizePlan = Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]


def _journey_database(tmp_path: Path) -> Path:
    return create_fixture_database(tmp_path / "composed-preview.sqlite3")


def _digest(database: Path) -> str:
    return hashlib.sha256(database.read_bytes()).hexdigest()


def _assert_child_create(create: GuardedCreate) -> dict[str, object]:
    assert create.resource == PURCHASE_ORDER.identity
    assert (create.tenant, create.scopes) == (TENANT, (SCOPE,))
    values = {assignment.column: assignment.value for assignment in create.values}
    assert values == {
        "product_id": _PRODUCT_ID,
        "warehouse_id": "warehouse-1",
        "supplier_id": "supplier-1",
        "quantity": 7,
        "request_key": _REQUEST_KEY,
    }
    return values


def test_composed_preview_plans_child_create_then_invoke_commits_it(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    before = _observed(database)
    digest_before = _digest(database)
    seen: list[tuple[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]]] = []
    observed_at_authorize: list[tuple[tuple[object, ...], ...]] = []

    def allow_and_record(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        seen.append((writes, creates))
        observed_at_authorize.append(_observed(database)[0])

    result = preview_composed_order(database, _REQUEST_KEY, authorize_plan=allow_and_record)

    assert result.kind == "planned"
    assert result.would_create
    assert result.detail is None
    assert result.writes == ()
    assert result.children == (CREATE_PURCHASE_ORDER,)
    assert len(result.creates) == 1
    planned = result.creates[0]
    assert planned.resource == PURCHASE_ORDER.identity
    planned_values = {assignment.column: assignment.value for assignment in planned.values}
    assert planned_values == {
        "product_id": _PRODUCT_ID,
        "warehouse_id": "warehouse-1",
        "supplier_id": "supplier-1",
        "quantity": 7,
        "request_key": _REQUEST_KEY,
    }
    # The plan authority judges the child's create pin once — a preview has
    # no staging or commit recheck — and nothing is durable while it judges.
    assert len(seen) == 1
    writes, creates = seen[0]
    assert writes == ()
    assert len(creates) == 1
    assert _assert_child_create(creates[0]) == planned_values
    assert observed_at_authorize == [()]
    # No row, no ledger, no file change and no committed identity: the
    # preview is consumer data only and grants the caller nothing.
    assert _observed(database) == before == ((), ())
    assert _digest(database) == digest_before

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


def test_composed_preview_plan_denial_hides_child_plan_and_claims_nothing(
    tmp_path: Path,
) -> None:
    database = _journey_database(tmp_path)
    before = _observed(database)
    seen: list[tuple[GuardedCreate, ...]] = []

    def deny_child_create(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        seen.append(creates)
        raise PermissionError("child plan detail that must not surface")

    result = preview_composed_order(database, _REQUEST_KEY, authorize_plan=deny_child_create)

    assert result.kind == "denied"
    assert result.detail == "the plan authority refused this plan."
    assert result.creates == () and result.writes == () and result.children == ()
    assert not result.would_create
    assert _PRODUCT_ID not in repr(result)
    assert "must not surface" not in repr(result)
    assert len(seen) == 1
    assert len(seen[0]) == 1
    _assert_child_create(seen[0][0])
    assert _observed(database) == before == ((), ())

    # The refused preview claimed nothing and granted nothing: the same key
    # still commits through the separate invoke.
    report = place_composed_order(database, _REQUEST_KEY)
    assert report.quantity == 7
    orders, ledger = _observed(database)
    assert len(orders) == 1
    assert len(ledger) == 1


def test_composed_preview_without_child_permission_reveals_no_plan(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path)
    before = _observed(database)
    seen: list[tuple[GuardedCreate, ...]] = []

    def record_plan(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        seen.append(creates)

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

    # The dispatch authority refuses before any plan exists to judge or leak.
    assert result.kind == "denied"
    assert result.detail == "the requester has no live delegated permission for this call."
    assert result.creates == () and result.writes == () and result.children == ()
    assert _PRODUCT_ID not in repr(result)
    assert seen == []
    assert _observed(database) == before


def test_composed_preview_without_delegation_reveals_no_plan(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path)
    before = _observed(database)
    bound = bind_action(
        snapshot(link_order_model()),
        _deployment(delegations=()),
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    )

    result = preview_result(
        linked=wiring.linked,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        bound=bound,
        provider=_ReadOnlyOrderProvider(wiring.provider),
        principal=_principal(context),
        grants=context.grants,
        parameters=_parameters(context),
    )

    assert result.kind == "denied"
    assert result.detail == "the call has no checked delegation grant."
    assert result.creates == () and result.writes == () and result.children == ()
    assert _PRODUCT_ID not in repr(result)
    assert _observed(database) == before


@pytest.mark.parametrize(
    ("quantity", "detail"),
    [(0, "quantity_must_be_positive"), (5, "proposal_quantity_stale")],
)
def test_composed_preview_rejected_proposal_carries_no_plan(
    tmp_path: Path, quantity: int, detail: str
) -> None:
    database, context, wiring = _setup(tmp_path)
    before = _observed(database)
    seen: list[tuple[GuardedCreate, ...]] = []

    def record_plan(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        seen.append(creates)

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
    assert seen == []
    assert _observed(database) == before


def test_composed_preview_stale_world_carries_no_plan(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    context, _report, product_ref, warehouse_ref, supplier_ref, proposal = _guarded_shortage(
        database, create_composed_order_context(database)
    )
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(f"UPDATE products SET version = version + 1 WHERE {_PRODUCT_WHERE}")
        connection.commit()
    before = _observed(database)

    result = preview_result(
        linked=context.wiring.linked,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        bound=context.wiring.bound,
        provider=_ReadOnlyOrderProvider(context.wiring.provider),
        principal=context.principal,
        grants=context.grants,
        parameters={
            "product": product_ref,
            "warehouse": warehouse_ref,
            "supplier": supplier_ref,
            "quantity": proposal.quantity,
            "reason": proposal.reason,
            "request_key": _REQUEST_KEY,
        },
    )

    assert result.kind == "stale"
    assert result.detail == "the resolved world changed during planning; re-read and recompute."
    assert result.creates == () and result.writes == () and result.children == ()
    assert _PRODUCT_ID not in repr(result)
    assert _observed(database) == before == ((), ())
