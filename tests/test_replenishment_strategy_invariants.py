"""Strategy dispatch leaves the preview, recovery, replay and delivery edges intact.

An independently read-only observer (orders, ledger, outbox) judges every
case. Preview never crosses dispatch: with a thread-executor strategy
selected and active, planning the composed root still hands the strategy
zero submissions, leaves the fixture byte-identical with no ledger claim
and no outbox intent, and the same key commits afterwards through the
strategy. A commit fault injected at the real provider boundary — before
the commit frame, or after a genuine commit with its acknowledgement
suppressed — reaches the caller through the executor exactly as the
engine produced it: an ambiguous ``UNKNOWN`` is reconciled only under the
original scope and key, never reported as a rollback and never retried
blindly, while a confirmed pre-commit failure leaves the key usable. A
replay dispatched through the strategy returns the stored execution and
adds no order, ledger entry or intent. Committing through the strategy
leaves the intent ``PENDING``; only a separate relay pass can advance it,
a lying or acknowledgement-lost receipt never reports ``DELIVERED``
early, and the relay pass itself dispatches no action again.
"""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from threading import get_ident
from typing import cast
from uuid import uuid4

import pytest
from test_replenishment_host_order import CHANNEL, CHILD, REQUEST_KEY, World, make_world

from codology.actions.engine import invoke
from codology.actions.ledger import EXECUTION_READ_PERMISSION
from codology.actions.planning import PreviewResult
from codology.actions.relay import (
    EFFECT_READ_PERMISSION,
    InvalidOutboxMessage,
    OutboxMessage,
    Receipt,
    TransientDelivery,
    deliver_committed,
    read_effect_status,
)
from codology.actions.results import ActionResult, reconcile
from codology.adapters.sqlite.relay import SQLiteRelayStore, create_relay_schema
from codology.host.dispatch import DispatchCall, dispatch_identified_call
from codology.plugins.registry import PluginRegistry, PluginSelection
from codology.read.query import Principal
from examples.replenishment.action import PLACE_PURCHASE_ORDER_FROM_PROPOSAL
from examples.replenishment.binding import TENANT
from examples.replenishment.execution_strategy import (
    STRATEGY_API_VERSION,
    STRATEGY_ID,
    STRATEGY_VERSION,
    ThreadExecutorStrategy,
    executor_strategy_descriptor,
)
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.host_order import HostOrderOutcome, place_composed_order_via_host
from examples.replenishment.order_binding import OrderWiring
from examples.replenishment.order_context import create_composed_order_context
from examples.replenishment.recovery import (
    disposition_for_attempt,
    reconcile_composed_order,
)
from examples.replenishment.runtime import (
    _guarded_shortage,  # pyright: ignore[reportPrivateUsage]
    preview_composed_order,
)
from tests.test_replenishment_composed_outbox import _empty, _trio  # pyright: ignore[reportPrivateUsage]
from tests.test_replenishment_composed_recovery import _faulty_wiring  # pyright: ignore[reportPrivateUsage]
from tests.test_replenishment_parent_child_bind import _setup  # pyright: ignore[reportPrivateUsage]

SELECTION = PluginSelection(STRATEGY_ID, STRATEGY_VERSION)
_OUTSIDER_KEY = "never-committed-key"

Observed = tuple[
    tuple[tuple[object, ...], ...],
    tuple[tuple[object, ...], ...],
    tuple[str, ...],
]


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "strategy-invariants" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _observed(database: Path) -> Observed:
    """Orders, ledger (incl. fingerprint and status) and outbox, read-only."""
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        orders = tuple(
            connection.execute(
                "SELECT tenant, scope, product_id, warehouse_id, supplier_id, quantity, "
                "request_key, version FROM purchase_orders ORDER BY request_key"
            ).fetchall()
        )
        ledger = tuple(
            connection.execute(
                "SELECT execution_id, tenant, principal, action, action_version, request_key, "
                "intent_fingerprint, status FROM request_ledger ORDER BY request_key"
            ).fetchall()
        )
        outbox = tuple(
            str(row[0])
            for row in connection.execute("SELECT status FROM outbox ORDER BY id").fetchall()
        )
    return orders, ledger, outbox


