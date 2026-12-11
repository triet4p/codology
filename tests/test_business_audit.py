"""Focused checks for business audit recording at trusted decision boundaries.

Every expectation is observed through a fresh SQLite connection against the
business database — audit rows, ledger rows and business rows — never
through the recording code under test.
"""

from __future__ import annotations

import decimal
import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import fields
from pathlib import Path
from typing import cast

import pytest

from codology import DefinitionKey, Principal
from codology.actions.audit import (
    AuditChange,
    AuditFact,
    new_audit_fact,
    record_attempt_fact,
    record_resolution_fact,
)
from codology.actions.binding import SessionPlan
from codology.actions.engine import ActionResult
from codology.actions.ledger import LedgerUnitOfWork
from codology.actions.outbox import EffectEnvelope, OutboxUnitOfWork
from codology.actions.ports import (
    ApplyResult,
    CommitOutcomeUnknown,
    FreshnessGuard,
    GuardCheckingUnitOfWork,
    GuardedWrite,
    UnitOfWork,
)
from codology.adapters.sqlite.audit import SqliteAuditRecorder, recorder_for_provider
from codology.adapters.sqlite.provider import SQLiteProvider, SQLiteUnitOfWork
from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.read.function_call import FunctionCallDenied, call_function
from codology.host.records import RECORD_TOOL_NAME
from codology.host.rpc import HostToolCall
from codology.money import MinorMoney
from codology.read.query import VersionedRef
from examples.atomic_approval import consumer as atomic_consumer
from examples.atomic_approval.database import build_database
from examples.atomic_approval.wiring import (
    APPROVE_KEY as ATOMIC_APPROVE_KEY,
)
from examples.atomic_approval.wiring import (
    SESSION as ATOMIC_SESSION,
)
from examples.atomic_approval.wiring import (
    alice,
    bound_approval,
    grants_for,
    linked_graph,
    sqlite_provider,
)
from examples.conditional_approval import consumer as conditional_consumer
from examples.conditional_approval import declarations as conditional_d
from examples.conditional_approval import wiring as conditional_wiring
from examples.conditional_approval.host_acceptance_support import (
    REQUESTER as CONDITIONAL_REQUESTER,
)
from examples.conditional_approval.host_acceptance_support import (
    SCOPE as CONDITIONAL_SCOPE,
)
from examples.conditional_approval.host_acceptance_support import (
    TENANT as CONDITIONAL_TENANT,
)
from examples.conditional_approval.host_acceptance_support import (
    handle_keys,
    make_fixture,
    make_requester,
)
from examples.governed_read import model as governed_model
from examples.governed_read import wiring as governed_wiring
from examples.governed_read.consumer import run as governed_run
from examples.governed_read.mapping import TENANT as GOVERNED_TENANT
from examples.procurement_finance import runtime as procurement_runtime

_FACT_COLUMNS = (
    "event_id, occurred_at, actor_ref, tenant_id, scopes_json, operation_kind, "
    "definition_identity, definition_version, decision_class, outcome_class, "
    "policy_revision, correlation_id, changes_json, supersedes_event_id"
)


def _facts(database: Path) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as connection:
        return list(
            connection.execute(f"SELECT {_FACT_COLUMNS} FROM business_audit ORDER BY rowid")
        )


def _rows(
    database: Path, statement: str, values: tuple[object, ...] = ()
) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as connection:
        return list(connection.execute(statement, values).fetchall())


def _atomic_refs(
    provider: SQLiteProvider, principal: Principal
) -> tuple[VersionedRef[object], VersionedRef[object], VersionedRef[object]]:
    grants = grants_for(principal)
    order = next(
        row
        for row in atomic_consumer.find_orders(provider, principal, grants).rows
        if row.key == "PO-1"
    )
    budget = atomic_consumer.find_budget(provider, principal, grants, "B-1")
    limit = atomic_consumer.find_budget_limit(provider, principal, grants, "B-1")
    return order.as_ref(), budget.as_ref(), limit.as_ref()


