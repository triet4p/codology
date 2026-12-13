"""Composed root guard: every input behind the proposal is held to commit.

The runtime journey selects a product, re-reads it under the order grants
and decides the shortage from the derived available stock, reservation
included. The coordinating root then rechecks that proposal against the
rows the engine resolved — quantity, stock inputs and both link
destinations — and the child's freshness guards pin the resolved rows
inside the committing transaction. Changing the reservation, the target,
the stock on hand or a link destination after planning therefore refuses
the attempt instead of committing the stale quantity or destination, an
invalid reservation refuses before invoke, and a provider whose unit
cannot verify guards refuses the commit. An independent read-only
observer sees orders and ledger before and after every case.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from codology.actions.binding import SessionPlan
from codology.actions.ports import GuardedCreate, GuardedWrite
from codology.actions.results import ActionResult
from codology.adapters.sqlite.provider import SQLiteProvider
from examples.replenishment.binding import SCOPE, TENANT
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.runtime import (
    _guarded_shortage,  # pyright: ignore[reportPrivateUsage]
    create_composed_order_context,
    invoke_composed_order,
    place_composed_order,
)
from tests.test_replenishment_parent_child_bind import _observed  # pyright: ignore[reportPrivateUsage]

_REQUEST_KEY = "guarded-attempt-1"
_PRODUCT_WHERE = "tenant = 'lab' AND id = 'product-1'"

AuthorizePlan = Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]


def _journey_database(tmp_path: Path) -> Path:
    return create_fixture_database(tmp_path / "guarded-journey.sqlite3")


def _mutate(database: Path, *statements: str) -> None:
    """Land an independent writer's change on the fixture file."""
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        for statement in statements:
            connection.execute(statement)
        connection.commit()


