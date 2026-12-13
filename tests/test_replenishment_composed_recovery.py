"""Composed order recovery at the local commit boundary, fault-injected for real.

The fault provider wraps the real SQLite provider: every staging step,
rollback and the after-commit case's physical commit run on the real
SQLite unit of work, and the wrapper only raises ``TransactionUnavailable``
before delegating a commit ("before_commit") or suppresses the
acknowledgement after a genuine commit ("after_commit"). No outcome is
faked: an independent read-only observer reads the order, ledger and
outbox rows directly, and a fresh receiver store on another file stands
in as the remote observer that must see no order for a rollback (and, at
this boundary, no delivery for a merely local commit either).

Attempts are invoked with the guarded intent the committing journey
computes (re-read refs, shortage quantity and reason), because that is
the intent reconciliation recomputes after a restart. Dispositions stay
separate: a pre-commit failure is confirmed not-committed and the same
key may be retried; a lost acknowledgement is ``UNKNOWN`` until a fresh
context reconciles the original key, scope and intent against the scoped
ledger; a same-key different-intent attempt is a conflict, never a
success and never a new key.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from codology.actions.binding import SessionPlan
from codology.actions.engine import invoke
from codology.actions.ledger import EXECUTION_READ_PERMISSION, RequestScope
from codology.actions.ports import (
    CommitOutcomeUnknown,
    TransactionUnavailable,
    UnitOfWork,
)
from codology.actions.results import ActionResult, reconcile
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.read.query import Principal
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
)
from examples.replenishment.binding import TENANT
from examples.replenishment.order_binding import OrderWiring
from examples.replenishment.order_context import create_composed_order_context
from examples.replenishment.purchasing_receiver import (
    _initialize_store,  # pyright: ignore[reportPrivateUsage]
)
from examples.replenishment.recovery import (
    disposition_for_attempt,
    reconcile_composed_order,
)
from examples.replenishment.runtime import (
    _guarded_shortage,  # pyright: ignore[reportPrivateUsage]
)
from tests.test_replenishment_composed_outbox import _empty, _trio  # pyright: ignore[reportPrivateUsage]
from tests.test_replenishment_parent_child_bind import (
    _REQUEST_KEY,  # pyright: ignore[reportPrivateUsage]
    _setup,  # pyright: ignore[reportPrivateUsage]
)


class _FaultUnit:
    """Delegate every unit operation to the real unit except ``commit``."""

    def __init__(self, inner: UnitOfWork, provider: _FaultProvider) -> None:
        self._inner = inner
        self._provider = provider

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def commit(self) -> None:
        if self._provider.mode == "before_commit":
            self._provider.fired.append("before_commit")
            raise TransactionUnavailable("fault injected before any commit frame was sent")
        self._inner.commit()
        self._provider.fired.append("after_commit")
        raise CommitOutcomeUnknown("fault injected: commit acknowledgement suppressed")


class _FaultProvider(SQLiteProvider):
    """The real SQLite provider with its commit acknowledgement fault-injected."""

    def __init__(self, inner: SQLiteProvider, mode: str) -> None:
        self.__dict__.update(inner.__dict__)
        self.mode = mode
        self.fired: list[str] = []

    def begin(self, plan: SessionPlan) -> UnitOfWork:
        return cast(UnitOfWork, _FaultUnit(super().begin(plan), self))


def _faulty_wiring(wiring: OrderWiring, mode: str) -> tuple[OrderWiring, _FaultProvider]:
    provider = _FaultProvider(wiring.provider, mode)
    return replace(wiring, provider=provider), provider


def _invoke_guarded(
    wiring: OrderWiring, database: Path, *, quantity: int | None = None
) -> ActionResult:
    """Invoke the root once with the journey's guarded intent under the fixed key."""
    context, _product, product, warehouse, supplier, guarded = _guarded_shortage(
        database, create_composed_order_context(database)
    )
    return invoke(
        linked=wiring.linked,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        bound=wiring.bound,
        provider=wiring.provider,
        principal=context.principal,
        grants=context.grants,
        parameters={
            "product": product,
            "warehouse": warehouse,
            "supplier": supplier,
            "quantity": guarded.quantity if quantity is None else quantity,
            "reason": guarded.reason,
            "request_key": _REQUEST_KEY,
        },
        request_key=_REQUEST_KEY,
    )


def _remote_order_count(remote: Path) -> int:
    _initialize_store(remote)
    with closing(sqlite3.connect(f"file:{remote.as_posix()}?mode=ro", uri=True)) as connection:
        return cast(
            int,
            connection.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0],
        )


def test_pre_commit_failure_is_confirmed_not_committed_then_same_key_commits_once(
    tmp_path: Path,
) -> None:
    database, _context, wiring = _setup(tmp_path, "recovery-before.sqlite3")
    remote = tmp_path / "remote.sqlite3"
    faulty_wiring, provider = _faulty_wiring(wiring, "before_commit")

    result = _invoke_guarded(faulty_wiring, database)

    assert provider.fired == ["before_commit"]
    assert result.attempt.code == "UNKNOWN"
    assert result.attempt.reason == "NOT_COMMITTED"
    assert result.execution is None
    disposition = disposition_for_attempt(result)
    assert disposition.state == "CONFIRMED_NOT_COMMITTED"
    assert _empty(database)
    assert _remote_order_count(remote) == 0

    # Absence of a ledger record on its own is not presented as a rollback.
    unreconciled = reconcile_composed_order(database, _REQUEST_KEY)
    assert unreconciled.state == "UNKNOWN"
    assert unreconciled.report is None
    assert _empty(database)

    # The same key and intent may now be retried explicitly and commits once.
    committed = _invoke_guarded(wiring, database)
    assert committed.attempt.code == "COMMITTED"
    orders, ledger, outbox = _trio(database)
    assert len(orders) == 1 and len(ledger) == 1 and len(outbox) == 1
    assert _remote_order_count(remote) == 0