def _atomic_approve(
    provider: SQLiteProvider,
    principal: Principal,
    request_key: str = "audit-fast-1",
    refs: tuple[VersionedRef[object], VersionedRef[object], VersionedRef[object]] | None = None,
) -> ActionResult:
    order, budget, limit = refs if refs is not None else _atomic_refs(provider, principal)
    return atomic_consumer.approve(
        provider=provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants_for(principal),
        order=cast(VersionedRef[procurement_runtime.PurchaseOrder], order),
        budget=cast(VersionedRef[procurement_runtime.Budget], budget),
        limit=cast(VersionedRef[procurement_runtime.BudgetLimit], limit),
        reason="approved after budget check",
        amount=MinorMoney.from_decimal(decimal.Decimal("40000"), "USD"),
        request_key=request_key,
    )


def test_fast_approve_records_one_committed_fact_and_replay_adds_none(tmp_path: Path) -> None:
    path = build_database(tmp_path / "approval.sqlite3")
    provider = sqlite_provider(path)
    principal = alice()

    refs = _atomic_refs(provider, principal)
    result = _atomic_approve(provider, principal, refs=refs)

    assert result.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    assert result.execution is not None  # type: ignore[attr-defined]
    facts = _facts(path)
    committed = [row for row in facts if row[9] == "COMMITTED"]
    assert len(committed) == 1
    fact = committed[0]
    assert fact[2] == principal.identity
    assert fact[3] == principal.tenant
    assert fact[5] == "action_invoke"
    assert (fact[6], fact[7]) == (ATOMIC_APPROVE_KEY.identity, ATOMIC_APPROVE_KEY.version)
    assert fact[8] == "ALLOW"
    assert fact[11] == result.execution.execution_id  # type: ignore[attr-defined]
    change_keys = {tuple(change[:2]) for change in json.loads(str(fact[12]))}
    assert change_keys == {
        (procurement_runtime.PurchaseOrder.identity, "PO-1"),
        (procurement_runtime.Budget.identity, "B-1"),
    }
    # Independent observer: ledger and business rows carry the same execution.
    ledger = _rows(path, "SELECT execution_id, status FROM request_ledger")
    assert ledger == [(result.execution.execution_id, "COMMITTED")]  # type: ignore[attr-defined]
    assert _rows(path, "SELECT status, version FROM purchase_orders WHERE id = 'PO-1'") == [
        ("APPROVED", 2)
    ]

    replayed = _atomic_approve(provider, principal, refs=refs)
    assert replayed.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    assert replayed.execution.deduplicated is True  # type: ignore[attr-defined]
    assert [row for row in _facts(path) if row[9] == "COMMITTED"] == committed


class _NoAuditUnit:
    """A real unit without the audit port, modeling an unwired provider."""

    def __init__(self, inner: UnitOfWork) -> None:
        self._inner = inner

    @property
    def transaction(self) -> str:
        return self._inner.transaction

    def apply(self, write: GuardedWrite) -> ApplyResult:
        return self._inner.apply(write)

    def lookup(self, scope: object, request_key: str) -> object:
        return cast(LedgerUnitOfWork, self._inner).lookup(scope, request_key)  # type: ignore[arg-type]

    def record(self, entry: object) -> None:
        cast(LedgerUnitOfWork, self._inner).record(entry)  # type: ignore[arg-type]

    def check_guard(self, guard: FreshnessGuard) -> None:
        cast(GuardCheckingUnitOfWork, self._inner).check_guard(guard)

    def record_effect(self, envelope: EffectEnvelope) -> bool:
        return cast(OutboxUnitOfWork, self._inner).record_effect(envelope)

    def commit(self) -> None:
        self._inner.commit()

    def rollback(self) -> None:
        self._inner.rollback()

    def close(self) -> None:
        self._inner.close()


class _NoAuditProvider(SQLiteProvider):
    def begin(self, plan: SessionPlan) -> UnitOfWork:
        return _NoAuditUnit(super().begin(plan))


