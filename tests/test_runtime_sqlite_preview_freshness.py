"""Freshness of a composed preview is rechecked at the write boundary on SQLite.

A composed preview is computed from one stored state. An independent SQL
writer then changes a stock input or a product link without bumping the
row revision, and the previewed inputs are invoked under the same request
key. The coordinating root rechecks the proposal against the rows the
engine resolves at invoke time and rejects the stale attempt before the
child registers anything. Every table is observed through an independent
read-only connection: each stale invoke leaves purchase_orders,
request_ledger and outbox row-identical to the pre-invoke snapshot and
consumes no key, while the unchanged control commits exactly one order,
one ledger entry and one outbox intent.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from codology.actions.planning import PreviewResult
from codology.actions.ports import Assignment
from codology.actions.results import ActionResult
from codology.read.query import VersionedRef
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PURCHASE_ORDER_SUBMISSION,
)
from examples.replenishment.binding import SCOPE, TENANT
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import PURCHASE_ORDER, Product, Supplier, Warehouse
from examples.replenishment.order_context import (
    OrderContext,
    create_composed_order_context,
    invoke_composed_order,
)
from examples.replenishment.runtime import (
    _guarded_shortage,  # pyright: ignore[reportPrivateUsage]
    preview_composed_order,
)

_REQUEST_KEY = "preview-freshness-1"
_PRODUCT_ID = "product-1"
_PRODUCT_WHERE = "tenant = 'lab' AND id = 'product-1'"
_EXPECTED_FIELDS: dict[str, object] = {
    "product_id": _PRODUCT_ID,
    "warehouse_id": "warehouse-1",
    "supplier_id": "supplier-1",
    "quantity": 7,
    "request_key": _REQUEST_KEY,
}
_REQUIRED_TABLES = (
    "outbox",
    "products",
    "purchase_orders",
    "request_ledger",
    "suppliers",
    "warehouses",
)


@dataclass(frozen=True, slots=True)
class _Prepared:
    """The previewed inputs retained across the intervening SQL mutation."""

    context: OrderContext
    product: VersionedRef[Product]
    warehouse: VersionedRef[Warehouse]
    supplier: VersionedRef[Supplier]
    quantity: int
    reason: str


def _tables(connection: sqlite3.Connection) -> tuple[str, ...]:
    return tuple(
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    )


def _snapshot(database: Path) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Ordered row dump of every table in the file, via a read-only connection."""
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        snapshot: dict[str, tuple[tuple[object, ...], ...]] = {}
        for name in _tables(connection):
            quoted = name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted}" ORDER BY rowid').fetchall()
            snapshot[name] = tuple(tuple(row) for row in rows)
        return snapshot


def _ledger_for_key(database: Path, request_key: str) -> tuple[tuple[object, ...], ...]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            "SELECT tenant, principal, action, request_key, intent_fingerprint, execution_id, "
            "action_version, status, payload FROM request_ledger WHERE request_key = ? "
            "ORDER BY tenant, principal, action, request_key",
            (request_key,),
        ).fetchall()
    return tuple(tuple(row) for row in rows)


def _changed_tables(
    before: dict[str, tuple[tuple[object, ...], ...]],
    after: dict[str, tuple[tuple[object, ...], ...]],
) -> set[str]:
    return {name for name in after if before.get(name) != after[name]} | {
        name for name in before if name not in after
    }


def _mutate(database: Path, *statements: str) -> None:
    """Land a direct SQL write on the file as an independent actor."""
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        for statement in statements:
            connection.execute(statement)
        connection.commit()


def _fields(assignments: Sequence[Assignment]) -> dict[str, object]:
    return {assignment.column: assignment.value for assignment in assignments}


def _prepare_preview(database: Path) -> _Prepared:
    """Capture the previewed inputs and assert the preview's planned shape."""
    context, _report, product_ref, warehouse_ref, supplier_ref, proposal = _guarded_shortage(
        database, create_composed_order_context(database)
    )
    preview: PreviewResult = preview_composed_order(database, _REQUEST_KEY)

    assert preview.kind == "planned"
    assert preview.would_create
    assert preview.detail is None
    assert preview.writes == ()
    assert preview.children == (CREATE_PURCHASE_ORDER,)
    assert len(preview.creates) == 1
    assert _fields(preview.creates[0].values) == _EXPECTED_FIELDS
    assert len(preview.effects) == 1
    assert preview.effects[0].effect == PURCHASE_ORDER_SUBMISSION
    assert _fields(preview.effects[0].payload) == _EXPECTED_FIELDS
    assert proposal.quantity == 7
    return _Prepared(
        context=context,
        product=product_ref,
        warehouse=warehouse_ref,
        supplier=supplier_ref,
        quantity=proposal.quantity,
        reason=proposal.reason,
    )


def _invoke_previewed(prepared: _Prepared) -> ActionResult:
    return invoke_composed_order(
        prepared.context,
        product=prepared.product,
        warehouse=prepared.warehouse,
        supplier=prepared.supplier,
        quantity=prepared.quantity,
        reason=prepared.reason,
        request_key=_REQUEST_KEY,
    )


