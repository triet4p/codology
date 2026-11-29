"""Public read and handler consumers of one logical schema on file-backed SQLite."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import fields
from pathlib import Path

import pytest

from codology import (
    AllOf,
    Comparison,
    FieldAuthority,
    FieldGrant,
    OrderBy,
    ProjectedPage,
    ProjectionRefused,
    QueryPage,
    QueryPredicate,
    QueryRequest,
    ReadRequest,
    SecureQueryProvider,
    VersionedRef,
    is_issued_ref,
    query_projection,
)
from examples.logical_projection import runtime


class _CountingProvider:
    """Observe whether a refused public request ever reached the provider."""

    def __init__(self, inner: SecureQueryProvider) -> None:
        self.inner = inner
        self.fetches = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.fetches += 1
        return self.inner.fetch(request)


def _orders(path: Path) -> tuple[str, int]:
    with closing(sqlite3.connect(path)) as connection:
        row = connection.execute(
            "SELECT status, version FROM purchase_orders WHERE id = 'PO-1'"
        ).fetchone()
    assert row is not None
    return str(row[0]), int(row[1])


def _read(
    database: Path,
    authority: FieldAuthority | None,
    observer: _CountingProvider,
    *,
    request: ReadRequest | None = None,
    order: OrderBy | None = None,
    predicate: QueryPredicate | None = None,
    count_requested: bool = True,
) -> ProjectedPage:
    return query_projection(
        provider=observer,
        principal=runtime.principal(),
        grant=runtime.read_grant(),
        schema=runtime.ORDER_SCHEMA,
        request=request if request is not None else ReadRequest(("status", "note")),
        authority=authority,
        order=order if order is not None else OrderBy("status"),
        predicate=predicate,
        count_requested=count_requested,
    )


def test_public_query_projection_reads_real_rows_with_schema_semantics(tmp_path: Path) -> None:
    database = runtime.build_database(tmp_path / "projection.sqlite3")
    page = runtime.read_projection(database, runtime.fixture_authority())

    assert page.count == 2
    assert [entry.projection.status for entry in page.rows] == [
        "APPROVED",
        "PENDING_APPROVAL",
    ]
    assert [entry.ref.key for entry in page.rows] == ["PO-2", "PO-1"]
    assert all(entry.ref.definition == runtime.ORDER for entry in page.rows)

    approved = page.rows[0].projection
    pending = page.rows[1].projection
    assert set(approved.values) == {"status", "note"}
    assert approved.note == "ready"
    assert pending.note is None
    assert "tax_id" not in pending.values
    assert "tax_id" not in dir(pending)
    assert pending.describe()["status"]["description"] == "order state"
    assert "tax_id" not in pending.describe()
    assert _orders(database) == ("PENDING_APPROVAL", 1)


def test_declared_handler_consumes_the_projected_view_of_a_resolved_order(
    tmp_path: Path,
) -> None:
    database = runtime.build_database(tmp_path / "handler.sqlite3")
    page = runtime.read_projection(database, runtime.fixture_authority())
    pending = next(entry for entry in page.rows if entry.projection.status == "PENDING_APPROVAL")

    assert runtime.invoke_read(database, pending.ref) == "COMMITTED"
    assert _orders(database) == ("PENDING_APPROVAL", 2)


@pytest.mark.parametrize(
    "authority",
    [None, FieldGrant(runtime.ORDER, frozenset({"status"}))],
    ids=("absent", "denied-note"),
)
def test_public_read_refuses_missing_or_partial_field_authority(
    tmp_path: Path, authority: FieldGrant | None
) -> None:
    database = runtime.build_database(tmp_path / "refusal.sqlite3")
    observer = _CountingProvider(runtime.provider(database))

    with pytest.raises(ProjectionRefused):
        _read(database, authority, observer)

    assert observer.fetches == 0
    assert _orders(database) == ("PENDING_APPROVAL", 1)


def test_denied_projection_field_refuses_before_provider_read(tmp_path: Path) -> None:
    database = runtime.build_database(tmp_path / "denied-projection.sqlite3")
    observer = _CountingProvider(runtime.provider(database))

    with pytest.raises(ProjectionRefused) as refused:
        _read(
            database,
            runtime.fixture_authority(),
            observer,
            request=ReadRequest(("status", "tax_id")),
        )

    assert "tax_id" not in str(refused.value)
    assert "TAX-" not in str(refused.value)
    assert observer.fetches == 0
    assert _orders(database) == ("PENDING_APPROVAL", 1)


@pytest.mark.parametrize(
    "order,predicate",
    [
        (OrderBy("tax_id"), None),
        (OrderBy("status"), Comparison("tax_id", "==", "TAX-2")),
        (
            OrderBy("status"),
            AllOf(
                (
                    Comparison("status", "==", "APPROVED"),
                    Comparison("tax_id", "==", "TAX-2"),
                )
            ),
        ),
    ],
    ids=("order", "filter", "nested-filter"),
)
def test_denied_query_field_is_refused_before_provider_read(
    tmp_path: Path, order: OrderBy, predicate: QueryPredicate | None
) -> None:
    database = runtime.build_database(tmp_path / "denied-query.sqlite3")
    observer = _CountingProvider(runtime.provider(database))

    with pytest.raises(ProjectionRefused) as refused:
        _read(database, runtime.fixture_authority(), observer, order=order, predicate=predicate)

    assert "tax_id" not in str(refused.value)
    assert "TAX-2" not in str(refused.value)
    assert observer.fetches == 0
    assert _orders(database) == ("PENDING_APPROVAL", 1)


def test_denied_field_refuses_even_when_its_filter_would_match_no_rows(tmp_path: Path) -> None:
    database = runtime.build_database(tmp_path / "denied-empty.sqlite3")
    observer = _CountingProvider(runtime.provider(database))

    with pytest.raises(ProjectionRefused):
        _read(
            database,
            runtime.fixture_authority(),
            observer,
            predicate=Comparison("tax_id", "==", "NO_SUCH_TAX"),
            count_requested=True,
        )

    assert observer.fetches == 0
    assert _orders(database) == ("PENDING_APPROVAL", 1)


def test_granted_empty_result_returns_a_real_empty_projected_page(tmp_path: Path) -> None:
    database = runtime.build_database(tmp_path / "granted-empty.sqlite3")
    observer = _CountingProvider(runtime.provider(database))

    page = _read(
        database,
        runtime.fixture_authority(),
        observer,
        predicate=Comparison("status", "==", "NO_SUCH_STATUS"),
        count_requested=True,
    )

    assert observer.fetches == 1
    assert page.rows == ()
    assert page.count == 0
    assert page.next_cursor is None


def test_projected_rows_expose_only_a_versioned_ref_and_the_redacted_view(
    tmp_path: Path,
) -> None:
    database = runtime.build_database(tmp_path / "no-raw-row.sqlite3")
    page = runtime.read_projection(database, runtime.fixture_authority())

    assert page.rows
    for entry in page.rows:
        assert tuple(field.name for field in fields(entry)) == ("ref", "projection")
        assert not hasattr(entry, "row")
        assert isinstance(entry.ref, VersionedRef)
        assert is_issued_ref(entry.ref)
        assert entry.ref.definition == runtime.ORDER
        assert "values" not in dir(entry.ref)
        assert "tax_id" not in repr(entry)
        assert "TAX-1" not in repr(entry)
        assert "TAX-2" not in repr(entry)
        assert set(entry.projection.values) == {"status", "note"}