def test_missing_audit_port_fails_closed_without_business_writes(tmp_path: Path) -> None:
    path = build_database(tmp_path / "approval.sqlite3")
    provider = sqlite_provider(path)
    principal = alice()
    order, budget, limit = _atomic_refs(provider, principal)
    no_audit = _NoAuditProvider(path, ATOMIC_SESSION, tuple(provider.resources.values()))

    result = atomic_consumer.approve(
        provider=no_audit,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants_for(principal),
        order=cast(VersionedRef[procurement_runtime.PurchaseOrder], order),
        budget=cast(VersionedRef[procurement_runtime.Budget], budget),
        limit=cast(VersionedRef[procurement_runtime.BudgetLimit], limit),
        reason="approved after budget check",
        amount=MinorMoney.from_decimal(decimal.Decimal("40000"), "USD"),
        request_key="audit-denied-1",
    )

    assert result.attempt.code == "DENIED"
    assert _rows(path, "SELECT status, version FROM purchase_orders WHERE id = 'PO-1'") == [
        ("PENDING_APPROVAL", 1)
    ]
    assert _rows(path, "SELECT count(*) FROM request_ledger") == [(0,)]
    facts = _facts(path)
    assert [row for row in facts if row[9] == "COMMITTED"] == []
    assert len([row for row in facts if row[8] == "DENIED" and row[9] == "DENIED"]) == 1


def _conditional_host(
    tmp_path: Path, name: str, amount: int
) -> tuple[Path, conditional_wiring.Host]:
    path = conditional_wiring.install(tmp_path / name, amount=amount)
    return path, conditional_wiring.open_host(path)


def _conditional_invoke(host: conditional_wiring.Host) -> ActionResult:
    order = conditional_consumer.typed_ref(
        host, conditional_wiring.ORDER_KEY, conditional_d.PurchaseOrder, "PO-1"
    )
    budget = conditional_consumer.typed_ref(
        host, conditional_wiring.BUDGET_KEY, conditional_d.Budget, "B-1"
    )
    return conditional_consumer.request_approval(
        host,
        order=cast(VersionedRef[conditional_d.PurchaseOrder], order),
        budget=cast(VersionedRef[conditional_d.Budget], budget),
        request_key=conditional_wiring.REQUEST_KEY,
        reason=conditional_wiring.REASON,
    )


def test_approval_chain_records_waiting_denied_decision_and_resume_facts(tmp_path: Path) -> None:
    path, host = _conditional_host(tmp_path, "chain.sqlite3", amount=120_000)

    waiting = _conditional_invoke(host)
    assert waiting.attempt.code == "AWAITING_APPROVAL"  # type: ignore[attr-defined]
    execution_id = waiting.execution.execution_id  # type: ignore[attr-defined]
    approval = waiting.execution.required_approval  # type: ignore[attr-defined]
    assert waiting.execution is not None and approval is not None
    assert _rows(path, "SELECT status, version FROM purchase_orders WHERE id = 'PO-1'") == [
        ("PENDING", 1)
    ]

    denied = conditional_consumer.decide(host, execution_id, approval, principal=host.requester)
    assert denied.attempt.code == "DENIED"
    assert _rows(
        path, "SELECT status FROM request_ledger WHERE execution_id = ?", (execution_id,)
    ) == [("AWAITING_APPROVAL",)]

    decided = conditional_consumer.decide(host, execution_id, approval)
    assert decided.attempt.code == "AWAITING_APPROVAL"
    assert decided.decision is not None
    assert decided.decision.authority_revision

    resumed = conditional_consumer.resume_execution(host, execution_id, approval.callback_key)
    assert resumed.attempt.code == "COMMITTED"
    assert _rows(path, "SELECT status, version FROM purchase_orders WHERE id = 'PO-1'") == [
        ("APPROVED", 2)
    ]

    facts = [row for row in _facts(path) if row[11] == execution_id]
    kinds = [(row[5], row[8], row[9]) for row in facts]
    assert kinds == [
        ("action_invoke", "ALLOW", "AWAITING_APPROVAL"),
        ("approval_decision", "DENIED", "DENIED"),
        ("approval_decision", "ALLOW", "AWAITING_APPROVAL"),
        ("action_resume", "ALLOW", "COMMITTED"),
    ]
    decision_fact = facts[2]
    assert decision_fact[10] == decided.decision.authority_revision
    resume_changes = {tuple(change[:2]) for change in json.loads(str(facts[3][12]))}
    assert resume_changes

    replayed = conditional_consumer.resume_execution(host, execution_id, approval.callback_key)
    assert replayed.attempt.code == "COMMITTED"
    assert [row for row in _facts(path) if row[11] == execution_id] == facts


