"""PostgreSQL commit-boundary and reconciliation evidence on an isolated server.

Faults are injected by the conformance harness at a named boundary of a real
transaction. The lost-acknowledgement case performs the real server COMMIT and
suppresses only delivery of its result, so the durable rows an independent
observer reads are genuine. No failover, lock or timeout behavior is claimed.
"""

from __future__ import annotations

from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from codology import BoundAction, ModuleDeclarations, bind_action, link, load, snapshot
from codology.actions.engine import ActionResult, HandlerCtx, invoke, reconcile
from codology.actions.ledger import (
    EXECUTION_READ_PERMISSION,
    LedgerEntry,
    RequestScope,
)
from codology.actions.ports import (
    Assignment,
    CommitOutcomeUnknown,
    Condition,
    GuardedWrite,
    TransactionUnavailable,
)
from codology.declarations import Action, CommitRequirement, ObjectRef
from codology.model.linking import LinkedDeclarations
from codology.money import MinorMoney
from codology.read.query import Principal
from conformance.commit_fault import (
    CommitBoundary,
    CommitFault,
    InjectedAcknowledgementLoss,
)
from conformance.field_fixture import ORDER_FIELDS
from conformance.fixtures import AMOUNT, PENDING, SCOPE_TEAM_1, TENANT_A, TENANT_B
from conformance.guarded_writes import WriteStatementLog
from conformance.postgres import (
    PostgresConfig,
    PostgresObserver,
    PostgresReadProvider,
    build_fixture,
    load_config,
    schema_for,
    server_record,
)
from conformance.postgres_unit import (
    PostgresLedgerReader,
    PostgresWriteProvider,
    bound_postgres,
    postgres_deployment,
)
from examples.atomic_approval.consumer import find_budget, find_orders
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    BUDGET_KEY,
    ORDER_KEY,
    alice,
    bob,
    grants_for,
)
from examples.procurement_finance import runtime


@pytest.fixture(scope="module")
def config() -> PostgresConfig:
    return load_config()


_HANDLER_CALLS = {"root": 0}


class CountingApprove(Action):
    """Observation twin: shipped contract and handler, plus a run counter."""

    identity = runtime.ApprovePurchaseOrder.identity
    version = runtime.ApprovePurchaseOrder.version
    order: ObjectRef[runtime.PurchaseOrder]
    budget: ObjectRef[runtime.Budget]
    reason: str
    amount: MinorMoney

    reads = (runtime.PurchaseOrder, runtime.Budget)
    writes = (runtime.PurchaseOrder,)
    calls = ("finance.reserve_budget",)
    permission = runtime.ApprovePurchaseOrder.permission
    commitRequirement = CommitRequirement.ATOMIC

    def handler(
        self,
        ctx: HandlerCtx,
        order: runtime.PurchaseOrder,
        budget: runtime.Budget,
        reason: str,
        amount: MinorMoney,
    ) -> None:
        _HANDLER_CALLS["root"] += 1
        shipped = cast(runtime.ApprovePurchaseOrder, self)
        runtime.ApprovePurchaseOrder.handler(  # pyright: ignore[reportCallIssue]
            shipped, ctx, order, budget, reason, amount
        )


@pytest.fixture
def handler_calls() -> dict[str, int]:
    """Reset the observation twin's counter for one case."""
    _HANDLER_CALLS["root"] = 0
    return _HANDLER_CALLS


def _counting_candidate() -> tuple[LinkedDeclarations, BoundAction]:
    graph = link(
        load(
            ModuleDeclarations(runtime.Procurement, (runtime.PurchaseOrder, CountingApprove)),
            ModuleDeclarations(runtime.Finance, (runtime.Budget, runtime.ReserveBudget)),
        )
    )
    return graph, bind_action(snapshot(graph), postgres_deployment(), APPROVE_KEY)


@dataclass(frozen=True, slots=True)
class Rig:
    case: Path
    reader: PostgresReadProvider
    writer: PostgresWriteProvider
    ledger: PostgresLedgerReader
    observer: PostgresObserver
    log: WriteStatementLog
    fault: CommitFault


def _rig(config: PostgresConfig, case_dir: Path, boundary: CommitBoundary) -> Rig:
    case = Path(case_dir.name)
    build_fixture(config, case)
    log = WriteStatementLog()
    fault = CommitFault(boundary, "controlled commit-boundary fault")
    return Rig(
        case=case,
        reader=PostgresReadProvider(config=config, case=case),
        writer=PostgresWriteProvider(
            config=config, case=case, statement_log=log, commit_probe=fault
        ),
        ledger=PostgresLedgerReader(config, case),
        observer=PostgresObserver(config, case),
        log=log,
        fault=fault,
    )


def _state(observer: PostgresObserver) -> tuple[tuple[object, ...], tuple[object, ...]]:
    def tenant_row(table: str, key: str) -> Mapping[str, object]:
        return next(
            row
            for row in observer.rows(table)
            if row.get("id") == key and row.get("tenant") == TENANT_A
        )

    order = tenant_row("purchase_orders", "PO-1")
    budget = tenant_row("budgets", "B-1")
    return (
        (order["status"], order["version"], order["approved_amount"]),
        (budget["reserved"], budget["version"]),
    )


