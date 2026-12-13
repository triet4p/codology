"""Expanded inventory fixture checked by an independent SQL observer.

The fixture database is file-backed SQLite created from its own seed SQL.
Expectations come from labeled read-only SELECT statements in
``object_set_oracle.sql`` executed over a separate ``mode=ro`` connection;
no provider or typed-query code produces the expected keys, link paths, or
counts. The base seed keeps exactly its original rows, and the expanded
seed keeps those rows identical inside the lab tenant and lab scope.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import cast

import pytest

from examples.replenishment.expanded_fixture import create_expanded_fixture_database
from examples.replenishment.fixture import create_fixture_database

_ORACLE_SQL = (
    Path(__file__).resolve().parents[1]
    / "examples"
    / "replenishment"
    / "fixtures"
    / "object_set_oracle.sql"
)

Row = tuple[str | int, ...]

EXPECTED: dict[str, tuple[Row, ...]] = {
    "O01": (
        ("product-9", 0, 0, "warehouse-3", "supplier-1"),
        ("product-6", 1, 4, "warehouse-3", "supplier-2"),
        ("product-1", 3, 10, "warehouse-1", "supplier-1"),
        ("product-3", 3, 10, "warehouse-2", "supplier-2"),
        ("product-4", 5, 10, "warehouse-2", "supplier-1"),
        ("product-8", 7, 7, "warehouse-1", "supplier-2"),
        ("product-5", 10, 10, "warehouse-3", "supplier-3"),
        ("product-2", 12, 10, "warehouse-1", "supplier-1"),
        ("product-7", 20, 10, "warehouse-2", "supplier-3"),
    ),
    "O02": ((9,),),
    "O03": (
        ("product-6", 1, 4),
        ("product-1", 3, 10),
        ("product-3", 3, 10),
        ("product-4", 5, 10),
    ),
    "O04": ((4,),),
    "O05": (("product-6",), ("product-1",)),
    "O06": (("product-3",), ("product-4",)),
    "O07": (),
    "O08": (("product-6",),),
    "O09": (("product-1",), ("product-2",), ("product-8",)),
    "O10": (("product-3",), ("product-6",), ("product-8",)),
    "O11": (("product-1",), ("product-2",)),
    "O12": (
        ("product-6", "warehouse-3"),
        ("product-1", "warehouse-1"),
        ("product-3", "warehouse-2"),
        ("product-4", "warehouse-2"),
    ),
    "O13": (("warehouse-1",), ("warehouse-2",), ("warehouse-3",)),
    "O14": (
        ("product-6", "supplier-2"),
        ("product-1", "supplier-1"),
        ("product-3", "supplier-2"),
        ("product-4", "supplier-1"),
    ),
    "O15": (("supplier-1",), ("supplier-2",)),
    "O16": (("product-1",), ("product-3",)),
    "O17": (),
    "O18": ((0,),),
    "O19": (("product-1", "other"),),
    "O20": (("product-10", "audit"),),
    "O21": ((10,),),
    "O22": ((3,),),
    "O23": ((3,),),
    "O24": (("product-1",),),
    "O25": (("product-5",), ("product-6",), ("product-7",), ("product-9",)),
}

_BASE_PRODUCTS: tuple[Row, ...] = (
    ("product-1", "lab", "lab", "Sample Widget", "warehouse-1", "supplier-1", 3, 10, 1),
    ("product-2", "lab", "lab", "Sample Gadget", "warehouse-1", "supplier-1", 12, 10, 1),
)


def _oracle_queries() -> dict[str, str]:
    queries: dict[str, str] = {}
    label: str | None = None
    for raw in _ORACLE_SQL.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("-- O") and line.split()[1] in EXPECTED:
            label = line.split()[1]
        elif line.startswith("SELECT"):
            assert label is not None, "oracle statement without a label"
            queries[label] = line.rstrip(";").strip()
            label = None
    assert set(queries) == set(EXPECTED), "oracle labels and expectations drifted apart"
    return queries


@contextmanager
def _observed(path: Path) -> Generator[sqlite3.Connection]:
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        yield connection
    finally:
        connection.close()


def _run(connection: sqlite3.Connection, label: str) -> tuple[Row, ...]:
    rows = connection.execute(_oracle_queries()[label]).fetchall()
    return cast("tuple[Row, ...]", tuple(tuple(row) for row in rows))


@pytest.fixture
def expanded_database(tmp_path: Path) -> Path:
    return create_expanded_fixture_database(tmp_path / "inventory-expanded.sqlite")


@pytest.mark.parametrize("label", sorted(EXPECTED))
def test_oracle_query_matches_expected(label: str, expanded_database: Path) -> None:
    with _observed(expanded_database) as connection:
        assert _run(connection, label) == EXPECTED[label]


def test_filter_before_pagination_differs_from_paginate_then_filter(
    expanded_database: Path,
) -> None:
    # product-9 (on_hand 0, target 0) heads the unfiltered order but is
    # excluded by the replenishment filter, so taking the first unfiltered
    # page and filtering it yields a short page that the correct
    # filter-first page does not have.
    with _observed(expanded_database) as connection:
        assert _run(connection, "O08") != _run(connection, "O05")
        assert _run(connection, "O08") == (("product-6",),)
        assert _run(connection, "O05") == (("product-6",), ("product-1",))


def test_observer_queries_leave_the_database_file_unchanged(expanded_database: Path) -> None:
    before = hashlib.sha256(expanded_database.read_bytes()).hexdigest()
    with _observed(expanded_database) as connection:
        for label in sorted(EXPECTED):
            _run(connection, label)
    assert hashlib.sha256(expanded_database.read_bytes()).hexdigest() == before


def test_base_seed_rows_are_unchanged_and_kept_in_the_expanded_seed(
    tmp_path: Path, expanded_database: Path
) -> None:
    base = create_fixture_database(tmp_path / "inventory-base.sqlite")
    product_sql = (
        "SELECT id, tenant, scope, name, warehouse_id, supplier_id,"
        " on_hand, target_stock, version FROM products"
        " WHERE tenant = 'lab' AND scope = 'lab' ORDER BY id"
    )
    with closing(sqlite3.connect(f"file:{base.as_posix()}?mode=ro", uri=True)) as connection:
        assert tuple(tuple(row) for row in connection.execute(product_sql)) == _BASE_PRODUCTS
        warehouses = connection.execute("SELECT COUNT(*) FROM warehouses").fetchone()
        suppliers = connection.execute("SELECT COUNT(*) FROM suppliers").fetchone()
    assert warehouses == (1,)
    assert suppliers == (1,)
    with _observed(expanded_database) as connection:
        expanded_lab = tuple(tuple(row) for row in connection.execute(product_sql))
    for base_row in _BASE_PRODUCTS:
        assert base_row in expanded_lab


def test_expanded_seeder_refuses_to_overwrite(expanded_database: Path) -> None:
    with pytest.raises(FileExistsError):
        create_expanded_fixture_database(expanded_database)