class _AckLossUnit:
    """Commit for real, then lose the acknowledgement."""

    def __init__(self, inner: UnitOfWork) -> None:
        self._inner = inner

    @property
    def transaction(self) -> str:
        return self._inner.transaction

    def apply(self, write: GuardedWrite) -> ApplyResult:
        return self._inner.apply(write)

    def lookup(self, scope: object, request_key: str) -> object:
        return cast(LedgerUnitOfWork, self._inner).lookup(scope, request_key)  # type: ignore[arg-type]

    def record(self, entry: object) -> None:
        cast(LedgerUnitOfWork, self._inner).record(entry)  # type: ignore[arg-type]

    def check_guard(self, guard: FreshnessGuard) -> None:
        cast(GuardCheckingUnitOfWork, self._inner).check_guard(guard)

    def record_effect(self, envelope: EffectEnvelope) -> bool:
        return cast(OutboxUnitOfWork, self._inner).record_effect(envelope)

    def record_audit(self, fact: object) -> None:
        cast(SQLiteUnitOfWork, self._inner).record_audit(fact)  # type: ignore[arg-type]

    def commit(self) -> None:
        self._inner.commit()
        raise CommitOutcomeUnknown("the commit acknowledgement was lost")

    def rollback(self) -> None:
        self._inner.rollback()

    def close(self) -> None:
        self._inner.close()


class _AckLossProvider:
    def __init__(self, inner: object) -> None:
        self._inner = inner

    @property
    def resources(self) -> Mapping[str, object]:
        return self._inner.resources  # type: ignore[attr-defined]

    def resolve(self, ref: object, grant: object) -> object:
        return self._inner.resolve(ref, grant)  # type: ignore[attr-defined]

    def lookup(self, scope: object, request_key: str) -> object:
        return self._inner.lookup(scope, request_key)  # type: ignore[attr-defined]

    def fetch(self, request: object) -> object:
        return self._inner.fetch(request)  # type: ignore[attr-defined]

    def storage_binding(self, definition: object) -> object:
        return self._inner.storage_binding(definition)  # type: ignore[attr-defined]

    def begin(self, plan: object) -> _AckLossUnit:
        return _AckLossUnit(self._inner.begin(plan))  # type: ignore[attr-defined]

    def decision_unit(self) -> object:
        return self._inner.decision_unit()  # type: ignore[attr-defined]

    def find_execution(self, execution_id: str) -> object:
        return self._inner.find_execution(execution_id)  # type: ignore[attr-defined]

    def read_decision(self, callback_key: str) -> object:
        return self._inner.read_decision(callback_key)  # type: ignore[attr-defined]


def test_lost_commit_acknowledgement_is_unknown_not_committed_and_reconcile_dedups(
    tmp_path: Path,
) -> None:
    path, host = _conditional_host(tmp_path, "ack.sqlite3", amount=99_999)
    order = conditional_consumer.typed_ref(
        host, conditional_wiring.ORDER_KEY, conditional_d.PurchaseOrder, "PO-1"
    )
    budget = conditional_consumer.typed_ref(
        host, conditional_wiring.BUDGET_KEY, conditional_d.Budget, "B-1"
    )

    result = conditional_consumer.request_approval(
        host,
        order=cast(VersionedRef[conditional_d.PurchaseOrder], order),
        budget=cast(VersionedRef[conditional_d.Budget], budget),
        request_key=conditional_wiring.REQUEST_KEY,
        reason=conditional_wiring.REASON,
        provider=cast(object, _AckLossProvider(host.provider)),  # type: ignore[arg-type]
    )

    assert result.attempt.code == "UNKNOWN"
    assert result.execution is None
    # The commit was durable; the ledger proves it independently.
    assert _rows(path, "SELECT status, version FROM purchase_orders WHERE id = 'PO-1'") == [
        ("APPROVED", 2)
    ]
    ledger = _rows(path, "SELECT execution_id, status FROM request_ledger")
    assert len(ledger) == 1 and ledger[0][1] == "COMMITTED"
    facts = _facts(path)
    committed = [row for row in facts if row[9] == "COMMITTED"]
    unknown = [row for row in facts if row[9] == "UNKNOWN"]
    assert len(committed) == 1 and len(unknown) == 1
    assert committed[0][11] == ledger[0][0] == unknown[0][11]

    reconciled = conditional_consumer.reconcile_request(
        host, conditional_wiring.ROOT_KEY, conditional_wiring.REQUEST_KEY
    )
    assert reconciled.attempt.code == "COMMITTED"
    assert _facts(path) == facts


