"""Aggregate at the public read gate: count over the whole authorized logical set.

The fixture uses a file-backed SQLite database behind a renamed field map and a
pinned typed codec. A second connection observes state. Count is obtained from
the provider's filtered authorized set, never from the returned page or a raw
provider read. Only ``count`` is a selected aggregate; every other operation is
refused before the provider does any work, so there is no float fallback, no
unit conversion and no overflow path for an unselected sum.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from codology import (
    AllOf,
    Comparison,
    DefinitionKey,
    OrderBy,
    Principal,
    QueryPage,
    QueryPolicy,
    QueryRequest,
    ReadGrant,
    UnsupportedSecureQuery,
    aggregate,
    query,
)
from codology.adapters.sqlite.typed_provider import TypedProvider
from codology.adapters.value_codec import DecimalSpec, DecimalUnit, ValueCodec
from codology.declarations import ObjectType
from codology.model.value_types import LogicalType
from codology.read.query import ReadDenied, SecureQueryProvider
from codology.read.schema import (
    FieldGrant,
    FieldSpec,
    LogicalSchema,
    ProjectionRefused,
    ReadRequest,
    query_projection,
)
from conformance.fieldmap import FieldMap, FieldMappedProvider

_DEFINITION = DefinitionKey("procurement.purchase_order", "1.0.0")
_SESSION = "sqlite:aggregate"
_ALL_FIELDS = frozenset({"status", "active", "amount", "note"})


class PurchaseOrder(ObjectType):
    identity = "procurement.purchase_order"
    version = "1.0.0"
    keyType = "PO"

    status: str
    active: bool
    amount: Decimal
    note: str | None


_SCHEMA_SQL = """
CREATE TABLE po_doc (
    po_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    po_status TEXT NOT NULL,
    po_active INTEGER NOT NULL,
    po_amount INTEGER NOT NULL,
    po_note TEXT,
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
        "amount": "po_amount",
        "note": "po_note",
    },
    value_types={
        "id": str,
        "version": int,
        "tenant": str,
        "scope": str,
        "status": str,
        "active": int,
        "amount": int,
        "note": str,
    },
    nullable=frozenset({"note"}),
)

# Four allowed rows in tenant A/scope team1 plus one hidden row in tenant B.
_ALLOWED: tuple[tuple[str, str, str, str, bool, Decimal, str | None, int], ...] = (
    ("PO-1", "A", "team1", "PENDING", True, Decimal("1.25"), "keep", 1),
    ("PO-2", "A", "team1", "PENDING", False, Decimal("2.00"), None, 1),
    ("PO-3", "A", "team1", "PENDING", True, Decimal("2.00"), "keep", 1),
    ("PO-4", "A", "team1", "APPROVED", False, Decimal("0.50"), None, 1),
)


def _schema() -> LogicalSchema:
    return LogicalSchema(
        _DEFINITION,
        PurchaseOrder,
        {
            "status": FieldSpec(lambda value: type(value) is str),
            "active": FieldSpec(lambda value: type(value) is bool),
            "amount": FieldSpec(lambda value: type(value) is Decimal),
            "note": FieldSpec(lambda value: type(value) is str, required=False, nullable=True),
        },
    )


def _codec() -> ValueCodec:
    return ValueCodec.bind(
        _schema(),
        types={
            "status": LogicalType.TEXT,
            "active": LogicalType.BOOLEAN,
            "amount": LogicalType.DECIMAL,
            "note": LogicalType.TEXT,
        },
        specs={"amount": DecimalSpec(2, DecimalUnit.UNITLESS)},
        columns={
            "status": "po_status",
            "active": "po_active",
            "amount": "po_amount",
            "note": "po_note",
        },
        table="po_doc",
    )


def _database(path: Path, *, hidden_status: str = "SECRET-A", hidden_note: str = "NOTE-A") -> Path:
    target = Path(path)
    if target.exists():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    codec = _codec()
    statement = (
        "INSERT INTO po_doc "
        "(po_key, tenant_id, scope_id, po_status, po_active, po_amount, po_note, rev) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
    )
    with closing(sqlite3.connect(target)) as connection:
        connection.executescript(_SCHEMA_SQL)
        connection.executemany(
            statement,
            tuple(
                (
                    key,
                    tenant,
                    scope,
                    status,
                    codec.encode_value("active", active),
                    codec.encode_value("amount", amount),
                    None if note is None else codec.encode_value("note", note),
                    version,
                )
                for key, tenant, scope, status, active, amount, note, version in _ALLOWED
            )
            + (
                (
                    "PO-9",
                    "B",
                    "team1",
                    hidden_status,
                    codec.encode_value("active", True),
                    codec.encode_value("amount", Decimal("999.99")),
                    codec.encode_value("note", hidden_note),
                    1,
                ),
            ),
        )
        connection.commit()
    return target


