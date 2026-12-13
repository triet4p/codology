"""Preview/invoke contrast: zero delta for preview, recheck at invoke.

An independent read-only observer snapshots every table of the fixture
database (business rows with their revision versions, the request ledger,
and any approval/audit/outbox table a database might carry) before and
after each step, and a counting read provider records any attempt to open
a writer transaction or claim a ledger key during preview. The contrast
covers the positive case, a business rejection, a permission denial, a
grant revoked between preview and invoke, a stock reservation moved
between preview and invoke, and a product link changed in between: a
preview never writes and never consumes the request key, a stale or
denied invoke writes nothing, and only a freshly computed plan with the
same key commits.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from codology.actions.binding import SessionPlan
from codology.actions.engine import invoke
from codology.actions.ledger import LedgerEntry, RequestScope
from codology.actions.planning import PreviewResult, preview_result
from codology.actions.ports import ResourceSpec
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, QueryRow, ReadGrant, VersionedRef
from examples.replenishment.action import CREATE_PURCHASE_ORDER, CREATE_PURCHASE_ORDER_PERMISSION
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import (
    PRODUCT,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
)
from examples.replenishment.runtime import (
    OrderContext,
    create_order_context,
    invoke_create_order,
    place_order,
    preview_order,
)

_PRODUCT_ID = "product-1"
_EXPECTED_ORDER_TABLES = {
    "warehouses",
    "suppliers",
    "products",
    "purchase_orders",
    "request_ledger",
    "outbox",
}


class _CountingReadProvider:
    """Delegates reads; records (and refuses) any writer/transport entry."""

    def __init__(self, inner: SQLiteProvider) -> None:
        self._inner = inner
        self.resolve_calls = 0
        self.begin_calls = 0
        self.lookup_calls = 0

    @property
    def resources(self) -> Mapping[str, ResourceSpec]:
        return self._inner.resources

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        self.resolve_calls += 1
        return self._inner.resolve(ref, grant)

    def begin(self, plan: SessionPlan) -> None:
        self.begin_calls += 1
        raise AssertionError("preview must not open a writer transaction")

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        self.lookup_calls += 1
        raise AssertionError("preview must not claim or look up a ledger key")

    def assert_not_used_for_writing(self) -> None:
        assert self.begin_calls == 0
        assert self.lookup_calls == 0


def _snapshot(database: Path) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Every table's rows, observed through a read-only connection."""
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        return {
            table: tuple(
                sorted(
                    (
                        tuple(cast("tuple[object, ...]", row))
                        for row in connection.execute(f'SELECT * FROM "{table}"')
                    ),
                    key=repr,
                )
            )
            for table in tables
        }


def _changed_tables(
    before: Mapping[str, tuple[tuple[object, ...], ...]],
    after: Mapping[str, tuple[tuple[object, ...], ...]],
) -> set[str]:
    return {name for name in after if before.get(name) != after[name]} | {
        name for name in before if name not in after
    }


def _context(tmp_path: Path) -> tuple[OrderContext, Path]:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    return create_order_context(database), database


def _parameters(context: OrderContext, *, quantity: int, request_key: str) -> dict[str, object]:
    product = context.read_row(PRODUCT, Product, _PRODUCT_ID)
    return {
        "product": product.as_ref(),
        "warehouse": context.read_ref(
            WAREHOUSE, Warehouse, cast(str, product.values["warehouse_id"])
        ),
        "supplier": context.read_ref(SUPPLIER, Supplier, cast(str, product.values["supplier_id"])),
        "quantity": quantity,
        "reason": "shortage",
        "request_key": request_key,
    }