def test_resolution_supersedes_unknown_attempt_exactly_once(tmp_path: Path) -> None:
    recorder = SqliteAuditRecorder(tmp_path / "audit.sqlite3")
    unknown = new_audit_fact(
        actor_ref="alice",
        tenant_id="tenant-a",
        scopes=("team-a",),
        operation_kind="action_invoke",
        definition=DefinitionKey("procurement.approve_purchase_order", "1.2.0"),
        decision_class="UNAVAILABLE",
        outcome_class="UNKNOWN",
        correlation_id="execution-1",
    )
    assert record_attempt_fact(recorder, unknown)

    assert record_resolution_fact(
        recorder,
        actor_ref="alice",
        tenant_id="tenant-a",
        scopes=("team-a",),
        operation_kind="execution_record",
        definition=DefinitionKey("procurement.approve_purchase_order", "1.2.0"),
        outcome_class="COMMITTED",
        correlation_id="execution-1",
    )
    assert not record_resolution_fact(
        recorder,
        actor_ref="alice",
        tenant_id="tenant-a",
        scopes=("team-a",),
        operation_kind="execution_record",
        definition=DefinitionKey("procurement.approve_purchase_order", "1.2.0"),
        outcome_class="COMMITTED",
        correlation_id="execution-1",
    )

    stored = recorder.find_correlation("execution-1")
    assert [fact.outcome_class for fact in stored] == ["UNKNOWN", "COMMITTED"]
    assert stored[1].supersedes_event_id == unknown.event_id
    assert stored[0].event_id == unknown.event_id


def test_function_denied_and_completed_record_distinct_facts(tmp_path: Path) -> None:
    host = governed_wiring.build(tmp_path, governed_model.LIBRARY)
    recorder = SqliteAuditRecorder(host.database)
    outsider = Principal(governed_wiring.SUBJECT, GOVERNED_TENANT, frozenset())

    with pytest.raises(FunctionCallDenied):
        call_function(
            published=host.published,  # type: ignore[arg-type]
            bound=host.bound,  # type: ignore[arg-type]
            linked=host.spec.declarations,
            principal=outsider,
            contract=host.contract,  # type: ignore[arg-type]
            parameters={},
            audit=recorder,
        )

    report = governed_run(host)
    assert report.function is not None

    facts = [row for row in _facts(host.database) if row[5] == "function_call"]
    denied = [row for row in facts if row[8] == "DENIED"]
    completed = [row for row in facts if row[9] == "COMPLETED"]
    assert len(denied) == 1 and len(completed) == 1
    assert denied[0][6] == host.bound.function.identity  # type: ignore[attr-defined]
    assert completed[0][6] == host.bound.function.identity  # type: ignore[attr-defined]
    assert completed[0][8] == "ALLOW"
    assert completed[0][11] != denied[0][11]
    assert len(str(completed[0][11])) == 32