def _provider(path: Path) -> TypedProvider:
    inner = FieldMappedProvider(
        database=path, session=_SESSION, maps=(_FIELDS,), ledger_table="ledger_entry"
    )
    return TypedProvider(inner, (_codec(),), database=path)


def _principal() -> Principal:
    return Principal("alice", "A", frozenset({"purchase_order.read"}))


def _grant() -> ReadGrant:
    return ReadGrant("alice", _DEFINITION, "A", ("team1",), "purchase_order.read")


def _policy(revision: str = "r1", *, operations: frozenset[str] | None = None) -> QueryPolicy:
    granted = (
        frozenset({"projection", "predicate", "order", "count", "cursor"})
        if operations is None
        else operations
    )
    fields: dict[str, frozenset[str]] = {
        "projection": _ALL_FIELDS,
        "predicate": _ALL_FIELDS,
        "order": _ALL_FIELDS,
        "count": frozenset[str](),
        "cursor": frozenset[str](),
    }
    return QueryPolicy(_DEFINITION, "alice", "A", granted, fields, revision)


def _aggregate(
    provider: SecureQueryProvider,
    *,
    operation: str = "count",
    predicate: Comparison | AllOf | None = None,
    policy: QueryPolicy | None = None,
) -> int:
    return aggregate(
        provider=provider,
        principal=_principal(),
        grant=_grant(),
        from_=_DEFINITION,
        target=PurchaseOrder,
        order=OrderBy("status"),
        operation=operation,
        predicate=predicate,
        policy=policy,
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


@dataclass(frozen=True)
class _ReplyProvider:
    """A provider that answers with an invalid count type, for the type guard."""

    count: object
    calls: int = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        object.__setattr__(self, "calls", self.calls + 1)
        return QueryPage(rows=(), count=cast(int, self.count), next_cursor=None)


def _state(path: Path) -> tuple[tuple[object, ...], ...]:
    with closing(sqlite3.connect(path)) as connection:
        return tuple(
            connection.execute(
                "SELECT po_key, tenant_id, scope_id, po_status, po_active, po_amount, "
                "po_note, rev FROM po_doc ORDER BY tenant_id, po_key"
            ).fetchall()
        )


def test_count_is_the_whole_authorized_set_not_a_page(tmp_path: Path) -> None:
    path = _database(tmp_path / "whole.sqlite3")
    provider = _CountingProvider(_provider(path))
    state = _state(path)
    pending = Comparison("status", "==", "PENDING")
    policy = _policy()

    result = _aggregate(provider, predicate=pending, policy=policy)
    assert result == 3 and type(result) is int
    assert provider.calls == 1

    page = query(
        provider=provider,
        principal=_principal(),
        grant=_grant(),
        from_=_DEFINITION,
        target=PurchaseOrder,
        order=OrderBy("status"),
        predicate=pending,
        limit=1,
        count_requested=True,
        policy=policy,
    )
    assert len(page.rows) == 1 and page.count == 3
    assert _aggregate(provider, predicate=None, policy=policy) == 4

    empty = _aggregate(
        provider, predicate=Comparison("status", "==", "NO_SUCH_STATUS"), policy=policy
    )
    assert empty == 0 and type(empty) is int
    assert _state(path) == state


def test_count_uses_exact_typed_and_null_predicates(tmp_path: Path) -> None:
    path = _database(tmp_path / "typed.sqlite3")
    provider = _CountingProvider(_provider(path))
    policy = _policy("typed")
    state = _state(path)

    assert _aggregate(provider, predicate=Comparison("active", "==", True), policy=policy) == 2
    assert _aggregate(provider, predicate=Comparison("active", "!=", True), policy=policy) == 2
    assert _aggregate(provider, predicate=Comparison("note", "==", None), policy=policy) == 2
    assert _aggregate(provider, predicate=Comparison("note", "!=", None), policy=policy) == 2
    amount = AllOf(
        (
            Comparison("amount", ">=", Decimal("2.00")),
            Comparison("amount", "<", Decimal("3.00")),
        )
    )
    assert _aggregate(provider, predicate=amount, policy=policy) == 2
    before = provider.calls
    with pytest.raises(UnsupportedSecureQuery):
        _aggregate(
            provider,
            predicate=Comparison("active", ">", True),
            policy=policy,
        )
    assert provider.calls == before
    assert _state(path) == state


def test_hidden_canary_does_not_change_count_or_error(tmp_path: Path) -> None:
    left = _database(
        tmp_path / "left.sqlite3", hidden_status="SECRET-A-9F3", hidden_note="NOTE-A-9F3"
    )
    right = _database(
        tmp_path / "right.sqlite3", hidden_status="SECRET-B-2D8", hidden_note="NOTE-B-2D8"
    )
    pending = Comparison("status", "==", "PENDING")
    denied = _policy("deny", operations=frozenset({"projection", "order", "cursor", "count"}))

    left_provider = _CountingProvider(_provider(left))
    right_provider = _CountingProvider(_provider(right))
    assert _aggregate(left_provider, predicate=pending, policy=_policy("left")) == 3
    assert _aggregate(right_provider, predicate=pending, policy=_policy("right")) == 3

    with pytest.raises(ReadDenied) as first:
        _aggregate(left_provider, predicate=pending, policy=denied)
    with pytest.raises(ReadDenied) as second:
        _aggregate(right_provider, predicate=pending, policy=denied)
    assert str(first.value) == str(second.value)
    assert "SECRET" not in str(first.value) and "SECRET" not in str(second.value)
    assert left_provider.calls == right_provider.calls == 1
    assert "9F3" not in str(first.value) and "2D8" not in str(second.value)


def test_policy_checks_aggregate_input_and_result_before_provider(tmp_path: Path) -> None:
    path = _database(tmp_path / "policy.sqlite3")
    provider = _CountingProvider(_provider(path))
    pending = Comparison("status", "==", "PENDING")
    no_count = _policy(
        "no-count", operations=frozenset({"projection", "predicate", "order", "cursor"})
    )

    with pytest.raises(ReadDenied) as result_denial:
        _aggregate(provider, predicate=pending, policy=no_count)
    assert provider.calls == 0
    assert "status" not in str(result_denial.value) and "PENDING" not in str(result_denial.value)

    restricted = _policy("restricted")
    restricted_fields: dict[str, frozenset[str]] = {
        "projection": _ALL_FIELDS,
        "predicate": frozenset({"active"}),
        "order": _ALL_FIELDS,
        "count": frozenset[str](),
        "cursor": frozenset[str](),
    }
    restricted = QueryPolicy(
        _DEFINITION, "alice", "A", restricted.operations, restricted_fields, "restricted"
    )
    with pytest.raises(ReadDenied) as input_denial:
        _aggregate(provider, predicate=pending, policy=restricted)
    assert provider.calls == 0
    assert str(input_denial.value) == str(result_denial.value)
    assert "status" not in str(input_denial.value)


def test_unsupported_aggregates_refuse_before_any_provider_work(tmp_path: Path) -> None:
    path = _database(tmp_path / "unsupported.sqlite3")
    provider = _CountingProvider(_provider(path))
    state = _state(path)
    amount = Decimal("2.00")

    for operation in ("sum", "avg", "min", "max", "group_by", "COUNT", None, 1, ""):
        before = provider.calls
        with pytest.raises(UnsupportedSecureQuery) as caught:
            _aggregate(
                provider,
                operation=operation,  # type: ignore[arg-type]
                predicate=Comparison("amount", "==", amount),
                policy=_policy("unsupported"),
            )
        assert provider.calls == before
        assert str(caught.value) == "unsupported aggregate operation."
        assert "amount" not in str(caught.value) and "2.00" not in str(caught.value)
    assert _state(path) == state


def test_aggregate_result_must_be_an_exact_int() -> None:
    for reply in (True, 3.0, Decimal("3"), "3", None):
        provider = _ReplyProvider(reply)
        with pytest.raises(UnsupportedSecureQuery) as caught:
            _aggregate(provider)
        assert provider.calls == 1
        assert str(caught.value) == "the aggregate result is not usable."


def test_governed_callers_keep_count_consistent_with_aggregate(tmp_path: Path) -> None:
    path = _database(tmp_path / "callers.sqlite3")
    provider = _provider(path)
    authority = FieldGrant(_DEFINITION, _ALL_FIELDS)
    predicate = Comparison("status", "==", "PENDING")
    request = ReadRequest(("status",), filters=("status",), order=("status",))

    projected = query_projection(
        provider=provider,
        principal=_principal(),
        grant=_grant(),
        schema=_schema(),
        request=request,
        authority=authority,
        order=OrderBy("status"),
        predicate=predicate,
        limit=10,
        count_requested=True,
    )
    assert projected.count == 3
    assert _aggregate(provider, predicate=predicate, policy=_policy("callers")) == 3

    with pytest.raises(ProjectionRefused):
        query_projection(
            provider=provider,
            principal=_principal(),
            grant=_grant(),
            schema=_schema(),
            request=request,
            authority=FieldGrant(_DEFINITION, frozenset({"note"})),
            order=OrderBy("status"),
            predicate=predicate,
        )
