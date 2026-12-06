"""Typed codec boundary exercised through public reads and guarded writes.

The fixture renames every physical column, keeps the shipped declarations,
consumers and handler, and observes the SQLite file through a separate
connection. The codec is bound from a logical schema; it is not a standalone
utility check.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from codology.actions.binding import Capability, SessionPlan
from codology.actions.ports import Assignment, Condition, GuardedWrite
from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.adapters.sqlite.typed_provider import TypedProvider, validate_codec_storage
from codology.adapters.value_codec import (
    CODEC_REVISION,
    CodecBindingError,
    DecimalSpec,
    MoneySpec,
    ValueCodec,
)
from codology.model.snapshot import DefinitionKey
from codology.money import MinorMoney
from codology.read.query import Comparison, OrderBy, query
from codology.read.schema import (
    FieldGrant,
    FieldSpec,
    FieldValueRejected,
    LogicalSchema,
    ReadRequest,
    query_projection,
)
from conformance.field_fixture import BUDGET_FIELDS, FIELD_SCHEMA, ORDER_FIELDS
from conformance.fieldmap import FieldMap, FieldMappedProvider, FixtureValueMismatch, MappingDrift
from conformance.fixtures import BUDGETS, ORDERS
from examples.atomic_approval import consumer
from examples.atomic_approval.consumer import find_budget, find_orders
from examples.atomic_approval.wiring import (
    BUDGET_KEY,
    DISCOUNT_UNIT,
    MONEY_CURRENCY,
    MONEY_EXPONENT,
    ORDER_KEY,
    SESSION,
    alice,
    grants_for,
    typed_value_codecs,
)
from examples.procurement_finance import runtime

_TYPED_SCHEMA = FIELD_SCHEMA.replace(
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
_TYPED_ORDER_FIELDS = replace(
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
_TYPED_BUDGET_FIELDS = replace(
    BUDGET_FIELDS,
    fields={**dict(BUDGET_FIELDS.fields), "commitment_limit": "budget_commitment_minor"},
    value_types={**dict(BUDGET_FIELDS.value_types), "commitment_limit": int},
)
_ORDER_SEED = (
    "id",
    "tenant",
    "scope",
    "status",
    "approved_amount",
    "created_at",
    "effective_on",
    "settlement_window",
    "active",
    "settlement_amount",
    "discount_rate",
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
_SYSTEM = ("id", "version", "tenant", "scope")
_STATUS_VALUES = frozenset({"PENDING_APPROVAL", "APPROVED"})

_UTC = UTC
_TEMPORAL_SEED = (
    (
        datetime(1969, 12, 31, 23, 59, 59, 123456, tzinfo=_UTC),
        date(1969, 12, 31),
        timedelta(microseconds=-1),
    ),
    (
        datetime(2024, 2, 29, 0, 0, 0, 1, tzinfo=_UTC),
        date(2024, 2, 29),
        timedelta(days=1, seconds=2, microseconds=3),
    ),
    (
        datetime(1970, 1, 1, tzinfo=_UTC),
        date(1970, 1, 1),
        timedelta(0),
    ),
    (
        datetime(2030, 2, 28, 12, tzinfo=_UTC),
        date(2030, 2, 28),
        timedelta(days=-2),
    ),
    (
        datetime(2038, 1, 19, 3, 14, 7, 999999, tzinfo=_UTC),
        date(2038, 1, 19),
        timedelta(seconds=1),
    ),
)

_ORDER_PLAN = SessionPlan(
    "approval-db",
    SESSION,
    frozenset({Capability.ATOMIC_TRANSACTION}),
    (ORDER_KEY,),
)
_BUDGET_PLAN = SessionPlan(
    "approval-db",
    SESSION,
    frozenset({Capability.ATOMIC_TRANSACTION}),
    (BUDGET_KEY,),
)


def _status(value: object) -> bool:
    return type(value) is str and value in _STATUS_VALUES


def _exact(kind: type[object]) -> Callable[[object], bool]:
    def accepts(value: object) -> bool:
        return type(value) is kind

    return accepts


def _numeric_seed(index: int, key: str) -> tuple[int, int]:
    if key == "PO-1":
        return 123_456, 1_250
    if key == "PO-2":
        return 2_500, 500
    return 1_000 + index * 100, 100


def _build_database(path: Path, *, schema: str = _TYPED_SCHEMA) -> Path:
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    codec, _ = typed_value_codecs()
    temporal = tuple(
        (
            codec.encode_value("created_at", values[0]),
            codec.encode_value("effective_on", values[1]),
            codec.encode_value("settlement_window", values[2]),
        )
        for values in _TEMPORAL_SEED
    )
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(schema)
        order_columns = ", ".join(_TYPED_ORDER_FIELDS.physical(name) for name in _ORDER_SEED)
        connection.executemany(
            f"INSERT INTO po_doc ({order_columns}) VALUES ({', '.join('?' for _ in _ORDER_SEED)})",
            tuple(
                (
                    row.key,
                    row.tenant,
                    row.scope,
                    row.status,
                    row.approved_amount,
                    temporal[index][0],
                    temporal[index][1],
                    temporal[index][2],
                    int(row.key.endswith("1")),
                    _numeric_seed(index, row.key)[0],
                    _numeric_seed(index, row.key)[1],
                    row.version,
                )
                for index, row in enumerate(ORDERS)
            ),
        )
        budget_columns = ", ".join(_TYPED_BUDGET_FIELDS.physical(name) for name in _BUDGET_SEED)
        connection.executemany(
            f"INSERT INTO budget_doc ({budget_columns}) VALUES (?, ?, ?, ?, ?, ?, ?)",
            tuple(
                (
                    row.key,
                    row.tenant,
                    row.scope,
                    row.ceiling,
                    row.reserved,
                    5_000_000,
                    row.version,
                )
                for row in BUDGETS
            ),
        )
        connection.commit()
    return target


def _order_codec(*, revision: int = CODEC_REVISION, version: str = ORDER_KEY.version) -> ValueCodec:
    codec, _ = typed_value_codecs()
    if revision != codec.revision or version != codec.definition.version:
        return replace(
            codec,
            revision=revision,
            definition=DefinitionKey(ORDER_KEY.identity, version),
        )
    return codec


def _budget_codec() -> ValueCodec:
    _, codec = typed_value_codecs()
    return codec


def _provider(
    database: Path,
    *,
    codecs: tuple[ValueCodec, ...] | None = None,
    maps: tuple[FieldMap, ...] | None = None,
    observer: Callable[[WriteStatement], None] | None = None,
) -> TypedProvider:
    inner = FieldMappedProvider(
        database=database,
        session=SESSION,
        maps=maps if maps is not None else (_TYPED_ORDER_FIELDS, _TYPED_BUDGET_FIELDS),
        ledger_table="ledger_entry",
        write_observer=observer,
    )
    bound = codecs if codecs is not None else (_order_codec(), _budget_codec())
    return TypedProvider(inner, bound, database=database)


def _observed(database: Path, key: str = "PO-1") -> Mapping[str, object] | None:
    with closing(sqlite3.connect(database)) as connection:
        connection.row_factory = sqlite3.Row
        found = connection.execute("SELECT * FROM po_doc WHERE po_key = ?", (key,)).fetchone()
    if found is None:
        return None
    return {
        _TYPED_ORDER_FIELDS.declared(name): value
        for name, value in zip(found.keys(), found, strict=True)
    }


def _corrupt(database: Path, column: str, value: object) -> None:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(f"UPDATE po_doc SET {column} = ? WHERE po_key = 'PO-2'", (value,))
        connection.commit()


def _write(**changes: object) -> GuardedWrite:
    return GuardedWrite(
        resource=ORDER_KEY.identity,
        key="PO-1",
        expected_version=1,
        changes=tuple(Assignment(name, "set", value) for name, value in changes.items()),
        conditions=(
            Condition("status", "==", "PENDING_APPROVAL"),
            Condition("active", "==", True),
        ),
        tenant="tenant-a",
        scopes=("team-1",),
    )


def test_public_read_round_trips_text_integer_boolean_and_null(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "roundtrip.sqlite3")
    provider = _provider(database)
    principal = alice()
    grants = grants_for(principal)

    orders = find_orders(provider, principal, grants)
    budget = find_budget(provider, principal, grants)

    assert orders.count == 2
    assert [row.key for row in orders.rows] == ["PO-1", "PO-2"]
    first_row = orders.rows[0]
    first = first_row.values
    assert type(first["status"]) is str and first["status"] == "PENDING_APPROVAL"
    assert type(first["active"]) is bool and first["active"] is True
    instant, day, span = consumer.typed_temporal(first_row)
    assert type(first["created_at"]) is datetime and first["created_at"].tzinfo is _UTC
    assert instant == _TEMPORAL_SEED[0][0] and type(day) is date
    assert day == _TEMPORAL_SEED[0][1] and type(span) is timedelta
    assert span == _TEMPORAL_SEED[0][2]
    assert first["approved_amount"] is None
    amount, rate = consumer.typed_settlement(first_row)
    assert type(amount) is MinorMoney and amount == MinorMoney(MONEY_CURRENCY, 123_456)
    assert type(rate) is Decimal and rate == Decimal("12.50")
    assert not (
        set(first)
        & {"po_status", "po_active", "po_key", "po_settlement_minor", "po_discount_coeff"}
    )
    assert type(budget.values["ceiling"]) is int and budget.values["ceiling"] == 100_000
    assert budget.values["commitment_limit"] == MinorMoney(MONEY_CURRENCY, 5_000_000)
    stored = _observed(database)
    assert stored is not None and stored["active"] == 1
    assert stored["settlement_amount"] == 123_456 and stored["discount_rate"] == 1_250


def test_typed_rows_feed_the_existing_logical_projection(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "projection.sqlite3")
    provider = _provider(database)
    principal = alice()
    grant = grants_for(principal)[ORDER_KEY]
    schema = LogicalSchema(
        ORDER_KEY,
        runtime.PurchaseOrder,
        {
            "created_at": FieldSpec(_exact(datetime)),
            "status": FieldSpec(_status),
            "active": FieldSpec(_exact(bool)),
            "approved_amount": FieldSpec(_exact(int), required=False, nullable=True),
        },
    )
    request = ReadRequest(("status", "active", "approved_amount"))
    authority = FieldGrant(ORDER_KEY, frozenset({*request.selected, "created_at"}))

    page = query_projection(
        provider=provider,
        principal=principal,
        grant=grant,
        schema=schema,
        request=request,
        authority=authority,
        order=OrderBy("created_at"),
        count_requested=True,
    )

    values = page.rows[0].projection.values
    assert type(values["active"]) is bool
    assert values["approved_amount"] is None
    assert set(values) == {"status", "active", "approved_amount"}
    assert page.count == 2


def test_guarded_write_preserves_exact_types_and_revision(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "write.sqlite3")
    statements: list[WriteStatement] = []
    provider = _provider(database, observer=statements.append)
    unit = provider.begin(_ORDER_PLAN)
    try:
        result = unit.apply(_write(status="APPROVED", active=False, approved_amount=40_000))
        assert result.rowcount == 1
        unit.commit()
    finally:
        unit.close()

    stored = _observed(database)
    assert stored is not None
    assert stored["status"] == "APPROVED"
    assert stored["active"] == 0
    assert stored["approved_amount"] == 40_000
    assert stored["version"] == 2
    assert len(statements) == 1
    assert 0 in statements[0].parameters and 40_000 in statements[0].parameters


def test_bad_input_type_range_and_validator_refuse_before_sql(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "input.sqlite3")
    statements: list[WriteStatement] = []
    provider = _provider(database, observer=statements.append)
    principal = alice()
    grants = grants_for(principal)
    before = _observed(database)
    unit = provider.begin(_ORDER_PLAN)
    try:
        with pytest.raises(FieldValueRejected):
            query(
                provider=provider,
                principal=principal,
                grant=grants[ORDER_KEY],
                from_=ORDER_KEY,
                target=runtime.PurchaseOrder,
                order=OrderBy("created_at"),
                predicate=Comparison("status", "==", 7),
            )
        with pytest.raises(FieldValueRejected):
            query(
                provider=provider,
                principal=principal,
                grant=grants[ORDER_KEY],
                from_=ORDER_KEY,
                target=runtime.PurchaseOrder,
                order=OrderBy("created_at"),
                predicate=Comparison("status", "==", "bad\x00text"),
            )
        for bad in (
            _write(active=1),
            _write(approved_amount=2**63),
            _write(status="REJECTED"),
            _write(status="\ud800"),
        ):
            with pytest.raises(FieldValueRejected):
                unit.apply(bad)
        unit.rollback()
    finally:
        unit.close()
    assert _observed(database) == before
    assert statements == []


def test_corrupt_storage_refuses_whole_page_and_keeps_redaction(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "corrupt.sqlite3")
    provider = _provider(database)
    principal = alice()
    grant = grants_for(principal)[ORDER_KEY]
    _corrupt(database, "po_active", 2)

    with pytest.raises(FieldValueRejected) as caught:
        query(
            provider=provider,
            principal=principal,
            grant=grant,
            from_=ORDER_KEY,
            target=runtime.PurchaseOrder,
            order=OrderBy("created_at"),
            count_requested=True,
        )

    message = str(caught.value)
    assert "PENDING_APPROVAL" not in message
    assert "po_active" not in message
    assert "tenant-a" not in message
    assert "PO-2" not in message
    assert _observed(database, "PO-2") is not None

    _corrupt(database, "po_active", 0)
    _corrupt(database, "po_status", "REJECTED")
    with pytest.raises(FieldValueRejected):
        query(
            provider=provider,
            principal=principal,
            grant=grant,
            from_=ORDER_KEY,
            target=runtime.PurchaseOrder,
            order=OrderBy("created_at"),
        )


def test_required_null_and_nullability_drift_are_distinct_from_false(tmp_path: Path) -> None:
    schema = _TYPED_SCHEMA.replace("po_active INTEGER NOT NULL", "po_active INTEGER")
    database = _build_database(tmp_path / "null.sqlite3", schema=schema)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("UPDATE po_doc SET po_active = NULL WHERE po_key = 'PO-2'")
        connection.commit()

    with pytest.raises(FieldValueRejected):
        _order_codec().decode_value("active", None)
    with pytest.raises(CodecBindingError):
        _provider(database)

    base = _order_codec()
    nullable = replace(base.fields["active"], nullable=True)
    codec = replace(base, fields={**dict(base.fields), "active": nullable})
    nullable_map = replace(
        _TYPED_ORDER_FIELDS,
        nullable=frozenset({*_TYPED_ORDER_FIELDS.nullable, "active"}),
    )
    provider = _provider(
        database, codecs=(codec, _budget_codec()), maps=(nullable_map, BUDGET_FIELDS)
    )
    principal = alice()
    page = query(
        provider=provider,
        principal=principal,
        grant=grants_for(principal)[ORDER_KEY],
        from_=ORDER_KEY,
        target=runtime.PurchaseOrder,
        order=OrderBy("created_at"),
    )
    absent = next(row for row in page.rows if row.key == "PO-2").values["active"]
    assert absent is None
    assert absent is not False


def test_wrong_revision_version_and_ddl_drift_refuse_at_preflight(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "binding.sqlite3")
    with pytest.raises(CodecBindingError):
        _provider(database, codecs=(_order_codec(revision=2), _budget_codec()))
    with pytest.raises(CodecBindingError):
        _provider(
            database,
            codecs=(
                replace(_order_codec(), definition=DefinitionKey(ORDER_KEY.identity, "9.9.9")),
                _budget_codec(),
            ),
        )
    wrong_map = replace(_TYPED_ORDER_FIELDS, definition_version="9.9.9")
    with pytest.raises(CodecBindingError):
        _provider(database, maps=(wrong_map, BUDGET_FIELDS))

    drift = _TYPED_SCHEMA.replace("po_active INTEGER NOT NULL", "po_active TEXT NOT NULL")
    drifted = _build_database(tmp_path / "drift.sqlite3", schema=drift)
    with pytest.raises(CodecBindingError):
        validate_codec_storage(_order_codec(), drifted)
    with pytest.raises((CodecBindingError, MappingDrift)):
        _provider(drifted)


def test_money_is_not_coerced_into_an_integer_codec(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "money.sqlite3")
    provider = _provider(database)

    unit = provider.begin(_BUDGET_PLAN)
    try:
        with pytest.raises(FieldValueRejected):
            unit.apply(
                GuardedWrite(
                    resource=BUDGET_KEY.identity,
                    key="B-1",
                    expected_version=1,
                    changes=(Assignment("reserved", "set", MinorMoney("USD", 100)),),
                    tenant="tenant-a",
                    scopes=("team-1",),
                )
            )
        unit.rollback()
    finally:
        unit.close()
    with closing(sqlite3.connect(database)) as connection:
        found = connection.execute(
            "SELECT reserved_minor FROM budget_doc WHERE budget_key = 'B-1'"
        ).fetchone()
    assert found is not None and found[0] == 0


def test_round_trip_percent_points_and_money_through_public_consumer(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "numeric.sqlite3")
    provider = _provider(database)
    principal = alice()
    grants = grants_for(principal)

    row = find_orders(provider, principal, grants).rows[0]
    amount, rate = consumer.typed_settlement(row)
    assert type(amount) is MinorMoney and amount == MinorMoney(MONEY_CURRENCY, 123_456)
    assert type(rate) is Decimal and rate == Decimal("12.50")
    assert str(rate) == "12.50"
    assert rate != Decimal("0.125")
    budget = find_budget(provider, principal, grants)
    limit = budget.values["commitment_limit"]
    assert type(limit) is MinorMoney and limit == MinorMoney(MONEY_CURRENCY, 5_000_000)
    with closing(sqlite3.connect(database)) as connection:
        physical = connection.execute(
            "SELECT budget_commitment_minor FROM budget_doc WHERE budget_key = 'B-1'"
        ).fetchone()
    assert physical is not None and type(physical[0]) is int and physical[0] == 5_000_000


def test_public_money_predicate_and_wrong_currency_refuse_before_sql(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "money_predicate.sqlite3")
    statements: list[WriteStatement] = []
    provider = _provider(database, observer=statements.append)
    principal = alice()
    grants = grants_for(principal)

    page = consumer.find_orders_by_settlement(
        provider, principal, grants, MinorMoney(MONEY_CURRENCY, 123_456)
    )
    assert [row.key for row in page.rows] == ["PO-1"]
    assert page.count == 1
    with pytest.raises(FieldValueRejected):
        consumer.find_orders_by_settlement(provider, principal, grants, MinorMoney("EUR", 123_456))
    unit = provider.begin(_BUDGET_PLAN)
    try:
        with pytest.raises(FieldValueRejected):
            unit.apply(
                GuardedWrite(
                    resource=BUDGET_KEY.identity,
                    key="B-1",
                    expected_version=1,
                    changes=(Assignment("commitment_limit", "set", MinorMoney("EUR", 1)),),
                    conditions=(Condition("reserved", "==", 0),),
                    tenant="tenant-a",
                    scopes=("team-1",),
                )
            )
        unit.rollback()
    finally:
        unit.close()
    assert statements == []


def test_decimal_exactness_rejects_fraction_nonfinite_float_and_ratio(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "exactness.sqlite3")
    codec, _ = typed_value_codecs()
    bad_values: tuple[object, ...] = (
        Decimal("12.345"),
        Decimal("0.125"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        12.5,
        Decimal("1E+100"),
    )
    for bad in bad_values:
        with pytest.raises(FieldValueRejected):
            codec.encode_value("discount_rate", bad)
    assert codec.encode_value("discount_rate", Decimal("0E+100")) == 0
    assert codec.decode_value("discount_rate", 0) == Decimal("0.00")
    assert codec.decode_value("discount_rate", -0) == Decimal("0.00")
    with pytest.raises(FieldValueRejected):
        codec.decode_value("discount_rate", "1250")

    statements: list[WriteStatement] = []
    provider = _provider(database, observer=statements.append)
    before = _observed(database)
    unit = provider.begin(_ORDER_PLAN)
    try:
        for bad in bad_values:
            with pytest.raises(FieldValueRejected):
                unit.apply(_write(discount_rate=bad))
        unit.rollback()
    finally:
        unit.close()
    assert _observed(database) == before
    assert statements == []


def test_signed_i64_bounds_trailing_zeros_and_signed_zero(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "bounds.sqlite3")
    codec, _ = typed_value_codecs()
    assert codec.encode_value("discount_rate", Decimal("92233720368547758.07")) == 2**63 - 1
    assert codec.encode_value("discount_rate", Decimal("-92233720368547758.08")) == -(2**63)
    assert codec.decode_value("discount_rate", 2**63 - 1) == Decimal("92233720368547758.07")
    assert codec.decode_value("discount_rate", -(2**63)) == Decimal("-92233720368547758.08")
    with pytest.raises(FieldValueRejected):
        codec.encode_value("discount_rate", Decimal("92233720368547758.08"))
    with pytest.raises(FieldValueRejected):
        codec.encode_value("discount_rate", Decimal("-92233720368547758.09"))
    with pytest.raises(FieldValueRejected):
        codec.decode_value("discount_rate", 2**63)
    assert (
        codec.encode_value("settlement_amount", MinorMoney(MONEY_CURRENCY, 2**63 - 1)) == 2**63 - 1
    )
    assert codec.encode_value("settlement_amount", MinorMoney(MONEY_CURRENCY, -(2**63))) == -(2**63)
    for bad in (MinorMoney(MONEY_CURRENCY, 2**63), MinorMoney(MONEY_CURRENCY, -(2**63) - 1)):
        with pytest.raises(FieldValueRejected):
            codec.encode_value("settlement_amount", bad)

    provider = _provider(database)
    unit = provider.begin(_ORDER_PLAN)
    try:
        result = unit.apply(
            _write(
                discount_rate=Decimal("12.5000"),
                settlement_amount=MinorMoney(MONEY_CURRENCY, 0),
            )
        )
        assert result.rowcount == 1
        unit.commit()
    finally:
        unit.close()
    stored = _observed(database)
    assert stored is not None
    assert stored["discount_rate"] == 1_250 and stored["settlement_amount"] == 0
    principal = alice()
    row = next(
        item
        for item in find_orders(provider, principal, grants_for(principal)).rows
        if item.key == "PO-1"
    )
    amount, rate = consumer.typed_settlement(row)
    assert amount == MinorMoney(MONEY_CURRENCY, 0)
    assert rate == Decimal("12.50") and str(rate) == "12.50"


def test_numeric_type_isolation_and_pin_mismatches_fail_closed(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "pins.sqlite3")
    statements: list[WriteStatement] = []
    provider = _provider(database, observer=statements.append)
    principal = alice()
    grants = grants_for(principal)
    codec, budget = typed_value_codecs()

    with pytest.raises(CodecBindingError):
        replace(codec.fields["discount_rate"], spec=None)
    with pytest.raises(CodecBindingError):
        replace(codec.fields["settlement_amount"], spec=DecimalSpec(2, DISCOUNT_UNIT))
    wrong_currency = replace(
        codec,
        fields={
            **dict(codec.fields),
            "settlement_amount": replace(
                codec.fields["settlement_amount"], spec=MoneySpec("EUR", MONEY_EXPONENT)
            ),
        },
    )
    with pytest.raises(FieldValueRejected):
        find_orders(_provider(database, codecs=(wrong_currency, budget)), principal, grants)
    wrong_scale = replace(
        codec,
        fields={
            **dict(codec.fields),
            "discount_rate": replace(
                codec.fields["discount_rate"], spec=DecimalSpec(4, DISCOUNT_UNIT)
            ),
        },
    )
    with pytest.raises(FieldValueRejected):
        find_orders(_provider(database, codecs=(wrong_scale, budget)), principal, grants)
    conflicting = replace(
        budget,
        fields={
            **dict(budget.fields),
            "commitment_limit": replace(
                budget.fields["commitment_limit"], spec=MoneySpec(MONEY_CURRENCY, 3)
            ),
        },
    )
    with pytest.raises(CodecBindingError):
        _provider(database, codecs=(codec, conflicting))

    before = _observed(database)
    unit = provider.begin(_ORDER_PLAN)
    try:
        for field, bad in (
            ("discount_rate", 1_250),
            ("discount_rate", MinorMoney(MONEY_CURRENCY, 1_250)),
            ("settlement_amount", 123_456),
            ("settlement_amount", Decimal("1234.56")),
            ("approved_amount", Decimal("40")),
        ):
            with pytest.raises(FieldValueRejected):
                unit.apply(_write(**{field: bad}))
        unit.rollback()
    finally:
        unit.close()
    assert _observed(database) == before
    assert statements == []


def test_corrupt_numeric_storage_refuses_whole_page_and_redacts(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "corrupt_numeric.sqlite3")
    provider = _provider(database)
    principal = alice()
    grants = grants_for(principal)
    _corrupt(database, "po_discount_coeff", "12.50")

    with pytest.raises((FixtureValueMismatch, FieldValueRejected)) as caught:
        find_orders(provider, principal, grants)
    message = str(caught.value)
    assert "12.50" not in message and "po_discount_coeff" not in message
    assert "tenant-a" not in message and "PO-2" not in message
    assert _observed(database, "PO-2") is not None

    codec, _ = typed_value_codecs()
    with pytest.raises(FieldValueRejected) as stored:
        codec.decode_value("settlement_amount", "123456")
    assert "123456" not in str(stored.value)
