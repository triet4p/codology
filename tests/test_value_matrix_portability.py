"""Full value-matrix parity on SQLite and a real PostgreSQL server."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from codology import OrderBy, QueryPage, UnsupportedSecureQuery, aggregate, query
from codology.adapters.value_codec import CodecBindingError
from codology.money import MinorMoney
from codology.read.query import Comparison
from codology.read.schema import FieldValueRejected
from conformance.postgres import PostgresConfig, load_config
from conformance.postgres_typed import validate_codec_storage
from conformance.postgres_value_matrix import (
    PostgresValueFixture,
    raw_snapshot,
)
from conformance.postgres_value_matrix import (
    build as build_postgres,
)
from conformance.postgres_value_matrix import (
    read_page as postgres_page,
)
from conformance.postgres_value_matrix import (
    summary as postgres_summary,
)
from conformance.value_matrix import (
    LOGICAL_FIELDS,
    VALUE_KEY,
    ValueRecord,
    build_sqlite,
    read_page,
    summary_call,
)
from conformance.value_matrix import (
    raw_snapshot as sqlite_raw_snapshot,
)


@pytest.fixture(scope="module")
def config() -> PostgresConfig:
    return load_config()


@pytest.fixture
def postgres(tmp_path: Path, config: PostgresConfig) -> PostgresValueFixture:
    return build_postgres(config, tmp_path / "postgres-values")


def _typed_values(page: QueryPage[object]) -> list[dict[str, object]]:
    return [{name: row.values[name] for name in LOGICAL_FIELDS} for row in page.rows]


def _assert_seed_types(values: list[dict[str, object]]) -> None:
    first, second, third = values
    assert type(first["label"]) is str and first["label"] == "alpha"
    assert type(first["active"]) is bool and first["active"] is True
    assert type(first["note"]) is str and first["note"] == "first"
    assert type(first["amount"]) is MinorMoney and first["amount"] == MinorMoney("USD", 1_250)
    assert type(first["rate"]) is Decimal and first["rate"] == Decimal("12.50")
    assert type(first["effective_on"]) is date and first["effective_on"] == date(1969, 12, 31)
    assert (
        type(first["created_at"]) is datetime
        and first["created_at"].tzinfo is UTC
        and first["created_at"] == datetime(1969, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)
    )
    assert type(first["window"]) is timedelta and first["window"] == timedelta(microseconds=-1)
    assert type(first["count"]) is int and first["count"] == 1

    assert second["active"] is False
    assert second["note"] is None
    assert second["amount"] == MinorMoney("USD", 0)
    assert second["rate"] == Decimal("0.00")
    assert second["window"] == timedelta(days=1, seconds=2, microseconds=3)
    assert third["label"] == "γ"
    assert third["window"] == timedelta(0)


def test_same_typed_values_refs_pages_and_function_on_both_backends(
    tmp_path: Path, postgres: PostgresValueFixture
) -> None:
    sqlite = build_sqlite(tmp_path / "values.sqlite3")
    sqlite_before = sqlite_raw_snapshot(sqlite.database, "value_rows_sqlite")
    postgres_before = raw_snapshot(postgres)

    sqlite_page = read_page(sqlite)
    pg_page = postgres_page(postgres)
    assert [row.key for row in sqlite_page.rows] == ["V-1", "V-2", "V-3"]
    assert [row.key for row in pg_page.rows] == ["V-1", "V-2", "V-3"]
    assert sqlite_page.count == pg_page.count == 3
    _assert_seed_types(_typed_values(sqlite_page))
    _assert_seed_types(_typed_values(pg_page))

    sqlite_first = sqlite.provider.resolve(sqlite_page.rows[0].as_ref(), sqlite.authority.grant)
    postgres_first = postgres.provider.resolve(pg_page.rows[0].as_ref(), postgres.authority.grant)
    assert sqlite_first is not None and postgres_first is not None
    assert sqlite_first.values["amount"] == postgres_first.values["amount"]
    assert sqlite_first.values["created_at"] == postgres_first.values["created_at"]

    sqlite_summary = summary_call(
        published=sqlite.published,
        bound=sqlite.bound,
        linked=sqlite.linked,
        contract=sqlite.contract,
        authority=sqlite.authority,
        provider=sqlite.provider,
    )
    assert sqlite_summary.value == postgres_summary(postgres).value == 2504

    raw_sqlite = sqlite_raw_snapshot(sqlite.database, "value_rows_sqlite")
    raw_postgres = raw_snapshot(postgres)["value_matrix_records"]
    assert raw_sqlite[0][5] in (0, 1) and raw_postgres[0]["active_flag"] is True
    assert raw_sqlite[0][7] == raw_postgres[0]["amount_minor"] == 1_250
    assert raw_sqlite[0][8] == raw_postgres[0]["rate_coeff"] == 1_250
    assert raw_sqlite[0][9] == raw_postgres[0]["effective_day"] == -1
    assert raw_sqlite[0][10] == raw_postgres[0]["created_us"] == -1
    assert raw_sqlite[0][11] == raw_postgres[0]["window_us"] == -1

    assert sqlite_raw_snapshot(sqlite.database, "value_rows_sqlite") == sqlite_before
    assert raw_snapshot(postgres) == postgres_before


def test_pages_cursors_and_aggregate_use_the_whole_authorized_set(
    tmp_path: Path, postgres: PostgresValueFixture
) -> None:
    sqlite = build_sqlite(tmp_path / "values-page.sqlite3")

    sqlite_first = read_page(sqlite, limit=2)
    postgres_first = postgres_page(postgres, limit=2)
    assert [row.key for row in sqlite_first.rows] == ["V-1", "V-2"]
    assert [row.key for row in postgres_first.rows] == ["V-1", "V-2"]
    assert sqlite_first.count == postgres_first.count == 3
    assert sqlite_first.next_cursor is not None and postgres_first.next_cursor is not None

    sqlite_second = read_page(sqlite, limit=2, cursor=sqlite_first.next_cursor)
    postgres_second = postgres_page(postgres, limit=2, cursor=postgres_first.next_cursor)
    assert [row.key for row in sqlite_second.rows] == ["V-3"]
    assert [row.key for row in postgres_second.rows] == ["V-3"]
    assert sqlite_second.count == postgres_second.count == 3

    for provider, authority in (
        (sqlite.provider, sqlite.authority),
        (postgres.provider, postgres.authority),
    ):
        count = aggregate(
            provider=provider,  # type: ignore[arg-type]
            principal=authority.principal,
            grant=authority.grant,
            from_=VALUE_KEY,
            target=ValueRecord,
            order=OrderBy("id"),
            operation="count",
            policy=authority.policy,
        )
        assert count == 3
        with pytest.raises(UnsupportedSecureQuery):
            aggregate(
                provider=provider,  # type: ignore[arg-type]
                principal=authority.principal,
                grant=authority.grant,
                from_=VALUE_KEY,
                target=ValueRecord,
                order=OrderBy("id"),
                operation="sum",
                policy=authority.policy,
            )


def test_corrupt_physical_values_refuse_the_whole_page_on_both_backends(
    tmp_path: Path, postgres: PostgresValueFixture, config: PostgresConfig
) -> None:
    sqlite = build_sqlite(tmp_path / "values-corrupt.sqlite3")
    with closing(sqlite3.connect(sqlite.database)) as connection:
        connection.execute(
            "UPDATE value_rows_sqlite SET effective_day = ? WHERE id = 'V-1'", (2**40,)
        )
        connection.commit()
    with pytest.raises(FieldValueRejected):
        read_page(sqlite)

    with closing(psycopg.connect(config.writer_dsn)) as connection:
        connection.autocommit = True
        connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(postgres.schema)))
        connection.execute(
            "UPDATE value_matrix_records SET created_us = %s WHERE id = 'V-1'", (2**63 - 1,)
        )
    with pytest.raises(FieldValueRejected):
        postgres_page(postgres)


def test_fixed_offset_instant_and_codec_guards_match_on_both_backends(
    tmp_path: Path, postgres: PostgresValueFixture
) -> None:
    sqlite = build_sqlite(tmp_path / "values-instant.sqlite3")
    local = datetime(2024, 2, 29, 5, 30, 0, 1, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert local == datetime(2024, 2, 29, 0, 0, 0, 1, tzinfo=UTC)

    for fixture, provider in ((sqlite, sqlite.provider), (postgres, postgres.provider)):
        page = query(
            provider=provider,  # type: ignore[arg-type]
            principal=fixture.authority.principal,
            grant=fixture.authority.grant,
            from_=VALUE_KEY,
            target=ValueRecord,
            order=OrderBy("id"),
            predicate=Comparison("created_at", "==", local),
            limit=10,
            count_requested=True,
            policy=fixture.authority.policy,
        )
        assert [row.key for row in page.rows] == ["V-2"]
        assert page.rows[0].values["created_at"] == datetime(2024, 2, 29, 0, 0, 0, 1, tzinfo=UTC)

    for codec in (sqlite.codec, postgres.codec):
        assert codec.encode_value("rate", Decimal("-0.00")) == 0
        for name, value in (
            ("count", True),
            ("amount", MinorMoney("EUR", 1)),
            ("rate", Decimal("12.345")),
            ("rate", float("nan")),
        ):
            with pytest.raises(FieldValueRejected):
                codec.encode_value(name, value)


def test_wrong_postgres_storage_is_refused_before_a_read(
    postgres: PostgresValueFixture, config: PostgresConfig
) -> None:
    with closing(psycopg.connect(config.writer_dsn)) as connection:
        connection.autocommit = True
        connection.execute(
            sql.SQL(
                "ALTER TABLE {}.value_matrix_records ALTER COLUMN active_flag TYPE INTEGER "
                "USING active_flag::int"
            ).format(sql.Identifier(postgres.schema))
        )
    with pytest.raises(CodecBindingError):
        validate_codec_storage(postgres.codec, config, postgres.schema)