def _assert_no_order_side_effects(
    database: Path,
    before_invoke: dict[str, tuple[tuple[object, ...], ...]],
    result: ActionResult,
    expected_detail: str,
) -> None:
    assert result.attempt.code == "REJECTED"
    assert result.attempt.detail == expected_detail
    assert result.execution is not None
    assert result.execution.status == "REJECTED"
    assert result.execution.committed == ()
    assert result.writes == ()

    after = _snapshot(database)
    assert after == before_invoke
    assert after["purchase_orders"] == before_invoke["purchase_orders"] == ()
    assert after["request_ledger"] == before_invoke["request_ledger"] == ()
    assert after["outbox"] == before_invoke["outbox"] == ()
    assert _ledger_for_key(database, _REQUEST_KEY) == ()


@pytest.mark.parametrize(
    "mutation",
    [
        f"UPDATE products SET on_hand = 5 WHERE {_PRODUCT_WHERE}",
        f"UPDATE products SET reserved_stock = 2 WHERE {_PRODUCT_WHERE}",
        f"UPDATE products SET target_stock = 12 WHERE {_PRODUCT_WHERE}",
    ],
    ids=["on-hand", "reserved", "target"],
)
def test_stock_mutation_after_preview_refuses_stale_composed_invoke(
    tmp_path: Path, mutation: str
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    assert set(_REQUIRED_TABLES) <= set(_snapshot(database))
    before_preview = _snapshot(database)
    prepared = _prepare_preview(database)
    assert _snapshot(database) == before_preview

    _mutate(database, mutation)
    before_invoke = _snapshot(database)
    assert _changed_tables(before_preview, before_invoke) == {"products"}

    result = _invoke_previewed(prepared)

    _assert_no_order_side_effects(database, before_invoke, result, "proposal_quantity_stale")


@pytest.mark.parametrize(
    ("setup", "mutation"),
    [
        (
            "INSERT INTO suppliers (id, tenant, scope, name, version) "
            "VALUES ('supplier-2', 'lab', 'lab', 'Beta Supply', 1)",
            f"UPDATE products SET supplier_id = 'supplier-2' WHERE {_PRODUCT_WHERE}",
        ),
        (
            "INSERT INTO warehouses (id, tenant, scope, name, version) "
            "VALUES ('warehouse-2', 'lab', 'lab', 'North Warehouse', 1)",
            f"UPDATE products SET warehouse_id = 'warehouse-2' WHERE {_PRODUCT_WHERE}",
        ),
    ],
    ids=["supplier-link", "warehouse-link"],
)
def test_link_mutation_after_preview_refuses_stale_composed_invoke(
    tmp_path: Path, setup: str, mutation: str
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    _mutate(database, setup)
    before_preview = _snapshot(database)
    prepared = _prepare_preview(database)
    assert _snapshot(database) == before_preview

    _mutate(database, mutation)
    before_invoke = _snapshot(database)
    assert _changed_tables(before_preview, before_invoke) == {"products"}

    result = _invoke_previewed(prepared)

    _assert_no_order_side_effects(database, before_invoke, result, "proposal_links_changed")


def test_unchanged_preview_invoke_commits_exactly_once(tmp_path: Path) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    before = _snapshot(database)
    prepared = _prepare_preview(database)
    assert _snapshot(database) == before

    result = _invoke_previewed(prepared)

    assert result.attempt.code == "COMMITTED"
    assert result.attempt.detail is None
    assert result.execution is not None
    execution = result.execution
    assert execution.status == "COMMITTED"
    assert execution.deduplicated is False
    committed = next(
        (change for change in execution.committed if change.resource == PURCHASE_ORDER.identity),
        None,
    )
    assert committed is not None
    assert _fields(committed.changes) == _EXPECTED_FIELDS

    after = _snapshot(database)
    for unchanged in ("warehouses", "suppliers", "products"):
        assert after[unchanged] == before[unchanged]
    assert after["purchase_orders"] == (
        (
            committed.key,
            TENANT,
            SCOPE,
            _PRODUCT_ID,
            "warehouse-1",
            "supplier-1",
            7,
            _REQUEST_KEY,
            1,
        ),
    )
    assert len(after["request_ledger"]) == 1
    ledger_row = after["request_ledger"][0]
    assert ledger_row[0:4] == (
        TENANT,
        execution.requester.identity,
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
        _REQUEST_KEY,
    )
    assert ledger_row[4] == result.attempt.intent_fingerprint
    assert ledger_row[5] == execution.execution_id
    assert ledger_row[7] == "COMMITTED"
    assert len(after["outbox"]) == 1
    intent_id, _dedup_id, raw_document, intent_status = after["outbox"][0]
    assert intent_status == "PENDING"
    assert intent_id == f"{execution.execution_id}:{PURCHASE_ORDER_SUBMISSION.identity}"
    document = cast(dict[str, object], json.loads(cast(str, raw_document)))
    assert document["execution_id"] == execution.execution_id
    payload = cast(dict[str, object], document["payload"])
    assert {name: payload[name] for name in _EXPECTED_FIELDS} == _EXPECTED_FIELDS
    assert payload["local_order_key"] == committed.key
