"""Set shortage from the derived available stock, through the Function gate.

Expected values come from an independent read-only SQL observer over the
same file (never from the code under test): raw ``on_hand`` /
``reserved_stock`` / ``target_stock`` per lab row, with the shortage
hand-computed as ``max(0, target - (on_hand - reserved))``. The set entry
resolves its own selection under the wiring's grant and pages internally,
so a fixture larger than one page must yield every member, a predicate
must filter before pagination, and a valid empty selection yields ``()``.
Every refusal — revoked invoke permission, denied source field, denied
policy operation, or one invalid member — returns nothing: no partial
tuple, and the exception text carries no key or count.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from codology.actions.function_call import FunctionCallDenied
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    Comparison,
    QueryPage,
    QueryPolicy,
    QueryRequest,
    ReadDenied,
)
from codology.read.schema import (
    FieldGrant,
    FieldValueRejected,
    ProjectionRefused,
)
from examples.replenishment.available_shortage import bind_available_shortage_gate
from examples.replenishment.available_shortage_set import shortages_for_selection
from examples.replenishment.available_stock import bind_reserved
from examples.replenishment.binding import TENANT, FixtureWiring
from examples.replenishment.model import PRODUCT
from examples.replenishment.reserved_fixture import create_reserved_fixture_database

_STOCK_GRANT = FieldGrant(PRODUCT, frozenset({"on_hand", "reserved_stock", "target_stock"}))
_ALL_OPERATIONS = frozenset({"projection", "predicate", "order", "count", "cursor"})

# Extra lab rows over the reserved seed (product-1..3), added by raw SQL so
# the authorized membership exceeds one page at the limits used below.
_EXTRA_PRODUCTS: tuple[tuple[str, int, int, int], ...] = (
    ("product-4", 4, 1, 10),  # available 3, shortage 7
    ("product-5", 20, 5, 10),  # available 15, shortage 0
    ("product-6", 0, 0, 6),  # available 0, shortage 6
    ("product-7", 9, 9, 9),  # available 0, shortage 9
    ("product-8", 15, 0, 15),  # available 15, shortage 0
)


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


def _observed(database: Path, where: str = "") -> tuple[tuple[str, int], ...]:
    """Observer oracle: (key, shortage) per lab row, hand-computed from raw SQL."""
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT id, on_hand, reserved_stock, target_stock FROM products "
            f"WHERE tenant = 'lab' AND scope = 'lab' {where} ORDER BY id"
        ).fetchall()
    return tuple((str(row[0]), max(0, int(row[3]) - (int(row[1]) - int(row[2])))) for row in rows)


def _policy(*, operations: frozenset[str] = _ALL_OPERATIONS) -> QueryPolicy:
    return QueryPolicy(
        PRODUCT,
        "lab-reader",
        TENANT,
        operations,
        {
            "projection": frozenset({"on_hand", "reserved_stock", "target_stock"}),
            "predicate": frozenset({"target_stock"}),
            "order": frozenset({"id"}),
        },
        "policy-1",
    )


def test_set_covers_all_pages_of_the_authorized_query(tmp_path: Path) -> None:
    database, wiring = _extended_wiring(tmp_path)
    counted, counting = _counted(wiring)

    result = shortages_for_selection(counted, _STOCK_GRANT, limit=3)

    # Eight lab members at three per page: a first-page-only cut would
    # return three rows; the whole membership must arrive, in key order.
    assert counting.calls == 3
    assert result == _observed(database)
    assert result == (
        ("product-1", 5),
        ("product-2", 10),
        ("product-3", 0),
        ("product-4", 7),
        ("product-5", 0),
        ("product-6", 6),
        ("product-7", 9),
        ("product-8", 0),
    )


def test_set_predicate_filters_before_pagination(tmp_path: Path) -> None:
    database, wiring = _extended_wiring(tmp_path)

    result = shortages_for_selection(
        wiring,
        _STOCK_GRANT,
        predicate=Comparison("target_stock", ">=", 10),
        policy=_policy(),
        limit=2,
    )

    # Filtered membership (target 10 or more) is six rows over three pages;
    # paginate-then-filter would short-change the pages and the set.
    assert result == _observed(database, "AND target_stock >= 10")
    assert tuple(key for key, _ in result) == (
        "product-1",
        "product-2",
        "product-3",
        "product-4",
        "product-5",
        "product-8",
    )


def test_empty_selection_returns_empty_result(tmp_path: Path) -> None:
    _, wiring = _extended_wiring(tmp_path)

    result = shortages_for_selection(
        wiring, _STOCK_GRANT, predicate=Comparison("on_hand", ">", 1000)
    )

    assert result == ()


def test_revoked_invoke_permission_refuses_without_reading_or_leaking(tmp_path: Path) -> None:
    _, wiring = _extended_wiring(tmp_path)
    counted, counting = _counted(wiring)
    revoked = bind_available_shortage_gate(permissions=())

    with pytest.raises(FunctionCallDenied) as caught:
        shortages_for_selection(counted, _STOCK_GRANT, gate=revoked)

    # Refusal precedes any read, and its text carries no key or count.
    assert counting.calls == 0
    assert str(caught.value) == "the function call was refused by the read gate."
    assert "product" not in str(caught.value)

    # Even the empty result is a membership fact a revoked caller must not get.
    with pytest.raises(FunctionCallDenied):
        shortages_for_selection(
            counted,
            _STOCK_GRANT,
            gate=revoked,
            predicate=Comparison("on_hand", ">", 1000),
        )
    assert counting.calls == 0


def test_denied_source_field_refuses_the_whole_set(tmp_path: Path) -> None:
    _, wiring = _extended_wiring(tmp_path)
    denied = FieldGrant(PRODUCT, frozenset({"on_hand", "target_stock"}))

    with pytest.raises(ProjectionRefused):
        shortages_for_selection(wiring, denied)
    with pytest.raises(ProjectionRefused):
        shortages_for_selection(wiring, None)


def test_invalid_canary_member_refuses_the_whole_set_without_leaking(tmp_path: Path) -> None:
    database, wiring = _extended_wiring(tmp_path)
    _execute(
        database,
        "INSERT INTO products "
        "(id, tenant, scope, name, warehouse_id, supplier_id,"
        " on_hand, reserved_stock, target_stock, version) VALUES "
        "('product-canary', 'lab', 'lab', 'Bad', 'warehouse-1', 'supplier-1', 'many', 0, 10, 1)",
    )

    # One mistyped member poisons the set: no partial tuple is returned and
    # the refusal names neither the canary nor any member.
    with pytest.raises(FieldValueRejected) as caught:
        shortages_for_selection(wiring, _STOCK_GRANT, limit=3)
    assert "product" not in str(caught.value)


def test_policy_without_predicate_operation_refuses_before_fetch(tmp_path: Path) -> None:
    _, wiring = _extended_wiring(tmp_path)
    counted, counting = _counted(wiring)
    denying = _policy(operations=_ALL_OPERATIONS - {"predicate"})

    with pytest.raises(ReadDenied):
        shortages_for_selection(
            counted,
            _STOCK_GRANT,
            predicate=Comparison("target_stock", ">=", 10),
            policy=denying,
        )
    assert counting.calls == 0


def test_computing_the_set_writes_nothing(tmp_path: Path) -> None:
    database, wiring = _extended_wiring(tmp_path)
    statements: Sequence[str] = (
        "SELECT id, on_hand, reserved_stock, target_stock FROM products ORDER BY tenant, id",
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name",
    )

    def _dump() -> tuple[tuple[tuple[object, ...], ...], ...]:
        with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as conn:
            return tuple(tuple(conn.execute(sql).fetchall()) for sql in statements)

    before = _dump()
    assert shortages_for_selection(wiring, _STOCK_GRANT, limit=3)
    assert _dump() == before
