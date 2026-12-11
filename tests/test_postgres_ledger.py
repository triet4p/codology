"""PostgreSQL request-ledger and replay evidence on an isolated server.

The host supplies role-separated endpoints through environment variables. Each
case uses a fresh private schema and the independent observer role; no mock,
SQLite substitute or skipped case stands in for the server. Outbox, ambiguous
commit, approval and host-policy cases belong to later conformance work.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from codology import BoundAction, ModuleDeclarations, bind_action, link, load, snapshot
from codology.actions.engine import ActionResult, HandlerCtx, invoke, reconcile
from codology.actions.ledger import (
    EXECUTION_READ_PERMISSION,
    DuplicateRequest,
    LedgerEntry,
    RequestScope,
)
from codology.actions.ports import Assignment, Condition, GuardedWrite, TransactionUnavailable
from codology.actions.uow import commit_guarded_writes
from codology.declarations import Action, CommitRequirement, ObjectRef
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey
from codology.money import MinorMoney
from codology.read.query import Principal, ReadGrant
from conformance.fixtures import AMOUNT, PENDING, SCOPE_TEAM_1, TENANT_A, TENANT_B
from conformance.guarded_writes import WriteStatementLog
from conformance.postgres import (
    PostgresConfig,
    PostgresObserver,
    PostgresReadProvider,
    build_fixture,
    load_config,
)
from conformance.postgres_unit import (
    PostgresLedgerReader,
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
)
from examples.procurement_finance import runtime


@pytest.fixture(scope="module")
def config() -> PostgresConfig:
    return load_config()


_HANDLER_CALLS = {"root": 0}


class CountingApprove(Action):
    """Observation twin: same contract and handler, plus a run counter."""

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


def _rig(config: PostgresConfig, tmp_path: Path, *, log: WriteStatementLog | None = None) -> Rig:
    case = Path(tmp_path.name)
    build_fixture(config, case)
    selected = log if log is not None else WriteStatementLog()
    return Rig(
        case=case,
        reader=PostgresReadProvider(config=config, case=case),
        writer=PostgresWriteProvider(config=config, case=case, statement_log=selected),
        ledger=PostgresLedgerReader(config, case),
        observer=PostgresObserver(config, case),
        log=selected,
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


def _plan() -> object:
    plan = bound_postgres().session
    assert plan is not None
    return plan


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
    principal: Principal | None = None,
    grants: Mapping[DefinitionKey, ReadGrant] | None = None,
    request_key: str | None = None,
    intent_fingerprint: str | None = None,
    linked: LinkedDeclarations | None = None,
    bound: BoundAction | None = None,
) -> ActionResult:
    selected = alice() if principal is None else principal
    selected_grants = grants_for(selected) if grants is None else grants
    return invoke(
        linked=linked_graph() if linked is None else linked,
        action=APPROVE_KEY,
        bound=bound_postgres() if bound is None else bound,
        provider=rig.writer,
        principal=selected,
        grants=selected_grants,
        parameters=parameters,
        request_key=request_key,
        intent_fingerprint=intent_fingerprint,
    )


def _order_write(*, key: str = "PO-1", version: int = 1) -> GuardedWrite:
    return GuardedWrite(
        ORDER_KEY.identity,
        key,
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


def _entry(request_key: str, *, payload: str = "stored-result") -> LedgerEntry:
    return LedgerEntry(
        RequestScope(TENANT_A, "alice", APPROVE_KEY.identity),
        request_key,
        "canonical-intent",
        f"execution-{request_key}",
        APPROVE_KEY.version,
        "COMMITTED",
        payload,
    )


def test_scoped_ledger_is_committed_with_business_writes(
    config: PostgresConfig, tmp_path: Path
) -> None:
    log = WriteStatementLog()
    rig = _rig(config, tmp_path, log=log)
    before = _state(rig.observer)

    result = _invoke(rig, parameters=_parameters(rig), request_key="req-pg-commit")

    assert result.attempt.code == "COMMITTED"
    assert result.execution is not None and result.execution.deduplicated is False
    assert len(result.writes) == 2
    assert {item.transaction for item in result.writes} == set(rig.writer.transactions)
    transaction = result.writes[0].transaction
    assert transaction.isdecimal()
    assert len(rig.writer.ledger_claims) == 1
    assert rig.writer.ledger_claims[0] == (
        TENANT_A,
        "alice",
        APPROVE_KEY.identity,
        "req-pg-commit",
        transaction,
    )
    assert len(log.updates) == 2
    assert rig.observer.count("request_ledger") == 1
    row = rig.observer.row("request_ledger", "req-pg-commit")
    assert row is not None
    assert (row["tenant"], row["principal"], row["action"]) == (
        TENANT_A,
        "alice",
        APPROVE_KEY.identity,
    )
    assert row["status"] == "COMMITTED"
    assert row["execution_id"] == result.execution.execution_id
    assert row["action_version"] == APPROVE_KEY.version
    assert row["intent_fingerprint"] == result.attempt.intent_fingerprint
    payload = str(row["payload"])
    assert payload and payload == payload.strip()
    assert before == ((PENDING, 1, None), (0, 1))
    assert _state(rig.observer) == (("APPROVED", 2, AMOUNT.minor), (AMOUNT.minor, 2))


def test_replay_returns_stored_result_without_running_handlers_again(
    config: PostgresConfig, tmp_path: Path, handler_calls: dict[str, int]
) -> None:
    log = WriteStatementLog()
    rig = _rig(config, tmp_path, log=log)
    watched, watched_bound = _counting_candidate()
    parameters = _parameters(rig)

    first = _invoke(
        rig, parameters=parameters, request_key="req-pg-replay", linked=watched, bound=watched_bound
    )
    assert first.attempt.code == "COMMITTED"
    assert handler_calls == {"root": 1}
    statements = len(log.updates)
    committed = _state(rig.observer)

    replayed = _invoke(
        rig, parameters=parameters, request_key="req-pg-replay", linked=watched, bound=watched_bound
    )

    assert replayed.attempt.code == "COMMITTED"
    assert replayed.execution is not None and first.execution is not None
    assert replayed.execution.deduplicated is True
    assert replayed.execution.execution_id == first.execution.execution_id
    assert replayed.writes == ()
    assert handler_calls == {"root": 1}
    assert len(log.updates) == statements
    assert _state(rig.observer) == committed
    assert rig.observer.count("request_ledger") == 1


def test_conflicting_intent_and_fingerprint_are_key_misuse(
    config: PostgresConfig, tmp_path: Path, handler_calls: dict[str, int]
) -> None:
    rig = _rig(config, tmp_path)
    watched, watched_bound = _counting_candidate()
    parameters = _parameters(rig)
    first = _invoke(
        rig, parameters=parameters, request_key="req-pg-intent", linked=watched, bound=watched_bound
    )
    assert first.attempt.code == "COMMITTED"

    changed = dict(parameters)
    changed["reason"] = "a different reason"
    conflict = _invoke(
        rig,
        parameters=changed,
        request_key="req-pg-intent",
        linked=watched,
        bound=watched_bound,
    )
    assert conflict.attempt.code == "DENIED"
    assert conflict.attempt.reason == "KEY_MISUSE"
    assert conflict.execution is None

    mismatch = _invoke(
        rig,
        parameters=parameters,
        request_key="req-pg-unclaimed",
        intent_fingerprint="not-the-canonical-intent",
        linked=watched,
        bound=watched_bound,
    )
    assert mismatch.attempt.code == "DENIED"
    assert mismatch.attempt.reason == "KEY_MISUSE"

    assert handler_calls == {"root": 1}
    assert rig.observer.count("request_ledger") == 1
    assert _state(rig.observer) == (("APPROVED", 2, AMOUNT.minor), (AMOUNT.minor, 2))


def test_other_scope_and_action_cannot_read_the_stored_result(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    result = _invoke(rig, parameters=_parameters(rig), request_key="req-pg-scope")
    assert result.attempt.code == "COMMITTED" and result.execution is not None

    own = reconcile(
        provider=rig.ledger,
        principal=alice(),
        action=APPROVE_KEY,
        request_key="req-pg-scope",
    )
    assert own.attempt.code == "COMMITTED" and own.execution is not None
    assert own.execution.execution_id == result.execution.execution_id
    assert own.execution.deduplicated is True

    other_tenant = Principal("alice", TENANT_B, frozenset({EXECUTION_READ_PERMISSION}))
    other_requester = Principal("bob", TENANT_A, frozenset({EXECUTION_READ_PERMISSION}))
    other_action = DefinitionKey("finance.reserve_budget", "1.0.0")
    for principal, action in (
        (other_tenant, APPROVE_KEY),
        (other_requester, APPROVE_KEY),
        (alice(), other_action),
    ):
        hidden = reconcile(
            provider=rig.ledger,
            principal=principal,
            action=action,
            request_key="req-pg-scope",
        )
        assert hidden.attempt.code == "UNKNOWN"
        assert hidden.execution is None

    unit = rig.writer.begin(_plan())  # type: ignore[arg-type]
    try:
        assert (
            unit.lookup(RequestScope(TENANT_B, "alice", APPROVE_KEY.identity), "req-pg-scope")
            is None
        )
        assert (
            unit.lookup(RequestScope(TENANT_A, "bob", APPROVE_KEY.identity), "req-pg-scope") is None
        )
        assert (
            unit.lookup(RequestScope(TENANT_A, "alice", other_action.identity), "req-pg-scope")
            is None
        )
        found = unit.lookup(RequestScope(TENANT_A, "alice", APPROVE_KEY.identity), "req-pg-scope")
        assert found is not None and found.execution_id == result.execution.execution_id
    finally:
        unit.rollback()
        unit.close()


def test_contending_ledger_claim_rolls_back_the_losing_unit(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    entry = _entry("req-pg-race")
    holder = rig.writer.begin(_plan())  # type: ignore[arg-type]
    contender = PostgresWriteProvider(config=config, case=rig.case).begin(_plan())  # type: ignore[arg-type]
    ready = threading.Event()
    outcome: dict[str, object] = {}

    def claim() -> None:
        try:
            contender.apply(_order_write(key="PO-2"))
            ready.set()
            contender.record(entry)
            contender.commit()
            outcome["code"] = "committed"
        except BaseException as exc:
            outcome["error"] = exc
            contender.rollback()
        finally:
            contender.close()

    holder.apply(_order_write())
    holder.record(entry)
    thread = threading.Thread(target=claim)
    thread.start()
    assert ready.wait(timeout=10)
    holder.commit()
    holder.close()
    thread.join(timeout=15)
    assert not thread.is_alive()

    assert isinstance(outcome.get("error"), DuplicateRequest)
    assert rig.observer.count("request_ledger") == 1
    assert rig.observer.count("purchase_orders") == 5
    orders = rig.observer.rows("purchase_orders")
    first = next(row for row in orders if row["id"] == "PO-1" and row["tenant"] == TENANT_A)
    second = next(row for row in orders if row["id"] == "PO-2" and row["tenant"] == TENANT_A)
    assert (first["status"], first["version"]) == ("APPROVED", 2)
    assert (second["status"], second["version"]) == (PENDING, 1)


def test_failed_record_after_business_write_rolls_back_the_unit(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    before = _state(rig.observer)

    with pytest.raises(TransactionUnavailable):
        commit_guarded_writes(
            rig.writer,
            _plan(),  # type: ignore[arg-type]
            (_order_write(), _budget_write()),
            entry=_entry("req-pg-fail", payload="invalid\x00payload"),
        )

    assert rig.writer.transactions != []
    assert rig.writer.ledger_claims == []
    assert rig.observer.count("request_ledger") == 0
    assert rig.observer.count("purchase_orders") == 5
    assert _state(rig.observer) == before


def test_environment_record_stays_non_secret(config: PostgresConfig, tmp_path: Path) -> None:
    facts = environment(config, Path(tmp_path.name + "-ledger-env"))

    assert facts.ddl_sha256 and facts.seed_sha256
    assert facts.isolation == "read committed"
    assert facts.writer_read_only == "off"
    assert facts.reader_read_only == "on"
    assert facts.autocommit == "off"
