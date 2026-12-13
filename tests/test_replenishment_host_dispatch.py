"""Host-selected execution dispatch in front of the policy invoke path.

The pinned composed root is handed to execution through a strategy the
host selects in its own plugin registry. The identified call crossing
dispatch carries no issued grant; the execution place re-authorizes live
before the engine runs, so a strategy that revokes the caller's
permission after submission refuses there and writes nothing. A selection
that does not resolve — incomplete pairing, unregistered, not
allowlisted, inactive, deactivated, or a mismatched active handle — is a
typed class-A refusal with no inline fallback and zero observer delta,
and a strategy cannot rewrite the call's input or request key or run
execution twice. The separate result-read gate still hides a committed
strategy outcome from a session without record permission.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing
from dataclasses import fields
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from test_replenishment_host_order import CHANNEL, CHILD, REQUEST_KEY, SUBJECT, World, make_world

from codology.actions.results import ActionResult
from codology.host.dispatch import DispatchCall, DispatchRefused
from codology.plugins.registry import (
    PluginDescriptor,
    PluginNotAllowed,
    PluginRegistry,
    PluginSelection,
)
from codology.read.query import ReadGrant
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
)
from examples.replenishment.binding import SCOPE, TENANT
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.host_order import HostOrderRefused, place_composed_order_via_host

STRATEGY_ID = "replenishment.execution-strategy"
SELECTION = PluginSelection(STRATEGY_ID, "1.0.0")


def _database(root: Path, name: str) -> Path:
    return create_fixture_database(root / name)


def _observed(database: Path) -> tuple[tuple[object, ...], tuple[object, ...], int]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        orders = tuple(
            connection.execute(
                "SELECT tenant, scope, product_id, warehouse_id, supplier_id, quantity, "
                "request_key, version FROM purchase_orders ORDER BY request_key"
            ).fetchall()
        )
        ledger = tuple(
            connection.execute(
                "SELECT tenant, principal, action, action_version, request_key "
                "FROM request_ledger ORDER BY request_key"
            ).fetchall()
        )
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        outbox = (
            int(connection.execute("SELECT count(*) FROM outbox").fetchone()[0])
            if "outbox" in tables
            else 0
        )
    return orders, ledger, outbox


@pytest.fixture
def root() -> Iterator[Path]:
    import shutil

    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-dispatch" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


class RecordingStrategy:
    """Strategy handle that records the call and executes it once, inline."""

    strategy_id = STRATEGY_ID
    version = "1.0.0"

    def __init__(self) -> None:
        self.calls: list[DispatchCall] = []
        self.submit_calls = 0

    def submit(self, call: DispatchCall, execute: Callable[[], ActionResult]) -> ActionResult:
        self.submit_calls += 1
        self.calls.append(call)
        return execute()


class RevokingStrategy(RecordingStrategy):
    """Strategy that revokes one permission at the source after submission."""

    def __init__(self, world: World) -> None:
        super().__init__()
        self._world = world

    def submit(self, call: DispatchCall, execute: Callable[[], ActionResult]) -> ActionResult:
        self.submit_calls += 1
        self.calls.append(call)
        self._world.authority.revoke_permission(
            SUBJECT,
            TENANT,
            "invoke",
            CREATE_PURCHASE_ORDER.identity,
            "invoke",
            SCOPE,
            actor="operator",
        )
        return execute()


class MutatingStrategy(RecordingStrategy):
    """Strategy that tries to rewrite the identified call in flight."""

    def __init__(self) -> None:
        super().__init__()
        self.mutation_errors: list[Exception] = []

    def submit(self, call: DispatchCall, execute: Callable[[], ActionResult]) -> ActionResult:
        self.submit_calls += 1
        self.calls.append(call)
        attempts: list[Callable[[], object]] = [
            lambda: setattr(call, "request_key", "strategy-key"),
            lambda: cast(dict[str, object], call.parameters).__setitem__(
                "request_key", "strategy-key"
            ),
            lambda: execute(call),  # type: ignore[call-arg]
        ]
        for mutate in attempts:
            try:
                mutate()
            except Exception as error:
                self.mutation_errors.append(error)
        return execute()


class RefusingStrategy(RecordingStrategy):
    """Strategy that fails the handoff before execution, with detail."""

    def submit(self, call: DispatchCall, execute: Callable[[], ActionResult]) -> ActionResult:
        self.submit_calls += 1
        raise RuntimeError("executor backend unavailable: sensitive-detail")


class NoopStrategy(RecordingStrategy):
    """Strategy that returns an outcome without ever executing the call."""

    def submit(self, call: DispatchCall, execute: Callable[[], ActionResult]) -> ActionResult:
        self.submit_calls += 1
        return cast(ActionResult, None)


class DoubleExecuteStrategy(RecordingStrategy):
    """Strategy that tries to run the guarded invocation twice."""

    def submit(self, call: DispatchCall, execute: Callable[[], ActionResult]) -> ActionResult:
        self.submit_calls += 1
        execute()
        return execute()


def _strategy_registry(
    handle: object,
    *,
    activate: bool = True,
    allowlisted: bool = True,
) -> tuple[PluginRegistry, list[Mapping[str, object]]]:
    factory_calls: list[Mapping[str, object]] = []

    def factory(config: Mapping[str, object]) -> object:
        factory_calls.append(config)
        return handle

    registry = PluginRegistry(
        supported_api_versions=("1",),
        selections=(SELECTION,) if allowlisted else (),
    )
    registry.register(
        PluginDescriptor(plugin_id=STRATEGY_ID, version="1.0.0", api_version="1", factory=factory)
    )
    if activate:
        registry.activate(STRATEGY_ID, {})
    return registry, factory_calls


def _place(
    world: World,
    database: Path,
    *,
    registry: PluginRegistry | None = None,
    selection: PluginSelection | None = None,
):
    return place_composed_order_via_host(
        database,
        REQUEST_KEY,
        authority=world.policy,
        ticket=world.ticket,
        child=CHILD,
        channel=CHANNEL,
        strategy_registry=registry,
        strategy_selection=selection,
    )


def _committed(database: Path) -> tuple[object, ...]:
    orders, ledger, outbox = _observed(database)
    assert orders == ((TENANT, SCOPE, "product-1", "warehouse-1", "supplier-1", 7, REQUEST_KEY, 1),)
    assert ledger == (
        (TENANT, SUBJECT, PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "1.0.0", REQUEST_KEY),
    )
    assert outbox == 1
    return orders, ledger, outbox


def test_inline_default_commits_without_a_strategy_selection(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")

    outcome = _place(world, database)

    assert outcome.status == "COMMITTED"
    assert outcome.result_visible is True
    _committed(database)


def test_selected_strategy_commits_the_same_outcome(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    strategy = RecordingStrategy()
    registry, _factory_calls = _strategy_registry(strategy)

    outcome = _place(world, database, registry=registry, selection=SELECTION)

    assert outcome.status == "COMMITTED"
    assert outcome.result_visible is True
    assert outcome.order_id is not None
    _committed(database)
    assert strategy.submit_calls == 1
    (call,) = strategy.calls
    assert call.action == PLACE_PURCHASE_ORDER_FROM_PROPOSAL
    assert call.request_key == REQUEST_KEY
    assert call.principal_id == SUBJECT
    assert call.tenant_id == TENANT
    assert set(call.parameters) == {
        "product",
        "warehouse",
        "supplier",
        "quantity",
        "reason",
        "request_key",
    }
    # Nothing but the identified call crosses dispatch: no grant, no
    # permission set, no session/provider/UoW-shaped field at all.
    assert {field.name for field in fields(call)} == {
        "action",
        "parameters",
        "request_key",
        "principal_id",
        "tenant_id",
    }
    assert not any(isinstance(value, ReadGrant) for value in call.parameters.values())


def test_a_grant_cannot_ride_in_dispatch_parameters() -> None:
    grant = ReadGrant(
        SUBJECT,
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        TENANT,
        (SCOPE,),
        "read",
    )

    with pytest.raises(TypeError):
        DispatchCall(
            action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
            parameters={"product": grant},
            request_key=REQUEST_KEY,
            principal_id=SUBJECT,
            tenant_id=TENANT,
        )


def test_strategy_cannot_rewrite_input_or_request_key(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    strategy = MutatingStrategy()
    registry, _factory_calls = _strategy_registry(strategy)

    outcome = _place(world, database, registry=registry, selection=SELECTION)

    assert outcome.request_key == REQUEST_KEY
    assert len(strategy.mutation_errors) == 3
    _committed(database)


def test_revoke_after_submit_refuses_at_execution_without_writing(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    strategy = RevokingStrategy(world)
    registry, _factory_calls = _strategy_registry(strategy)

    with pytest.raises(HostOrderRefused):
        _place(world, database, registry=registry, selection=SELECTION)

    assert strategy.submit_calls == 1
    assert _observed(database) == before


def test_incomplete_selection_pair_refuses_without_fallback(root: Path) -> None:
    world = make_world(root)
    strategy = RecordingStrategy()
    registry, factory_calls = _strategy_registry(strategy, activate=False)

    registry_only = _database(root, "db-registry-only.sqlite3")
    selection_only = _database(root, "db-selection-only.sqlite3")
    attempts: list[tuple[Path, Callable[[], object]]] = [
        (registry_only, lambda: _place(world, registry_only, registry=registry)),
        (selection_only, lambda: _place(world, selection_only, selection=SELECTION)),
    ]
    for database, attempt in attempts:
        before = _observed(database)
        with pytest.raises(DispatchRefused) as caught:
            attempt()
        assert caught.value.code == "DISPATCH_REFUSED"
        assert caught.value.reason == "selection_incomplete"
        assert _observed(database) == before
    assert strategy.submit_calls == 0
    assert factory_calls == []


def test_unregistered_strategy_refuses_without_fallback(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    registry = PluginRegistry(supported_api_versions=("1",), selections=(SELECTION,))

    with pytest.raises(DispatchRefused) as caught:
        _place(
            world,
            database,
            registry=registry,
            selection=PluginSelection("missing.strategy", "1.0.0"),
        )

    assert caught.value.reason == "strategy_not_registered"
    assert _observed(database) == before


def test_not_allowlisted_strategy_refuses_without_running_factory(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    strategy = RecordingStrategy()
    registry, factory_calls = _strategy_registry(strategy, activate=False, allowlisted=False)

    with pytest.raises(PluginNotAllowed):
        registry.activate(STRATEGY_ID, {})
    with pytest.raises(DispatchRefused) as caught:
        _place(world, database, registry=registry, selection=SELECTION)

    assert caught.value.reason == "strategy_not_active"
    assert factory_calls == []
    assert strategy.submit_calls == 0
    assert _observed(database) == before


def test_inactive_strategy_refuses_without_running_factory(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    strategy = RecordingStrategy()
    registry, factory_calls = _strategy_registry(strategy, activate=False)

    with pytest.raises(DispatchRefused) as caught:
        _place(world, database, registry=registry, selection=SELECTION)

    assert caught.value.reason == "strategy_not_active"
    assert factory_calls == []
    assert strategy.submit_calls == 0
    assert _observed(database) == before


def test_deactivated_strategy_refuses_without_handoff(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    strategy = RecordingStrategy()
    registry, _factory_calls = _strategy_registry(strategy)
    registry.deactivate(STRATEGY_ID)

    with pytest.raises(DispatchRefused) as caught:
        _place(world, database, registry=registry, selection=SELECTION)

    assert caught.value.reason == "strategy_not_active"
    assert strategy.submit_calls == 0
    assert _observed(database) == before


def test_version_mismatch_refuses_without_handoff(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    strategy = RecordingStrategy()
    registry, _factory_calls = _strategy_registry(strategy)

    with pytest.raises(DispatchRefused) as caught:
        _place(
            world,
            database,
            registry=registry,
            selection=PluginSelection(STRATEGY_ID, "9.9.9"),
        )

    assert caught.value.reason == "strategy_invalid"
    assert strategy.submit_calls == 0
    assert _observed(database) == before


def test_handle_without_submit_refuses_without_handoff(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    registry, _factory_calls = _strategy_registry(object())

    with pytest.raises(DispatchRefused) as caught:
        _place(world, database, registry=registry, selection=SELECTION)

    assert caught.value.reason == "strategy_invalid"
    assert _observed(database) == before


def test_handoff_failure_refuses_without_leaking_detail(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    strategy = RefusingStrategy()
    registry, _factory_calls = _strategy_registry(strategy)

    with pytest.raises(DispatchRefused) as caught:
        _place(world, database, registry=registry, selection=SELECTION)

    assert caught.value.reason == "handoff_refused"
    assert "sensitive-detail" not in str(caught.value)
    assert strategy.submit_calls == 1
    assert _observed(database) == before


def test_strategy_returning_without_executing_refuses(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    before = _observed(database)
    strategy = NoopStrategy()
    registry, _factory_calls = _strategy_registry(strategy)

    with pytest.raises(DispatchRefused) as caught:
        _place(world, database, registry=registry, selection=SELECTION)

    assert caught.value.reason == "handoff_refused"
    assert _observed(database) == before


def test_strategy_cannot_execute_twice(root: Path) -> None:
    world = make_world(root)
    database = _database(root, "db.sqlite3")
    strategy = DoubleExecuteStrategy()
    registry, _factory_calls = _strategy_registry(strategy)

    with pytest.raises(DispatchRefused) as caught:
        _place(world, database, registry=registry, selection=SELECTION)

    assert caught.value.reason == "execute_reused"
    # The single permitted execution committed exactly once; the second
    # invocation never reached the guarded path again.
    _committed(database)


def test_result_read_still_gates_a_strategy_outcome(root: Path) -> None:
    world = make_world(
        root,
        omit=frozenset({("record", PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "invoke", SCOPE)}),
    )
    database = _database(root, "db.sqlite3")
    strategy = RecordingStrategy()
    registry, _factory_calls = _strategy_registry(strategy)

    outcome = _place(world, database, registry=registry, selection=SELECTION)

    assert outcome.status == "COMMITTED"
    assert outcome.result_visible is False
    assert outcome.order_id is None
    assert outcome.product_id is None
    assert strategy.submit_calls == 1
    _committed(database)
