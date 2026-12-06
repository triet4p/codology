"""Canary evidence for field and operation policy at the public query gate."""

from __future__ import annotations

import inspect
import sqlite3
from collections.abc import Mapping
from pathlib import Path

import pytest

from codology import (
    Comparison,
    DefinitionKey,
    InvalidCursor,
    OrderBy,
    Principal,
    QueryPage,
    QueryPredicate,
    QueryRequest,
    ReadDenied,
    ReadGrant,
    SecureQueryProvider,
    authorize_query_policy,
    issue_query_policy,
    query,
)
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.declarations import ObjectType
from codology.read.mapping import ResourceBinding
from codology.read.query_policy import QUERY_OPERATIONS, QueryPolicy
from codology.read.schema import FieldGrant, ProjectedPage, ReadRequest, query_projection
from examples.logical_projection import runtime

_KEY = "read.policy_order"
_DEFINITION = DefinitionKey(_KEY, "1.0.0")
_SESSION = "sqlite:policy"
_ALLOWED = "ALLOWED-7C1"
_HIDDEN_A = "SECRET-A-9F3"
_HIDDEN_B = "SECRET-B-2D8"


class Order(ObjectType):
    identity = _KEY
    version = "1.0.0"
    keyType = "PO"

    status: str
    note: str
    tax_id: str


_SCHEMA = """
CREATE TABLE policy_orders (
    id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT,
    tax_id TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    version INTEGER NOT NULL
);
"""


def _rows(hidden: str) -> tuple[tuple[object, ...], ...]:
    return (
        ("R-1", "A", "team1", "OPEN", _ALLOWED, hidden, 1, 1),
        ("R-2", "A", "team1", "OPEN", _ALLOWED, hidden, 2, 2),
        ("R-3", "A", "team1", "CLOSED", _ALLOWED, hidden, 3, 1),
    )


def _database(tmp_path: Path, label: str, hidden: str) -> Path:
    path = tmp_path / f"{label}.sqlite3"
    connection = sqlite3.connect(path)
    try:
        connection.executescript(_SCHEMA)
        connection.executemany(
            "INSERT INTO policy_orders "
            "(id, tenant, scope, status, note, tax_id, created_at, version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            _rows(hidden),
        )
        connection.commit()
    finally:
        connection.close()
    return path


def _provider(path: Path) -> SQLiteProvider:
    binding = ResourceBinding(
        _KEY,
        "1.0.0",
        "policy_orders",
        ("status", "note", "tax_id"),
        tenant_column="tenant",
        scope_column="scope",
    )
    return SQLiteProvider(path, _SESSION, (binding,))


def _principal() -> Principal:
    return Principal("alice", "A", frozenset({"order.read"}))


def _grant(principal: str = "alice", tenant: str = "A") -> ReadGrant:
    return ReadGrant(principal, _DEFINITION, tenant, ("team1",), "order.read")


class _Authority:
    """Host-supplied live authority with operation and field grants."""

    def __init__(
        self,
        *,
        operations: frozenset[str] | None = None,
        permissions: Mapping[tuple[str, str], bool] | None = None,
        unavailable: bool = False,
    ) -> None:
        self.operations = frozenset(QUERY_OPERATIONS) if operations is None else operations
        self.permissions = dict(permissions or {})
        self.unavailable = unavailable

    def permits(self, definition: DefinitionKey, operation: str, name: str | None = None) -> bool:
        if self.unavailable:
            raise RuntimeError(_HIDDEN_A)
        if definition != _DEFINITION or operation not in self.operations:
            return False
        if name is None:
            return True
        return self.permissions.get((operation, name), False)


_DEFAULT = {
    ("projection", "status"): True,
    ("projection", "note"): True,
    ("predicate", "status"): True,
    ("order", "created_at"): True,
}


def _authority(
    *,
    operations: frozenset[str] | None = None,
    permissions: Mapping[tuple[str, str], bool] | None = None,
    unavailable: bool = False,
) -> _Authority:
    return _Authority(
        operations=operations,
        permissions=_DEFAULT if permissions is None else permissions,
        unavailable=unavailable,
    )


def _policy(
    authority: _Authority,
    *,
    projection: tuple[str, ...] = ("status", "note"),
    predicate: tuple[str, ...] = ("status",),
    order: tuple[str, ...] = ("created_at",),
) -> QueryPolicy:
    return issue_query_policy(
        authority,
        definition=_DEFINITION,
        principal="alice",
        tenant="A",
        candidates={
            "projection": projection,
            "predicate": predicate,
            "order": order,
            "count": (),
            "cursor": (),
        },
    )


