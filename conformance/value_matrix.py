"""Shared value-matrix declaration, schema, codec and SQLite fixture.

The declarations and Function handler are backend-independent. SQLite and
PostgreSQL fixtures bind the same logical fields to different physical storage
through the public ``ValueCodec`` and compare the decoded values.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

from codology import (
    DefinitionKey,
    LinkedDeclarations,
    LogicalType,
    OrderBy,
    Principal,
    QueryPolicy,
    ReadGrant,
    Snapshot,
    link,
    load,
    snapshot,
)
from codology.adapters.sqlite.typed_provider import TypedProvider
from codology.adapters.value_codec import (
    DecimalSpec,
    DecimalUnit,
    FieldCodec,
    MoneySpec,
    StorageProfile,
    ValueCodec,
)
from codology.declarations import Function, Module, ObjectType
from codology.host.read.function_call import (
    FunctionContext,
    FunctionContract,
    FunctionResult,
    bind_function,
    bind_function_contract,
    call_function,
)
from codology.model.loading import ModuleDeclarations
from codology.money import MinorMoney
from codology.read.function_read import FunctionReads
from codology.read.query import QueryPage, query
from codology.read.schema import FieldSpec, LogicalSchema
from conformance.fieldmap import FieldMap, FieldMappedProvider

VALUE_KEY = DefinitionKey("conformance.value_matrix_record", "1.0.0")
SUMMARY_KEY = DefinitionKey("conformance.value_matrix_summary", "1.0.0")
VALUE_PERMISSION = "conformance.value_matrix_record.read"
SUMMARY_PERMISSION = "conformance.value_matrix_summary.invoke"
TENANT = "tenant-values"
SCOPE = "scope-values"
SESSION = "sqlite:value-matrix"

LOGICAL_FIELDS = (
    "label",
    "active",
    "note",
    "amount",
    "rate",
    "effective_on",
    "created_at",
    "window",
    "count",
)
PHYSICAL_COLUMNS: Mapping[str, str] = {
    "label": "label_text",
    "active": "active_flag",
    "note": "note_text",
    "amount": "amount_minor",
    "rate": "rate_coeff",
    "effective_on": "effective_day",
    "created_at": "created_us",
    "window": "window_us",
    "count": "count_value",
}
SQLITE_TABLE = "value_rows_sqlite"

SEED: tuple[Mapping[str, object], ...] = (
    {
        "id": "V-1",
        "label": "alpha",
        "active": True,
        "note": "first",
        "amount": MinorMoney("USD", 1_250),
        "rate": Decimal("12.50"),
        "effective_on": date(1969, 12, 31),
        "created_at": datetime(1969, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        "window": timedelta(microseconds=-1),
        "count": 1,
    },
    {
        "id": "V-2",
        "label": "beta",
        "active": False,
        "note": None,
        "amount": MinorMoney("USD", 0),
        "rate": Decimal("0.00"),
        "effective_on": date(2024, 2, 29),
        "created_at": datetime(2024, 2, 29, 0, 0, 0, 1, tzinfo=UTC),
        "window": timedelta(days=1, seconds=2, microseconds=3),
        "count": 2,
    },
    {
        "id": "V-3",
        "label": "γ",
        "active": True,
        "note": None,
        "amount": MinorMoney("USD", 2_500),
        "rate": Decimal("99.99"),
        "effective_on": date(1970, 1, 1),
        "created_at": datetime(1970, 1, 1, tzinfo=UTC),
        "window": timedelta(0),
        "count": 3,
    },
)


class ValueRecord(ObjectType):
    identity = VALUE_KEY.identity
    version = VALUE_KEY.version
    label: str
    active: bool
    note: str | None
    amount: MinorMoney
    rate: Decimal
    effective_on: date
    created_at: datetime
    window: timedelta
    count: int


class ValueSummary(Function):
    identity = SUMMARY_KEY.identity
    version = SUMMARY_KEY.version
    permission = SUMMARY_PERMISSION
    reads = (ValueRecord,)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        page = ctx.query(ValueRecord, order=OrderBy("id"), count_requested=True)
        first = ctx.resolve(page.rows[0].as_ref())
        assert first is not None
        return (
            int(page.count or 0)
            + sum(int(bool(row.values["active"])) for row in page.rows)
            + first.values["amount"].minor  # type: ignore[union-attr]
            + int(first.values["rate"] * 100)  # type: ignore[operator]
            + first.values["window"].days  # type: ignore[union-attr]
        )


class ValueModule(Module):
    identity = "conformance.value_matrix_module"
    version = "1.0.0"
    exports = (ValueRecord, ValueSummary)


def declarations() -> LinkedDeclarations:
    return link(load(ModuleDeclarations(ValueModule, (ValueRecord, ValueSummary))))


def value_schema() -> LogicalSchema:
    return LogicalSchema(
        VALUE_KEY,
        ValueRecord,
        {
            "label": FieldSpec(lambda value: type(value) is str),
            "active": FieldSpec(lambda value: type(value) is bool),
            "note": FieldSpec(lambda value: type(value) is str, required=False, nullable=True),
            "amount": FieldSpec(lambda value: type(value) is MinorMoney),
            "rate": FieldSpec(lambda value: type(value) is Decimal),
            "effective_on": FieldSpec(lambda value: type(value) is date),
            "created_at": FieldSpec(lambda value: type(value) is datetime),
            "window": FieldSpec(lambda value: type(value) is timedelta),
            "count": FieldSpec(lambda value: type(value) is int),
        },
    )


def value_codec(storage: StorageProfile, table: str) -> ValueCodec:
    return ValueCodec.bind(
        value_schema(),
        types={
            "label": LogicalType.TEXT,
            "active": LogicalType.BOOLEAN,
            "note": LogicalType.TEXT,
            "amount": LogicalType.MONEY,
            "rate": LogicalType.DECIMAL,
            "effective_on": LogicalType.DATE,
            "created_at": LogicalType.INSTANT,
            "window": LogicalType.DURATION,
            "count": LogicalType.INTEGER,
        },
        columns=PHYSICAL_COLUMNS,
        table=table,
        storage=storage,
        specs={
            "amount": MoneySpec("USD", 2),
            "rate": DecimalSpec(2, DecimalUnit.PERCENT_POINT),
        },
    )


def field_map(table: str) -> FieldMap:
    return FieldMap(
        VALUE_KEY.identity,
        VALUE_KEY.version,
        table,
        {
            "id": "id",
            "version": "version",
            "tenant": "tenant",
            "scope": "scope",
            **{name: PHYSICAL_COLUMNS[name] for name in LOGICAL_FIELDS},
        },
        {"id": str, "version": int, "tenant": str, "scope": str, "label": str},
        nullable=frozenset({"note"}),
    )


def encoded_seed(codec: ValueCodec) -> tuple[dict[str, object], ...]:
    rows: list[dict[str, object]] = []
    for seed in SEED:
        row: dict[str, object] = {
            "id": seed["id"],
            "tenant": TENANT,
            "scope": SCOPE,
            "version": 1,
        }
        for name in LOGICAL_FIELDS:
            row[name] = codec.encode_value(name, seed[name])
        rows.append(row)
    return tuple(rows)


@dataclass(frozen=True, slots=True)
class ValueAuthority:
    """Fixed read authority for the value-matrix public query/Function calls."""

    principal: Principal
    grant: ReadGrant
    policy: QueryPolicy

    def read_grant(self, definition: DefinitionKey) -> ReadGrant | None:
        return self.grant if definition == VALUE_KEY else None

    def query_policy(self, definition: DefinitionKey) -> QueryPolicy | None:
        return self.policy if definition == VALUE_KEY else None

    def permits_definition(self, definition: DefinitionKey) -> bool:
        return definition == VALUE_KEY

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return False


def authority() -> ValueAuthority:
    principal = Principal("value-reader", TENANT, frozenset({VALUE_PERMISSION, SUMMARY_PERMISSION}))
    grant = ReadGrant(principal.identity, VALUE_KEY, TENANT, (SCOPE,), VALUE_PERMISSION)
    policy = QueryPolicy(
        VALUE_KEY,
        principal.identity,
        TENANT,
        frozenset({"projection", "predicate", "order", "count", "cursor"}),
        {
            "projection": frozenset(LOGICAL_FIELDS),
            "predicate": frozenset({"created_at"}),
            "order": frozenset({"id"}),
        },
        "value-policy-1",
    )
    return ValueAuthority(principal, grant, policy)


def int_codec(name: str, storage: StorageProfile) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def function_contract(
    linked: LinkedDeclarations, published: Snapshot, bound: Any, storage: StorageProfile
) -> FunctionContract:
    return bind_function_contract(linked, bound, {}, int_codec("result", storage), storage=storage)


def summary_call(
    *,
    published: Snapshot,
    bound: Any,
    linked: LinkedDeclarations,
    contract: FunctionContract,
    authority: ValueAuthority,
    provider: object,
) -> FunctionResult[object]:
    return call_function(
        published=published,
        bound=bound,
        linked=linked,
        principal=authority.principal,
        contract=contract,
        parameters={},
        reads=FunctionReads(provider=provider, authority=authority),  # type: ignore[arg-type]
    )


@dataclass(frozen=True, slots=True)
class SqliteValueFixture:
    database: Path
    provider: TypedProvider
    codec: ValueCodec
    linked: LinkedDeclarations
    published: Snapshot
    bound: Any
    contract: FunctionContract
    authority: ValueAuthority


def build_sqlite(path: Path) -> SqliteValueFixture:
    database = Path(path)
    database.parent.mkdir(parents=True, exist_ok=True)
    if database.exists():
        raise FileExistsError("the SQLite value fixture destination must be new.")
    codec = value_codec(StorageProfile.SQLITE, SQLITE_TABLE)
    rows = encoded_seed(codec)
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(
            f"""
            CREATE TABLE {SQLITE_TABLE} (
                id TEXT NOT NULL,
                tenant TEXT NOT NULL,
                scope TEXT NOT NULL,
                version INTEGER NOT NULL,
                label_text TEXT NOT NULL,
                active_flag INTEGER NOT NULL,
                note_text TEXT,
                amount_minor INTEGER NOT NULL,
                rate_coeff INTEGER NOT NULL,
                effective_day INTEGER NOT NULL,
                created_us INTEGER NOT NULL,
                window_us INTEGER NOT NULL,
                count_value INTEGER NOT NULL,
                PRIMARY KEY (tenant, id)
            );
            """
        )
        columns = (
            "id",
            "tenant",
            "scope",
            "version",
            *(PHYSICAL_COLUMNS[name] for name in LOGICAL_FIELDS),
        )
        connection.executemany(
            f"INSERT INTO {SQLITE_TABLE} ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            tuple(
                (
                    row["id"],
                    row["tenant"],
                    row["scope"],
                    row["version"],
                    *(row[name] for name in LOGICAL_FIELDS),
                )
                for row in rows
            ),
        )
        connection.commit()
    inner = FieldMappedProvider(
        database=database,
        session=SESSION,
        maps=(field_map(SQLITE_TABLE),),
        ledger_table="request_ledger",
    )
    provider = TypedProvider(inner, (codec,), database=database)
    linked = declarations()
    published = snapshot(linked)
    bound = bind_function(published, SUMMARY_KEY)
    contract = function_contract(linked, published, bound, StorageProfile.SQLITE)
    return SqliteValueFixture(
        database=database,
        provider=provider,
        codec=codec,
        linked=linked,
        published=published,
        bound=bound,
        contract=contract,
        authority=authority(),
    )


def read_page(
    fixture: SqliteValueFixture, *, limit: int = 10, cursor: str | None = None
) -> QueryPage[object]:
    return query(
        provider=fixture.provider,
        principal=fixture.authority.principal,
        grant=fixture.authority.grant,
        from_=VALUE_KEY,
        target=ValueRecord,
        order=OrderBy("id"),
        limit=limit,
        count_requested=True,
        cursor=cursor,
        policy=fixture.authority.policy,
    )


def raw_snapshot(database: Path, table: str) -> tuple[tuple[object, ...], ...]:
    with closing(sqlite3.connect(database)) as connection:
        rows = connection.execute(f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
    return tuple(tuple(cast(Sequence[object], row)) for row in rows)


__all__ = [
    "LOGICAL_FIELDS",
    "PHYSICAL_COLUMNS",
    "SCOPE",
    "SEED",
    "SESSION",
    "SQLITE_TABLE",
    "SUMMARY_KEY",
    "SUMMARY_PERMISSION",
    "TENANT",
    "VALUE_KEY",
    "VALUE_PERMISSION",
    "SqliteValueFixture",
    "ValueAuthority",
    "ValueRecord",
    "ValueSummary",
    "authority",
    "build_sqlite",
    "declarations",
    "encoded_seed",
    "field_map",
    "function_contract",
    "int_codec",
    "raw_snapshot",
    "read_page",
    "summary_call",
    "value_codec",
    "value_schema",
]