def _preview(
    context: OrderContext,
    parameters: Mapping[str, object],
    *,
    principal: Principal | None = None,
    grants: Mapping[DefinitionKey, ReadGrant] | None = None,
) -> tuple[PreviewResult, _CountingReadProvider]:
    provider = _CountingReadProvider(context.wiring.provider)
    result = preview_result(
        linked=context.wiring.linked,
        action=CREATE_PURCHASE_ORDER,
        bound=context.wiring.bound,
        provider=provider,
        principal=principal or context.principal,
        grants=grants if grants is not None else context.grants,
        parameters=parameters,
    )
    return result, provider


def _planned_fields(result: PreviewResult) -> dict[str, object]:
    assert len(result.creates) == 1
    return {assignment.column: assignment.value for assignment in result.creates[0].values}


def _invoke(
    context: OrderContext,
    parameters: Mapping[str, object],
    request_key: str,
    *,
    principal: Principal | None = None,
    grants: Mapping[DefinitionKey, ReadGrant] | None = None,
):
    if principal is None and grants is None:
        return invoke_create_order(
            context,
            product=cast(VersionedRef[Product], parameters["product"]),
            warehouse=cast(VersionedRef[Warehouse], parameters["warehouse"]),
            supplier=cast(VersionedRef[Supplier], parameters["supplier"]),
            quantity=cast(int, parameters["quantity"]),
            reason=cast(str, parameters["reason"]),
            request_key=request_key,
        )
    return invoke(
        linked=context.wiring.linked,
        action=CREATE_PURCHASE_ORDER,
        bound=context.wiring.bound,
        provider=context.wiring.provider,
        principal=principal or context.principal,
        grants=grants if grants is not None else context.grants,
        parameters=parameters,
        request_key=request_key,
    )


def _orders(database: Path) -> list[tuple[str, str, str, str, int, str]]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            "SELECT id, product_id, warehouse_id, supplier_id, quantity, request_key "
            "FROM purchase_orders ORDER BY request_key"
        ).fetchall()
    return [(str(r[0]), str(r[1]), str(r[2]), str(r[3]), int(r[4]), str(r[5])) for r in rows]


def _external_change(database: Path, *statements: str) -> None:
    """A write by another actor, outside preview/invoke: the world moves."""
    with closing(sqlite3.connect(database)) as connection:
        for statement in statements:
            connection.execute(statement)
        connection.commit()


def test_positive_preview_changes_no_table_and_invoke_delta_is_exact(
    tmp_path: Path,
) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5, request_key="contrast-positive")
    before = _snapshot(database)
    # The observer enumerates whatever durable surfaces this database has:
    # business rows (with revision versions), the ledger, and — were they
    # present — approval, audit and outbox tables.
    assert set(before) == _EXPECTED_ORDER_TABLES

    result, provider = _preview(context, parameters)

    assert result.kind == "planned"
    assert result.would_create
    planned = _planned_fields(result)
    assert planned == {
        "product_id": "product-1",
        "warehouse_id": "warehouse-1",
        "supplier_id": "supplier-1",
        "quantity": 5,
        "request_key": "contrast-positive",
    }
    assert provider.resolve_calls > 0
    provider.assert_not_used_for_writing()
    assert _snapshot(database) == before

    committed = _invoke(context, parameters, "contrast-positive")

    assert committed.attempt.code == "COMMITTED"
    after = _snapshot(database)
    assert _changed_tables(before, after) == {"purchase_orders", "request_ledger"}
    observed = _orders(database)
    assert len(observed) == 1
    assert observed[0][1:] == (
        str(planned["product_id"]),
        str(planned["warehouse_id"]),
        str(planned["supplier_id"]),
        int(cast(int, planned["quantity"])),
        "contrast-positive",
    )