class _CountingProvider:
    def __init__(self, inner: SecureQueryProvider) -> None:
        self.inner = inner
        self.calls = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.calls += 1
        return self.inner.fetch(request)


def _run(
    provider: SecureQueryProvider,
    policy: QueryPolicy,
    *,
    cursor: str | None = None,
    predicate: QueryPredicate | None = None,
    order: OrderBy | None = None,
    count: bool = False,
    limit: int = 2,
    principal: Principal | None = None,
    grant: ReadGrant | None = None,
) -> QueryPage[Order]:
    result: QueryPage[Order] = query(
        provider=provider,
        principal=_principal() if principal is None else principal,
        grant=_grant() if grant is None else grant,
        from_=_DEFINITION,
        target=Order,
        order=OrderBy("created_at") if order is None else order,
        predicate=predicate,
        cursor=cursor,
        limit=limit,
        count_requested=count,
        policy=policy,
    )
    return result


def _state(path: Path) -> tuple[tuple[object, ...], ...]:
    connection = sqlite3.connect(path)
    try:
        return tuple(
            connection.execute(
                "SELECT id, status, note, tax_id FROM policy_orders ORDER BY id"
            ).fetchall()
        )
    finally:
        connection.close()


def test_allowed_canary_is_visible_and_denied_field_is_redacted(tmp_path: Path) -> None:
    path = _database(tmp_path, "allowed", _HIDDEN_A)
    provider = _CountingProvider(_provider(path))
    page = _run(
        provider, _policy(_authority()), predicate=Comparison("status", "==", "OPEN"), count=True
    )

    assert provider.calls == 1
    assert [row.key for row in page.rows] == ["R-1", "R-2"]
    assert page.count == 2
    assert all(row.values["note"] == _ALLOWED for row in page.rows)
    assert all("tax_id" not in row.values for row in page.rows)
    assert _ALLOWED in repr(page.rows)
    assert _HIDDEN_A not in repr(page)
    assert _HIDDEN_A not in repr(page.rows)


@pytest.mark.parametrize(
    ("predicate", "order"),
    [
        (Comparison("tax_id", "==", _HIDDEN_A), OrderBy("status")),
        (None, OrderBy("tax_id")),
    ],
    ids=("denied-predicate", "denied-order"),
)
def test_denied_predicate_or_order_field_is_refused_before_provider(
    tmp_path: Path, predicate: QueryPredicate | None, order: OrderBy
) -> None:
    path = _database(tmp_path, "denied-field", _HIDDEN_A)
    before = _state(path)
    provider = _CountingProvider(_provider(path))
    policy = _policy(
        _authority(),
        predicate=("tax_id",) if predicate is not None else ("status",),
        order=("tax_id",) if order.field == "tax_id" else ("created_at",),
    )

    with pytest.raises(ReadDenied) as refused:
        _run(provider, policy, predicate=predicate, order=order, count=True)

    message = str(refused.value)
    assert "tax_id" not in message
    assert _HIDDEN_A not in message
    assert provider.calls == 0
    assert _state(path) == before


@pytest.mark.parametrize("missing", ["count", "cursor"], ids=("no-count", "no-cursor"))
def test_count_and_cursor_operations_are_required_before_provider(
    tmp_path: Path, missing: str
) -> None:
    path = _database(tmp_path, f"denied-{missing}", _HIDDEN_A)
    before = _state(path)
    provider = _CountingProvider(_provider(path))
    operations = frozenset(QUERY_OPERATIONS - {missing})
    policy = _policy(_Authority(operations=operations, permissions=_DEFAULT))

    with pytest.raises(ReadDenied) as refused:
        _run(provider, policy, count=True)

    assert missing not in str(refused.value)
    assert provider.calls == 0
    assert _state(path) == before