def _digest(database: Path) -> str:
    return hashlib.sha256(database.read_bytes()).hexdigest()


def _registry_with_active_executor() -> tuple[PluginRegistry, ThreadExecutorStrategy]:
    registry = PluginRegistry(
        supported_api_versions=(STRATEGY_API_VERSION,), selections=(SELECTION,)
    )
    registry.register(executor_strategy_descriptor())
    strategy = cast(ThreadExecutorStrategy, registry.activate(STRATEGY_ID, {"max_workers": 1}))
    return registry, strategy


def _host_database(root: Path, name: str) -> tuple[World, Path]:
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    return make_world(directory), create_fixture_database(directory / "orders.sqlite3")


def _place_via_host(
    world: World, database: Path, registry: PluginRegistry, selection: PluginSelection | None
) -> HostOrderOutcome:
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


def test_preview_bypasses_the_selected_strategy_and_writes_nothing(root: Path) -> None:
    world, database = _host_database(root, "preview")
    registry, strategy = _registry_with_active_executor()
    try:
        before_digest = _digest(database)

        result = preview_composed_order(database, REQUEST_KEY)

        assert isinstance(result, PreviewResult)
        assert result.kind == "planned"
        assert result.would_create
        # Zero delta, zero send: the file is byte-identical, no order,
        # ledger claim or outbox intent exists for a relay to reach, and
        # the selected strategy was never handed the call at all.
        assert _digest(database) == before_digest
        assert _observed(database) == ((), (), ())
        assert strategy.submit_calls == 0
        assert strategy.execution_threads == ()

        # The preview claimed no key: the same request key now commits
        # through the strategy, on a worker, exactly once.
        outcome = _place_via_host(world, database, registry, SELECTION)
        assert outcome.status == "COMMITTED"
        assert outcome.result_visible is True
        assert strategy.submit_calls == 1
        ((ident, name),) = strategy.execution_threads
        assert ident != get_ident()
        assert name.startswith("codology-executor")
        orders, ledger, outbox = _observed(database)
        assert len(orders) == 1 and len(ledger) == 1 and outbox == ("PENDING",)
    finally:
        registry.deactivate_all()


def _dispatch_guarded(
    database: Path, wiring: OrderWiring, registry: PluginRegistry
) -> ActionResult:
    """Invoke the guarded root once through the selected executor strategy."""
    context, _row, product, warehouse, supplier, guarded = _guarded_shortage(
        database, create_composed_order_context(database)
    )
    parameters: dict[str, object] = {
        "product": product,
        "warehouse": warehouse,
        "supplier": supplier,
        "quantity": guarded.quantity,
        "reason": guarded.reason,
        "request_key": REQUEST_KEY,
    }
    call = DispatchCall(
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        parameters=dict(parameters),
        request_key=REQUEST_KEY,
        principal_id=context.principal.identity,
        tenant_id=TENANT,
    )

    def execute() -> ActionResult:
        return invoke(
            linked=wiring.linked,
            action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
            bound=wiring.bound,
            provider=wiring.provider,
            principal=context.principal,
            grants=context.grants,
            parameters=parameters,
            request_key=REQUEST_KEY,
        )

    return dispatch_identified_call(
        call, execute=execute, strategy_registry=registry, strategy_selection=SELECTION
    )