def _planned_attempt(
    database: Path, *mutations: str, quantity: int | None = None
) -> tuple[ActionResult, list[tuple[GuardedCreate, ...]]]:
    """Plan the composed proposal, mutate, then invoke the root with it.

    The snapshot (refs and decided quantity) is taken through the same
    guarded re-read the journey uses; the mutations then land as an
    independent writer's change after planning and before the invoke
    resolves the refs. Returns the invoke result and the creates the
    host plan judgment saw (empty when the root refused during planning).
    """
    context, _report, product_ref, warehouse_ref, supplier_ref, proposal = _guarded_shortage(
        database, create_composed_order_context(database)
    )
    if mutations:
        _mutate(database, *mutations)
    seen: list[tuple[GuardedCreate, ...]] = []

    def record_plan(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        seen.append(creates)

    result = invoke_composed_order(
        context,
        product=product_ref,
        warehouse=warehouse_ref,
        supplier=supplier_ref,
        quantity=proposal.quantity if quantity is None else quantity,
        reason=proposal.reason,
        request_key=_REQUEST_KEY,
        authorize_plan=record_plan,
    )
    return result, seen


def test_reservation_governs_quantity_committed_by_composed_journey(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    _mutate(database, f"UPDATE products SET reserved_stock = 1 WHERE {_PRODUCT_WHERE}")

    report = place_composed_order(database, _REQUEST_KEY)

    # Available stock is 3 - 1 = 2 against a target of 10, so the order
    # carries 8, not the 7 an on-hand-only decision would have proposed.
    assert report.quantity == 8
    orders, ledger = _observed(database)
    assert orders == (
        (TENANT, SCOPE, "product-1", "warehouse-1", "supplier-1", 8, _REQUEST_KEY, 1),
    )
    assert len(ledger) == 1


def test_invalid_reservation_refuses_before_any_invoke(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    _mutate(database, f"UPDATE products SET reserved_stock = 99 WHERE {_PRODUCT_WHERE}")
    before = _observed(database)

    with pytest.raises(ValueError):
        place_composed_order(database, _REQUEST_KEY)

    assert _observed(database) == before


def test_unchanged_planned_proposal_commits_through_root(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)

    result, seen = _planned_attempt(database)

    assert result.attempt.code == "COMMITTED"
    assert len(seen) == 2
    orders, ledger = _observed(database)
    assert orders == (
        (TENANT, SCOPE, "product-1", "warehouse-1", "supplier-1", 7, _REQUEST_KEY, 1),
    )
    assert len(ledger) == 1


@pytest.mark.parametrize(
    "mutation",
    [
        f"UPDATE products SET reserved_stock = 2 WHERE {_PRODUCT_WHERE}",
        f"UPDATE products SET target_stock = 12 WHERE {_PRODUCT_WHERE}",
        f"UPDATE products SET on_hand = 5 WHERE {_PRODUCT_WHERE}",
    ],
)
def test_stock_change_after_planning_refuses_stale_quantity(tmp_path: Path, mutation: str) -> None:
    database = _journey_database(tmp_path)
    before = _observed(database)

    result, seen = _planned_attempt(database, mutation)

    assert result.attempt.code == "REJECTED"
    assert result.attempt.detail == "proposal_quantity_stale"
    assert seen == []
    assert _observed(database) == before


@pytest.mark.parametrize(
    ("setup", "mutation"),
    [
        (
            "INSERT INTO warehouses VALUES ('warehouse-2', 'lab', 'lab', 'North Warehouse', 1)",
            f"UPDATE products SET warehouse_id = 'warehouse-2' WHERE {_PRODUCT_WHERE}",
        ),
        (
            "INSERT INTO suppliers VALUES ('supplier-2', 'lab', 'lab', 'North Supply', 1)",
            f"UPDATE products SET supplier_id = 'supplier-2' WHERE {_PRODUCT_WHERE}",
        ),
    ],
)
def test_link_change_after_planning_refuses_stale_destination(
    tmp_path: Path, setup: str, mutation: str
) -> None:
    database = _journey_database(tmp_path)
    _mutate(database, setup)
    before = _observed(database)

    result, seen = _planned_attempt(database, mutation)

    assert result.attempt.code == "REJECTED"
    assert result.attempt.detail == "proposal_links_changed"
    assert seen == []
    assert _observed(database) == before


def test_revision_change_after_planning_refuses_at_resolve(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    before = _observed(database)

    result, seen = _planned_attempt(
        database,
        f"UPDATE products SET reserved_stock = 2, version = version + 1 WHERE {_PRODUCT_WHERE}",
    )

    assert result.attempt.code == "StalePlan"
    assert seen == []
    assert _observed(database) == before


@pytest.mark.parametrize(
    ("quantity", "detail"),
    [
        (0, "quantity_must_be_positive"),
        (-1, "quantity_must_be_positive"),
        (5, "proposal_quantity_stale"),
    ],
)
def test_invalid_root_quantity_is_refused_before_dispatch(
    tmp_path: Path, quantity: int, detail: str
) -> None:
    database = _journey_database(tmp_path)
    before = _observed(database)

    result, seen = _planned_attempt(database, quantity=quantity)

    assert result.attempt.code == "REJECTED"
    assert result.attempt.detail == detail
    assert seen == []
    assert _observed(database) == before


class _UnguardedUnit:
    """Delegates to the real unit but exposes no guard-check port."""

    check_guard = None

    def __init__(self, inner: object) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


class _UnguardedProvider:
    """Delegates to the real provider but begins units without guard checks."""

    def __init__(self, inner: SQLiteProvider) -> None:
        self._inner = inner

    def begin(self, plan: SessionPlan) -> _UnguardedUnit:
        return _UnguardedUnit(self._inner.begin(plan))

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


def test_provider_without_guard_port_refuses_the_commit(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    before = _observed(database)
    context, _report, product_ref, warehouse_ref, supplier_ref, proposal = _guarded_shortage(
        database, create_composed_order_context(database)
    )
    unguarded = replace(
        context,
        wiring=replace(
            context.wiring,
            provider=cast(SQLiteProvider, _UnguardedProvider(context.wiring.provider)),
        ),
    )

    result = invoke_composed_order(
        unguarded,
        product=product_ref,
        warehouse=warehouse_ref,
        supplier=supplier_ref,
        quantity=proposal.quantity,
        reason=proposal.reason,
        request_key=_REQUEST_KEY,
    )

    # The unit cannot prove the child's freshness guards inside its own
    # transaction, so the commit refuses outright and rolls back: no
    # order row and no ledger entry survive.
    assert result.attempt.code == "UNKNOWN"
    assert result.execution is None
    assert _observed(database) == before