def test_hidden_values_do_not_change_set_order_count_or_cursor(tmp_path: Path) -> None:
    first = _database(tmp_path, "hidden-a", _HIDDEN_A)
    second = _database(tmp_path, "hidden-b", _HIDDEN_B)
    policy = _policy(_authority())
    open_orders = Comparison("status", "==", "OPEN")

    left = _run(
        _CountingProvider(_provider(first)), policy, predicate=open_orders, count=True, limit=1
    )
    right = _run(
        _CountingProvider(_provider(second)), policy, predicate=open_orders, count=True, limit=1
    )

    assert [row.key for row in left.rows] == [row.key for row in right.rows] == ["R-1"]
    assert left.count == right.count == 2
    assert left.next_cursor == right.next_cursor
    cursor_a = left.next_cursor
    assert cursor_a is not None
    assert _HIDDEN_A not in cursor_a and _HIDDEN_B not in cursor_a

    denied_policy = _policy(_authority(), predicate=("tax_id",))
    messages: list[str] = []
    for path in (first, second):
        with pytest.raises(ReadDenied) as refused:
            _run(
                _CountingProvider(_provider(path)),
                denied_policy,
                predicate=Comparison("tax_id", "==", _HIDDEN_A),
            )
        messages.append(str(refused.value))
    assert messages[0] == messages[1] == "the query is not authorized by current policy."


def test_revoked_field_policy_invalidates_an_outstanding_cursor(tmp_path: Path) -> None:
    path = _database(tmp_path, "revoked", _HIDDEN_A)
    before = _state(path)
    provider = _CountingProvider(_provider(path))
    first = _run(provider, _policy(_authority()), limit=1)
    assert first.next_cursor is not None

    narrowed = {
        ("projection", "status"): True,
        ("predicate", "status"): True,
        ("order", "created_at"): True,
    }
    revoked = _policy(_Authority(permissions=narrowed))

    with pytest.raises(InvalidCursor):
        _run(provider, revoked, cursor=first.next_cursor, limit=1)
    assert provider.calls == 1

    with pytest.raises(ReadDenied):
        _run(provider, _policy(_authority()), grant=_grant("bob"), limit=1)
    assert provider.calls == 1
    assert _state(path) == before


def test_unavailable_or_absent_authority_fails_closed(tmp_path: Path) -> None:
    path = _database(tmp_path, "unavailable", _HIDDEN_A)
    provider = _CountingProvider(_provider(path))
    candidates = {
        "projection": ("status",),
        "predicate": ("status",),
        "order": ("created_at",),
        "count": (),
        "cursor": (),
    }
    for authority in (None, _Authority(unavailable=True)):
        with pytest.raises(PermissionError) as refused:
            issue_query_policy(
                authority,
                definition=_DEFINITION,
                principal="alice",
                tenant="A",
                candidates=candidates,
            )
        message = str(refused.value)
        assert _HIDDEN_A not in message
        assert "tax_id" not in message

    policy = _policy(_authority())
    with pytest.raises(PermissionError) as foreign:
        authorize_query_policy(
            policy,
            principal=_principal(),
            grant=_grant("bob"),
            definition=_DEFINITION,
            operations=("projection", "order", "cursor"),
            fields={},
        )
    assert _HIDDEN_A not in str(foreign.value)
    with pytest.raises(ReadDenied):
        _run(provider, policy, grant=_grant("bob"))
    assert provider.calls == 0
    assert _state(path) == _state(path)


def test_aggregate_operation_has_no_public_query_entry_point(tmp_path: Path) -> None:
    path = _database(tmp_path, "aggregate", _HIDDEN_A)
    provider = _CountingProvider(_provider(path))
    assert "aggregate" not in inspect.signature(query).parameters

    aggregate_only = _policy(_Authority(operations=frozenset({"aggregate"}), permissions=_DEFAULT))
    with pytest.raises(ReadDenied) as refused:
        _run(provider, aggregate_only, count=True)

    assert "aggregate" not in str(refused.value)
    assert provider.calls == 0
    assert _state(path) == _state(path)


def test_governed_projection_refuses_a_revoked_field_before_provider(tmp_path: Path) -> None:
    database = runtime.build_database(tmp_path / "projection.sqlite3")
    provider = _CountingProvider(runtime.provider(database))
    principal = runtime.principal()
    grant = runtime.read_grant()

    def read(authority: FieldGrant, cursor: str | None = None) -> ProjectedPage:
        page: ProjectedPage = query_projection(
            provider=provider,
            principal=principal,
            grant=grant,
            schema=runtime.ORDER_SCHEMA,
            request=ReadRequest(("status", "note")),
            authority=authority,
            order=OrderBy("status"),
            cursor=cursor,
            limit=1,
            count_requested=True,
        )
        return page

    first = read(FieldGrant(runtime.ORDER, frozenset({"status", "note"})))
    assert first.next_cursor is not None
    assert provider.calls == 1

    with pytest.raises(PermissionError) as refused:
        read(FieldGrant(runtime.ORDER, frozenset({"status"})), first.next_cursor)
    assert "TAX-" not in str(refused.value)
    assert provider.calls == 1