def _parameters(rig: Rig) -> dict[str, object]:
    principal = alice()
    grants = grants_for(principal)
    order = find_orders(rig.reader, principal, grants).rows[0].as_ref()
    budget = find_budget(rig.reader, principal, grants).as_ref()
    return {"order": order, "budget": budget, "reason": "within budget", "amount": AMOUNT}


def _invoke(
    rig: Rig,
    *,
    parameters: Mapping[str, object],
    request_key: str,
    linked: LinkedDeclarations,
    bound: BoundAction,
) -> ActionResult:
    principal = alice()
    return invoke(
        linked=linked,
        action=APPROVE_KEY,
        bound=bound,
        provider=rig.writer,
        principal=principal,
        grants=grants_for(principal),
        parameters=parameters,
        request_key=request_key,
    )


def _order_write(*, version: int = 1) -> GuardedWrite:
    return GuardedWrite(
        ORDER_KEY.identity,
        "PO-1",
        version,
        (
            Assignment("status", "set", "APPROVED"),
            Assignment("approved_amount", "set", AMOUNT.minor),
        ),
        (Condition("status", "==", PENDING),),
        tenant=TENANT_A,
        scopes=(SCOPE_TEAM_1,),
    )


def _budget_write(*, version: int = 1) -> GuardedWrite:
    return GuardedWrite(
        BUDGET_KEY.identity,
        "B-1",
        version,
        (Assignment("reserved", "set", AMOUNT.minor),),
        (Condition("reserved", "==", 0),),
        tenant=TENANT_A,
        scopes=(SCOPE_TEAM_1,),
    )


def _entry(request_key: str) -> LedgerEntry:
    return LedgerEntry(
        RequestScope(TENANT_A, "alice", APPROVE_KEY.identity),
        request_key,
        "canonical-intent",
        f"execution-{request_key}",
        APPROVE_KEY.version,
        "COMMITTED",
        "stored-result",
    )


def _reconcile(rig: Rig, key: str, principal: Principal | None = None) -> ActionResult:
    return reconcile(
        provider=rig.ledger,
        principal=alice() if principal is None else principal,
        action=APPROVE_KEY,
        request_key=key,
    )


class StaleSnapshot:
    """A repeatable-read view fixed before the commit attempt."""

    def __init__(self, config: PostgresConfig, case: Path) -> None:
        raw = psycopg.connect(
            config.observer_dsn,
            row_factory=dict_row,  # pyright: ignore[reportArgumentType]
        )
        self._connection = cast(psycopg.Connection[DictRow], raw)
        self._connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        self._connection.execute(
            sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema_for(case, config)))
        )

    def order(self) -> tuple[str, int]:
        found = self._connection.execute(
            sql.SQL(
                "SELECT {status} AS status, {version} AS version FROM {table} "
                "WHERE {key} = %s AND {tenant} = %s"
            ).format(
                status=sql.Identifier(ORDER_FIELDS.physical("status")),
                version=sql.Identifier(ORDER_FIELDS.physical("version")),
                table=sql.Identifier(ORDER_FIELDS.table),
                key=sql.Identifier(ORDER_FIELDS.physical(ORDER_FIELDS.key_field)),
                tenant=sql.Identifier(ORDER_FIELDS.physical(ORDER_FIELDS.tenant_field)),
            ),
            ("PO-1", TENANT_A),
        ).fetchone()
        assert found is not None
        return str(found["status"]), int(found["version"])

    def close(self) -> None:
        self._connection.rollback()
        self._connection.close()


@contextmanager
def _stale_snapshot(config: PostgresConfig, case: Path) -> Generator[StaleSnapshot]:
    view = StaleSnapshot(config, case)
    try:
        yield view
    finally:
        view.close()


def test_lost_acknowledgement_is_unknown_and_reconciles_to_durable_commit(
    config: PostgresConfig, tmp_path: Path, handler_calls: dict[str, int]
) -> None:
    rig = _rig(config, tmp_path, "after_commit")
    graph, bound = _counting_candidate()
    key = "req-pg-ack-loss"
    result = _invoke(rig, parameters=_parameters(rig), request_key=key, linked=graph, bound=bound)

    assert rig.fault.fired == ["after_commit"]
    assert result.attempt.code == "UNKNOWN"
    assert result.attempt.reason is None
    assert result.execution is None
    assert result.writes == ()
    assert handler_calls["root"] == 1

    # The observer is on its own role/connection and sees the real COMMIT.
    assert _state(rig.observer) == (("APPROVED", 2, AMOUNT.minor), (AMOUNT.minor, 2))
    assert rig.observer.count("request_ledger") == 1
    stored = rig.observer.row("request_ledger", key)
    assert stored is not None
    assert str(stored["status"]) == "COMMITTED"
    execution_id = str(stored["execution_id"])

    reconciled = _reconcile(rig, key)
    assert reconciled.attempt.code == "COMMITTED"
    assert reconciled.execution is not None
    assert reconciled.execution.execution_id == execution_id
    assert handler_calls["root"] == 1  # reconcile never replays the handler


