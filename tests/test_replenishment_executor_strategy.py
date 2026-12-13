"""Reference thread-executor strategy in front of the guarded invoke path.

The strategy runs the host's guarded execution callback on a worker
thread of a host-managed Python executor and returns the engine outcome
unchanged, measuring where execution actually started. An independent
read-only observer compares order, ledger and outbox intent between the
inline default and the executor strategy on separate fixtures. An
executor that cannot accept the call refuses at dispatch with no business
write, and a failure or ambiguous outcome after execution started is
propagated exactly once — never retried, never reported as rolled back.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from threading import get_ident
from typing import cast
from uuid import uuid4

import pytest
from test_replenishment_host_order import CHANNEL, CHILD, REQUEST_KEY, SUBJECT, World, make_world

from codology.actions.results import ActionResult, outcome
from codology.host.dispatch import DispatchCall, DispatchRefused, dispatch_identified_call
from codology.plugins.registry import (
    PluginActivationRefused,
    PluginDescriptor,
    PluginRegistry,
    PluginSelection,
)
from examples.replenishment.action import PLACE_PURCHASE_ORDER_FROM_PROPOSAL
from examples.replenishment.binding import SCOPE, TENANT
from examples.replenishment.execution_strategy import (
    STRATEGY_API_VERSION,
    STRATEGY_ID,
    STRATEGY_VERSION,
    ThreadExecutorStrategy,
    executor_strategy_descriptor,
)
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.host_order import HostOrderRefused, place_composed_order_via_host

SELECTION = PluginSelection(STRATEGY_ID, STRATEGY_VERSION)


def _world_at(path: Path) -> tuple[World, Path]:
    path.mkdir(parents=True, exist_ok=True)
    return make_world(path), create_fixture_database(path / "orders.sqlite3")


def _observed(database: Path) -> tuple[tuple[object, ...], tuple[object, ...], tuple[str, ...]]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        orders = tuple(
            connection.execute(
                "SELECT tenant, scope, product_id, warehouse_id, supplier_id, quantity, "
                "request_key, version FROM purchase_orders ORDER BY request_key"
            ).fetchall()
        )
        ledger = tuple(
            connection.execute(
                "SELECT tenant, principal, action, action_version, request_key, "
                "intent_fingerprint, status FROM request_ledger ORDER BY request_key"
            ).fetchall()
        )
        outbox = tuple(
            str(row[0])
            for row in connection.execute("SELECT status FROM outbox ORDER BY id").fetchall()
        )
    return orders, ledger, outbox


@pytest.fixture
def root() -> Iterator[Path]:
    import shutil

    path = Path(__file__).resolve().parents[1] / ".tmp" / "executor-strategy" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _registry_with_descriptor(descriptor: PluginDescriptor) -> PluginRegistry:
    registry = PluginRegistry(
        supported_api_versions=(STRATEGY_API_VERSION,), selections=(SELECTION,)
    )
    registry.register(descriptor)
    return registry


def _active_executor(registry: PluginRegistry, **config: object) -> ThreadExecutorStrategy:
    return cast(ThreadExecutorStrategy, registry.activate(STRATEGY_ID, config))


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


def _call() -> DispatchCall:
    return DispatchCall(
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        parameters={"request_key": REQUEST_KEY},
        request_key=REQUEST_KEY,
        principal_id=SUBJECT,
        tenant_id=TENANT,
    )


def _registry_for(handle: ThreadExecutorStrategy) -> PluginRegistry:
    registry = PluginRegistry(
        supported_api_versions=(STRATEGY_API_VERSION,), selections=(SELECTION,)
    )
    registry.register(
        PluginDescriptor(
            plugin_id=STRATEGY_ID,
            version=STRATEGY_VERSION,
            api_version=STRATEGY_API_VERSION,
            factory=lambda config: handle,
        )
    )
    registry.activate(STRATEGY_ID, {})
    return registry


class RevokingExecutorStrategy(ThreadExecutorStrategy):
    """Reference executor that revokes one permission after submission."""

    def __init__(self, world: World) -> None:
        super().__init__(max_workers=1)
        self._world = world

    def submit[T](self, call: DispatchCall, execute: Callable[[], T]) -> T:
        self._world.authority.revoke_permission(
            SUBJECT,
            TENANT,
            "invoke",
            PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
            "invoke",
            SCOPE,
            actor="operator",
        )
        return super().submit(call, execute)


def test_executor_commits_the_same_outcome_as_inline_on_a_worker_thread(
    root: Path,
) -> None:
    inline_world, inline_database = _world_at(root / "inline")
    inline_outcome = _place(inline_world, inline_database)

    executor_world, executor_database = _world_at(root / "executor")
    registry = _registry_with_descriptor(executor_strategy_descriptor())
    strategy = _active_executor(registry, max_workers=1)
    try:
        executor_outcome = _place(
            executor_world, executor_database, registry=registry, selection=SELECTION
        )

        assert executor_outcome.status == inline_outcome.status == "COMMITTED"
        assert executor_outcome.order_id is not None
        assert executor_outcome.product_id == inline_outcome.product_id
        assert executor_outcome.quantity == inline_outcome.quantity
        assert executor_outcome.result_visible is True

        # Measured, not assumed: the guarded callback started exactly once,
        # on a pool worker thread and not on this caller thread.
        assert strategy.submit_calls == 1
        ((ident, name),) = strategy.execution_threads
        assert ident != get_ident()
        assert name.startswith("codology-executor")

        observed = _observed(executor_database)
        assert observed == _observed(inline_database)
        assert observed[0] == (
            (TENANT, SCOPE, "product-1", "warehouse-1", "supplier-1", 7, REQUEST_KEY, 1),
        )
        assert observed[2] == ("PENDING",)
    finally:
        registry.deactivate_all()


def test_closed_executor_refuses_at_dispatch_without_a_business_write(
    root: Path,
) -> None:
    world, database = _world_at(root / "closed")
    registry = _registry_with_descriptor(executor_strategy_descriptor())
    strategy = _active_executor(registry, max_workers=1)
    try:
        strategy.close()
        with pytest.raises(DispatchRefused) as raised:
            _place(world, database, registry=registry, selection=SELECTION)

        assert raised.value.code == "DISPATCH_REFUSED"
        assert raised.value.reason == "handoff_refused"
        assert "cannot schedule" not in str(raised.value)
        assert strategy.submit_calls == 1
        assert strategy.execution_threads == ()
        assert _observed(database) == ((), (), ())
    finally:
        registry.deactivate_all()


def test_revoke_after_submit_refuses_on_the_worker_without_writing(root: Path) -> None:
    world, database = _world_at(root / "revoke")
    handle = RevokingExecutorStrategy(world)
    registry = _registry_for(handle)
    try:
        with pytest.raises(HostOrderRefused):
            _place(world, database, registry=registry, selection=SELECTION)

        assert handle.submit_calls == 1
        ((ident, _name),) = handle.execution_threads
        assert ident != get_ident()
        assert _observed(database) == ((), (), ())
    finally:
        registry.deactivate_all()


def test_deactivation_closes_the_executor_and_withdraws_the_route(root: Path) -> None:
    world, database = _world_at(root / "deactivate")
    registry = _registry_with_descriptor(executor_strategy_descriptor())
    strategy = _active_executor(registry, max_workers=1)

    registry.deactivate(STRATEGY_ID)
    assert strategy.closed is True

    with pytest.raises(DispatchRefused) as raised:
        _place(world, database, registry=registry, selection=SELECTION)
    assert raised.value.reason == "strategy_not_active"
    assert strategy.submit_calls == 0
    assert _observed(database) == ((), (), ())


def test_invalid_executor_config_refuses_activation() -> None:
    registry = _registry_with_descriptor(executor_strategy_descriptor())
    with pytest.raises(PluginActivationRefused):
        registry.activate(STRATEGY_ID, {"max_workers": 0})
    assert registry.active(STRATEGY_ID) is None


def test_unknown_outcome_from_execution_passes_through_unchanged() -> None:
    strategy = ThreadExecutorStrategy(max_workers=1)
    registry = _registry_for(strategy)
    try:
        expected = outcome("UNKNOWN", "no authoritative result is available for this request.")
        starts: list[int] = []

        def execute() -> ActionResult:
            starts.append(get_ident())
            return expected

        result = dispatch_identified_call(
            _call(),
            execute=execute,
            strategy_registry=registry,
            strategy_selection=SELECTION,
        )

        assert result is expected
        assert result.attempt.code == "UNKNOWN"
        assert result.execution is None
        assert len(starts) == 1
        assert starts[0] != get_ident()
        assert len(strategy.execution_threads) == 1
    finally:
        registry.deactivate_all()
        strategy.close()


def test_error_after_execution_started_propagates_once_without_retry() -> None:
    strategy = ThreadExecutorStrategy(max_workers=1)
    registry = _registry_for(strategy)
    try:
        sentinel = RuntimeError("the commit outcome was not confirmed")
        starts = 0

        def execute() -> ActionResult:
            nonlocal starts
            starts += 1
            raise sentinel

        with pytest.raises(RuntimeError) as raised:
            dispatch_identified_call(
                _call(),
                execute=execute,
                strategy_registry=registry,
                strategy_selection=SELECTION,
            )

        assert raised.value is sentinel
        assert "rolled back" not in str(raised.value)
        assert starts == 1
        assert len(strategy.execution_threads) == 1
    finally:
        registry.deactivate_all()
        strategy.close()
