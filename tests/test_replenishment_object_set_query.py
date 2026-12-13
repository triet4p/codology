"""Composed typed queries over the expanded inventory object set.

One governed request composes conjunction/disjunction predicates, order,
keyset pagination and the filtered count over the same authorized product
set. Expected keys, order and counts are the expanded-fixture oracle values
in ``object_set_oracle.sql`` (observer SQL, no provider code): the full
lab/lab set ordered by ``on_hand`` then key, the head filters, the shared
head conjunction, the tie pair, the valid empty set, and the warehouse-3 /
supplier-3 disjunction. Refused shapes — wrong grant, wrong target, a field
outside policy, a cursor from another predicate/order/policy revision —
raise before any row, count or cursor is returned.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path

import pytest

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    AllOf,
    AnyOf,
    Comparison,
    InvalidCursor,
    OrderBy,
    Principal,
    QueryPage,
    QueryPolicy,
    QueryPredicate,
    QueryRequest,
    ReadDenied,
    ReadGrant,
    UnsupportedSecureQuery,
    query,
)
from examples.replenishment.binding import (
    TENANT,
    FixtureWiring,
    bind,
    read_permission,
)
from examples.replenishment.expanded_fixture import create_expanded_fixture_database
from examples.replenishment.model import PRODUCT, Product, Warehouse

_ALL_OPERATIONS = frozenset({"projection", "predicate", "order", "count", "cursor"})
_SYSTEM_FIELDS = frozenset({"id", "key", "version", "tenant", "scope"})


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


def _wiring(tmp_path: Path) -> tuple[Path, FixtureWiring]:
    database = create_expanded_fixture_database(tmp_path / "inventory-expanded.sqlite")
    return database, bind(database)


def _keys(page: QueryPage[Product]) -> tuple[str, ...]:
    return tuple(row.key for row in page.rows)


def _policy(
    *,
    predicate_fields: tuple[str, ...] = (),
    projection_fields: tuple[str, ...] = ("name", "on_hand"),
    order_fields: tuple[str, ...] = ("id",),
    operations: frozenset[str] = _ALL_OPERATIONS,
    revision: str = "policy-1",
) -> QueryPolicy:
    return QueryPolicy(
        PRODUCT,
        "lab-reader",
        TENANT,
        operations,
        {
            "projection": frozenset(projection_fields),
            "predicate": frozenset(predicate_fields),
            "order": frozenset(order_fields),
        },
        revision,
    )


def _query(
    wiring: FixtureWiring,
    provider: object,
    *,
    predicate: QueryPredicate | None = None,
    order: OrderBy | None = None,
    cursor: str | None = None,
    limit: int = 20,
    count_requested: bool = False,
    policy: QueryPolicy | None = None,
    principal: Principal | None = None,
    grant: ReadGrant | None = None,
    target: type[object] = Product,
) -> QueryPage[object]:
    return query(
        provider=provider,  # type: ignore[arg-type]
        principal=wiring.principal if principal is None else principal,
        grant=wiring.grants[PRODUCT] if grant is None else grant,
        from_=PRODUCT,
        target=target,  # type: ignore[arg-type]
        order=OrderBy("id") if order is None else order,
        predicate=predicate,
        cursor=cursor,
        limit=limit,
        count_requested=count_requested,
        policy=policy,
    )


def test_unfiltered_set_pages_match_oracle_order_and_count(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)

    page = wiring.query_products(order=OrderBy("on_hand"), limit=4, count_requested=True)
    assert _keys(page) == ("product-9", "product-6", "product-1", "product-3")
    assert page.count == 9
    assert page.next_cursor is not None

    page = wiring.query_products(
        order=OrderBy("on_hand"), limit=4, count_requested=True, cursor=page.next_cursor
    )
    assert _keys(page) == ("product-4", "product-8", "product-5", "product-2")
    assert page.count == 9
    assert page.next_cursor is not None

    page = wiring.query_products(
        order=OrderBy("on_hand"), limit=4, count_requested=True, cursor=page.next_cursor
    )
    assert _keys(page) == ("product-7",)
    assert page.count == 9
    assert page.next_cursor is None

    # The plain entry reads the same authorized lab/lab set by key.
    assert _keys(wiring.query_products()) == tuple(f"product-{n}" for n in range(1, 10))


def test_or_predicate_matches_oracle_over_two_pages(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)
    predicate = AnyOf(
        (
            Comparison("warehouse_id", "==", "warehouse-3"),
            Comparison("supplier_id", "==", "supplier-3"),
        )
    )

    page = wiring.query_products(predicate=predicate, limit=2, count_requested=True)
    assert _keys(page) == ("product-5", "product-6")
    assert page.count == 4
    assert page.next_cursor is not None

    page = wiring.query_products(
        predicate=predicate, limit=2, count_requested=True, cursor=page.next_cursor
    )
    assert _keys(page) == ("product-7", "product-9")
    assert page.count == 4
    assert page.next_cursor is None


def test_and_predicate_and_single_head_filters_match_oracle(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)

    shared = wiring.query_products(
        predicate=AllOf(
            (
                Comparison("warehouse_id", "==", "warehouse-1"),
                Comparison("supplier_id", "==", "supplier-1"),
            )
        ),
        count_requested=True,
    )
    assert _keys(shared) == ("product-1", "product-2")
    assert shared.count == 2

    warehouse = wiring.query_products(predicate=Comparison("warehouse_id", "==", "warehouse-1"))
    assert _keys(warehouse) == ("product-1", "product-2", "product-8")

    supplier = wiring.query_products(predicate=Comparison("supplier_id", "==", "supplier-2"))
    assert _keys(supplier) == ("product-3", "product-6", "product-8")


def test_changing_one_or_branch_changes_the_set(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)

    page = wiring.query_products(
        predicate=AnyOf(
            (
                Comparison("warehouse_id", "==", "warehouse-3"),
                Comparison("supplier_id", "==", "supplier-2"),
            )
        ),
        count_requested=True,
    )

    assert _keys(page) == ("product-3", "product-5", "product-6", "product-8", "product-9")
    assert page.count == 5


def test_and_of_or_nested_composition(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)

    page = wiring.query_products(
        predicate=AllOf(
            (
                AnyOf(
                    (
                        Comparison("warehouse_id", "==", "warehouse-3"),
                        Comparison("supplier_id", "==", "supplier-3"),
                    )
                ),
                Comparison("on_hand", ">=", 10),
            )
        ),
        count_requested=True,
    )

    assert _keys(page) == ("product-5", "product-7")
    assert page.count == 2


def test_filter_runs_before_pagination(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)
    # product-9 (on_hand 0) heads the unfiltered order; a literal
    # filter-first page still starts at product-6/product-1 with a full
    # page, where paginate-then-filter would return a short first page.
    page = wiring.query_products(
        predicate=Comparison("on_hand", ">", 0),
        order=OrderBy("on_hand"),
        limit=2,
        count_requested=True,
    )

    assert _keys(page) == ("product-6", "product-1")
    assert page.count == 8


def test_tie_break_and_valid_empty_set(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)

    tied = wiring.query_products(
        predicate=Comparison("on_hand", "==", 3), order=OrderBy("on_hand"), count_requested=True
    )
    assert _keys(tied) == ("product-1", "product-3")
    assert tied.count == 2

    empty = wiring.query_products(predicate=Comparison("on_hand", ">", 1000), count_requested=True)
    assert empty.rows == ()
    assert empty.count == 0
    assert empty.next_cursor is None


def test_descending_order_and_projection_policy(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)

    page = wiring.query_products(order=OrderBy("on_hand", "desc"), limit=3, count_requested=True)
    assert _keys(page) == ("product-7", "product-2", "product-5")
    assert page.count == 9

    projected = wiring.query_products(
        predicate=Comparison("on_hand", ">=", 10),
        order=OrderBy("on_hand"),
        count_requested=True,
        policy=_policy(
            predicate_fields=("on_hand",),
            projection_fields=("on_hand",),
            order_fields=("on_hand",),
        ),
    )
    assert _keys(projected) == ("product-5", "product-2", "product-7")
    assert projected.count == 3
    for row in projected.rows:
        assert set(row.values) <= _SYSTEM_FIELDS | {"on_hand"}
        assert "on_hand" in row.values
        assert "warehouse_id" not in row.values
        assert "name" not in row.values


def test_cursor_is_bound_to_predicate_order_and_policy_revision(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)
    counting = _CountingProvider(wiring.provider)
    predicate = AnyOf(
        (
            Comparison("warehouse_id", "==", "warehouse-3"),
            Comparison("supplier_id", "==", "supplier-3"),
        )
    )
    first = _query(wiring, counting, predicate=predicate, limit=2)
    assert first.next_cursor is not None
    calls = counting.calls

    changed_branch = AnyOf(
        (
            Comparison("warehouse_id", "==", "warehouse-3"),
            Comparison("supplier_id", "==", "supplier-2"),
        )
    )
    with pytest.raises(InvalidCursor):
        _query(wiring, counting, predicate=changed_branch, limit=2, cursor=first.next_cursor)

    conjunction = AllOf(
        (
            Comparison("warehouse_id", "==", "warehouse-3"),
            Comparison("supplier_id", "==", "supplier-3"),
        )
    )
    with pytest.raises(InvalidCursor):
        _query(wiring, counting, predicate=conjunction, limit=2, cursor=first.next_cursor)

    with pytest.raises(InvalidCursor):
        _query(
            wiring,
            counting,
            predicate=predicate,
            order=OrderBy("on_hand"),
            limit=2,
            cursor=first.next_cursor,
        )

    with pytest.raises(InvalidCursor):
        _query(wiring, counting, predicate=predicate, limit=2, cursor="not-a-cursor")

    assert counting.calls == calls

    policy = _policy(predicate_fields=("warehouse_id", "supplier_id"))
    issued = wiring.query_products(predicate=predicate, limit=2, policy=policy)
    assert issued.next_cursor is not None
    with pytest.raises(InvalidCursor):
        wiring.query_products(
            predicate=predicate,
            limit=2,
            cursor=issued.next_cursor,
            policy=_policy(predicate_fields=("warehouse_id", "supplier_id"), revision="policy-2"),
        )
    continued = wiring.query_products(
        predicate=predicate, limit=2, cursor=issued.next_cursor, policy=policy
    )
    assert _keys(continued) == ("product-7", "product-9")


def test_refusals_return_no_partial_data(tmp_path: Path) -> None:
    database, wiring = _wiring(tmp_path)
    counting = _CountingProvider(wiring.provider)
    before = hashlib.sha256(database.read_bytes()).hexdigest()

    outsider = Principal("mallory", TENANT, frozenset())
    outsider_grant = ReadGrant("mallory", PRODUCT, TENANT, ("lab",), read_permission(PRODUCT))
    with pytest.raises(ReadDenied):
        _query(wiring, counting, principal=outsider, grant=outsider_grant)
    assert counting.calls == 0

    with pytest.raises(UnsupportedSecureQuery):
        _query(wiring, counting, target=Warehouse)
    assert counting.calls == 0

    with pytest.raises(UnsupportedSecureQuery):
        wiring.query_products(limit=0)

    with pytest.raises(UnsupportedSecureQuery):
        wiring.query_products(predicate=Comparison("secret_field", "==", "x"))

    # A policy that omits one disjunction branch field refuses the whole
    # request before the provider is called.
    narrow = _policy(predicate_fields=("warehouse_id",))
    with pytest.raises(ReadDenied):
        _query(
            wiring,
            counting,
            predicate=AnyOf(
                (
                    Comparison("warehouse_id", "==", "warehouse-3"),
                    Comparison("supplier_id", "==", "supplier-3"),
                )
            ),
            policy=narrow,
        )
    assert counting.calls == 0

    no_count = _policy(
        predicate_fields=("warehouse_id",),
        operations=_ALL_OPERATIONS - {"count"},
    )
    with pytest.raises(ReadDenied):
        _query(
            wiring,
            counting,
            predicate=Comparison("warehouse_id", "==", "warehouse-3"),
            count_requested=True,
            policy=no_count,
        )
    assert counting.calls == 0

    with pytest.raises(UnsupportedSecureQuery):
        AnyOf(())
    with pytest.raises(UnsupportedSecureQuery):
        Comparison("on_hand", "==", [3])  # type: ignore[arg-type]

    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_grants_cover_only_the_lab_product_set(tmp_path: Path) -> None:
    _, wiring = _wiring(tmp_path)
    grants: Mapping[DefinitionKey, ReadGrant] = wiring.grants

    assert grants[PRODUCT].tenant == TENANT
    assert grants[PRODUCT].scopes == ("lab",)
    page = wiring.query_products(count_requested=True)
    assert page.count == 9
    assert all(row.values.get("tenant", TENANT) == TENANT for row in page.rows)