def test_business_rejection_writes_nothing_and_the_key_stays_usable(
    tmp_path: Path,
) -> None:
    context, database = _context(tmp_path)
    rejected = _parameters(context, quantity=0, request_key="contrast-rejected")
    before = _snapshot(database)

    result, provider = _preview(context, rejected)

    assert result.kind == "rejected"
    assert result.detail == "quantity_must_be_positive"
    assert result.creates == () and result.writes == ()
    provider.assert_not_used_for_writing()
    assert _snapshot(database) == before

    refused = _invoke(context, rejected, "contrast-rejected")

    assert refused.attempt.code == "REJECTED"
    assert refused.attempt.detail == "quantity_must_be_positive"
    # Not even a ledger row: the rejected attempt does not consume the key.
    assert _snapshot(database) == before
    assert _orders(database) == []

    corrected = _parameters(context, quantity=5, request_key="contrast-rejected")
    committed = _invoke(context, corrected, "contrast-rejected")

    assert committed.attempt.code == "COMMITTED"
    assert _changed_tables(before, _snapshot(database)) == {"purchase_orders", "request_ledger"}


def test_denied_preview_and_invoke_write_nothing_and_the_key_stays_usable(
    tmp_path: Path,
) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5, request_key="contrast-denied")
    stranger = Principal(
        context.principal.identity,
        context.principal.tenant,
        frozenset(
            permission
            for permission in context.principal.permissions
            if permission != CREATE_PURCHASE_ORDER_PERMISSION
        ),
    )
    before = _snapshot(database)

    result, provider = _preview(context, parameters, principal=stranger)

    assert result.kind == "denied"
    assert result.detail == "the requester lacks the action's invoke permission."
    assert result.creates == () and result.writes == ()
    provider.assert_not_used_for_writing()
    assert _snapshot(database) == before

    refused = _invoke(context, parameters, "contrast-denied", principal=stranger)

    assert refused.attempt.code == "DENIED"
    assert refused.attempt.detail == "the requester lacks the action's invoke permission."
    assert _snapshot(database) == before

    committed = _invoke(context, parameters, "contrast-denied")

    assert committed.attempt.code == "COMMITTED"
    assert _changed_tables(before, _snapshot(database)) == {"purchase_orders", "request_ledger"}


def test_grant_revoked_between_preview_and_invoke_blocks_the_commit(
    tmp_path: Path,
) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5, request_key="contrast-grant")
    before = _snapshot(database)

    result, provider = _preview(context, parameters)

    assert result.kind == "planned"
    provider.assert_not_used_for_writing()
    assert _snapshot(database) == before

    revoked = {key: grant for key, grant in context.grants.items() if key != PRODUCT}
    refused = _invoke(context, parameters, "contrast-grant", grants=revoked)

    assert refused.attempt.code == "DENIED"
    assert refused.attempt.detail == "no current read grant covers this ref's definition."
    assert _snapshot(database) == before

    committed = _invoke(context, parameters, "contrast-grant")

    assert committed.attempt.code == "COMMITTED"
    assert _changed_tables(before, _snapshot(database)) == {"purchase_orders", "request_ledger"}


def test_reservation_between_preview_and_invoke_stales_old_refs_and_a_fresh_plan_commits(
    tmp_path: Path,
) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5, request_key="contrast-reservation")
    before = _snapshot(database)

    result, provider = _preview(context, parameters)

    assert result.kind == "planned"
    assert _planned_fields(result)["quantity"] == 5
    provider.assert_not_used_for_writing()
    assert _snapshot(database) == before

    # Stock is reserved elsewhere: on-hand drops and the guarded product
    # row's revision moves, so the previewed refs no longer pin the world.
    _external_change(
        database,
        "UPDATE products SET on_hand = 1, version = version + 1 WHERE id = 'product-1'",
    )
    moved = _snapshot(database)
    assert _changed_tables(before, moved) == {"products"}

    stale = _invoke(context, parameters, "contrast-reservation")

    assert stale.attempt.code == "StalePlan"
    assert stale.attempt.detail == (
        "the resolved world changed; re-read and recompute before retrying."
    )
    assert _snapshot(database) == moved

    # A fresh plan over the moved world (shortage is now 10 - 1) commits
    # under the same key: neither the preview nor the stale invoke used it.
    fresh = _parameters(context, quantity=9, request_key="contrast-reservation")
    fresh_result, fresh_provider = _preview(context, fresh)

    assert fresh_result.kind == "planned"
    assert _planned_fields(fresh_result)["quantity"] == 9
    fresh_provider.assert_not_used_for_writing()
    assert _snapshot(database) == moved

    committed = _invoke(context, fresh, "contrast-reservation")

    assert committed.attempt.code == "COMMITTED"
    assert _changed_tables(moved, _snapshot(database)) == {"purchase_orders", "request_ledger"}
    assert _orders(database)[0][1:] == (
        "product-1",
        "warehouse-1",
        "supplier-1",
        9,
        "contrast-reservation",
    )


