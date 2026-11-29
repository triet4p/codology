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
from pathlib import Path

import pytest

from codology.binding import Capability, SessionPlan
from codology.guarded_sql import WriteStatement
from codology.money import MinorMoney
from codology.ports import Assignment, Condition, GuardedWrite
from codology.query import Comparison, OrderBy, query
from codology.schema import (
    FieldGrant,
    FieldSpec,
    FieldValueRejected,
    LogicalSchema,
    ReadRequest,
    query_projection,
)
from codology.snapshot import DefinitionKey
from codology.value_codec import (
    CODEC_REVISION,
    CodecBindingError,
    LogicalType,
    TypedProvider,
    ValueCodec,
)
from conformance.field_fixture import BUDGET_FIELDS, FIELD_SCHEMA, ORDER_FIELDS
from conformance.fieldmap import FieldMap, FieldMappedProvider, MappingDrift
from conformance.fixtures import BUDGETS, ORDERS
from examples.atomic_approval.consumer import find_budget, find_orders
from examples.atomic_approval.wiring import BUDGET_KEY, ORDER_KEY, SESSION, alice, grants_for
from examples.procurement_finance import runtime

_TYPED_SCHEMA = FIELD_SCHEMA.replace(
    "    po_status TEXT NOT NULL,\n",
    "    po_status TEXT NOT NULL,\n    po_active INTEGER NOT NULL,\n",
    1,
)
_TYPED_ORDER_FIELDS = replace(
    ORDER_FIELDS,
    fields={**dict(ORDER_FIELDS.fields), "active": "po_active"},
    value_types={**dict(ORDER_FIELDS.value_types), "active": int},
)
_ORDER_SEED = (
    "id",
    "tenant",
    "scope",
    "status",
    "approved_amount",
    "created_at",
    "active",
    "version",
)
_BUDGET_SEED = ("id", "tenant", "scope", "ceiling", "reserved", "version")
_SYSTEM = ("id", "version", "tenant", "scope")
_STATUS_VALUES = frozenset({"PENDING_APPROVAL", "APPROVED"})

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


def _build_database(path: Path, *, schema: str = _TYPED_SCHEMA) -> Path:
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(schema)
        order_columns = ", ".join(_TYPED_ORDER_FIELDS.physical(name) for name in _ORDER_SEED)
        connection.executemany(
            f"INSERT INTO po_doc ({order_columns}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            tuple(
                (
                    row.key,
                    row.tenant,
                    row.scope,
                    row.status,
                    row.approved_amount,
                    row.created_at,
                    int(row.key.endswith("1")),
                    row.version,
                )
                for row in ORDERS
            ),
        )
        budget_columns = ", ".join(BUDGET_FIELDS.physical(name) for name in _BUDGET_SEED)
        connection.executemany(
            f"INSERT INTO budget_doc ({budget_columns}) VALUES (?, ?, ?, ?, ?, ?)",
            tuple(
                (row.key, row.tenant, row.scope, row.ceiling, row.reserved, row.version)
                for row in BUDGETS
            ),
        )
        connection.commit()
    return target


def _order_codec(*, revision: int = CODEC_REVISION, version: str = ORDER_KEY.version) -> ValueCodec:
    schema = LogicalSchema(
        DefinitionKey(ORDER_KEY.identity, version),
        runtime.PurchaseOrder,
        {
            "status": FieldSpec(_status),
            "active": FieldSpec(_exact(bool)),
            "approved_amount": FieldSpec(_exact(int), required=False, nullable=True),
            "created_at": FieldSpec(_exact(int)),
        },
    )
    fields = ("status", "active", "approved_amount", "created_at")
    return ValueCodec.bind(
        schema,
        types={
            "status": LogicalType.TEXT,
            "active": LogicalType.BOOLEAN,
            "approved_amount": LogicalType.INTEGER,
            "created_at": LogicalType.INTEGER,
        },
        columns={name: _TYPED_ORDER_FIELDS.physical(name) for name in fields},
        table="po_doc",
        revision=revision,
        passthrough=_SYSTEM,
    )


def _budget_codec() -> ValueCodec:
    schema = LogicalSchema(
        BUDGET_KEY,
        runtime.Budget,
        {"ceiling": FieldSpec(_exact(int)), "reserved": FieldSpec(_exact(int))},
    )
    return ValueCodec.bind(
        schema,
        types={"ceiling": LogicalType.INTEGER, "reserved": LogicalType.INTEGER},
        columns={name: BUDGET_FIELDS.physical(name) for name in ("ceiling", "reserved")},
        table="budget_doc",
        passthrough=_SYSTEM,
    )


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
        maps=maps if maps is not None else (_TYPED_ORDER_FIELDS, BUDGET_FIELDS),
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
    first = orders.rows[0].values
    assert type(first["status"]) is str and first["status"] == "PENDING_APPROVAL"
    assert type(first["active"]) is bool and first["active"] is True
    assert type(first["created_at"]) is int and first["created_at"] == 1
    assert first["approved_amount"] is None
    assert not (set(first) & {"po_status", "po_active", "po_key"})
    assert type(budget.values["ceiling"]) is int and budget.values["ceiling"] == 100_000
    stored = _observed(database)
    assert stored is not None and stored["active"] == 1


def test_typed_rows_feed_the_existing_logical_projection(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "projection.sqlite3")
    provider = _provider(database)
    principal = alice()
    grant = grants_for(principal)[ORDER_KEY]
    schema = LogicalSchema(
        ORDER_KEY,
        runtime.PurchaseOrder,
        {
            "created_at": FieldSpec(_exact(int)),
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
        _order_codec().validate_storage(drifted)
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