def test_audit_fact_allowlist_is_closed_and_changes_only_on_commits() -> None:
    assert {field.name for field in fields(AuditFact)} == {
        "event_id",
        "occurred_at",
        "actor_ref",
        "tenant_id",
        "scopes",
        "operation_kind",
        "definition_identity",
        "definition_version",
        "decision_class",
        "outcome_class",
        "policy_revision",
        "correlation_id",
        "changes",
        "supersedes_event_id",
    }
    with pytest.raises(ValueError, match="only a committed fact"):
        new_audit_fact(
            actor_ref="alice",
            tenant_id="tenant-a",
            scopes=(),
            operation_kind="action_invoke",
            definition=DefinitionKey("example.action", "1.0.0"),
            decision_class="DENIED",
            outcome_class="DENIED",
            correlation_id="execution-1",
            changes=(AuditChange("example.resource", "K-1", 2),),
        )


def test_record_refusal_before_reconcile_records_denied_fact(tmp_path: Path) -> None:
    fixture = make_fixture(tmp_path, "record-denied", amount=99_999, layout="standard")
    host = make_requester(fixture)
    try:
        host.authority.revoke_permission(
            CONDITIONAL_REQUESTER,
            CONDITIONAL_TENANT,
            "record",
            conditional_d.ROOT,
            "approve",
            CONDITIONAL_SCOPE,
            actor="acceptance-operator",
        )
        reply = host.record.dispatch(
            HostToolCall(
                "call-record-denied",
                "use-record-denied",
                RECORD_TOOL_NAME,
                {"request_key": "req-record-denied"},
            ),
            host.grants(),
        )
        assert reply.is_error is True
        assert reply.texts == ("record refused",)
        facts = [row for row in _facts(fixture.business) if row[5] == "execution_record"]
        assert len(facts) == 1
        fact = facts[0]
        assert fact[2] == CONDITIONAL_REQUESTER
        assert fact[3] == CONDITIONAL_TENANT
        assert json.loads(str(fact[4])) == [CONDITIONAL_SCOPE]
        assert (fact[6], fact[7]) == (
            conditional_wiring.ROOT_KEY.identity,
            conditional_wiring.ROOT_KEY.version,
        )
        assert (fact[8], fact[9]) == ("DENIED", "DENIED")
        assert len(str(fact[11])) == 32
        assert fact[11] != "req-record-denied"
        assert json.loads(str(fact[12])) == []
        assert _rows(fixture.business, "SELECT count(*) FROM request_ledger") == [(0,)]
        assert _rows(
            fixture.business, "SELECT status, version FROM purchase_orders WHERE id = 'PO-1'"
        ) == [("PENDING", 1)]
    finally:
        host.close()


def test_record_unknown_key_records_unknown_fact(tmp_path: Path) -> None:
    fixture = make_fixture(tmp_path, "record-unknown", amount=99_999, layout="standard")
    host = make_requester(fixture)
    try:
        reply = host.record.dispatch(
            HostToolCall(
                "call-record-unknown",
                "use-record-unknown",
                RECORD_TOOL_NAME,
                {"request_key": "never-committed-audit"},
            ),
            host.grants(),
        )
        assert reply.is_error is False
        body = json.loads(reply.texts[0])
        assert body == {"status": "UNKNOWN", "request_key": "never-committed-audit"}
        facts = [row for row in _facts(fixture.business) if row[5] == "execution_record"]
        assert len(facts) == 1
        fact = facts[0]
        assert fact[2] == CONDITIONAL_REQUESTER
        assert fact[3] == CONDITIONAL_TENANT
        assert (fact[8], fact[9]) == ("UNAVAILABLE", "UNKNOWN")
        assert len(str(fact[11])) == 32
        assert fact[11] != "never-committed-audit"
        assert _rows(fixture.business, "SELECT count(*) FROM request_ledger") == [(0,)]
    finally:
        host.close()