def test_link_change_between_preview_and_invoke_stales_old_refs_and_a_fresh_plan_commits(
    tmp_path: Path,
) -> None:
    context, database = _context(tmp_path)
    parameters = _parameters(context, quantity=5, request_key="contrast-link")
    before = _snapshot(database)

    result, provider = _preview(context, parameters)

    assert result.kind == "planned"
    assert _planned_fields(result)["supplier_id"] == "supplier-1"
    provider.assert_not_used_for_writing()
    assert _snapshot(database) == before

    # The product's supplier Link is repointed to a new supplier row.
    _external_change(
        database,
        "INSERT INTO suppliers (id, tenant, scope, name, version) "
        "VALUES ('supplier-2', 'lab', 'lab', 'Beta Supply', 1)",
        "UPDATE products SET supplier_id = 'supplier-2', version = version + 1 "
        "WHERE id = 'product-1'",
    )
    moved = _snapshot(database)
    assert _changed_tables(before, moved) == {"products", "suppliers"}

    stale = _invoke(context, parameters, "contrast-link")

    assert stale.attempt.code == "StalePlan"
    assert _snapshot(database) == moved

    fresh = _parameters(context, quantity=5, request_key="contrast-link")
    fresh_result, fresh_provider = _preview(context, fresh)

    assert fresh_result.kind == "planned"
    assert _planned_fields(fresh_result)["supplier_id"] == "supplier-2"
    fresh_provider.assert_not_used_for_writing()
    assert _snapshot(database) == moved

    committed = _invoke(context, fresh, "contrast-link")

    assert committed.attempt.code == "COMMITTED"
    assert _changed_tables(moved, _snapshot(database)) == {"purchase_orders", "request_ledger"}
    assert _orders(database)[0][3] == "supplier-2"


def test_place_order_recomputes_instead_of_committing_the_previewed_quantity(
    tmp_path: Path,
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    before = _snapshot(database)

    previewed = preview_order(database, "contrast-journey")

    assert previewed.kind == "planned"
    assert _planned_fields(previewed)["quantity"] == 7
    assert _snapshot(database) == before

    _external_change(
        database,
        "UPDATE products SET on_hand = 5, version = version + 1 WHERE id = 'product-1'",
    )
    moved = _snapshot(database)

    report = place_order(database, "contrast-journey")

    # The invoke recomputed the shortage from the moved world (10 - 5)
    # instead of committing the previewed quantity 7.
    assert report.quantity == 5
    assert report.request_key == "contrast-journey"
    assert _changed_tables(moved, _snapshot(database)) == {"purchase_orders", "request_ledger"}
    assert _orders(database)[0][4] == 5


def test_place_order_refuses_without_writing_when_the_shortage_disappears(
    tmp_path: Path,
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    before = _snapshot(database)

    previewed = preview_order(database, "contrast-vanished")

    assert previewed.kind == "planned"
    assert _snapshot(database) == before

    _external_change(
        database,
        "UPDATE products SET on_hand = 10, version = version + 1 WHERE id = 'product-1'",
    )
    moved = _snapshot(database)

    with pytest.raises(LookupError, match="no product needs a replenishment order"):
        place_order(database, "contrast-vanished")

    assert _snapshot(database) == moved
    assert _orders(database) == []
