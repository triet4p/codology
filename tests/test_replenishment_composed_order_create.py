"""Composed replenishment root: the child's typed create in the root unit of work.

The runtime journey selects the replenishment proposal and re-reads its rows
under the composed context, then invokes the coordinating root. The root
dispatches the declared child creation through the engine, so the child's
guarded create is planned in the root's single unit of work: the host plan
authorization sees it pinned to the writer scope before staging and again at
commit, and the committed outcome is exactly one order row with the root's
ledger entry. Refusing the plan that carries the child create — at either
judgment — or failing the child handler before commit leaves nothing behind:
the child create has no transaction of its own, so nothing staged for it can
survive the root's rollback. An independent read-only observer connection
sees orders and ledger before and after every case.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from codology.actions.ports import GuardedCreate, GuardedWrite
from examples.replenishment.action import PLACE_PURCHASE_ORDER_FROM_PROPOSAL
from examples.replenishment.binding import ORDERER_IDENTITY, SCOPE, TENANT
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import PURCHASE_ORDER
from examples.replenishment.runtime import OrderRefused, place_composed_order
from tests.test_replenishment_parent_child_bind import (
    _invoke_root,  # pyright: ignore[reportPrivateUsage]
    _observed,  # pyright: ignore[reportPrivateUsage]
    _setup,  # pyright: ignore[reportPrivateUsage]
)

_REQUEST_KEY = "composed-attempt-1"
_PRODUCT_ID = "product-1"


def _journey_database(tmp_path: Path) -> Path:
    return create_fixture_database(tmp_path / "composed-journey.sqlite3")


def _assert_child_create(create: GuardedCreate) -> None:
    assert create.resource == PURCHASE_ORDER.identity
    assert (create.tenant, create.scopes) == (TENANT, (SCOPE,))
    values = {assignment.column: assignment.value for assignment in create.values}
    assert values["product_id"] == _PRODUCT_ID
    assert values["warehouse_id"] == "warehouse-1"
    assert values["supplier_id"] == "supplier-1"
    assert values["quantity"] == 7
    assert values["request_key"] == _REQUEST_KEY


def test_composed_journey_commits_one_child_order_and_root_ledger(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    seen: list[tuple[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]]] = []
    observed_at_authorize: list[tuple[tuple[object, ...], ...]] = []

    def allow_and_record(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        seen.append((writes, creates))
        observed_at_authorize.append(_observed(database)[0])

    before = _observed(database)
    report = place_composed_order(database, _REQUEST_KEY, authorize_plan=allow_and_record)

    assert report.product_id == _PRODUCT_ID
    assert report.quantity == 7
    assert report.request_key == _REQUEST_KEY
    # The host plan gate sees exactly the child's create, twice (pre-staging
    # judgment and commit-phase recheck), pinned to the writer scope, while
    # nothing is durable yet.
    assert len(seen) == 2
    for writes, creates in seen:
        assert writes == ()
        assert len(creates) == 1
        _assert_child_create(creates[0])
    assert observed_at_authorize == [(), ()]
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        order_ids = [row[0] for row in connection.execute("SELECT id FROM purchase_orders")]
    assert order_ids == [report.order_id]
    orders, ledger = _observed(database)
    assert orders == (
        (TENANT, SCOPE, _PRODUCT_ID, "warehouse-1", "supplier-1", 7, _REQUEST_KEY, 1),
    )
    assert ledger == (
        (
            TENANT,
            ORDERER_IDENTITY,
            PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
            PLACE_PURCHASE_ORDER_FROM_PROPOSAL.version,
            _REQUEST_KEY,
        ),
    )
    assert before == ((), ())


def test_composed_journey_denial_of_child_create_writes_nothing(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    seen: list[tuple[GuardedCreate, ...]] = []

    def deny_child_create(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        seen.append(creates)
        if creates:
            raise PermissionError("child create is not authorized by this plan.")

    before = _observed(database)
    with pytest.raises(OrderRefused) as excinfo:
        place_composed_order(database, _REQUEST_KEY, authorize_plan=deny_child_create)

    assert excinfo.value.code == "DENIED"
    assert len(seen) == 1
    assert len(seen[0]) == 1
    _assert_child_create(seen[0][0])
    assert _observed(database) == before


def test_composed_journey_recheck_denial_rolls_back_staged_child_create(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    seen: list[tuple[GuardedCreate, ...]] = []

    def deny_at_recheck(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        seen.append(creates)
        if len(seen) == 2:
            raise PermissionError("authority revoked while the unit staged.")

    before = _observed(database)
    with pytest.raises(OrderRefused) as excinfo:
        place_composed_order(database, _REQUEST_KEY, authorize_plan=deny_at_recheck)

    assert excinfo.value.code == "DENIED"
    # The second judgment is the commit-phase recheck, which runs after the
    # child's create has been staged in the root's transaction. Rolling back
    # leaves no order and no ledger: the staged child create had no
    # independent transaction to commit through.
    assert len(seen) == 2
    for creates in seen:
        assert len(creates) == 1
        _assert_child_create(creates[0])
    assert _observed(database) == before


def test_composed_child_rejects_zero_quantity_without_partial_writes(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path)
    seen: list[tuple[GuardedCreate, ...]] = []

    def record_plan(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        seen.append(creates)

    before = _observed(database)
    result = _invoke_root(wiring=wiring, context=context, authorize_plan=record_plan, quantity=0)

    assert result.attempt.code == "REJECTED"
    # The rejection reason is the child's own quantity guard, proving the
    # dispatched child handler ran and refused before registering anything.
    assert result.attempt.detail == "quantity_must_be_positive"
    assert result.execution is not None
    assert result.execution.committed == ()
    # The child handler refused during planning, before any plan was judged
    # or staged, so no create ever reached a transaction.
    assert seen == []
    assert _observed(database) == before