def test_lost_commit_ack_through_executor_is_unknown_until_same_scope_reconcile(
    tmp_path: Path,
) -> None:
    database, _context, wiring = _setup(tmp_path, "strategy-lost-ack.sqlite3")
    faulty_wiring, provider = _faulty_wiring(wiring, "after_commit")
    registry, strategy = _registry_with_active_executor()
    try:
        result = _dispatch_guarded(database, faulty_wiring, registry)

        # The fault fired at the real commit window, on the worker, and the
        # ambiguous outcome came back unchanged: not committed, not rolled
        # back, no execution presented to the caller.
        assert provider.fired == ["after_commit"]
        assert result.attempt.code == "UNKNOWN"
        assert result.attempt.reason is None
        assert result.execution is None
        assert disposition_for_attempt(result).state == "UNKNOWN"
        assert strategy.submit_calls == 1
        ((ident, name),) = strategy.execution_threads
        assert ident != get_ident()
        assert name.startswith("codology-executor")

        # The commit was real: exactly one trio is durable, though nothing
        # was reported as placed through the strategy.
        trio_after_fault = _trio(database)
        orders, ledger, outbox = trio_after_fault
        assert len(orders) == 1 and len(ledger) == 1 and len(outbox) == 1

        # Only reconciliation under the original scope and key resolves it;
        # a fresh context over the same file sees the stored commit.
        del faulty_wiring, provider
        recovered = reconcile_composed_order(database, REQUEST_KEY)
        assert recovered.state == "COMMITTED"
        assert recovered.report is not None
        assert recovered.report.order_id == orders[0][0]
        assert recovered.report.request_key == REQUEST_KEY
        assert _trio(database) == trio_after_fault

        # Another principal's scope and an unrecorded key learn nothing:
        # both stay UNKNOWN with no execution, and reconciliation mints
        # no ledger row for any scope.
        outsider = Principal("another-orderer", TENANT, frozenset({EXECUTION_READ_PERMISSION}))
        other_scope = reconcile(
            provider=wiring.provider,
            principal=outsider,
            action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
            request_key=REQUEST_KEY,
        )
        assert other_scope.attempt.code == "UNKNOWN"
        assert other_scope.execution is None
        unrecorded = reconcile_composed_order(database, _OUTSIDER_KEY)
        assert unrecorded.state == "UNKNOWN"
        assert unrecorded.report is None
        assert _trio(database) == trio_after_fault

        # Replaying the original key through the strategy returns the
        # stored execution without minting a second trio or intent.
        replay = _dispatch_guarded(database, wiring, registry)
        assert replay.attempt.code == "COMMITTED"
        assert replay.execution is not None and replay.execution.deduplicated is True
        assert replay.execution.execution_id == ledger[0][0]
        assert _trio(database) == trio_after_fault
        assert strategy.submit_calls == 2
        assert len(strategy.execution_threads) == 2
    finally:
        registry.deactivate_all()


def test_pre_commit_fault_through_executor_confirms_not_committed_then_key_commits_once(
    tmp_path: Path,
) -> None:
    database, _context, wiring = _setup(tmp_path, "strategy-before-commit.sqlite3")
    faulty_wiring, provider = _faulty_wiring(wiring, "before_commit")
    registry, strategy = _registry_with_active_executor()
    try:
        result = _dispatch_guarded(database, faulty_wiring, registry)

        assert provider.fired == ["before_commit"]
        assert result.attempt.code == "UNKNOWN"
        assert result.attempt.reason == "NOT_COMMITTED"
        assert result.execution is None
        assert disposition_for_attempt(result).state == "CONFIRMED_NOT_COMMITTED"
        assert _empty(database)
        assert strategy.submit_calls == 1
        assert len(strategy.execution_threads) == 1

        # Reconciliation alone still proves nothing either way.
        unreconciled = reconcile_composed_order(database, REQUEST_KEY)
        assert unreconciled.state == "UNKNOWN"
        assert unreconciled.report is None
        assert _empty(database)

        # The same key and intent, dispatched explicitly again through the
        # strategy over the clean provider, commits exactly once.
        committed = _dispatch_guarded(database, wiring, registry)
        assert committed.attempt.code == "COMMITTED"
        orders, ledger, outbox = _trio(database)
        assert len(orders) == 1 and len(ledger) == 1 and len(outbox) == 1
        assert strategy.submit_calls == 2
    finally:
        registry.deactivate_all()


def test_replay_through_the_host_strategy_adds_no_order_ledger_or_intent(
    root: Path,
) -> None:
    world, database = _host_database(root, "replay")
    registry, strategy = _registry_with_active_executor()
    try:
        first = _place_via_host(world, database, registry, SELECTION)
        assert first.status == "COMMITTED" and first.order_id is not None
        after_first = _observed(database)
        orders, ledger, outbox = after_first
        assert len(orders) == 1 and len(ledger) == 1 and outbox == ("PENDING",)

        second = _place_via_host(world, database, registry, SELECTION)

        # The stored execution replays: same business outcome and order,
        # and the independent observer sees byte-identical tables —
        # fingerprint and status included — after the second dispatch.
        assert second.status == "COMMITTED"
        assert second.order_id == first.order_id
        assert second.product_id == first.product_id == "product-1"
        assert second.quantity == first.quantity == 7
        assert second.result_visible is True
        assert _observed(database) == after_first

        # Both calls really crossed dispatch onto the worker; the replay
        # added submissions, not business rows.
        assert strategy.submit_calls == 2
        assert len(strategy.execution_threads) == 2
        assert all(
            ident != get_ident() and name.startswith("codology-executor")
            for ident, name in strategy.execution_threads
        )
    finally:
        registry.deactivate_all()