def test_lost_acknowledgement_is_unknown_until_fresh_reconcile_after_restart(
    tmp_path: Path,
) -> None:
    database, _context, wiring = _setup(tmp_path, "recovery-after.sqlite3")
    remote = tmp_path / "remote.sqlite3"
    faulty_wiring, provider = _faulty_wiring(wiring, "after_commit")

    result = _invoke_guarded(faulty_wiring, database)

    assert provider.fired == ["after_commit"]
    assert result.attempt.code == "UNKNOWN"
    assert result.attempt.reason is None
    assert result.execution is None
    assert disposition_for_attempt(result).state == "UNKNOWN"
    # The commit was real: exactly one trio is durable, though nothing was
    # reported as placed, and nothing reached the remote receiver.
    trio_after_fault = _trio(database)
    orders, ledger, outbox = trio_after_fault
    assert len(orders) == 1 and len(ledger) == 1 and len(outbox) == 1
    assert _remote_order_count(remote) == 0

    # A fresh context over the same file is what a restarted process sees;
    # the fault provider and its in-memory outcome are discarded.
    del faulty_wiring, provider
    recovered = reconcile_composed_order(database, _REQUEST_KEY)

    assert recovered.state == "COMMITTED"
    assert recovered.report is not None
    assert recovered.report.order_id == orders[0][0]
    assert recovered.report.request_key == _REQUEST_KEY
    assert recovered.report.product_id == "product-1"
    assert recovered.report.quantity == 7
    assert _trio(database) == trio_after_fault

    # Retrying remains on the original key and intent: the stored result
    # replays, no handler rerun mints a second trio or a new intent.
    replay = _invoke_guarded(wiring, database)
    assert replay.attempt.code == "COMMITTED"
    assert replay.execution is not None and replay.execution.deduplicated is True
    assert replay.execution.execution_id == ledger[0][0]
    assert _trio(database) == trio_after_fault


def test_same_key_different_intent_is_conflict_never_success(tmp_path: Path) -> None:
    database, _context, wiring = _setup(tmp_path, "recovery-conflict.sqlite3")
    committed = _invoke_guarded(wiring, database)
    assert committed.attempt.code == "COMMITTED"
    trio_after_commit = _trio(database)

    conflicted = _invoke_guarded(wiring, database, quantity=8)
    assert conflicted.attempt.code == "DENIED"
    assert conflicted.attempt.reason == "KEY_MISUSE"
    assert conflicted.execution is None
    assert disposition_for_attempt(conflicted).state == "INTENT_CONFLICT"
    assert _trio(database) == trio_after_commit

    # After a restart-style reconcile, a world whose guarded revision moved
    # recomputes a different intent for the same key: conflict, no report.
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("UPDATE products SET version = version + 1 WHERE id = 'product-1'")
    recovered = reconcile_composed_order(database, _REQUEST_KEY)
    assert recovered.state == "INTENT_CONFLICT"
    assert recovered.report is None
    assert _trio(database) == trio_after_commit


def test_reconcile_never_leaks_across_scope_or_to_unrecorded_key(tmp_path: Path) -> None:
    database, _context, wiring = _setup(tmp_path, "recovery-scope.sqlite3")
    committed = _invoke_guarded(wiring, database)
    assert committed.attempt.code == "COMMITTED"
    trio_after_commit = _trio(database)

    outsider = Principal(
        "another-orderer",
        TENANT,
        frozenset({EXECUTION_READ_PERMISSION}),
    )
    other_principal = reconcile(
        provider=wiring.provider,
        principal=outsider,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        request_key=_REQUEST_KEY,
    )
    assert other_principal.attempt.code == "UNKNOWN"
    assert other_principal.execution is None

    # The child action's scope does not see the root's record under this key.
    identity = create_composed_order_context(database).principal.identity
    child_scope_lookup = wiring.provider.lookup(
        RequestScope(TENANT, identity, CREATE_PURCHASE_ORDER.identity),
        _REQUEST_KEY,
    )
    assert child_scope_lookup is None

    unrecorded = reconcile_composed_order(database, "never-committed-key")
    assert unrecorded.state == "UNKNOWN"
    assert unrecorded.report is None

    # Reconciliation is read-only: no ledger row was minted for any scope.
    assert _trio(database) == trio_after_commit
    assert len(trio_after_commit[1]) == 1


def test_business_rejection_is_refused_and_same_key_stays_usable(tmp_path: Path) -> None:
    database, _context, wiring = _setup(tmp_path, "recovery-rejected.sqlite3")

    rejected = _invoke_guarded(wiring, database, quantity=0)

    assert rejected.attempt.code == "REJECTED"
    disposition = disposition_for_attempt(rejected)
    assert disposition.state == "REFUSED"
    assert _empty(database)

    unreconciled = reconcile_composed_order(database, _REQUEST_KEY)
    assert unreconciled.state == "UNKNOWN"
    assert unreconciled.report is None

    committed = _invoke_guarded(wiring, database)
    assert committed.attempt.code == "COMMITTED"
    orders, ledger, outbox = _trio(database)
    assert len(orders) == 1 and len(ledger) == 1 and len(outbox) == 1
    recovered = reconcile_composed_order(database, _REQUEST_KEY)
    assert recovered.state == "COMMITTED"
    assert recovered.report is not None
    assert recovered.report.order_id == orders[0][0]
