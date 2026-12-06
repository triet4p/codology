"""Temporal values at a configured provider's typed read and write boundary.

The fixture renames every physical column, keeps the shipped declarations,
consumer and authority, and observes the SQLite file through another connection.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import cast

import pytest

from codology.actions.binding import Capability, SessionPlan
from codology.actions.ports import Assignment, Condition, GuardedWrite
from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.adapters.sqlite.typed_provider import TypedProvider
from codology.adapters.value_codec import ValueCodec
from codology.read.query import OrderBy
from codology.read.schema import (
    FieldGrant,
    FieldSpec,
    FieldValueRejected,
    LogicalSchema,
    ReadRequest,
    query_projection,
)
from conformance.field_fixture import BUDGET_FIELDS, FIELD_SCHEMA, ORDER_FIELDS
from conformance.fieldmap import FieldMap, FieldMappedProvider, FixtureValueMismatch
from conformance.fixtures import BUDGETS, ORDERS
from examples.atomic_approval import consumer
from examples.atomic_approval.consumer import find_orders
from examples.atomic_approval.wiring import (
    ORDER_KEY,
    SCOPE,
    SESSION,
    TENANT_A,
    alice,
    grants_for,
    typed_value_codecs,
)
from examples.procurement_finance import runtime

_UTC = UTC
_INSTANT = datetime(2024, 2, 29, 1, 2, 3, 456789, tzinfo=_UTC)
_EARLIER = datetime(1969, 12, 31, 23, 59, 59, 999999, tzinfo=_UTC)
_SPAN = timedelta(days=1, seconds=2, microseconds=3)
_SEED: tuple[tuple[datetime, date, timedelta], ...] = (
    (_EARLIER, date(1969, 12, 31), timedelta(microseconds=-1)),
    (_INSTANT, date(2024, 2, 29), _SPAN),
    (datetime(1970, 1, 1, tzinfo=_UTC), date(1970, 1, 1), timedelta(0)),
    (datetime(2030, 3, 1, tzinfo=_UTC), date(2030, 3, 1), timedelta(days=-2)),
    (datetime(2040, 1, 1, tzinfo=_UTC), date(2040, 1, 1), timedelta(seconds=1)),
)

_TEMPORAL_SCHEMA = FIELD_SCHEMA.replace(
    "    po_status TEXT NOT NULL,\n",
    "    po_status TEXT NOT NULL,\n"
    "    po_active INTEGER NOT NULL,\n"
    "    po_settlement_minor INTEGER NOT NULL,\n"
    "    po_discount_coeff INTEGER NOT NULL,\n"
    "    po_effective_day INTEGER NOT NULL,\n"
    "    po_window_us INTEGER NOT NULL,\n",
    1,
).replace(
    "    reserved_minor INTEGER NOT NULL,\n",
    "    reserved_minor INTEGER NOT NULL,\n    budget_commitment_minor INTEGER NOT NULL,\n",
    1,
)
_ALTERNATE_SCHEMA = (
    _TEMPORAL_SCHEMA.replace("created_epoch", "alt_created_us")
    .replace("po_effective_day", "alt_valid_day")
    .replace("po_window_us", "alt_span_us")
)

_ORDER_FIELDS = replace(
    ORDER_FIELDS,
    fields={
        **dict(ORDER_FIELDS.fields),
        "active": "po_active",
        "settlement_amount": "po_settlement_minor",
        "discount_rate": "po_discount_coeff",
        "effective_on": "po_effective_day",
        "settlement_window": "po_window_us",
    },
    value_types={
        **dict(ORDER_FIELDS.value_types),
        "active": int,
        "settlement_amount": int,
        "discount_rate": int,
        "effective_on": int,
        "settlement_window": int,
    },
)
_BUDGET_FIELDS = replace(
    BUDGET_FIELDS,
    fields={**dict(BUDGET_FIELDS.fields), "commitment_limit": "budget_commitment_minor"},
    value_types={**dict(BUDGET_FIELDS.value_types), "commitment_limit": int},
)
_ALTERNATE_ORDER_FIELDS = replace(
    _ORDER_FIELDS,
    fields={
        **dict(_ORDER_FIELDS.fields),
        "created_at": "alt_created_us",
        "effective_on": "alt_valid_day",
        "settlement_window": "alt_span_us",
    },
)
_ORDER_SEED = (
    "id",
    "tenant",
    "scope",
    "status",
    "approved_amount",
    "created_at",
    "active",
    "settlement_amount",
    "discount_rate",
    "effective_on",
    "settlement_window",
    "version",
)
_BUDGET_SEED = (
    "id",
    "tenant",
    "scope",
    "ceiling",
    "reserved",
    "commitment_limit",
    "version",
)
_ORDER_PLAN = SessionPlan(
    "approval-db",
    SESSION,
    frozenset({Capability.ATOMIC_TRANSACTION}),
    (ORDER_KEY,),
)


class _NamedZone(tzinfo):
    """A non-fixed tzinfo must never be accepted as an instant."""

    def utcoffset(self, value: datetime | None) -> timedelta:
        return timedelta(0)

    def tzname(self, value: datetime | None) -> str:
        return "named"

    def dst(self, value: datetime | None) -> timedelta:
        return timedelta(0)


def _build_database(
    path: Path,
    *,
    schema: str = _TEMPORAL_SCHEMA,
    order_fields: FieldMap = _ORDER_FIELDS,
) -> Path:
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    codec, _ = typed_value_codecs()
    physical = tuple(
        (
            codec.encode_value("created_at", values[0]),
            codec.encode_value("effective_on", values[1]),
            codec.encode_value("settlement_window", values[2]),
        )
        for values in _SEED
    )
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(schema)
        order_columns = ", ".join(order_fields.physical(name) for name in _ORDER_SEED)
        connection.executemany(
            f"INSERT INTO {order_fields.table} ({order_columns}) "
            f"VALUES ({', '.join('?' for _ in _ORDER_SEED)})",
            tuple(
                (
                    row.key,
                    row.tenant,
                    row.scope,
                    row.status,
                    row.approved_amount,
                    physical[index][0],
                    1,
                    123_456,
                    1_250,
                    physical[index][1],
                    physical[index][2],
                    row.version,
                )
                for index, row in enumerate(ORDERS)
            ),
        )
        budget_columns = ", ".join(_BUDGET_FIELDS.physical(name) for name in _BUDGET_SEED)
        connection.executemany(
            f"INSERT INTO budget_doc ({budget_columns}) "
            f"VALUES ({', '.join('?' for _ in _BUDGET_SEED)})",
            tuple(
                (row.key, row.tenant, row.scope, row.ceiling, row.reserved, 5_000_000, row.version)
                for row in BUDGETS
            ),
        )
        connection.commit()
    return target


def _provider(
    database: Path,
    *,
    codecs: tuple[ValueCodec, ValueCodec] | None = None,
    maps: tuple[FieldMap, FieldMap] | None = None,
    observer: Callable[[WriteStatement], None] | None = None,
) -> TypedProvider:
    inner = FieldMappedProvider(
        database=database,
        session=SESSION,
        maps=maps if maps is not None else (_ORDER_FIELDS, _BUDGET_FIELDS),
        ledger_table="ledger_entry",
        write_observer=observer,
    )
    return TypedProvider(
        inner, codecs if codecs is not None else typed_value_codecs(), database=database
    )


def _observed(database: Path, column: str, key: str = "PO-2") -> object:
    with closing(sqlite3.connect(database)) as connection:
        found = connection.execute(
            f"SELECT {column} FROM po_doc WHERE po_key = ?", (key,)
        ).fetchone()
    return None if found is None else found[0]


def _change(database: Path, column: str, value: object, key: str = "PO-2") -> None:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(f"UPDATE po_doc SET {column} = ? WHERE po_key = ?", (value, key))
        connection.commit()


def _write(**changes: object) -> GuardedWrite:
    return GuardedWrite(
        resource=ORDER_KEY.identity,
        key="PO-1",
        expected_version=1,
        changes=tuple(Assignment(name, "set", value) for name, value in changes.items()),
        conditions=(Condition("status", "==", "PENDING_APPROVAL"),),
        tenant=TENANT_A,
        scopes=(SCOPE,),
    )


def test_public_read_returns_exact_instant_date_and_duration(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "temporal.sqlite3")
    provider = _provider(database)
    principal = alice()
    page = find_orders(provider, principal, grants_for(principal))

    assert [row.key for row in page.rows] == ["PO-1", "PO-2"]
    instant, day, span = consumer.typed_temporal(page.rows[1])
    assert type(instant) is datetime and instant.tzinfo is _UTC and instant == _INSTANT
    assert type(day) is date and day == date(2024, 2, 29)
    assert type(span) is timedelta and span == _SPAN
    earlier = consumer.typed_temporal(page.rows[0])[0]
    assert earlier == _EARLIER and earlier < instant
    assert type(day) is not type(instant) and day != instant

    codec, _ = typed_value_codecs()
    assert type(_observed(database, "created_epoch")) is int
    assert codec.encode_value("created_at", instant) == _observed(database, "created_epoch")
    assert codec.encode_value("effective_on", day) == _observed(database, "po_effective_day")
    assert codec.encode_value("settlement_window", span) == _observed(database, "po_window_us")


def test_fixed_offset_equivalent_writes_back_as_canonical_utc(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "offset.sqlite3")
    statements: list[WriteStatement] = []
    provider = _provider(database, observer=statements.append)
    codec, _ = typed_value_codecs()
    offset = timezone(timedelta(hours=7, minutes=30))
    local = datetime(2024, 2, 29, 8, 32, 3, 456789, tzinfo=offset)

    assert codec.encode_value("created_at", local) == codec.encode_value("created_at", _INSTANT)
    unit = provider.begin(_ORDER_PLAN)
    try:
        result = unit.apply(
            _write(created_at=local, effective_on=date(2024, 2, 29), settlement_window=_SPAN)
        )
        assert result.rowcount == 1
        unit.commit()
    finally:
        unit.close()

    assert len(statements) == 1
    assert codec.encode_value("created_at", _INSTANT) in statements[0].parameters
    row = find_orders(provider, alice(), grants_for(alice())).rows[0]
    assert consumer.typed_temporal(row)[0] == _INSTANT
    assert consumer.typed_temporal(row)[0].tzinfo is _UTC


def test_leap_days_calendar_bounds_and_microsecond_fidelity(tmp_path: Path) -> None:
    _build_database(tmp_path / "calendar.sqlite3")
    codec, _ = typed_value_codecs()

    for value in (date.min, date(2000, 2, 29), date(2024, 2, 29), date.max):
        physical = codec.encode_value("effective_on", value)
        assert type(physical) is int and codec.decode_value("effective_on", physical) == value
    assert codec.encode_value("effective_on", date(2024, 2, 29)) != codec.encode_value(
        "effective_on", date(2024, 3, 1)
    )
    day_min = cast(int, codec.encode_value("effective_on", date.min))
    day_max = cast(int, codec.encode_value("effective_on", date.max))
    bad_days: tuple[object, ...] = (day_min - 1, day_max + 1, "2024-02-29", date(2024, 2, 29))
    for bad in bad_days:
        with pytest.raises(FieldValueRejected):
            codec.decode_value("effective_on", bad)

    for value in (
        datetime.min.replace(tzinfo=_UTC),
        _EARLIER,
        datetime(1970, 1, 1, 0, 0, 0, 1, tzinfo=_UTC),
        _INSTANT,
        datetime.max.replace(tzinfo=_UTC),
    ):
        physical = codec.encode_value("created_at", value)
        assert type(physical) is int and codec.decode_value("created_at", physical) == value
    assert codec.encode_value("created_at", datetime(1970, 1, 1, 0, 0, 0, 1, tzinfo=_UTC)) == 1
    assert codec.decode_value("created_at", -1) == datetime(
        1969, 12, 31, 23, 59, 59, 999999, tzinfo=_UTC
    )
    us_max = cast(int, codec.encode_value("created_at", datetime.max.replace(tzinfo=_UTC)))
    us_min = cast(int, codec.encode_value("created_at", datetime.min.replace(tzinfo=_UTC)))
    bad_instants: tuple[object, ...] = (us_min - 1, us_max + 1, 2**63, "2024-02-29", _INSTANT)
    for bad in bad_instants:
        with pytest.raises(FieldValueRejected):
            codec.decode_value("created_at", bad)


def test_duration_sign_zero_extrema_and_i64_bounds(tmp_path: Path) -> None:
    _build_database(tmp_path / "duration.sqlite3")
    codec, _ = typed_value_codecs()
    for value, expected in (
        (timedelta(0), 0),
        (timedelta(microseconds=1), 1),
        (timedelta(microseconds=-1), -1),
        (-_SPAN, -86_402_000_003),
        (timedelta(days=1, seconds=-1), 86_399_000_000),
    ):
        physical = codec.encode_value("settlement_window", value)
        assert physical == expected and codec.decode_value("settlement_window", physical) == value
    assert codec.decode_value("settlement_window", 2**63 - 1) == timedelta(microseconds=2**63 - 1)
    assert codec.decode_value("settlement_window", -(2**63)) == timedelta(microseconds=-(2**63))
    assert codec.encode_value("settlement_window", timedelta(microseconds=2**63 - 1)) == 2**63 - 1
    assert codec.encode_value("settlement_window", timedelta(microseconds=-(2**63))) == -(2**63)
    for bad in (2**63, -(2**63) - 1, "1", 1.5, True):
        with pytest.raises(FieldValueRejected):
            codec.decode_value("settlement_window", bad)
    for bad in (1, "1", datetime(1970, 1, 1, tzinfo=_UTC)):
        with pytest.raises(FieldValueRejected):
            codec.encode_value("settlement_window", bad)


def test_naive_named_zone_wrong_types_and_overflow_refuse_before_sql(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "reject.sqlite3")
    statements: list[WriteStatement] = []
    provider = _provider(database, observer=statements.append)
    codec, _ = typed_value_codecs()
    bad_inputs: tuple[tuple[str, object], ...] = (
        ("created_at", _INSTANT.replace(tzinfo=None)),
        ("created_at", datetime(2024, 2, 29, tzinfo=_NamedZone())),
        ("created_at", date(2024, 2, 29)),
        ("created_at", datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=1)))),
        ("created_at", 1_700_000_000),
        ("effective_on", _INSTANT),
        ("effective_on", "2024-02-29"),
        ("settlement_window", 1),
    )
    for field, bad in bad_inputs:
        with pytest.raises(FieldValueRejected):
            codec.encode_value(field, bad)

    before = tuple(_observed(database, column) for column in ("created_epoch", "po_window_us"))
    unit = provider.begin(_ORDER_PLAN)
    try:
        for field, bad in bad_inputs:
            with pytest.raises(FieldValueRejected) as caught:
                unit.apply(_write(**{field: bad}))
            message = str(caught.value)
            assert "2024" not in message and "1700000000" not in message
            assert "PENDING_APPROVAL" not in message and TENANT_A not in message
        unit.rollback()
    finally:
        unit.close()
    assert statements == []
    assert before == tuple(
        _observed(database, column) for column in ("created_epoch", "po_window_us")
    )


def test_corrupt_temporal_storage_refuses_the_whole_page(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "corrupt.sqlite3")
    provider = _provider(database)
    principal = alice()
    grants = grants_for(principal)
    codec, _ = typed_value_codecs()

    _change(database, "po_effective_day", "2024-02-29")
    with pytest.raises((FixtureValueMismatch, FieldValueRejected)) as caught:
        find_orders(provider, principal, grants)
    assert "2024-02-29" not in str(caught.value)
    assert "po_effective_day" not in str(caught.value)
    assert TENANT_A not in str(caught.value)

    _change(database, "po_effective_day", codec.encode_value("effective_on", date(2024, 2, 29)))
    _change(
        database,
        "created_epoch",
        cast(int, codec.encode_value("created_at", datetime.max.replace(tzinfo=_UTC))) + 1,
    )
    with pytest.raises(FieldValueRejected) as invalid_instant:
        find_orders(provider, principal, grants)
    assert "2024" not in str(invalid_instant.value) and "PO-2" not in str(invalid_instant.value)

    _change(database, "created_epoch", codec.encode_value("created_at", _INSTANT))
    _change(database, "po_window_us", "one")
    with pytest.raises((FixtureValueMismatch, FieldValueRejected)):
        find_orders(provider, principal, grants)
    assert _observed(database, "po_window_us") == "one"


def test_temporal_projection_keeps_native_types_under_field_authority(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "projection.sqlite3")
    provider = _provider(database)
    principal = alice()
    grant = grants_for(principal)[ORDER_KEY]
    schema = LogicalSchema(
        ORDER_KEY,
        runtime.PurchaseOrder,
        {
            "created_at": FieldSpec(lambda value: type(value) is datetime),
            "effective_on": FieldSpec(lambda value: type(value) is date),
            "settlement_window": FieldSpec(lambda value: type(value) is timedelta),
            "status": FieldSpec(lambda value: type(value) is str),
        },
    )
    request = ReadRequest(
        ("status", "created_at", "effective_on", "settlement_window"), order=("created_at",)
    )
    authority = FieldGrant(ORDER_KEY, frozenset(request.selected))

    page = query_projection(
        provider=provider,
        principal=principal,
        grant=grant,
        schema=schema,
        request=request,
        authority=authority,
        order=OrderBy("created_at"),
    )
    values = page.rows[0].projection.values
    assert type(values["created_at"]) is datetime and values["created_at"] == _EARLIER
    assert type(values["effective_on"]) is date and values["effective_on"] == date(1969, 12, 31)
    assert type(values["settlement_window"]) is timedelta
    assert values["settlement_window"] == timedelta(microseconds=-1)
    assert set(values) == set(request.selected)


def test_temporal_values_survive_a_second_column_remap(tmp_path: Path) -> None:
    database = _build_database(
        tmp_path / "remap.sqlite3",
        schema=_ALTERNATE_SCHEMA,
        order_fields=_ALTERNATE_ORDER_FIELDS,
    )
    codec, budget = typed_value_codecs()
    remapped = replace(
        codec,
        columns={
            **dict(codec.columns),
            "created_at": "alt_created_us",
            "effective_on": "alt_valid_day",
            "settlement_window": "alt_span_us",
        },
    )
    provider = _provider(
        database, codecs=(remapped, budget), maps=(_ALTERNATE_ORDER_FIELDS, _BUDGET_FIELDS)
    )
    principal = alice()
    page = find_orders(provider, principal, grants_for(principal))

    assert [row.key for row in page.rows] == ["PO-1", "PO-2"]
    assert consumer.typed_temporal(page.rows[1]) == (
        _INSTANT,
        date(2024, 2, 29),
        _SPAN,
    )
    with closing(sqlite3.connect(database)) as connection:
        found = connection.execute(
            "SELECT alt_created_us, alt_valid_day, alt_span_us FROM po_doc WHERE po_key = 'PO-2'"
        ).fetchone()
    assert found is not None and all(type(value) is int for value in found)
    assert found == (
        codec.encode_value("created_at", _INSTANT),
        codec.encode_value("effective_on", date(2024, 2, 29)),
        codec.encode_value("settlement_window", _SPAN),
    )