class _LyingReceiver:
    """Acknowledge a different dedup ID than the message carried."""

    def receive(self, message: OutboxMessage) -> Receipt:
        del message
        return Receipt("a-different-dedup-id", "notification-lying", False)


class _DurableReceiver:
    """A durable receiver that can lose its first acknowledgement."""

    def __init__(self, *, drop_first_ack: bool) -> None:
        self._drop_first_ack = drop_first_ack
        self._receipts: dict[str, Receipt] = {}
        self.writes = 0

    def receive(self, message: OutboxMessage) -> Receipt:
        existing = self._receipts.get(message.dedup_id)
        if existing is not None:
            return Receipt(existing.dedup_id, existing.notification_id, True)
        self.writes += 1
        receipt = Receipt(message.dedup_id, f"notification-{self.writes}", False)
        self._receipts[message.dedup_id] = receipt
        if self._drop_first_ack:
            self._drop_first_ack = False
            raise TransientDelivery("the receiver acknowledgement was lost")
        return receipt


def _effect_status(store: SQLiteRelayStore, execution_id: str) -> str:
    reader = Principal("effect-observer", TENANT, frozenset({EFFECT_READ_PERMISSION}))
    states = read_effect_status(store, reader, execution_id)
    assert len(states) == 1
    return states[0].status


def test_only_a_separate_relay_with_a_valid_receipt_delivers(root: Path) -> None:
    world, database = _host_database(root, "relay")
    registry, strategy = _registry_with_active_executor()
    try:
        outcome = _place_via_host(world, database, registry, SELECTION)
        assert outcome.status == "COMMITTED"
        after_commit = _observed(database)
        execution_id = str(after_commit[1][0][0])

        create_relay_schema(database)
        store = SQLiteRelayStore(database)

        # Dispatch success is not delivery: the committed intent is still
        # PENDING, observed through its own effect-read gate.
        assert _effect_status(store, execution_id) == "PENDING"

        # A receipt naming a different dedup ID is refused outright and
        # advances nothing — still PENDING, no row rewritten as delivered.
        with pytest.raises(InvalidOutboxMessage):
            deliver_committed(store, _LyingReceiver())
        assert _effect_status(store, execution_id) == "PENDING"

        # The receiver durably accepted the message but its ack was lost:
        # the relay holds the effect at PENDING_RETRY, never DELIVERED
        # early, on exactly one recorded remote write.
        receiver = _DurableReceiver(drop_first_ack=True)
        held = deliver_committed(store, receiver)
        assert len(held) == 1
        assert held[0].status == "PENDING_RETRY"
        assert held[0].recorded is True
        assert receiver.writes == 1
        assert _effect_status(store, execution_id) == "PENDING_RETRY"

        # The next relay pass replays the same dedup ID: the receiver
        # answers with its stored receipt without writing twice, and only
        # now — a valid receipt actually recorded — is the effect
        # DELIVERED.
        delivered = deliver_committed(store, receiver)
        assert len(delivered) == 1
        assert delivered[0].status == "DELIVERED"
        assert delivered[0].replayed is True
        assert delivered[0].recorded is True
        assert receiver.writes == 1
        assert _effect_status(store, execution_id) == "DELIVERED"

        # Relay is a separate act: it dispatched no action again, and it
        # added no order, ledger row or intent — only the effect state
        # moved, from PENDING to DELIVERED.
        assert strategy.submit_calls == 1
        orders, ledger, outbox = _observed(database)
        assert (orders, ledger) == (after_commit[0], after_commit[1])
        assert len(orders) == 1 and len(ledger) == 1 and outbox == ("DELIVERED",)
    finally:
        registry.deactivate_all()
