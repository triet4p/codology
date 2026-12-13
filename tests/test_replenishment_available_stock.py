"""Read-only derived ``available_stock`` over the reserved-stock binding.

Expected values are hand-computed from the reserved fixture seed and
cross-checked with raw observer SQL on a separate connection; the
product code under test is the governed read plus the derived
projection. A legitimately fully reserved product projects to ``0`` by
subtraction, while missing, denied, mistyped, wrong-unit or
invariant-breaking sources refuse — never a substitute zero, never a
partial set. The pre-reservation journey keeps its established ``7/0``
decision quantities.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

import pytest

from codology.read.query import (
    Comparison,
    OrderBy,
    QueryPage,
    QueryPolicy,
    QueryRequest,
    ReadDenied,
    query,
)
from codology.read.schema import (
    FieldGrant,
    FieldValueRejected,
    LogicalSchema,
    ProjectionRefused,
    ReadProjection,
    ReadRequest,
    project,
)
from codology.read.schema import (
    FieldSpec as SchemaFieldSpec,
)
from examples.replenishment.available_stock import (
    RESERVED_BINDINGS,
    STOCK_UNIT,
    AvailableStockRefused,
    bind_reserved,
    product_stock_schema,
    project_available_stock,
    read_available_stock,
)
from examples.replenishment.binding import BINDINGS, TENANT, FixtureWiring, bind
from examples.replenishment.decision import decide_database
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import PRODUCT, Product
from examples.replenishment.reserved_fixture import create_reserved_fixture_database

_FULL_GRANT = FieldGrant(PRODUCT, frozenset({"on_hand", "reserved_stock"}))
_ALL_OPERATIONS = frozenset({"projection", "predicate", "order", "count", "cursor"})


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


def _project(values: Mapping[str, object], selected: tuple[str, ...]) -> ReadProjection:
    return project(
        product_stock_schema(),
        dict(values),
        ReadRequest(selected=selected),
        _FULL_GRANT,
    )


class _CountingProvider:
    """Delegate to the real provider while counting fetches."""

    def __init__(self, inner: object) -> None:
        self._inner = inner
        self.calls = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.calls += 1
        return self._inner.fetch(request)  # type: ignore[attr-defined]

    def codec_for(self, definition: object) -> object:
        method = getattr(self._inner, "codec_for", None)
        return None if method is None else method(definition)

    def query_binding_fingerprint(self, definition: object) -> object:
        method = getattr(self._inner, "query_binding_fingerprint", None)
        return None if method is None else method(definition)


def test_derived_matches_raw_sql_oracle(tmp_path: Path) -> None:
    database, wiring = _reserved_wiring(tmp_path)
    raw = _raw_products(database)
    assert raw == (
        ("product-1", 8, 3, 10),
        ("product-2", 5, 5, 10),
        ("product-3", 12, 2, 10),
    )

    derived = read_available_stock(wiring, _FULL_GRANT)

    # Hand oracle: on_hand - reserved_stock per raw row, same lab/lab keys.
    # The other-tenant product-1 control row never appears.
    expected = tuple((row[0], row[1] - row[2]) for row in raw)
    assert derived == expected == (("product-1", 5), ("product-2", 0), ("product-3", 10))
    # Shortage oracle over the derived values: sufficient stock yields 0.
    shortages = tuple(
        max(0, int(row[3]) - available) for row, (_, available) in zip(raw, derived, strict=True)
    )
    assert shortages == (5, 10, 0)


def test_reserved_change_changes_derived(tmp_path: Path) -> None:
    database, wiring = _reserved_wiring(tmp_path)
    assert read_available_stock(wiring, _FULL_GRANT)[0] == ("product-1", 5)

    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "UPDATE products SET reserved_stock = 6 WHERE tenant = 'lab' AND id = 'product-1'"
        )
        connection.commit()
    assert _raw_products(database)[0] == ("product-1", 8, 6, 10)

    assert read_available_stock(wiring, _FULL_GRANT)[0] == ("product-1", 2)


def test_derivation_is_read_only_and_stores_no_derived_column(tmp_path: Path) -> None:
    database, wiring = _reserved_wiring(tmp_path)
    with closing(sqlite3.connect(database)) as connection:
        columns = tuple(
            row[1] for row in connection.execute("PRAGMA table_info(products)").fetchall()
        )
    assert "reserved_stock" in columns
    assert "available_stock" not in columns

    product_columns = next(
        binding.columns for binding in RESERVED_BINDINGS if binding.identity == PRODUCT.identity
    )
    assert "reserved_stock" in product_columns
    assert "available_stock" not in product_columns

    before = _raw_products(database)
    read_available_stock(wiring, _FULL_GRANT)
    assert _raw_products(database) == before


def test_governed_query_never_serves_derived_as_stored_field(tmp_path: Path) -> None:
    _, wiring = _reserved_wiring(tmp_path)
    counting = _CountingProvider(wiring.provider)
    # Even a policy naming the derived attribute cannot make the provider
    # serve it: rows carry only bound columns, and the derived value must
    # be projected from the typed sources instead.
    naming = QueryPolicy(
        PRODUCT,
        "lab-reader",
        TENANT,
        _ALL_OPERATIONS,
        {
            "projection": frozenset({"available_stock", "on_hand"}),
            "predicate": frozenset(),
            "order": frozenset({"id"}),
        },
        "policy-1",
    )
    page = query(
        provider=counting,  # type: ignore[arg-type]
        principal=wiring.principal,
        grant=wiring.grants[PRODUCT],
        from_=PRODUCT,
        target=Product,
        order=OrderBy("id"),
        policy=naming,
    )
    assert page.rows
    assert "on_hand" in page.rows[0].values
    assert "available_stock" not in page.rows[0].values

    # Filtering on the derived attribute is refused before any fetch when
    # the policy does not grant it, like every other ungranted field.
    denying = QueryPolicy(
        PRODUCT,
        "lab-reader",
        TENANT,
        _ALL_OPERATIONS,
        {
            "projection": frozenset({"on_hand", "reserved_stock"}),
            "predicate": frozenset(),
            "order": frozenset({"id"}),
        },
        "policy-2",
    )
    counting.calls = 0
    with pytest.raises(ReadDenied):
        query(
            provider=counting,  # type: ignore[arg-type]
            principal=wiring.principal,
            grant=wiring.grants[PRODUCT],
            from_=PRODUCT,
            target=Product,
            order=OrderBy("id"),
            predicate=Comparison("available_stock", "==", 5),
            policy=denying,
        )
    assert counting.calls == 0


def test_denied_or_absent_authority_refuses_whole_set(tmp_path: Path) -> None:
    _, wiring = _reserved_wiring(tmp_path)
    denied = FieldGrant(PRODUCT, frozenset({"on_hand"}))
    with pytest.raises(ProjectionRefused):
        read_available_stock(wiring, denied)
    with pytest.raises(ProjectionRefused):
        read_available_stock(wiring, None)


def test_missing_reserved_source_refuses_instead_of_zero() -> None:
    projection = _project({"on_hand": 8}, ("on_hand",))
    with pytest.raises(AvailableStockRefused):
        project_available_stock(projection)


def test_wrong_unit_refuses_instead_of_zero() -> None:
    spec = SchemaFieldSpec(
        lambda value: type(value) is int,
        True,
        False,
        descriptive={"unit": "cases"},
    )
    schema = LogicalSchema(PRODUCT, Product, {"on_hand": spec, "reserved_stock": spec})
    projection = project(
        schema,
        {"on_hand": 8, "reserved_stock": 3},
        ReadRequest(selected=("on_hand", "reserved_stock")),
        _FULL_GRANT,
    )
    with pytest.raises(AvailableStockRefused):
        project_available_stock(projection)


def test_wrong_type_refuses_instead_of_zero() -> None:
    with pytest.raises(FieldValueRejected):
        _project({"on_hand": 8, "reserved_stock": "3"}, ("on_hand", "reserved_stock"))
    with pytest.raises(FieldValueRejected):
        _project({"on_hand": 8, "reserved_stock": True}, ("on_hand", "reserved_stock"))
    with pytest.raises(FieldValueRejected):
        _project({"on_hand": 8.0, "reserved_stock": 3}, ("on_hand", "reserved_stock"))


@pytest.mark.parametrize(
    "values",
    (
        {"on_hand": 3, "reserved_stock": 5},
        {"on_hand": -1, "reserved_stock": 0},
        {"on_hand": 8, "reserved_stock": -1},
    ),
)
def test_invariant_violation_refuses_instead_of_zero(values: dict[str, object]) -> None:
    projection = _project(values, ("on_hand", "reserved_stock"))
    with pytest.raises(AvailableStockRefused):
        project_available_stock(projection)


def test_fully_reserved_projects_to_zero_by_subtraction() -> None:
    projection = _project({"on_hand": 5, "reserved_stock": 5}, ("on_hand", "reserved_stock"))
    assert project_available_stock(projection) == 0


def test_profile_without_reservation_source_has_no_derived_value(tmp_path: Path) -> None:
    base_columns = next(
        binding.columns for binding in BINDINGS if binding.identity == PRODUCT.identity
    )
    assert "reserved_stock" not in base_columns

    database = create_fixture_database(tmp_path / "inventory.sqlite")
    wiring = bind(database)
    with pytest.raises(FieldValueRejected):
        read_available_stock(wiring, _FULL_GRANT)


def test_pre_reservation_journey_keeps_established_quantities(tmp_path: Path) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    proposals = decide_database(database)
    assert tuple((proposal.quantity, proposal.reason) for proposal in proposals) == (
        (7, "thiếu hàng"),
        (0, "đã đủ"),
    )


def test_stock_unit_is_the_declared_source_unit() -> None:
    schema = product_stock_schema()
    for field in ("on_hand", "reserved_stock", "target_stock"):
        assert schema.fields[field].descriptive["unit"] == STOCK_UNIT
