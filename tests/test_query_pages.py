"""Logical query sets: typed operands, exact ordering, pages and cursor scope.

The fixture uses a file-backed SQLite database behind a renamed field map and a
bound typed codec. A second connection observes state; no full-database read or
client-side postfilter participates in any answer.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from codology import (
    AllOf,
    Comparison,
    DefinitionKey,
    InvalidCursor,
    OrderBy,
    Principal,
    QueryPage,
    QueryPolicy,
    QueryRequest,
    ReadGrant,
    UnsupportedSecureQuery,
    query,
)
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.typed_provider import (
    ObjectMaterializer,
    TypedProvider,
    inspect_unique_key,
)
from codology.adapters.value_codec import DecimalSpec, DecimalUnit, ValueCodec
from codology.declarations import ObjectType
from codology.host.authority.keys import HostKeyRegistry
from codology.model.value_types import LogicalType
from codology.read.mapping import ResourceBinding
from codology.read.query import SecureQueryProvider
from codology.read.schema import (
    FieldGrant,
    FieldSpec,
    FieldValueRejected,
    LogicalSchema,
    ProjectionRefused,
    ReadRequest,
    query_projection,
)
from codology.read.typed_object import (
    KeyEntry,
)
from conformance.fieldmap import FieldMap, FieldMappedProvider

_DEFINITION = DefinitionKey("procurement.purchase_order", "1.0.0")
_SESSION = "sqlite:pages"
_EARLY = datetime(1969, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class QueryOrder(ObjectType):
    identity = "procurement.purchase_order"
    version = "1.0.0"
    keyType = "PO"

    status: str
    active: bool
    discount_rate: Decimal
    created_at: datetime | None
    effective_on: date


_SCHEMA = """
CREATE TABLE po_doc (
    po_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    po_status TEXT NOT NULL,
    po_active INTEGER NOT NULL,
    po_rate INTEGER NOT NULL,
    created_us INTEGER,
    valid_day INTEGER NOT NULL,
    rev INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, po_key)
);
CREATE TABLE ledger_entry (
    tenant TEXT NOT NULL,
    principal TEXT NOT NULL,
    action TEXT NOT NULL,
    request_key TEXT NOT NULL,
    intent_fingerprint TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    action_version TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (tenant, principal, action, request_key)
);
"""

_FIELDS = FieldMap(
    identity=_DEFINITION.identity,
    definition_version=_DEFINITION.version,
    table="po_doc",
    fields={
        "id": "po_key",
        "version": "rev",
        "tenant": "tenant_id",
        "scope": "scope_id",
        "status": "po_status",
        "active": "po_active",
        "discount_rate": "po_rate",
        "created_at": "created_us",
        "effective_on": "valid_day",
    },
    value_types={
        "id": str,
        "version": int,
        "tenant": str,
        "scope": str,
        "status": str,
        "active": int,
        "discount_rate": int,
        "created_at": int,
        "effective_on": int,
    },
    nullable=frozenset({"created_at"}),
)

_ROWS: tuple[tuple[str, str, str, str, bool, Decimal, datetime | None, date, int], ...] = (
    ("PO-1", "A", "team1", "PENDING", True, Decimal("1.25"), _EARLY, date(1969, 12, 31), 1),
    ("PO-2", "A", "team1", "PENDING", False, Decimal("2.00"), None, date(1970, 1, 1), 1),
    ("PO-3", "A", "team1", "PENDING", True, Decimal("2.00"), _EARLY, date(1970, 1, 2), 1),
    ("PO-4", "A", "team1", "APPROVED", False, Decimal("0.50"), _EPOCH, date(2030, 1, 1), 1),
    ("PO-5", "B", "team1", "PENDING", True, Decimal("2.00"), _EARLY, date(1969, 12, 31), 1),
)

_POLICY_FIELDS = ("status", "active", "discount_rate", "created_at", "effective_on")


def _schema() -> LogicalSchema:
    return LogicalSchema(
        _DEFINITION,
        QueryOrder,
        {
            "status": FieldSpec(lambda value: type(value) is str),
            "active": FieldSpec(lambda value: type(value) is bool),
            "discount_rate": FieldSpec(lambda value: type(value) is Decimal),
            "created_at": FieldSpec(
                lambda value: type(value) is datetime, required=False, nullable=True
            ),
            "effective_on": FieldSpec(lambda value: type(value) is date),
        },
    )


def _codec(created_column: str = "created_us") -> ValueCodec:
    schema = _schema()
    return ValueCodec.bind(
        schema,
        types={
            "status": LogicalType.TEXT,
            "active": LogicalType.BOOLEAN,
            "discount_rate": LogicalType.DECIMAL,
            "created_at": LogicalType.INSTANT,
            "effective_on": LogicalType.DATE,
        },
        specs={"discount_rate": DecimalSpec(2, DecimalUnit.UNITLESS)},
        columns={
            "status": "po_status",
            "active": "po_active",
            "discount_rate": "po_rate",
            "created_at": created_column,
            "effective_on": "valid_day",
        },
        table="po_doc",
    )


def _database(path: Path, *, created_column: str = "created_us") -> Path:
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    codec = _codec(created_column)
    schema = (
        _SCHEMA if created_column == "created_us" else _SCHEMA.replace("created_us", created_column)
    )
    statement = (
        "INSERT INTO po_doc "
        f"(po_key, tenant_id, scope_id, po_status, po_active, po_rate, {created_column}, "
        "valid_day, rev) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(schema)
        connection.executemany(
            statement,
            tuple(
                (
                    key,
                    tenant,
                    scope,
                    status,
                    codec.encode_value("active", active),
                    codec.encode_value("discount_rate", rate),
                    None if instant is None else codec.encode_value("created_at", instant),
                    codec.encode_value("effective_on", day),
                    version,
                )
                for key, tenant, scope, status, active, rate, instant, day, version in _ROWS
            ),
        )
        connection.commit()
    return target


def _provider(path: Path, *, created_column: str = "created_us") -> TypedProvider:
    fields = (
        _FIELDS
        if created_column == "created_us"
        else replace(_FIELDS, fields={**dict(_FIELDS.fields), "created_at": created_column})
    )
    inner = FieldMappedProvider(
        database=path, session=_SESSION, maps=(fields,), ledger_table="ledger_entry"
    )
    return TypedProvider(inner, (_codec(created_column),), database=path)


def _principal() -> Principal:
    return Principal("alice", "A", frozenset({"purchase_order.read"}))


def _grant() -> ReadGrant:
    return ReadGrant("alice", _DEFINITION, "A", ("team1",), "purchase_order.read")


def _policy(revision: str = "r1", *, order_fields: tuple[str, ...] = _POLICY_FIELDS) -> QueryPolicy:
    fields = frozenset(_POLICY_FIELDS)
    return QueryPolicy(
        _DEFINITION,
        "alice",
        "A",
        frozenset({"projection", "predicate", "order", "count", "cursor"}),
        {
            "projection": fields,
            "predicate": fields,
            "order": frozenset(order_fields),
            "count": frozenset(),
            "cursor": frozenset(),
        },
        revision,
    )


def _read(
    provider: SecureQueryProvider,
    *,
    predicate: Comparison | AllOf | None,
    order: OrderBy,
    policy: QueryPolicy,
    cursor: str | None = None,
    limit: int = 1,
    count_requested: bool = True,
) -> QueryPage[QueryOrder]:
    return query(
        provider=provider,
        principal=_principal(),
        grant=_grant(),
        from_=_DEFINITION,
        target=QueryOrder,
        order=order,
        predicate=predicate,
        cursor=cursor,
        limit=limit,
        count_requested=count_requested,
        policy=policy,
    )


def _keys(page: QueryPage[QueryOrder]) -> list[str]:
    return [row.key for row in page.rows]


def _state(path: Path) -> tuple[tuple[object, ...], ...]:
    with closing(sqlite3.connect(path)) as connection:
        return tuple(
            connection.execute(
                "SELECT po_key, tenant_id, scope_id, po_status, po_active, po_rate, "
                "created_us, valid_day, rev FROM po_doc ORDER BY tenant_id, po_key"
            ).fetchall()
        )


@dataclass(frozen=True)
class _CountingProvider:
    inner: SecureQueryProvider
    calls: int = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        object.__setattr__(self, "calls", self.calls + 1)
        return self.inner.fetch(request)

    def codec_for(self, definition: DefinitionKey) -> object | None:
        method = getattr(self.inner, "codec_for", None)
        return method(definition) if callable(method) else None

    def query_binding_fingerprint(self, definition: DefinitionKey) -> str | None:
        method = getattr(self.inner, "query_binding_fingerprint", None)
        result = method(definition) if callable(method) else None
        return cast(str | None, result)


def test_pages_keep_expected_set_null_order_ties_count_and_final_page(tmp_path: Path) -> None:
    path = _database(tmp_path / "pages.sqlite3")
    provider = _provider(path)
    before = _state(path)
    pending = Comparison("status", "==", "PENDING")
    order = OrderBy("created_at")
    policy = _policy()

    first = _read(provider, predicate=pending, order=order, policy=policy)
    assert _keys(first) == ["PO-1"]
    assert first.count == 3
    assert first.next_cursor is not None

    seen: list[str] = []
    cursor = first.next_cursor
    counts: list[int | None] = []
    while cursor is not None:
        page = _read(provider, predicate=pending, order=order, policy=policy, cursor=cursor)
        seen.extend(_keys(page))
        counts.append(page.count)
        cursor = page.next_cursor
    assert seen == ["PO-3", "PO-2"]
    assert counts == [3, 3]
    assert _state(path) == before

    last = _read(provider, predicate=pending, order=order, policy=policy, limit=10)
    assert _keys(last) == ["PO-1", "PO-3", "PO-2"]
    assert last.next_cursor is None
    assert last.rows[-1].values["created_at"] is None

    empty = _read(
        provider,
        predicate=Comparison("status", "==", "NO_SUCH_STATUS"),
        order=order,
        policy=policy,
        limit=10,
    )
    assert empty.rows == ()
    assert empty.count == 0
    assert empty.next_cursor is None
    assert "PO-5" not in _keys(last)

    descending: list[str] = []
    cursor = None
    while True:
        page = _read(
            provider,
            predicate=None,
            order=OrderBy("created_at", "desc"),
            policy=policy,
            cursor=cursor,
        )
        descending.extend(_keys(page))
        assert page.count == 4
        cursor = page.next_cursor
        if cursor is None:
            break
    assert descending == ["PO-4", "PO-1", "PO-3", "PO-2"]


def test_typed_bool_equality_is_exact_and_never_ordered(tmp_path: Path) -> None:
    path = _database(tmp_path / "bool.sqlite3")
    provider = _CountingProvider(_provider(path))
    state = _state(path)
    policy = _policy("bool")
    order = OrderBy("effective_on")

    yes = _read(
        provider,
        predicate=Comparison("active", "==", True),
        order=order,
        policy=policy,
        limit=10,
    )
    no = _read(
        provider,
        predicate=Comparison("active", "!=", True),
        order=order,
        policy=policy,
        limit=10,
    )
    assert _keys(yes) == ["PO-1", "PO-3"] and yes.count == 2
    assert _keys(no) == ["PO-2", "PO-4"] and no.count == 2

    before = provider.calls
    with pytest.raises(UnsupportedSecureQuery):
        _read(provider, predicate=Comparison("active", ">", True), order=order, policy=policy)
    assert provider.calls == before
    with pytest.raises(FieldValueRejected) as caught:
        _read(provider, predicate=Comparison("active", "==", 1), order=order, policy=policy)
    assert provider.calls == before + 1 and "active" not in str(caught.value)
    assert _state(path) == state


def test_decimal_date_and_instant_ranges_use_exact_typed_operands(tmp_path: Path) -> None:
    path = _database(tmp_path / "ranges.sqlite3")
    provider = _CountingProvider(_provider(path))
    policy = _policy("ranges")

    rates: AllOf = AllOf(
        (
            Comparison("discount_rate", ">=", Decimal("2.00")),
            Comparison("discount_rate", "<", Decimal("3.00")),
        )
    )
    order = OrderBy("effective_on")
    first = _read(provider, predicate=rates, order=order, policy=policy)
    assert _keys(first) == ["PO-2"] and first.count == 2
    second = _read(provider, predicate=rates, order=order, policy=policy, cursor=first.next_cursor)
    assert _keys(second) == ["PO-3"] and second.count == 2 and second.next_cursor is None

    exact = AllOf(
        (
            Comparison("discount_rate", ">=", Decimal("2.01")),
            Comparison("discount_rate", "<", Decimal("3.00")),
        )
    )
    missed = _read(provider, predicate=exact, order=order, policy=policy, limit=10)
    assert missed.rows == () and missed.count == 0

    instants: AllOf = AllOf(
        (
            Comparison("created_at", ">=", _EARLY),
            Comparison("created_at", "<", _EPOCH),
        )
    )
    paged: list[str] = []
    cursor: str | None = None
    while True:
        page = _read(
            provider,
            predicate=instants,
            order=OrderBy("created_at"),
            policy=policy,
            cursor=cursor,
        )
        paged.extend(_keys(page))
        assert page.count == 2
        cursor = page.next_cursor
        if cursor is None:
            break
    assert paged == ["PO-1", "PO-3"]

    days = AllOf(
        (
            Comparison("effective_on", ">=", date(1970, 1, 1)),
            Comparison("effective_on", "<", date(1971, 1, 1)),
        )
    )
    by_day = _read(provider, predicate=days, order=OrderBy("effective_on"), policy=policy, limit=10)
    assert _keys(by_day) == ["PO-2", "PO-3"] and by_day.count == 2

    before = provider.calls
    with pytest.raises(UnsupportedSecureQuery):
        _read(
            provider,
            predicate=Comparison("created_at", ">=", date(1970, 1, 1)),
            order=order,
            policy=policy,
        )
    assert provider.calls == before
    with pytest.raises(FieldValueRejected) as caught:
        _read(
            provider,
            predicate=Comparison("discount_rate", ">=", Decimal("2.001")),
            order=order,
            policy=policy,
        )
    assert "2.001" not in str(caught.value) and provider.calls == before + 1


def test_cursor_scope_covers_policy_filter_order_and_binding(tmp_path: Path) -> None:
    path = _database(tmp_path / "scope.sqlite3")
    provider = _CountingProvider(_provider(path))
    pending = Comparison("status", "==", "PENDING")
    order = OrderBy("created_at")
    policy = _policy("r1")
    first = _read(provider, predicate=pending, order=order, policy=policy)
    assert first.next_cursor is not None
    cursor = first.next_cursor
    before = provider.calls

    changes: tuple[dict[str, object], ...] = (
        {"policy": _policy("r2")},
        {"predicate": Comparison("status", "==", "APPROVED")},
        {"order": OrderBy("created_at", "desc")},
        {"order": OrderBy("effective_on")},
    )
    for change in changes:
        with pytest.raises(InvalidCursor):
            _read(
                provider,
                predicate=cast(Comparison, change.get("predicate", pending)),
                order=cast(OrderBy, change.get("order", order)),
                policy=cast(QueryPolicy, change.get("policy", policy)),
                cursor=cursor,
            )
    assert provider.calls == before

    other_path = _database(tmp_path / "remapped.sqlite3", created_column="alt_created_us")
    other = _CountingProvider(_provider(other_path, created_column="alt_created_us"))
    with pytest.raises(InvalidCursor):
        _read(other, predicate=pending, order=order, policy=policy, cursor=cursor)
    assert other.calls == 0


def test_logical_set_is_reused_under_other_binding_policy_filter_and_order(
    tmp_path: Path,
) -> None:
    for name, column in (("plain", "created_us"), ("remapped", "alt_created_us")):
        path = _database(tmp_path / f"{name}.sqlite3", created_column=column)
        provider = _provider(path, created_column=column)
        pending = _read(
            provider,
            predicate=Comparison("status", "==", "PENDING"),
            order=OrderBy("effective_on"),
            policy=_policy(f"policy-{name}"),
            limit=10,
        )
        assert _keys(pending) == ["PO-1", "PO-2", "PO-3"]
        assert pending.count == 3 and pending.next_cursor is None

        inactive = _read(
            provider,
            predicate=Comparison("active", "==", False),
            order=OrderBy("created_at"),
            policy=_policy(f"other-{name}"),
            limit=10,
        )
        assert _keys(inactive) == ["PO-4", "PO-2"] and inactive.count == 2


def test_unsupported_operands_refuse_before_any_provider_work(tmp_path: Path) -> None:
    path = _database(tmp_path / "unsupported.sqlite3")
    binding = ResourceBinding(
        _DEFINITION.identity,
        _DEFINITION.version,
        "po_doc",
        ("po_status", "po_active", "po_rate", "created_us", "valid_day"),
        key_column="po_key",
        version_column="rev",
        tenant_column="tenant_id",
        scope_column="scope_id",
    )
    plain = SQLiteProvider(path, _SESSION, (binding,), ledger_table="ledger_entry")
    provider = _CountingProvider(plain)
    before = _state(path)
    bad: tuple[Comparison, ...] = (
        Comparison("active", "==", True),
        Comparison("effective_on", ">=", date(1970, 1, 1)),
        Comparison("created_at", "==", None),
    )
    for predicate in bad:
        with pytest.raises(UnsupportedSecureQuery):
            _read(
                provider,
                predicate=predicate,
                order=OrderBy("created_us"),
                policy=_policy("plain", order_fields=("created_us",)),
            )
    assert provider.calls == 0 and _state(path) == before


def test_live_keyset_and_count_after_mutation_between_pages(tmp_path: Path) -> None:
    path = _database(tmp_path / "mutate.sqlite3")
    provider = _provider(path)
    pending = Comparison("status", "==", "PENDING")
    order = OrderBy("created_at")
    policy = _policy("live")
    codec = _codec()

    first = _read(provider, predicate=pending, order=order, policy=policy)
    assert _keys(first) == ["PO-1"] and first.count == 3

    inserted = (
        ("PO-0", datetime(1969, 12, 31, 23, 59, 59, 999996, tzinfo=UTC)),
        ("PO-0B", datetime(1969, 12, 31, 23, 59, 59, 999997, tzinfo=UTC)),
    )
    with closing(sqlite3.connect(path)) as connection:
        connection.executemany(
            "INSERT INTO po_doc "
            "(po_key, tenant_id, scope_id, po_status, po_active, po_rate, created_us, "
            "valid_day, rev) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    key,
                    "A",
                    "team1",
                    "PENDING",
                    codec.encode_value("active", True),
                    codec.encode_value("discount_rate", Decimal("1.00")),
                    codec.encode_value("created_at", instant),
                    codec.encode_value("effective_on", date(1960, 1, 1)),
                    1,
                )
                for key, instant in inserted
            ),
        )
        connection.execute("DELETE FROM po_doc WHERE tenant_id = 'A' AND po_key = 'PO-3'")
        connection.commit()

    second = _read(
        provider, predicate=pending, order=order, policy=policy, cursor=first.next_cursor
    )
    assert _keys(second) == ["PO-2"]
    assert second.count == 4
    assert second.next_cursor is None
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM po_doc WHERE tenant_id = 'A' AND scope_id = 'team1' "
            "AND po_status = 'PENDING'"
        ).fetchone() == (4,)


def test_governed_callers_issue_typed_predicates(tmp_path: Path) -> None:
    path = _database(tmp_path / "callers.sqlite3")
    provider = _provider(path)
    authority = FieldGrant(_DEFINITION, frozenset(_POLICY_FIELDS))
    predicate = Comparison("active", "==", True)

    projected = query_projection(
        provider=provider,
        principal=_principal(),
        grant=_grant(),
        schema=_schema(),
        request=ReadRequest(("status",), filters=("active",), order=("effective_on",)),
        authority=authority,
        order=OrderBy("effective_on"),
        predicate=predicate,
        limit=10,
        count_requested=True,
    )
    assert [item.ref.key for item in projected.rows] == ["PO-1", "PO-3"]
    assert projected.count == 2
    assert all(set(item.projection.values) == {"status"} for item in projected.rows)

    with pytest.raises(ProjectionRefused):
        query_projection(
            provider=provider,
            principal=_principal(),
            grant=_grant(),
            schema=_schema(),
            request=ReadRequest(("status",), filters=("active",), order=("effective_on",)),
            authority=FieldGrant(_DEFINITION, frozenset({"status"})),
            order=OrderBy("effective_on"),
            predicate=predicate,
        )

    registry = HostKeyRegistry(provider, (_DEFINITION,))
    for key in ("PO-1", "PO-2", "PO-3", "PO-4"):
        registry.issue(KeyEntry(_DEFINITION, "A", key))
    proof = inspect_unique_key(
        path,
        _DEFINITION,
        tenant_column="tenant_id",
        table="po_doc",
        key_column="po_key",
    )
    materializer = ObjectMaterializer((_codec(),), registry, authority=authority, proofs=(proof,))
    typed = materializer.query_objects(
        provider=provider,
        principal=_principal(),
        grant=_grant(),
        schema=_schema(),
        request=ReadRequest(("status",)),
        order=OrderBy("effective_on"),
        predicate=predicate,
        limit=10,
        count_requested=True,
    )
    assert [item.key for item in typed.objects] == ["PO-1", "PO-3"]
    assert typed.count == 2
    assert all(type(item.values["status"]) is str for item in typed.objects)


def test_typed_provider_maps_raw_sqlite_fields_and_keeps_cursor_scope(tmp_path: Path) -> None:
    path = _database(tmp_path / "raw-typed.sqlite3")
    raw = SQLiteProvider(
        path,
        _SESSION,
        (
            ResourceBinding(
                _DEFINITION.identity,
                _DEFINITION.version,
                "po_doc",
                ("po_status", "po_active", "po_rate", "created_us", "valid_day"),
                key_column="po_key",
                version_column="rev",
                tenant_column="tenant_id",
                scope_column="scope_id",
            ),
        ),
        ledger_table="ledger_entry",
    )
    provider = TypedProvider(raw, (_codec(),), database=path)
    before = _state(path)
    predicate = Comparison("status", "==", "PENDING")
    order = OrderBy("created_at")
    policy = _policy("raw-physical-fields")

    first = _read(provider, predicate=predicate, order=order, policy=policy, limit=1)
    assert _keys(first) == ["PO-1"]
    assert first.rows[0].values["status"] == "PENDING"
    assert first.rows[0].values["created_at"] == _EARLY
    assert first.count == 3 and first.next_cursor is not None

    second = _read(
        provider,
        predicate=predicate,
        order=order,
        policy=policy,
        cursor=first.next_cursor,
        limit=1,
    )
    assert _keys(second) == ["PO-3"]
    assert second.rows[0].values["created_at"] == _EARLY
    assert second.count == 3
    assert _state(path) == before

    with pytest.raises(InvalidCursor):
        _read(
            _provider(path),
            predicate=predicate,
            order=order,
            policy=policy,
            cursor=first.next_cursor,
            limit=1,
        )
