"""One-product shortage from the derived available stock, through the gate.

Expected shortages are hand-computed from the reserved fixture seed
(``on_hand``/``reserved_stock``/``target_stock`` per raw row) and decided by
the declared Function through its call gate; the product code under test is
the governed read, the typed derivation, and the gate invocation. Invalid
stock data refuses before the Function is called, a wrong Function revision
refuses at bind time, and a caller without the invoke permission is refused
by the gate. The pre-existing on-hand journey keeps its established ``7/0``
quantities and its ``on_hand`` meaning.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from codology import DefinitionKey
from codology.actions.function_call import (
    FunctionCallDenied,
    bind_function,
    bind_function_contract,
    call_function,
)
from codology.adapters.value_codec import FieldCodec
from codology.model.snapshot import snapshot
from codology.model.value_types import LogicalType
from codology.read.query import Principal
from codology.read.schema import (
    FieldGrant,
    ProjectionRefused,
    ReadProjection,
    ReadRequest,
    project,
)
from examples.replenishment.available_shortage import (
    bind_available_shortage_gate,
    shortage_for_product,
    shortage_for_projection,
)
from examples.replenishment.available_stock import (
    AvailableStockRefused,
    bind_reserved,
    product_stock_schema,
)
from examples.replenishment.binding import READER_IDENTITY, TENANT, FixtureWiring
from examples.replenishment.decision import decide_database
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import (
    PRODUCT,
    REPLENISHMENT_QUANTITY,
    REPLENISHMENT_QUANTITY_PERMISSION,
    link_model,
)
from examples.replenishment.reserved_fixture import create_reserved_fixture_database

_STOCK_GRANT = FieldGrant(PRODUCT, frozenset({"on_hand", "reserved_stock", "target_stock"}))
_SELECTED = ("on_hand", "reserved_stock", "target_stock")


def _reserved_wiring(tmp_path: Path) -> tuple[Path, FixtureWiring]:
    database = create_reserved_fixture_database(tmp_path / "inventory-reserved.sqlite")
    return database, bind_reserved(database)


def _raw_products(database: Path) -> tuple[tuple[str, int, int, int], ...]:
    with closing(sqlite3.connect(database)) as connection:
        rows = connection.execute(
            "SELECT id, on_hand, reserved_stock, target_stock FROM products "
            "WHERE tenant = 'lab' AND scope = 'lab' ORDER BY id"
        ).fetchall()
    return tuple((str(row[0]), int(row[1]), int(row[2]), int(row[3])) for row in rows)


def _project(values: Mapping[str, object]) -> ReadProjection:
    return project(
        product_stock_schema(),
        dict(values),
        ReadRequest(selected=_SELECTED),
        _STOCK_GRANT,
    )


def _int_codec(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def _on_hand_shortage(on_hand: int, target_stock: int) -> int:
    """Decide through the pre-existing on-hand Function and its gate."""
    linked = link_model()
    published = snapshot(linked)
    bound = bind_function(published, REPLENISHMENT_QUANTITY)
    contract = bind_function_contract(
        linked,
        bound,
        {"on_hand": _int_codec("on_hand"), "target_stock": _int_codec("target_stock")},
        _int_codec("result"),
    )
    result = call_function(
        published=published,
        bound=bound,
        linked=linked,
        principal=Principal(
            READER_IDENTITY, TENANT, frozenset({REPLENISHMENT_QUANTITY_PERMISSION})
        ),
        contract=contract,
        parameters={"on_hand": on_hand, "target_stock": target_stock},
    )
    return cast(int, result.value)


def test_shortage_for_8_3_10_uses_derived_available_stock(tmp_path: Path) -> None:
    database, wiring = _reserved_wiring(tmp_path)
    assert _raw_products(database)[0] == ("product-1", 8, 3, 10)

    # Hand oracle: available = 8 - 3 = 5; shortage = max(0, 10 - 5) = 5.
    # The on-hand figure alone would give 2, so 5 proves the derived value
    # — not on-hand — drove the decision.
    assert shortage_for_product(wiring, _STOCK_GRANT, "product-1") == 5


def test_sufficient_derived_stock_needs_nothing(tmp_path: Path) -> None:
    _, wiring = _reserved_wiring(tmp_path)

    # product-3: available = 12 - 2 = 10, target 10 — exactly sufficient.
    assert shortage_for_product(wiring, _STOCK_GRANT, "product-3") == 0


def test_fully_reserved_product_needs_the_full_target(tmp_path: Path) -> None:
    _, wiring = _reserved_wiring(tmp_path)

    # product-2: available = 5 - 5 = 0 by subtraction, so the shortage is
    # the full target — a computed value, distinct from every refusal.
    assert shortage_for_product(wiring, _STOCK_GRANT, "product-2") == 10


def test_invariant_violation_refuses_before_the_function() -> None:
    projection = _project({"on_hand": 3, "reserved_stock": 5, "target_stock": 10})

    with pytest.raises(AvailableStockRefused):
        shortage_for_projection(bind_available_shortage_gate(), projection)
    # Even a caller without the invoke permission meets the data refusal
    # first: invalid stock never reaches the Function gate.
    with pytest.raises(AvailableStockRefused):
        shortage_for_projection(bind_available_shortage_gate(permissions=()), projection)


def test_wrong_function_revision_refuses_at_bind() -> None:
    wrong = DefinitionKey("replenishment.available_stock_shortage", "2.0.0")

    with pytest.raises(Exception, match="no published definition"):
        bind_available_shortage_gate(function=wrong)


def test_revoked_invoke_permission_refuses_the_call() -> None:
    projection = _project({"on_hand": 8, "reserved_stock": 3, "target_stock": 10})

    with pytest.raises(FunctionCallDenied):
        shortage_for_projection(bind_available_shortage_gate(permissions=()), projection)
    # The same typed data decides once the permission is present again.
    assert shortage_for_projection(bind_available_shortage_gate(), projection) == 5


def test_computing_the_shortage_writes_nothing(tmp_path: Path) -> None:
    database, wiring = _reserved_wiring(tmp_path)
    before = _raw_products(database)
    with closing(sqlite3.connect(database)) as connection:
        tables_before = tuple(
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
        )

    assert shortage_for_product(wiring, _STOCK_GRANT, "product-1") == 5

    assert _raw_products(database) == before
    with closing(sqlite3.connect(database)) as connection:
        tables_after = tuple(
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
        )
    assert tables_after == tables_before


def test_denied_authority_and_unknown_product_refuse(tmp_path: Path) -> None:
    _, wiring = _reserved_wiring(tmp_path)

    with pytest.raises(ProjectionRefused):
        shortage_for_product(wiring, None, "product-1")
    with pytest.raises(LookupError):
        shortage_for_product(wiring, _STOCK_GRANT, "product-absent")


def test_both_functions_share_the_shortage_rule_and_old_meaning(tmp_path: Path) -> None:
    gate = bind_available_shortage_gate()
    for stock, target in ((5, 10), (10, 10), (12, 5), (0, 0), (3, 10)):
        derived = shortage_for_projection(
            gate,
            _project({"on_hand": stock, "reserved_stock": 0, "target_stock": target}),
        )
        assert derived == _on_hand_shortage(stock, target) == max(0, target - stock)

    # The old interface still reads its first input as on-hand: 8 on hand
    # against a target of 10 needs 2, regardless of any reservation.
    assert _on_hand_shortage(8, 10) == 2

    database = create_fixture_database(tmp_path / "inventory.sqlite")
    proposals = decide_database(database)
    assert tuple((proposal.quantity, proposal.reason) for proposal in proposals) == (
        (7, "thiếu hàng"),
        (0, "đã đủ"),
    )
