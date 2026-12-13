"""Whole-set Link traversal from a filtered Product set.

Starting from the replenishment-needing products of the expanded fixture
(oracle O03), the declared ``warehouse`` and ``supplier`` links are traversed
as one governed whole-set operation: the per-product mapping matches the
observer link paths (O12/O14), the distinct targets match the observer
distinct sets (O13/O15), a valid foreign-key change moves exactly that
product's path, and a blocked edge/target or a broken required link refuses
the whole traversal without returning a partial mapping. Expectations are
produced by read-only SQL over the same file, never by the traversal code.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import cast

import pytest

from codology.adapters.sqlite.link_execution import (
    LinkExecutionRejected,
    LinkStateCorruption,
)
from codology.read.query import (
    Comparison,
    OrderBy,
    Principal,
    QueryPolicy,
    QueryRow,
    ReadGrant,
)
from examples.replenishment.binding import (
    READER_IDENTITY,
    TENANT,
    FixtureWiring,
    bind,
    read_permission,
)
from examples.replenishment.expanded_fixture import create_expanded_fixture_database
from examples.replenishment.model import (
    PRODUCT,
    SUPPLIER,
    WAREHOUSE,
    Product,
)

_OPERATIONS = frozenset({"projection", "predicate", "order", "count", "cursor"})

_WAREHOUSE_PATH_SQL = (
    "SELECT p.id, w.id FROM products AS p"
    " JOIN warehouses AS w ON w.tenant = p.tenant AND w.id = p.warehouse_id"
    " WHERE p.tenant = 'lab' AND p.scope = 'lab' AND p.on_hand < p.target_stock"
    " ORDER BY p.on_hand ASC, p.id ASC"
)
_SUPPLIER_PATH_SQL = (
    "SELECT p.id, s.id FROM products AS p"
    " JOIN suppliers AS s ON s.tenant = p.tenant AND s.id = p.supplier_id"
    " WHERE p.tenant = 'lab' AND p.scope = 'lab' AND p.on_hand < p.target_stock"
    " ORDER BY p.on_hand ASC, p.id ASC"
)
_WAREHOUSE_DISTINCT_SQL = (
    "SELECT DISTINCT p.warehouse_id FROM products AS p"
    " WHERE p.tenant = 'lab' AND p.scope = 'lab' AND p.on_hand < p.target_stock"
    " ORDER BY p.warehouse_id ASC"
)
_SUPPLIER_DISTINCT_SQL = (
    "SELECT DISTINCT p.supplier_id FROM products AS p"
    " WHERE p.tenant = 'lab' AND p.scope = 'lab' AND p.on_hand < p.target_stock"
    " ORDER BY p.supplier_id ASC"
)


def _wiring(tmp_path: Path) -> tuple[Path, FixtureWiring]:
    database = create_expanded_fixture_database(tmp_path / "inventory-expanded.sqlite")
    return database, bind(database)


def _needs(wiring: FixtureWiring) -> tuple[QueryRow[Product], ...]:
    """The replenishment-needing set (O03) in oracle filter order."""
    page = wiring.query_products(order=OrderBy("on_hand"), limit=20)
    needs = tuple(
        row
        for row in page.rows
        if cast(int, row.values["on_hand"]) < cast(int, row.values["target_stock"])
    )
    assert tuple(row.key for row in needs) == (
        "product-6",
        "product-1",
        "product-3",
        "product-4",
    )
    return needs


def _observed(database: Path, sql: str) -> tuple[tuple[str, ...], ...]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as conn:
        return tuple(cast("tuple[str, ...]", tuple(row)) for row in conn.execute(sql))


def _update(database: Path, *statements: str) -> None:
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        for statement in statements:
            conn.execute(statement)
        conn.commit()


def _mapping(wiring_result: object) -> tuple[tuple[str, str], ...]:
    by_product = cast(Mapping[str, QueryRow[object]], wiring_result.by_product)  # type: ignore[attr-defined]
    return tuple((key, row.key) for key, row in by_product.items())


def test_warehouse_and_supplier_sets_match_observer_paths_and_distinct(
    tmp_path: Path,
) -> None:
    database, wiring = _wiring(tmp_path)
    sources = _needs(wiring)

    warehouses = wiring.warehouses_of(sources)
    assert _mapping(warehouses) == _observed(database, _WAREHOUSE_PATH_SQL)
    assert _mapping(warehouses) == (
        ("product-6", "warehouse-3"),
        ("product-1", "warehouse-1"),
        ("product-3", "warehouse-2"),
        ("product-4", "warehouse-2"),
    )
    # Two products share warehouse-2: one distinct target row, first-seen order.
    assert tuple(row.key for row in warehouses.targets) == (
        "warehouse-3",
        "warehouse-1",
        "warehouse-2",
    )
    assert tuple(sorted(row.key for row in warehouses.targets)) == tuple(
        row[0] for row in _observed(database, _WAREHOUSE_DISTINCT_SQL)
    )
    assert warehouses.by_product["product-3"] is warehouses.by_product["product-4"]
    assert warehouses.targets[2].values["name"] == "North Warehouse"
    assert all(row.definition == WAREHOUSE for row in warehouses.targets)

    suppliers = wiring.suppliers_of(sources)
    assert _mapping(suppliers) == _observed(database, _SUPPLIER_PATH_SQL)
    assert _mapping(suppliers) == (
        ("product-6", "supplier-2"),
        ("product-1", "supplier-1"),
        ("product-3", "supplier-2"),
        ("product-4", "supplier-1"),
    )
    assert tuple(row.key for row in suppliers.targets) == ("supplier-2", "supplier-1")
    assert tuple(sorted(row.key for row in suppliers.targets)) == tuple(
        row[0] for row in _observed(database, _SUPPLIER_DISTINCT_SQL)
    )
    assert suppliers.by_product["product-6"] is suppliers.by_product["product-3"]
    assert all(row.definition == SUPPLIER for row in suppliers.targets)


def test_valid_fk_change_moves_only_that_product_path(tmp_path: Path) -> None:
    database, wiring = _wiring(tmp_path)
    before = wiring.warehouses_of(_needs(wiring))
    assert tuple(row.key for row in before.targets) == (
        "warehouse-3",
        "warehouse-1",
        "warehouse-2",
    )

    _update(
        database,
        "UPDATE products SET warehouse_id = 'warehouse-3'"
        " WHERE tenant = 'lab' AND id = 'product-4'",
    )
    changed_wiring = bind(database)
    after = changed_wiring.warehouses_of(_needs(changed_wiring))

    assert _mapping(after) == _observed(database, _WAREHOUSE_PATH_SQL)
    assert after.by_product["product-4"].key == "warehouse-3"
    for key in ("product-6", "product-1", "product-3"):
        assert after.by_product[key].key == before.by_product[key].key
    # warehouse-2 is still reached, now only through product-3.
    assert tuple(row.key for row in after.targets) == (
        "warehouse-3",
        "warehouse-1",
        "warehouse-2",
    )
    assert [key for key, row in after.by_product.items() if row.key == "warehouse-2"] == [
        "product-3"
    ]
    # The other declared edge is untouched by the warehouse FK change.
    assert _mapping(changed_wiring.suppliers_of(_needs(changed_wiring))) == (
        ("product-6", "supplier-2"),
        ("product-1", "supplier-1"),
        ("product-3", "supplier-2"),
        ("product-4", "supplier-1"),
    )


def test_blocked_target_and_edge_refuse_whole_set(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)
    sources = _needs(wiring)

    # Target authority blocked: the principal holds no warehouse read.
    denied = replace(
        wiring,
        principal=Principal(
            READER_IDENTITY,
            TENANT,
            frozenset({read_permission(PRODUCT), read_permission(SUPPLIER)}),
        ),
    )
    with pytest.raises(LinkExecutionRejected):
        denied.warehouses_of(sources)

    # Target grant wider than the source seal: the hop is refused.
    widened = replace(
        wiring,
        grants=MappingProxyType(
            {
                **wiring.grants,
                WAREHOUSE: ReadGrant(
                    READER_IDENTITY, WAREHOUSE, TENANT, ("lab", "audit"), read_permission(WAREHOUSE)
                ),
            }
        ),
    )
    with pytest.raises(LinkExecutionRejected):
        widened.warehouses_of(sources)

    # Edge blocked at the source: a policy that does not project the
    # foreign key leaves the declared link untraversable for the set.
    narrow = QueryPolicy(
        PRODUCT,
        READER_IDENTITY,
        TENANT,
        _OPERATIONS,
        {
            "projection": frozenset({"on_hand"}),
            "predicate": frozenset(),
            "order": frozenset({"id"}),
        },
        "policy-1",
    )
    projected = wiring.query_products(policy=narrow, limit=20)
    assert projected.rows
    assert all("warehouse_id" not in row.values for row in projected.rows)
    with pytest.raises(LinkExecutionRejected):
        wiring.warehouses_of(projected.rows)


def test_broken_required_link_late_in_set_refuses_without_partial(
    tmp_path: Path,
) -> None:
    database, wiring = _wiring(tmp_path)
    sources = _needs(wiring)
    # The first three products traverse fine on their own.
    assert wiring.warehouses_of(sources[:3]).by_product["product-3"].key == "warehouse-2"

    # product-4 (last in filter order) now points at a warehouse that only
    # exists in the audit scope: the FK is valid, the required target is
    # outside the lab grant scope.
    _update(
        database,
        "INSERT INTO warehouses (id, tenant, scope, name, version)"
        " VALUES ('warehouse-9', 'lab', 'audit', 'Audit Warehouse', 1)",
        "UPDATE products SET warehouse_id = 'warehouse-9'"
        " WHERE tenant = 'lab' AND id = 'product-4'",
    )
    changed_wiring = bind(database)
    with pytest.raises(LinkStateCorruption):
        changed_wiring.warehouses_of(_needs(changed_wiring))


def test_empty_set_and_duplicate_source(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)

    empty = wiring.query_products(predicate=Comparison("on_hand", ">", 1000))
    assert empty.rows == ()
    result = wiring.warehouses_of(empty.rows)
    assert dict(result.by_product) == {}
    assert result.targets == ()

    sources = _needs(wiring)
    with pytest.raises(ValueError, match="duplicate source product"):
        wiring.warehouses_of((sources[0], *sources))