def test_pre_commit_fault_is_a_definite_no_commit(
    config: PostgresConfig, tmp_path: Path, handler_calls: dict[str, int]
) -> None:
    rig = _rig(config, tmp_path, "before_commit")
    before = _state(rig.observer)
    graph, bound = _counting_candidate()
    key = "req-pg-pre-commit"
    result = _invoke(rig, parameters=_parameters(rig), request_key=key, linked=graph, bound=bound)

    assert rig.fault.fired == ["before_commit"]
    assert result.attempt.code == "UNKNOWN"
    assert result.attempt.reason == "NOT_COMMITTED"
    assert result.execution is None
    assert handler_calls["root"] == 1
    assert _state(rig.observer) == before
    assert rig.observer.count("request_ledger") == 0
    assert _reconcile(rig, key).attempt.code == "UNKNOWN"


def test_commit_error_classes_distinguish_the_two_boundaries(
    config: PostgresConfig, tmp_path: Path
) -> None:
    lost = _rig(config, tmp_path / "lost", "after_commit")
    plan = bound_postgres().session
    assert plan is not None
    unit = lost.writer.begin(plan)
    try:
        unit.apply(_order_write())
        unit.apply(_budget_write())
        unit.record(_entry("req-pg-direct-lost"))
        with pytest.raises(CommitOutcomeUnknown) as unknown:
            unit.commit()
    finally:
        unit.rollback()
        unit.close()
    assert isinstance(unknown.value.__cause__, InjectedAcknowledgementLoss)
    assert isinstance(unknown.value.__cause__, psycopg.Error)
    assert _state(lost.observer) == (("APPROVED", 2, AMOUNT.minor), (AMOUNT.minor, 2))

    pre = _rig(config, tmp_path / "pre", "before_commit")
    before = _state(pre.observer)
    plan = bound_postgres().session
    assert plan is not None
    unit = pre.writer.begin(plan)
    try:
        unit.apply(_order_write())
        unit.apply(_budget_write())
        unit.record(_entry("req-pg-direct-pre"))
        with pytest.raises(TransactionUnavailable) as unavailable:
            unit.commit()
    finally:
        unit.rollback()
        unit.close()
    assert not isinstance(unavailable.value, psycopg.Error)
    assert unavailable.value.__cause__ is None
    assert _state(pre.observer) == before
    assert pre.observer.count("request_ledger") == 0


def test_stale_absence_does_not_justify_a_retry(
    config: PostgresConfig, tmp_path: Path, handler_calls: dict[str, int]
) -> None:
    rig = _rig(config, tmp_path, "after_commit")
    graph, bound = _counting_candidate()
    key = "req-pg-stale-view"
    with _stale_snapshot(config, rig.case) as view:
        before = view.order()
        assert before == (PENDING, 1)
        result = _invoke(
            rig, parameters=_parameters(rig), request_key=key, linked=graph, bound=bound
        )
        assert result.attempt.code == "UNKNOWN"
        assert view.order() == before  # this view cannot see the committed row

        # The decision comes from reconciliation, not from that empty view.
        assert _state(rig.observer) == (("APPROVED", 2, AMOUNT.minor), (AMOUNT.minor, 2))
        assert _reconcile(rig, key).attempt.code == "COMMITTED"
        assert handler_calls["root"] == 1


def test_reconcile_uses_original_key_and_read_authority(
    config: PostgresConfig, tmp_path: Path, handler_calls: dict[str, int]
) -> None:
    rig = _rig(config, tmp_path, "after_commit")
    graph, bound = _counting_candidate()
    key = "req-pg-authority"
    result = _invoke(rig, parameters=_parameters(rig), request_key=key, linked=graph, bound=bound)
    assert result.attempt.code == "UNKNOWN"

    assert _reconcile(rig, key, bob()).attempt.code == "DENIED"
    assert _reconcile(rig, "req-pg-other").attempt.code == "UNKNOWN"
    foreign = Principal("foreign-reader", TENANT_B, frozenset({EXECUTION_READ_PERMISSION}))
    assert _reconcile(rig, key, foreign).attempt.code == "UNKNOWN"
    assert rig.ledger.lookup(RequestScope(TENANT_A, "alice", APPROVE_KEY.identity), key) is not None
    assert rig.ledger.lookup(RequestScope(TENANT_B, "alice", APPROVE_KEY.identity), key) is None
    assert handler_calls["root"] == 1


def test_environment_record_names_boundary_not_failover(config: PostgresConfig) -> None:
    facts = server_record(config)
    assert set(facts) >= {"python", "os", "driver", "server", "isolation", "schema_prefix"}
    assert facts["isolation"] == "read committed"
    assert config.writer_dsn not in repr(facts)
