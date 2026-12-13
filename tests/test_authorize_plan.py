"""Plan authorization sees registered creates before any mutation is staged.

Drives the real engine over a file-backed SQLite lab whose handler registers
one guarded create and one guarded write. The plan verifier receives both
sides of the plan — target, tenant, scopes and fields of the create included
— before the committing unit stages anything, so a verifier that refuses
plans containing a create denies the invoke with the row, the mutation and
the ledger entry all unapplied, while a verifier that allows the exact
create commits distinguishably. A recording wrapper around the provider
unit pins the observable order: authorization precedes the first
create/apply/record call on the unit.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import cast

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
from codology.actions.engine import HandlerCtx, ResolvedObject, ScopedEngineProvider, invoke
from codology.actions.ports import GuardedCreate, GuardedWrite
from codology.actions.results import ActionResult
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

AuthorizePlan = Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]


class Part(ObjectType):
    """An existing row the handler guards and mutates beside its create."""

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


class CreateAndMutate(Action):
    """Register one create and one mutation as a single plan."""

    identity = _ROOT
    version = "1.0.0"
    part: ObjectRef[Part]
    quantity: int
    order_key: str

    reads = (Part,)
    writes = (Order, Part)
    permission = _CREATE_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC

    def handler(
        self,
        ctx: HandlerCtx,
        part: Part,
        quantity: int,
        order_key: str,
    ) -> None:
        resolved = cast(ResolvedObject[Part], part)
        ctx.uow.register_create(
            _ORDER_KEY,
            key=order_key,
            part_id=resolved.key,
            quantity=quantity,
            request_key="req-1",
        )
        ctx.uow.register_mutation(
            resolved,
            on_hand=cast(int, resolved.on_hand) + 1,
            expectedVersion=resolved.version,
        )


class LabCatalog(Module):
    identity = "lab"
    version = "1.0.0"
    exports = (Part, Order, CreateAndMutate)


class _RecordingUnit:
    """Delegate unit that logs every mutating call in call order."""

    def __init__(self, delegate: object, events: list[str]) -> None:
        self._delegate = delegate
        self._events = events

    def create(self, create: GuardedCreate) -> object:
        self._events.append("create")
        return cast(Callable[[GuardedCreate], object], self._delegate.create)(create)  # type: ignore[attr-defined]

    def apply(self, write: GuardedWrite) -> object:
        self._events.append("apply")
        return cast(Callable[[GuardedWrite], object], self._delegate.apply)(write)  # type: ignore[attr-defined]

    def record(self, entry: object) -> None:
        self._events.append("record")
        cast(Callable[[object], None], self._delegate.record)(entry)  # type: ignore[attr-defined]

    def check_guard(self, guard: object) -> None:
        self._events.append("check_guard")
        cast(Callable[[object], None], self._delegate.check_guard)(guard)  # type: ignore[attr-defined]

    def commit(self) -> None:
        self._events.append("commit")
        cast(Callable[[], None], self._delegate.commit)()  # type: ignore[attr-defined]

    def rollback(self) -> None:
        self._events.append("rollback")
        cast(Callable[[], None], self._delegate.rollback)()  # type: ignore[attr-defined]

    def __getattr__(self, name: str) -> object:
        return getattr(self._delegate, name)


class _RecordingProvider:
    """Delegate provider whose units log into the shared event list."""

    def __init__(self, delegate: SQLiteProvider, events: list[str]) -> None:
        self._delegate = delegate
        self._events = events

    def begin(self, plan: object) -> _RecordingUnit:
        self._events.append("begin")
        unit = self._delegate.begin(cast(object, plan))  # type: ignore[arg-type]
        return _RecordingUnit(unit, self._events)

    def __getattr__(self, name: str) -> object:
        return getattr(self._delegate, name)


def _database(tmp_path: Path) -> Path:
    path = tmp_path / "authorize.sqlite3"
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(_SCHEMA)
        connection.execute(
            "INSERT INTO parts (id, tenant, scope, name, on_hand, version) "
            "VALUES ('part-1', ?, ?, 'Widget', 3, 1)",
            (_TENANT, _SCOPE),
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
    return link(load(ModuleDeclarations(LabCatalog, (Part, Order, CreateAndMutate))))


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


def _parameters(path: Path) -> dict[str, object]:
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
    return {"part": matching[0].as_ref(), "quantity": 7, "order_key": "order-1"}


def _invoke(
    path: Path,
    *,
    authorize_plan: AuthorizePlan,
    events: list[str],
) -> ActionResult:
    graph = _linked()
    principal = _principal()
    provider = _RecordingProvider(_provider(path), events)
    return invoke(
        linked=graph,
        action=_ROOT_KEY,
        bound=bind_action(snapshot(graph), _deployment(), _ROOT_KEY),
        provider=cast(ScopedEngineProvider, provider),
        principal=principal,
        grants={
            _PART_KEY: _grant(principal, _PART_KEY),
            _ORDER_KEY: _grant(principal, _ORDER_KEY),
        },
        parameters=_parameters(path),
        request_key="req-1",
        authorize_plan=authorize_plan,
    )


def _state(path: Path) -> tuple[tuple[tuple[object, ...], ...], tuple[str, ...], int]:
    with closing(sqlite3.connect(path)) as connection:
        orders = tuple(
            connection.execute(
                "SELECT id, tenant, scope, part_id, quantity, request_key, version "
                "FROM orders ORDER BY id"
            ).fetchall()
        )
        ledger = tuple(
            str(row[0])
            for row in connection.execute(
                "SELECT request_key FROM request_ledger ORDER BY request_key"
            ).fetchall()
        )
        row = connection.execute("SELECT on_hand FROM parts WHERE id = 'part-1'").fetchone()
    assert row is not None
    return orders, ledger, int(row[0])


def test_create_in_plan_is_seen_and_denied_before_any_mutation(tmp_path: Path) -> None:
    path = _database(tmp_path)
    events: list[str] = []
    seen: list[tuple[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]]] = []
    observed_at_authorize: list[tuple[tuple[tuple[object, ...], ...], tuple[str, ...], int]] = []

    def deny_create_plans(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        events.append("authorize_plan")
        seen.append((writes, creates))
        observed_at_authorize.append(_state(path))
        if creates:
            raise PermissionError("creates are not authorized by this plan.")

    result = _invoke(path, authorize_plan=deny_create_plans, events=events)

    assert result.attempt.code == "DENIED"
    assert len(seen) == 1
    writes, creates = seen[0]
    assert [write.resource for write in writes] == [_PART]
    assert len(creates) == 1
    create = creates[0]
    assert (create.resource, create.key) == (_ORDER, "order-1")
    assert (create.tenant, create.scopes) == (_TENANT, (_SCOPE,))
    assert {assignment.column for assignment in create.values} == {
        "part_id",
        "quantity",
        "request_key",
    }
    # Nothing was staged or committed when the verifier judged the plan,
    # and the denial left row, mutation and ledger untouched.
    assert observed_at_authorize == [((), (), 3)]
    assert _state(path) == ((), (), 3)
    assert "authorize_plan" in events
    assert events.index("authorize_plan") < len(events)
    for mutation in ("create", "apply", "record", "commit"):
        assert mutation not in events


def test_allowed_create_commits_after_authorization_in_order(tmp_path: Path) -> None:
    path = _database(tmp_path)
    events: list[str] = []
    observed_at_authorize: list[tuple[tuple[tuple[object, ...], ...], tuple[str, ...], int]] = []

    def allow_exact_create(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        events.append("authorize_plan")
        observed_at_authorize.append(_state(path))
        assert [write.resource for write in writes] == [_PART]
        assert len(creates) == 1
        create = creates[0]
        assert (create.resource, create.key) == (_ORDER, "order-1")
        assert (create.tenant, create.scopes) == (_TENANT, (_SCOPE,))
        assert {assignment.column for assignment in create.values} == {
            "part_id",
            "quantity",
            "request_key",
        }

    result = _invoke(path, authorize_plan=allow_exact_create, events=events)

    assert result.attempt.code == "COMMITTED"
    # Both the pre-staging judgment and the commit-phase recheck observe the
    # still-uncommitted world: no row, mutation or ledger entry is durable yet.
    assert observed_at_authorize == [((), (), 3), ((), (), 3)]
    assert _state(path) == (
        (("order-1", _TENANT, _SCOPE, "part-1", 7, "req-1", 1),),
        ("req-1",),
        4,
    )
    authorize_at = events.index("authorize_plan")
    assert authorize_at < events.index("create")
    assert authorize_at < events.index("apply")
    assert authorize_at < events.index("record")
    assert events.index("create") < events.index("record") < events.index("commit")
    # The verifier judges the plan before staging and rechecks it as the
    # commit-phase gate after staging, before the physical commit.
    assert events.count("authorize_plan") == 2
    authorize_positions = [index for index, event in enumerate(events) if event == "authorize_plan"]
    assert events.index("record") < authorize_positions[1] < events.index("commit")


def test_verifier_can_deny_on_create_scope_mismatch(tmp_path: Path) -> None:
    path = _database(tmp_path)
    events: list[str] = []

    def require_other_scope(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        events.append("authorize_plan")
        for create in creates:
            if create.scopes != ("other-scope",):
                raise PermissionError("create scope is outside this plan.")

    result = _invoke(path, authorize_plan=require_other_scope, events=events)

    assert result.attempt.code == "DENIED"
    assert _state(path) == ((), (), 3)
    assert "create" not in events and "apply" not in events and "record" not in events