def test_invoke_read_denial_before_engine_records_denied_fact(tmp_path: Path) -> None:
    fixture = make_fixture(tmp_path, "invoke-pre-engine", amount=99_999, layout="standard")
    host = make_requester(fixture)
    try:
        order, budget = handle_keys(host)
        host.authority.revoke_permission(
            CONDITIONAL_REQUESTER,
            CONDITIONAL_TENANT,
            "query",
            conditional_d.BUDGET,
            "read",
            CONDITIONAL_SCOPE,
            actor="acceptance-operator",
        )
        reply = host.dispatch(
            INVOKE_TOOL_NAME,
            {
                "order_handle": order,
                "budget_handle": budget,
                "reason": "budget approval requested",
                "request_key": "audit-pre-engine-1",
            },
        )
        assert reply.is_error is True
        assert reply.texts == ("invoke refused",)
        facts = [row for row in _facts(fixture.business) if row[5] == "action_invoke"]
        assert [row for row in facts if row[9] == "COMMITTED"] == []
        denied = [row for row in facts if row[8] == "DENIED" and row[9] == "DENIED"]
        assert len(denied) == 1
        fact = denied[0]
        assert fact[2] == CONDITIONAL_REQUESTER
        assert fact[3] == CONDITIONAL_TENANT
        assert json.loads(str(fact[4])) == [CONDITIONAL_SCOPE]
        assert (fact[6], fact[7]) == (
            conditional_wiring.ROOT_KEY.identity,
            conditional_wiring.ROOT_KEY.version,
        )
        assert len(str(fact[11])) == 32
        assert fact[11] != "audit-pre-engine-1"
        assert _rows(fixture.business, "SELECT count(*) FROM request_ledger") == [(0,)]
        assert _rows(
            fixture.business, "SELECT status, version FROM purchase_orders WHERE id = 'PO-1'"
        ) == [("PENDING", 1)]
        assert _rows(
            fixture.business, "SELECT reserved, version FROM budgets WHERE id = 'B-1'"
        ) == [(0, 1)]
    finally:
        host.close()


def test_invoke_display_refusal_after_commit_adds_no_denied_fact(tmp_path: Path) -> None:
    fixture = make_fixture(tmp_path, "invoke-display", amount=99_999, layout="standard")
    host = make_requester(fixture)
    try:
        order, budget = handle_keys(host)
        host.authority.revoke_permission(
            CONDITIONAL_REQUESTER,
            CONDITIONAL_TENANT,
            "record",
            conditional_d.ROOT,
            "approve",
            CONDITIONAL_SCOPE,
            actor="acceptance-operator",
        )
        reply = host.dispatch(
            INVOKE_TOOL_NAME,
            {
                "order_handle": order,
                "budget_handle": budget,
                "reason": "budget approval requested",
                "request_key": "audit-display-1",
            },
        )
        assert reply.is_error is True
        assert reply.texts == ("invoke refused",)
        assert _rows(
            fixture.business, "SELECT status, version FROM purchase_orders WHERE id = 'PO-1'"
        ) == [("APPROVED", 2)]
        assert _rows(fixture.business, "SELECT status FROM request_ledger") == [("COMMITTED",)]
        facts = [row for row in _facts(fixture.business) if row[5] == "action_invoke"]
        assert len([row for row in facts if row[9] == "COMMITTED"]) == 1
        assert [row for row in facts if row[8] == "DENIED"] == []
    finally:
        host.close()


def test_field_mapped_fast_approve_records_committed_fact(tmp_path: Path) -> None:
    from conformance.field_fixture import build_field_database, field_provider

    database = build_field_database(tmp_path / "field.sqlite3")
    provider = field_provider(database)
    # The wrapper derives its recorder from the inner SQLite provider.
    assert recorder_for_provider(provider) is not None

    principal = alice()
    refs = _atomic_refs(provider, principal)  # type: ignore[arg-type]
    result = _atomic_approve(provider, principal, refs=refs)  # type: ignore[arg-type]

    assert result.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    assert result.execution is not None  # type: ignore[attr-defined]
    facts = _facts(database)
    committed = [row for row in facts if row[9] == "COMMITTED"]
    assert len(committed) == 1
    assert committed[0][11] == result.execution.execution_id  # type: ignore[attr-defined]
    # Independent observer over the renamed physical tables.
    assert _rows(
        database,
        "SELECT po_status, rev FROM po_doc WHERE po_key = 'PO-1' AND tenant_id = 'tenant-a'",
    ) == [("APPROVED", 2)]
    assert _rows(database, "SELECT execution_id, status FROM ledger_entry") == [
        (result.execution.execution_id, "COMMITTED")  # type: ignore[attr-defined]
    ]
