"""Guarded ``CREATE`` seam: one insert inside the committing transaction.

Drives the real engine over a file-backed SQLite lab. A handler registers a
new row through ``ScopedUoW.register_create``; the provider inserts it at
version 1 on the same transaction that claims the scoped ledger entry, so a
refused guard, a key collision or an aborted insert leaves neither the row
nor a ledger record behind. Resubmitting the same request key and intent
replays the stored result — same created identity, handler not run again —
while the same key under a different intent is denied before any write.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from codology import (
    Capability,
    DefinitionKey,
    Deployment,
    Enlistment,
    ModuleDeclarations,
    OrderBy,
    Principal,
    Provider,
    ReadGrant,
    bind_action,
    link,
    load,
    query,
    snapshot,
)
from codology.actions.engine import (
    ActionResult,
    HandlerCtx,
    InvokeDenied,
    ResolvedObject,
    ScopedUoW,
    WriteNotDeclared,
    invoke,
)
from codology.actions.ledger import RequestScope
from codology.actions.write_scope import create_batch_for
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.declarations import Action, CommitRequirement, Link, Module, ObjectRef, ObjectType
from codology.model.linking import LinkedDeclarations
from codology.read.mapping import ResourceBinding

_PART = "lab.part"
_ORDER = "lab.order"
_ROOT = "lab.create_order"
_PART_KEY = DefinitionKey(_PART, "1.0.0")
_ORDER_KEY = DefinitionKey(_ORDER, "1.0.0")
_ROOT_KEY = DefinitionKey(_ROOT, "1.0.0")
_SESSION = "sqlite:main"
_TENANT = "lab"
_SCOPE = "lab"
_READ = "lab.read"
_CREATE_PERMISSION = "lab.create_order.invoke"

_SCHEMA = """
CREATE TABLE parts (
    id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    name TEXT NOT NULL,
    on_hand INTEGER NOT NULL,
    version INTEGER NOT NULL
);
CREATE TABLE orders (
    id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    part_id TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    request_key TEXT NOT NULL UNIQUE,
    version INTEGER NOT NULL
);
CREATE TABLE request_ledger (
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


class Part(ObjectType):
    """An existing row a handler may pin with a freshness guard."""

    identity = _PART
    version = "1.0.0"
    name: str
    on_hand: int


class Order(ObjectType):
    """A row that only comes into being through a guarded create."""

    identity = _ORDER
    version = "1.0.0"
    quantity: int
    request_key: str
    part = Link[Part, "one", "navigable", "required"]


class _HandlerCounts:
    def __init__(self) -> None:
        self.runs = 0
        self._lock = threading.Lock()

    def bump(self) -> None:
        with self._lock:
            self.runs += 1


_COUNTS = _HandlerCounts()


class CreateOrder(Action):
    """Register one guarded create, optionally colliding or mutating its guard."""

    identity = _ROOT
    version = "1.0.0"
    part: ObjectRef[Part]
    quantity: int
    request_key: str
    order_key: str
    mutate_part: bool

    reads = (Part,)
    writes = (Order, Part)
    permission = _CREATE_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC

    def handler(
        self,
        ctx: HandlerCtx,
        part: Part,
        quantity: int,
        request_key: str,
        order_key: str,
        mutate_part: bool,
    ) -> None:
        _COUNTS.bump()
        resolved = cast(ResolvedObject[Part], part)
        ctx.require(quantity > 0, reason="quantity_must_be_positive")
        ctx.uow.register_guard(resolved)
        ctx.uow.register_create(
            _ORDER_KEY,
            key=order_key or None,
            part_id=resolved.key,
            quantity=quantity,
            request_key=request_key,
        )
        if mutate_part:
            ctx.uow.register_mutation(
                resolved,
                on_hand=cast(int, resolved.on_hand) + 1,
                expectedVersion=resolved.version,
            )


class LabCatalog(Module):
    identity = "lab"
    version = "1.0.0"
    exports = (Part, Order, CreateOrder)


@pytest.fixture(autouse=True)
def counts() -> _HandlerCounts:
    """Reset the handler counter for each test."""
    _COUNTS.runs = 0
    return _COUNTS


def _database(tmp_path: Path, *, abort_insert: bool = False) -> Path:
    path = tmp_path / "create.sqlite3"
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(_SCHEMA)
        connection.execute(
            "INSERT INTO parts (id, tenant, scope, name, on_hand, version) "
            "VALUES ('part-1', ?, ?, 'Widget', 3, 1)",
            (_TENANT, _SCOPE),
        )
        if abort_insert:
            connection.execute(
                "CREATE TRIGGER abort_order_insert BEFORE INSERT ON orders "
                "BEGIN SELECT RAISE(ABORT, 'insert aborted'); END"
            )
        connection.commit()
    return path


def _provider(path: Path) -> SQLiteProvider:
    return SQLiteProvider(
        path,
        _SESSION,
        (
            ResourceBinding(
                _PART,
                "1.0.0",
                "parts",
                ("name", "on_hand"),
                tenant_column="tenant",
                scope_column="scope",
            ),
            ResourceBinding(
                _ORDER,
                "1.0.0",
                "orders",
                ("part_id", "quantity", "request_key"),
                tenant_column="tenant",
                scope_column="scope",
            ),
        ),
    )


def _linked() -> LinkedDeclarations:
    return link(load(ModuleDeclarations(LabCatalog, (Part, Order, CreateOrder))))


def _deployment() -> Deployment:
    return Deployment(
        providers=(Provider("lab-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),),
        enlistments=(
            Enlistment(_PART, "lab-db", _SESSION),
            Enlistment(_ORDER, "lab-db", _SESSION),
        ),
    )


def _principal() -> Principal:
    return Principal("alice", _TENANT, frozenset({_READ, _CREATE_PERMISSION}))


def _grant(principal: Principal, definition: DefinitionKey) -> ReadGrant:
    return ReadGrant(principal.identity, definition, principal.tenant, (_SCOPE,), _READ)


def _parameters(
    path: Path,
    *,
    quantity: int = 7,
    request_key: str = "req-1",
    order_key: str = "",
    mutate_part: bool = False,
) -> dict[str, object]:
    provider = _provider(path)
    principal = _principal()
    page = query(
        provider=provider,
        principal=principal,
        grant=_grant(principal, _PART_KEY),
        from_=_PART_KEY,
        target=Part,
        order=OrderBy("id"),
        limit=10,
    )
    matching = [row for row in page.rows if row.key == "part-1"]
    assert len(matching) == 1
    return {
        "part": matching[0].as_ref(),
        "quantity": quantity,
        "request_key": request_key,
        "order_key": order_key,
        "mutate_part": mutate_part,
    }


def _invoke(
    path: Path,
    *,
    request_key: str = "req-1",
    parameters: Mapping[str, object] | None = None,
) -> ActionResult:
    graph = _linked()
    principal = _principal()
    return invoke(
        linked=graph,
        action=_ROOT_KEY,
        bound=bind_action(snapshot(graph), _deployment(), _ROOT_KEY),
        provider=_provider(path),
        principal=principal,
        grants={
            _PART_KEY: _grant(principal, _PART_KEY),
            _ORDER_KEY: _grant(principal, _ORDER_KEY),
        },
        parameters=parameters
        if parameters is not None
        else _parameters(path, request_key=request_key),
        request_key=request_key,
    )


def _orders(path: Path) -> tuple[tuple[object, ...], ...]:
    with closing(sqlite3.connect(path)) as connection:
        return tuple(
            connection.execute(
                "SELECT id, tenant, scope, part_id, quantity, request_key, version "
                "FROM orders ORDER BY id"
            ).fetchall()
        )


def _ledger_keys(path: Path) -> tuple[str, ...]:
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute("SELECT request_key FROM request_ledger ORDER BY request_key")
        return tuple(str(row[0]) for row in rows.fetchall())


def _part_on_hand(path: Path) -> int:
    with closing(sqlite3.connect(path)) as connection:
        row = connection.execute("SELECT on_hand FROM parts WHERE id = 'part-1'").fetchone()
    assert row is not None
    return int(row[0])


def test_create_commits_one_row_and_ledger_in_one_transaction(tmp_path: Path) -> None:
    path = _database(tmp_path)

    result = _invoke(path)

    assert result.attempt.code == "COMMITTED"
    assert _COUNTS.runs == 1
    rows = _orders(path)
    assert len(rows) == 1
    created_id, tenant, scope, part_id, quantity, stored_key, version = rows[0]
    assert (tenant, scope, part_id, quantity, stored_key, version) == (
        _TENANT,
        _SCOPE,
        "part-1",
        7,
        "req-1",
        1,
    )
    assert _ledger_keys(path) == ("req-1",)
    assert result.execution is not None
    assert len(result.execution.committed) == 1
    change = result.execution.committed[0]
    assert change.resource == _ORDER
    assert change.key == created_id
    assert change.version == 1
    assert len(result.writes) == 1
    assert result.writes[0].key == created_id
    assert result.writes[0].rowcount == 1


def test_replay_same_key_and_intent_keeps_id_without_rerunning_handler(tmp_path: Path) -> None:
    path = _database(tmp_path)
    first = _invoke(path)
    created_id = _orders(path)[0][0]

    replayed = _invoke(path)

    assert replayed.attempt.code == "COMMITTED"
    assert replayed.execution is not None
    assert replayed.execution.deduplicated is True
    assert replayed.execution.committed[0].key == created_id
    assert first.execution is not None
    assert replayed.execution.execution_id == first.execution.execution_id
    assert _COUNTS.runs == 1
    assert len(_orders(path)) == 1
    assert _ledger_keys(path) == ("req-1",)


def test_same_key_different_intent_is_denied_without_retarget(tmp_path: Path) -> None:
    path = _database(tmp_path)
    _invoke(path)

    denied = _invoke(path, parameters=_parameters(path, quantity=8))

    assert denied.attempt.code == "DENIED"
    assert denied.attempt.reason == "KEY_MISUSE"
    assert _COUNTS.runs == 1
    rows = _orders(path)
    assert len(rows) == 1
    assert rows[0][4] == 7
    assert _ledger_keys(path) == ("req-1",)


def test_existing_key_create_is_rejected_without_partial_write(tmp_path: Path) -> None:
    path = _database(tmp_path)
    first = _invoke(
        path,
        request_key="req-1",
        parameters=_parameters(path, request_key="req-1", order_key="order-1"),
    )
    assert first.attempt.code == "COMMITTED"

    refused = _invoke(
        path,
        request_key="req-2",
        parameters=_parameters(path, request_key="req-2", order_key="order-1"),
    )

    assert refused.attempt.code == "DENIED"
    assert _COUNTS.runs == 2
    rows = _orders(path)
    assert len(rows) == 1
    assert rows[0][0] == "order-1"
    assert rows[0][5] == "req-1"
    assert _ledger_keys(path) == ("req-1",)


def test_guard_failure_after_create_rolls_back_row_mutation_and_ledger(tmp_path: Path) -> None:
    path = _database(tmp_path)

    result = _invoke(path, parameters=_parameters(path, mutate_part=True))

    assert result.attempt.code == "StalePlan"
    assert _orders(path) == ()
    assert _ledger_keys(path) == ()
    assert _part_on_hand(path) == 3


def test_trigger_abort_on_insert_leaves_no_row_or_ledger(tmp_path: Path) -> None:
    path = _database(tmp_path, abort_insert=True)

    result = _invoke(path)

    assert result.attempt.code == "DENIED"
    assert _orders(path) == ()
    assert _ledger_keys(path) == ()


def test_derived_create_key_is_stable_per_seed_and_needs_one() -> None:
    columns = {_ORDER: ("part_id", "quantity", "request_key")}
    allowed = frozenset({_ORDER})

    def register(fingerprint: str | None) -> str:
        scope = RequestScope(_TENANT, "alice", _ROOT) if fingerprint is not None else None
        batch = create_batch_for(scope, "req-1" if fingerprint else None, fingerprint, "1.0.0")
        uow = ScopedUoW(allowed, columns, create_batch=batch)
        return uow.register_create(_ORDER_KEY, part_id="part-1", quantity=7, request_key="req-1")

    first = register("fp-1")
    again = register("fp-1")
    other_intent = register("fp-2")
    assert first == again
    assert first != other_intent
    with pytest.raises(InvokeDenied):
        register(None)
    with pytest.raises(InvokeDenied):
        ScopedUoW(allowed, columns).register_create(
            _ORDER_KEY, part_id="part-1", quantity=7, request_key="req-1"
        )


def test_create_outside_declared_writes_is_refused() -> None:
    batch = create_batch_for(RequestScope(_TENANT, "alice", _ROOT), "req-1", "fp-1", "1.0.0")
    uow = ScopedUoW(frozenset({_PART}), {_ORDER: ("quantity",)}, create_batch=batch)
    with pytest.raises(WriteNotDeclared):
        uow.register_create(_ORDER_KEY, quantity=1)
