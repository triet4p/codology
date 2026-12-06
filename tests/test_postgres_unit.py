"""Physical PostgreSQL unit-of-work evidence on an isolated server.

The host supplies role-separated endpoints through environment variables. Every
case uses a fresh private schema and an independent observer connection; no
mock, SQLite substitute or skipped case stands in for the server. Ledger,
outbox, replay and decision cases belong to later conformance work.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from codology.actions.binding import (
    BoundAction,
    Capability,
    Deployment,
    Enlistment,
    InconsistentSession,
    MissingCapability,
    NoSharedTransaction,
    Provider,
    SessionPlan,
    bind_action,
)
from codology.actions.engine import ActionResult, invoke
from codology.actions.ports import (
    Assignment,
    Condition,
    GuardedWrite,
    SessionMismatch,
    StalePlan,
    TransactionUnavailable,
)
from codology.actions.uow import commit_guarded_writes
from conformance.fixtures import AMOUNT, PENDING, SCOPE_TEAM_1, TENANT_A, TENANT_B
from conformance.guarded_writes import WriteStatementLog
from conformance.postgres import (
    PostgresConfig,
    PostgresObserver,
    PostgresReadProvider,
    build_fixture,
    load_config,
    server_record,
)
from conformance.postgres_unit import (
    SESSION,
    PostgresWriteProvider,
    bound_postgres,
    environment,
    postgres_deployment,
)
from examples.atomic_approval.consumer import find_budget, find_orders
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    BUDGET_KEY,
    ORDER_KEY,
    alice,
    grants_for,
    linked_graph,
    published_snapshot,
)

ATOMIC = frozenset({Capability.ATOMIC_TRANSACTION})


@pytest.fixture(scope="module")
def config() -> PostgresConfig:
    return load_config()


@dataclass(frozen=True, slots=True)
class Rig:
    case: Path
    reader: PostgresReadProvider
    writer: PostgresWriteProvider
    observer: PostgresObserver
    log: WriteStatementLog


def _rig(
    config: PostgresConfig,
    tmp_path: Path,
    *,
    session: str = SESSION,
    log: WriteStatementLog | None = None,
    write_config: PostgresConfig | None = None,
) -> Rig:
    case = Path(tmp_path.name)
    build_fixture(config, case)
    selected = log if log is not None else WriteStatementLog()
    return Rig(
        case=case,
        reader=PostgresReadProvider(config=config, case=case),
        writer=PostgresWriteProvider(
            config=write_config if write_config is not None else config,
            case=case,
            session=session,
            statement_log=selected,
        ),
        observer=PostgresObserver(config, case),
        log=selected,
    )


def _state(observer: PostgresObserver) -> tuple[tuple[object, ...], tuple[object, ...]]:
    def tenant_row(table: str, key: str) -> Mapping[str, object]:
        found = next(
            row
            for row in observer.rows(table)
            if row.get("id") == key and row.get("tenant") == TENANT_A
        )
        return found

    order = tenant_row("purchase_orders", "PO-1")
    budget = tenant_row("budgets", "B-1")
    return (
        (order["status"], order["version"], order["approved_amount"]),
        (budget["reserved"], budget["version"]),
    )


def _plan(bound: BoundAction | None = None) -> SessionPlan:
    selected = bound if bound is not None else bound_postgres()
    assert selected.session is not None
    return selected.session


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


def _budget_write(*, version: int = 1, reserved: int = AMOUNT.minor) -> GuardedWrite:
    return GuardedWrite(
        BUDGET_KEY.identity,
        "B-1",
        version,
        (Assignment("reserved", "set", reserved),),
        (Condition("reserved", "==", 0),),
        tenant=TENANT_A,
        scopes=(SCOPE_TEAM_1,),
    )


def _invoke(
    rig: Rig, *, reason: str = "within budget", bound: BoundAction | None = None
) -> ActionResult:
    principal = alice()
    grants = grants_for(principal)
    order = find_orders(rig.reader, principal, grants).rows[0].as_ref()
    budget = find_budget(rig.reader, principal, grants).as_ref()
    return invoke(
        linked=linked_graph(),
        action=APPROVE_KEY,
        bound=bound_postgres() if bound is None else bound,
        provider=rig.writer,
        principal=principal,
        grants=grants,
        parameters={
            "order": order,
            "budget": budget,
            "reason": reason,
            "amount": AMOUNT,
        },
        request_key=None,
    )


def test_invoke_commits_both_modules_on_one_physical_transaction(
    config: PostgresConfig, tmp_path: Path
) -> None:
    log = WriteStatementLog()
    rig = _rig(config, tmp_path, log=log)
    before = _state(rig.observer)

    result = _invoke(rig)

    assert result.attempt.code == "COMMITTED"
    assert len(result.writes) == 2
    transactions = {item.transaction for item in result.writes}
    assert len(transactions) == 1
    assert transactions == set(rig.writer.transactions)
    transaction = next(iter(transactions))
    assert transaction.isdecimal()
    assert all(item.rowcount == 1 for item in result.writes)

    statements = log.updates
    assert len(statements) == 2
    assert {item.transaction for item in statements} == transactions
    assert {item.resource for item in statements} == {ORDER_KEY.identity, BUDGET_KEY.identity}
    for statement in statements:
        assert '"rev" = "rev" + 1' in statement.statement
        assert '"tenant_id" = %s' in statement.statement
        assert '"scope_id" IN (%s)' in statement.statement
        assert TENANT_A in statement.parameters
        assert SCOPE_TEAM_1 in statement.parameters
        assert TENANT_B not in statement.parameters
    orders = next(item for item in statements if item.resource == ORDER_KEY.identity)
    assert '"po_key" = %s' in orders.statement
    assert '"po_status" = %s' in orders.statement
    budgets = next(item for item in statements if item.resource == BUDGET_KEY.identity)
    assert '"budget_key" = %s' in budgets.statement
    assert '"reserved_minor" = %s' in budgets.statement

    assert _state(rig.observer) == (
        ("APPROVED", 2, AMOUNT.minor),
        (AMOUNT.minor, 2),
    )
    assert before == ((PENDING, 1, None), (0, 1))
    assert rig.observer.count("request_ledger") == 0
    assert rig.observer.count("purchase_orders") == 5
    assert rig.observer.count("budgets") == 4
    record = server_record(config)
    assert "PostgreSQL 16" in record["server"]
    assert record["driver"].startswith("3.")


def test_transaction_id_is_observed_on_the_executing_connection(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    before = _state(rig.observer)
    unit = rig.writer.begin(_plan())

    observed = unit.observe_transaction()
    assert observed.isdecimal()
    assert observed == unit.transaction
    applied = unit.apply(_order_write())

    assert applied.rowcount == 1
    assert applied.transaction == observed
    unit.rollback()
    unit.close()
    assert _state(rig.observer) == before
    with pytest.raises(RuntimeError):
        unit.apply(_order_write())


def test_contending_writer_cannot_overwrite_stale_state(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    unit = rig.writer.begin(_plan())
    unit.apply(_order_write())

    with psycopg.connect(config.writer_dsn, autocommit=True) as contender:
        contender.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(rig.writer.schema))
        )
        changed = contender.execute(
            sql.SQL(
                "UPDATE budget_doc SET reserved_minor = %s, rev = %s "
                "WHERE budget_key = %s AND tenant_id = %s AND scope_id = %s AND rev = %s"
            ),
            (500, 2, "B-1", TENANT_A, SCOPE_TEAM_1, 1),
        )
    assert changed.rowcount == 1

    with pytest.raises(StalePlan) as stale:
        unit.apply(_budget_write())
    assert stale.value.rowcount == 0
    unit.rollback()
    unit.close()

    assert rig.observer.row("purchase_orders", "PO-1") is not None
    assert _state(rig.observer) == ((PENDING, 1, None), (500, 2))
    assert rig.observer.count("request_ledger") == 0


def test_failure_after_first_write_rolls_back_the_whole_unit(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    before = _state(rig.observer)

    with pytest.raises(StalePlan):
        commit_guarded_writes(
            rig.writer,
            _plan(),
            (_order_write(), _budget_write(version=9)),
        )

    assert len(rig.writer.transactions) == 1
    assert _state(rig.observer) == before
    assert rig.observer.count("request_ledger") == 0
    assert rig.observer.count("purchase_orders") == 5


def test_business_rejection_commits_no_write(config: PostgresConfig, tmp_path: Path) -> None:
    log = WriteStatementLog()
    rig = _rig(config, tmp_path, log=log)
    before = _state(rig.observer)

    result = _invoke(rig, reason="   ")

    assert result.attempt.code == "REJECTED"
    assert result.writes == ()
    assert log.updates == ()
    assert rig.writer.transactions == []
    assert _state(rig.observer) == before
    assert rig.observer.count("request_ledger") == 0


def test_capability_split_and_duplicate_session_refuse_before_handler(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    before = _state(rig.observer)
    published = published_snapshot()

    with pytest.raises(MissingCapability):
        bind_action(published, postgres_deployment(capabilities=frozenset()), APPROVE_KEY)

    with pytest.raises(NoSharedTransaction):
        bind_action(
            published,
            Deployment(
                providers=(
                    Provider("one", "postgresql", ATOMIC),
                    Provider("two", "postgresql", ATOMIC),
                ),
                enlistments=(
                    Enlistment(ORDER_KEY.identity, "one", "session-a"),
                    Enlistment(BUDGET_KEY.identity, "two", "session-b"),
                ),
            ),
            APPROVE_KEY,
        )

    with pytest.raises(InconsistentSession):
        bind_action(
            published,
            Deployment(
                providers=(
                    Provider("one", "postgresql", ATOMIC),
                    Provider("two", "postgresql", ATOMIC),
                ),
                enlistments=(
                    Enlistment(ORDER_KEY.identity, "one", "shared"),
                    Enlistment(BUDGET_KEY.identity, "two", "shared"),
                ),
            ),
            APPROVE_KEY,
        )

    assert log_updates(rig) == ()
    assert _state(rig.observer) == before


def test_wrong_session_plan_is_refused_before_a_write(
    config: PostgresConfig, tmp_path: Path
) -> None:
    log = WriteStatementLog()
    rig = _rig(config, tmp_path, log=log)
    before = _state(rig.observer)
    wrong = bind_action(
        published_snapshot(), postgres_deployment(session="postgres:other"), APPROVE_KEY
    )

    with pytest.raises(SessionMismatch):
        rig.writer.begin(_plan(wrong))
    result = _invoke(rig, bound=wrong)

    assert result.attempt.code == "UNKNOWN"
    assert result.writes == ()
    assert log.updates == ()
    assert rig.writer.transactions == []
    assert _state(rig.observer) == before


def test_read_only_session_is_refused_when_the_unit_opens(
    config: PostgresConfig, tmp_path: Path
) -> None:
    log = WriteStatementLog()
    readonly = replace(config, writer_dsn=config.reader_dsn)
    rig = _rig(config, tmp_path, log=log, write_config=readonly)
    before = _state(rig.observer)

    with pytest.raises(TransactionUnavailable):
        rig.writer.begin(_plan())

    assert log.updates == ()
    assert rig.writer.transactions == []
    assert _state(rig.observer) == before


def test_environment_record_contains_only_non_secret_facts(
    config: PostgresConfig, tmp_path: Path
) -> None:
    facts = environment(config, Path(tmp_path.name + "-env"))

    assert facts.ddl_sha256 and facts.seed_sha256
    assert facts.isolation == "read committed"
    assert facts.writer_read_only == "off"
    assert facts.reader_read_only == "on"
    assert facts.autocommit == "off"


def log_updates(rig: Rig) -> tuple[object, ...]:
    return rig.log.updates
