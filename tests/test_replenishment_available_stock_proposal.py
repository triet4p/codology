"""Explainable proposals decided from the derived available stock.

Expected quantities and reasons are hand-computed from the reserved fixture
seed (``on_hand``/``reserved_stock``/``target_stock`` per raw row, shortage
``max(0, target - (on_hand - reserved))``); the code under test is the
governed read, the typed projection, the Function gate call, the Link
traversals and the proposal they assemble. Changing only the reservation,
the target or the supplier must move only the matching part of the
explanation, a field the caller's authority denies must reach neither a
proposal nor a refusal text, and a proposal itself carries no write
capability: no permission, grant, action or request key travels on it.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from codology.actions.function_call import FunctionCallDenied
from codology.adapters.sqlite.link_execution import LinkExecutionRejected
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    Comparison,
    Principal,
    QueryPage,
    QueryRequest,
)
from codology.read.schema import (
    FieldGrant,
    FieldValueRejected,
    ProjectionRefused,
)
from examples.replenishment.available_proposal import (
    REASON_SHORTAGE,
    REASON_SUFFICIENT,
    DecisionProposal,
    proposal_for_product,
    proposals_for_selection,
)
from examples.replenishment.available_shortage import bind_available_shortage_gate
from examples.replenishment.available_stock import bind_reserved
from examples.replenishment.binding import (
    READER_IDENTITY,
    TENANT,
    FixtureWiring,
    read_permission,
)
from examples.replenishment.model import (
    AVAILABLE_STOCK_SHORTAGE,
    PRODUCT,
    SUPPLIER,
    WAREHOUSE,
)
from examples.replenishment.reserved_fixture import create_reserved_fixture_database

_STOCK_GRANT = FieldGrant(PRODUCT, frozenset({"on_hand", "reserved_stock", "target_stock"}))
_CANARY_PRODUCT_NAME = "canary-product-name-4519"
_CANARY_SUPPLIER_NAME = "canary-supplier-name-7823"

# Extra lab rows over the reserved seed (product-1..3), added by raw SQL so
# the authorized membership exceeds one page at the limits used below.
_EXTRA_PRODUCTS: tuple[tuple[str, int, int, int], ...] = (
    ("product-4", 4, 1, 10),  # available 3, shortage 7
    ("product-5", 20, 5, 10),  # available 15, shortage 0
    ("product-6", 0, 0, 6),  # available 0, shortage 6
    ("product-7", 9, 9, 9),  # available 0, shortage 9
    ("product-8", 15, 0, 15),  # available 15, shortage 0
)

_EXPECTED_SET_QUANTITIES = (5, 10, 0, 7, 0, 6, 9, 0)


class _CountingProvider:
    """Delegate to the real provider while counting fetches."""

    def __init__(self, inner: SQLiteProvider) -> None:
        self._inner = inner
        self.calls = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.calls += 1
        return self._inner.fetch(request)

    def codec_for(self, definition: DefinitionKey) -> object:
        method = getattr(self._inner, "codec_for", None)
        return None if method is None else method(definition)

    def query_binding_fingerprint(self, definition: DefinitionKey) -> object:
        method = getattr(self._inner, "query_binding_fingerprint", None)
        return None if method is None else method(definition)


def _execute(database: Path, *statements: str) -> None:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        for statement in statements:
            connection.execute(statement)
        connection.commit()


def _wiring(tmp_path: Path) -> tuple[Path, FixtureWiring]:
    database = create_reserved_fixture_database(tmp_path / "inventory-reserved.sqlite")
    return database, bind_reserved(database)


def _extended_wiring(tmp_path: Path) -> tuple[Path, FixtureWiring]:
    database = create_reserved_fixture_database(tmp_path / "inventory-reserved.sqlite")
    inserts = tuple(
        "INSERT INTO products "
        "(id, tenant, scope, name, warehouse_id, supplier_id,"
        " on_hand, reserved_stock, target_stock, version) VALUES "
        f"('{key}', 'lab', 'lab', '{key}', 'warehouse-1', 'supplier-1', {on_hand}, {reserved},"
        f" {target}, 1)"
        for key, on_hand, reserved, target in _EXTRA_PRODUCTS
    )
    _execute(database, *inserts)
    return database, bind_reserved(database)


def _counted(wiring: FixtureWiring) -> tuple[FixtureWiring, _CountingProvider]:
    counting = _CountingProvider(wiring.provider)
    return replace(wiring, provider=cast(SQLiteProvider, counting)), counting


def _changed_wiring(database: Path, *statements: str) -> FixtureWiring:
    """A fresh wiring over the same file after a raw-SQL change."""
    _execute(database, *statements)
    return bind_reserved(database)


def test_proposal_for_8_3_10_is_typed_and_repeatable(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)

    proposal = proposal_for_product(wiring, _STOCK_GRANT, "product-1")
    again = proposal_for_product(wiring, _STOCK_GRANT, "product-1")

    # Same input: same proposal — quantity, reason, refs and fingerprint.
    assert proposal == again
    assert proposal.operands.on_hand == 8
    assert proposal.operands.reserved_stock == 3
    assert proposal.operands.target_stock == 10
    assert proposal.operands.available_stock == 5
    assert proposal.quantity == 5
    assert proposal.reason_code == REASON_SHORTAGE
    assert proposal.rule == AVAILABLE_STOCK_SHORTAGE
    assert proposal.rule.identity == "replenishment.available_stock_shortage"
    assert proposal.rule.version == "1.0.0"
    assert (proposal.product.definition, proposal.product.key) == (PRODUCT, "product-1")
    assert (proposal.warehouse.definition, proposal.warehouse.key) == (WAREHOUSE, "warehouse-1")
    assert (proposal.supplier.definition, proposal.supplier.key) == (SUPPLIER, "supplier-1")
    assert proposal.product.instance_version == 1
    assert len(proposal.input_fingerprint) == 64
    assert all(char in "0123456789abcdef" for char in proposal.input_fingerprint)


def test_sufficient_stock_proposal_reports_zero_with_sufficient_reason(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)

    # product-3: available = 12 - 2 = 10, target 10 — exactly sufficient.
    proposal = proposal_for_product(wiring, _STOCK_GRANT, "product-3")

    assert proposal.operands.available_stock == 10
    assert proposal.quantity == 0
    assert proposal.reason_code == REASON_SUFFICIENT


def test_reservation_change_alone_moves_quantity_and_fingerprint(tmp_path: Path) -> None:
    database, wiring = _wiring(tmp_path)
    baseline = proposal_for_product(wiring, _STOCK_GRANT, "product-1")
    assert baseline.quantity == 5

    # Only the reservation moves: 3 -> 6 reserved of 8 on hand.
    changed = proposal_for_product(
        _changed_wiring(
            database,
            "UPDATE products SET reserved_stock = 6 WHERE tenant = 'lab' AND id = 'product-1'",
        ),
        _STOCK_GRANT,
        "product-1",
    )

    # The stock part of the explanation moved; refs, rule and reason did not.
    assert changed.operands.reserved_stock == 6
    assert changed.operands.available_stock == 2
    assert changed.quantity == 8
    assert changed.reason_code == baseline.reason_code == REASON_SHORTAGE
    assert changed.input_fingerprint != baseline.input_fingerprint
    assert changed.product == baseline.product
    assert changed.warehouse == baseline.warehouse
    assert changed.supplier == baseline.supplier
    assert changed.rule == baseline.rule


def test_target_change_alone_flips_quantity_and_reason(tmp_path: Path) -> None:
    database, wiring = _wiring(tmp_path)
    baseline = proposal_for_product(wiring, _STOCK_GRANT, "product-1")
    assert baseline.reason_code == REASON_SHORTAGE

    # Only the target moves (10 -> 5): available 5 now meets it exactly.
    changed = proposal_for_product(
        _changed_wiring(
            database,
            "UPDATE products SET target_stock = 5 WHERE tenant = 'lab' AND id = 'product-1'",
        ),
        _STOCK_GRANT,
        "product-1",
    )

    assert changed.operands.target_stock == 5
    assert changed.operands.available_stock == baseline.operands.available_stock
    assert changed.quantity == 0
    assert changed.reason_code == REASON_SUFFICIENT
    assert changed.input_fingerprint != baseline.input_fingerprint
    assert changed.supplier == baseline.supplier


def test_supplier_change_alone_moves_supplier_ref_and_fingerprint(tmp_path: Path) -> None:
    database, wiring = _wiring(tmp_path)
    baseline = proposal_for_product(wiring, _STOCK_GRANT, "product-1")

    # Only the supplier link moves: a second lab supplier takes over.
    changed = proposal_for_product(
        _changed_wiring(
            database,
            "INSERT INTO suppliers (id, tenant, scope, name, version) VALUES "
            "('supplier-2', 'lab', 'lab', 'Beta Supply Co.', 1)",
            "UPDATE products SET supplier_id = 'supplier-2' "
            "WHERE tenant = 'lab' AND id = 'product-1'",
        ),
        _STOCK_GRANT,
        "product-1",
    )

    # The supplier part (and hence the fingerprint) moved; the decision did not.
    assert (changed.supplier.definition, changed.supplier.key) == (SUPPLIER, "supplier-2")
    assert changed.input_fingerprint != baseline.input_fingerprint
    assert changed.quantity == baseline.quantity == 5
    assert changed.reason_code == baseline.reason_code
    assert changed.operands == baseline.operands
    assert changed.product == baseline.product
    assert changed.warehouse == baseline.warehouse
    assert changed.rule == baseline.rule


def test_denied_field_reaches_neither_proposal_nor_error(tmp_path: Path) -> None:
    database, wiring = _wiring(tmp_path)
    _execute(
        database,
        f"UPDATE products SET name = '{_CANARY_PRODUCT_NAME}' "
        "WHERE tenant = 'lab' AND id = 'product-1'",
    )

    # The authority never permits the product name: a proposal computed under
    # it contains no trace of the denied value.
    proposal = proposal_for_product(wiring, _STOCK_GRANT, "product-1")
    assert _CANARY_PRODUCT_NAME not in repr(proposal)
    assert _CANARY_PRODUCT_NAME not in repr(dataclasses.asdict(proposal))

    # Denying one needed operand refuses as a whole, and the static refusal
    # names neither the canary nor any withheld value.
    denied = FieldGrant(PRODUCT, frozenset({"on_hand", "target_stock"}))
    with pytest.raises(ProjectionRefused) as caught:
        proposal_for_product(wiring, denied, "product-1")
    assert str(caught.value) == "the read request was refused by current field authority."
    assert _CANARY_PRODUCT_NAME not in str(caught.value)

    with pytest.raises(ProjectionRefused):
        proposal_for_product(wiring, None, "product-1")


def test_denied_supplier_link_refuses_without_leaking(tmp_path: Path) -> None:
    database, wiring = _wiring(tmp_path)
    _execute(
        database,
        f"UPDATE suppliers SET name = '{_CANARY_SUPPLIER_NAME}' "
        "WHERE tenant = 'lab' AND id = 'supplier-1'",
    )
    # The principal holds no supplier read: the link hop is refused whole.
    denied = replace(
        wiring,
        principal=Principal(
            READER_IDENTITY,
            TENANT,
            frozenset({read_permission(PRODUCT), read_permission(WAREHOUSE)}),
        ),
    )

    with pytest.raises(LinkExecutionRejected) as caught:
        proposal_for_product(denied, _STOCK_GRANT, "product-1")

    assert str(caught.value) == "the link edge cannot be executed."
    assert _CANARY_SUPPLIER_NAME not in str(caught.value)
    assert "supplier-1" not in str(caught.value)


def test_proposal_carries_no_write_capability_and_cannot_be_tampered(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)
    proposal = proposal_for_product(wiring, _STOCK_GRANT, "product-1")
    assert isinstance(proposal, DecisionProposal)

    # No field of the explanation is a permission, grant, principal, action
    # or request key: carrying a proposal grants nothing by itself.
    field_names = {field.name for field in dataclasses.fields(proposal)}
    assert field_names == {
        "product",
        "warehouse",
        "supplier",
        "operands",
        "quantity",
        "rule",
        "reason_code",
        "input_fingerprint",
    }
    assert field_names.isdisjoint(
        {"permission", "grant", "capability", "principal", "action", "request_key", "token"}
    )

    # The explanation is frozen, and a quantity that disagrees with its own
    # operands under the shared rule cannot even be constructed.
    with pytest.raises(dataclasses.FrozenInstanceError):
        proposal.quantity = 99  # type: ignore[misc]
    with pytest.raises(ValueError, match="quantity does not match"):
        replace(proposal, quantity=99)


def test_revoked_invoke_permission_refuses_before_any_read(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)
    counted, counting = _counted(wiring)
    revoked = bind_available_shortage_gate(permissions=())

    with pytest.raises(FunctionCallDenied) as caught:
        proposal_for_product(counted, _STOCK_GRANT, "product-1", gate=revoked)

    assert counting.calls == 0
    assert str(caught.value) == "the function call was refused by the read gate."
    assert "product" not in str(caught.value)


def test_set_proposals_cover_the_verified_selection(tmp_path: Path) -> None:
    _, wiring = _extended_wiring(tmp_path)

    proposals = proposals_for_selection(wiring, _STOCK_GRANT, limit=3)

    # Eight lab members at three per page: every member arrives, in key
    # order, each with its own typed explanation.
    assert len(proposals) == 8
    assert tuple(proposal.product.key for proposal in proposals) == tuple(
        f"product-{index}" for index in range(1, 9)
    )
    assert tuple(proposal.quantity for proposal in proposals) == _EXPECTED_SET_QUANTITIES
    assert tuple(proposal.reason_code for proposal in proposals) == (
        REASON_SHORTAGE,
        REASON_SHORTAGE,
        REASON_SUFFICIENT,
        REASON_SHORTAGE,
        REASON_SUFFICIENT,
        REASON_SHORTAGE,
        REASON_SHORTAGE,
        REASON_SUFFICIENT,
    )
    assert all(proposal.rule == AVAILABLE_STOCK_SHORTAGE for proposal in proposals)
    assert all(proposal.supplier.key == "supplier-1" for proposal in proposals)
    # Distinct members never share a fingerprint, even at equal quantity.
    assert len({proposal.input_fingerprint for proposal in proposals}) == 8

    # A valid empty selection is an empty tuple, distinct from a refusal.
    assert (
        proposals_for_selection(wiring, _STOCK_GRANT, predicate=Comparison("on_hand", ">", 1000))
        == ()
    )


def test_set_proposals_refuse_whole_on_denied_field_or_invalid_member(tmp_path: Path) -> None:
    database, wiring = _extended_wiring(tmp_path)
    denied = FieldGrant(PRODUCT, frozenset({"on_hand", "target_stock"}))

    with pytest.raises(ProjectionRefused):
        proposals_for_selection(wiring, denied, limit=3)

    # One mistyped member poisons the set: no partial proposal escapes and
    # the refusal names no member.
    _execute(
        database,
        "INSERT INTO products "
        "(id, tenant, scope, name, warehouse_id, supplier_id,"
        " on_hand, reserved_stock, target_stock, version) VALUES "
        "('product-canary', 'lab', 'lab', 'Bad', 'warehouse-1', 'supplier-1', 'many', 0, 10, 1)",
    )
    with pytest.raises(FieldValueRejected) as caught:
        proposals_for_selection(wiring, _STOCK_GRANT, limit=3)
    assert "product" not in str(caught.value)


def test_computing_proposals_writes_nothing(tmp_path: Path) -> None:
    database, wiring = _extended_wiring(tmp_path)
    statements: Sequence[str] = (
        "SELECT tenant, id, on_hand, reserved_stock, target_stock, supplier_id "
        "FROM products ORDER BY tenant, id",
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name",
    )

    def _dump() -> tuple[tuple[tuple[object, ...], ...], ...]:
        with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as conn:
            return tuple(tuple(conn.execute(sql).fetchall()) for sql in statements)

    before = _dump()
    proposal_for_product(wiring, _STOCK_GRANT, "product-1")
    assert proposals_for_selection(wiring, _STOCK_GRANT, limit=3)
    assert _dump() == before
