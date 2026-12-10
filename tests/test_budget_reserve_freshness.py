"""Focused checks for commit-time freshness of the Finance limit source.

``ReserveBudget`` pins the resolved ``BudgetLimit`` as a freshness guard:
its key, revision, tenant, scopes and mapped ceiling values are rechecked
inside the committing transaction, beside the business writes, the ledger
entry and any outbox intent. A Finance change landed after the handler
decision — with the ``Budget`` revision untouched — refuses the whole
commit with no partial mutation. After an approval wait, resume recomputes
under the current source against the old pin: a still-sufficient change
requires reapproval and then commits the new derived value, while an
insufficient change mutates nothing. Expected values are hand-computed
from the seed manifest and read back through independent read-only
connections; no product compute function is called.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from host_workflow_support import (
    AMOUNT,
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
    REQUEST_KEY,
    SUBJECT,
    Requester,
    open_approver,
    open_requester,
    outbox_state,
    reset_handler_counts,
    set_reserve_hook,
)

from codology import DefinitionKey, Principal, QueryRow, ReadGrant, VersionedRef
from codology.actions.audit import AuditFact
from codology.actions.binding import NoSharedTransaction, SessionPlan, bind_action
from codology.actions.engine import invoke
from codology.actions.ledger import LedgerEntry, LedgerUnitOfWork, RequestScope
from codology.actions.ports import ApplyResult, FreshnessGuard, GuardedWrite
from codology.adapters.sqlite.provider import SQLiteProvider, SQLiteUnitOfWork
from codology.adapters.sqlite.storage import StorageBinding
from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.rpc import HostToolCall, ToolReply
from codology.host.workflow import RESUME_TOOL_NAME
from codology.money import MinorMoney
from conformance.field_fixture import FIELD_MAPS, build_field_database, field_provider
from conformance.fieldmap import FieldMappedProvider
from examples.atomic_approval import consumer
from examples.atomic_approval.database import build_database
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    BUDGET_KEY,
    LIMIT_KEY,
    RESERVE_KEY,
    SCOPE,
    SET_LIMIT_KEY,
    TENANT_A,
    alice,
    bound_approval,
    bound_set_budget_limit,
    finance_officer,
    grants_for,
    limit_grant,
    linked_graph,
    published_snapshot,
    split_deployment,
    sqlite_provider,
)

APPROVE_REQUEST_KEY = "tenant-a:alice:approve:PO-1:fresh-001"


def _observe(
    database: Path, statement: str, parameters: tuple[object, ...] = ()
) -> tuple[object, ...] | None:
    with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as connection:
        return connection.execute(statement, parameters).fetchone()


def _budget_row(database: Path) -> tuple[object, ...]:
    row = _observe(
        database,
        "SELECT ceiling, reserved, available_after_reservation, available_source_key, "
        "available_source_revision, available_source_ceiling_minor, "
        "available_reserved_after_minor, version FROM budgets WHERE id = 'B-1'",
    )
    assert row is not None
    return row


def _order_row(database: Path) -> tuple[object, ...]:
    row = _observe(
        database,
        "SELECT status, approved_amount, version FROM purchase_orders WHERE id = 'PO-1'",
    )
    assert row is not None
    return row


def _limit_row(database: Path) -> tuple[object, ...]:
    row = _observe(
        database,
        "SELECT ceiling, version FROM budget_limits WHERE id = 'BL-1' AND tenant = ?",
        (TENANT_A,),
    )
    assert row is not None
    return row


def _ledger_count(database: Path, request_key: str = APPROVE_REQUEST_KEY) -> int:
    row = _observe(
        database, "SELECT COUNT(*) FROM request_ledger WHERE request_key = ?", (request_key,)
    )
    assert row is not None
    return int(cast(int, row[0]))


def _raw_set(database: Path, statement: str, parameters: tuple[object, ...] = ()) -> None:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(statement, parameters)
        connection.commit()


def _set_limit(database: Path, ceiling: int, request_key: str) -> object:
    provider = sqlite_provider(database)
    officer = finance_officer()
    grants = {LIMIT_KEY: limit_grant(officer)}
    limit_row = consumer.find_budget_limit(provider, officer, grants, "B-1")  # type: ignore[arg-type]
    return invoke(
        linked=linked_graph(),
        action=SET_LIMIT_KEY,
        bound=bound_set_budget_limit(),
        provider=provider,
        principal=officer,
        grants=grants,
        parameters={
            "limit": limit_row.as_ref(),
            "ceiling": MinorMoney("USD", ceiling),
            "expectedVersion": limit_row.instance_version,
        },
        request_key=request_key,
    )


def _refs(
    provider: object, principal: Principal, grants: dict[DefinitionKey, ReadGrant]
) -> tuple[object, object, object]:
    order = next(row for row in consumer.find_orders(provider, principal, grants).rows)  # type: ignore[arg-type]
    budget = consumer.find_budget(provider, principal, grants)  # type: ignore[arg-type]
    limit = consumer.find_budget_limit(provider, principal, grants, "B-1")  # type: ignore[arg-type]
    return order.as_ref(), budget.as_ref(), limit.as_ref()


def _approve_with(
    *,
    provider: object,
    principal: Principal,
    grants: dict[DefinitionKey, ReadGrant],
    refs: tuple[object, object, object],
    amount: int = 25_000,
    request_key: str = APPROVE_REQUEST_KEY,
) -> object:
    order_ref, budget_ref, limit_ref = refs
    return consumer.approve(
        provider=provider,  # type: ignore[arg-type]
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order_ref,  # type: ignore[arg-type]
        budget=budget_ref,  # type: ignore[arg-type]
        limit=limit_ref,  # type: ignore[arg-type]
        reason="freshness check",
        amount=MinorMoney("USD", amount),
        request_key=request_key,
    )


def test_barrier_source_update_between_refs_and_invoke_refuses_without_mutation(
    tmp_path: Path,
) -> None:
    database = build_database(tmp_path / "race.sqlite3")
    provider = sqlite_provider(database)
    principal = alice()
    grants = grants_for(principal)
    refs = _refs(provider, principal, grants)
    barrier = threading.Barrier(2)
    done = threading.Event()
    updater_result: list[object] = []

    def update_limit() -> None:
        barrier.wait(timeout=10)
        updater_result.append(
            _set_limit(database, 80_000, "tenant-a:frank:set-limit:fresh-race-001")
        )
        done.set()

    thread = threading.Thread(target=update_limit)
    thread.start()
    barrier.wait(timeout=10)
    assert done.wait(timeout=20)
    thread.join(timeout=20)
    assert not thread.is_alive()

    # The independent Finance writer advanced only the limit revision; the
    # budget revision the reserve decision pinned is untouched.
    assert [result.attempt.code for result in updater_result] == ["COMMITTED"]  # type: ignore[attr-defined]
    assert _limit_row(database) == (80_000, 2)
    assert _budget_row(database) == (100_000, 0, None, None, None, None, None, 1)

    result = _approve_with(provider=provider, principal=principal, grants=grants, refs=refs)

    assert result.attempt.code == "StalePlan"  # type: ignore[attr-defined]
    assert _budget_row(database) == (100_000, 0, None, None, None, None, None, 1)
    assert _order_row(database) == ("PENDING_APPROVAL", None, 1)
    assert _ledger_count(database) == 0
    assert _ledger_count(database, "tenant-a:frank:set-limit:fresh-race-001") == 1


def test_commit_time_guard_fires_when_source_changes_after_plan(tmp_path: Path) -> None:
    database = build_database(tmp_path / "guard.sqlite3")
    provider = sqlite_provider(database)
    principal = alice()
    grants = grants_for(principal)
    order_ref, budget_ref, limit_ref = _refs(provider, principal, grants)
    fired: list[bool] = []

    def write_authorizer(definition: DefinitionKey, fields: frozenset[str]) -> None:
        if fired or definition != BUDGET_KEY or "reserved" not in fields:
            return
        fired.append(True)
        # The handler has resolved the limit and registered its plan; the
        # Finance writer now commits a new ceiling before the reserve
        # transaction begins. The budget row is not touched.
        updated = _set_limit(database, 80_000, "tenant-a:frank:set-limit:fresh-guard-001")
        assert updated.attempt.code == "COMMITTED"  # type: ignore[attr-defined]

    result = invoke(
        linked=linked_graph(),
        action=APPROVE_KEY,
        bound=bound_approval(),
        provider=provider,
        principal=principal,
        grants=grants,
        parameters={
            "order": order_ref,
            "budget": budget_ref,
            "limit": limit_ref,
            "reason": "freshness check",
            "amount": MinorMoney("USD", 25_000),
        },
        write_authorizer=write_authorizer,
    )

    assert fired == [True]
    assert result.attempt.code == "StalePlan"
    assert result.writes == ()
    assert _limit_row(database) == (80_000, 2)
    assert _budget_row(database) == (100_000, 0, None, None, None, None, None, 1)
    assert _order_row(database) == ("PENDING_APPROVAL", None, 1)
    assert _ledger_count(database) == 0
    assert _ledger_count(database, "tenant-a:frank:set-limit:fresh-guard-001") == 1


class _UnguardedUnit:
    """A wrapper missing one optional commit port: it must refuse, not commit.

    ``with_audit`` / ``with_guard`` choose which optional port is exposed;
    the other delegates to the real unit. Port exposure is presence-based
    in the committing transaction, so a withheld port is a ``None``
    attribute rather than a method.
    """

    check_guard: Callable[[FreshnessGuard], None] | None
    record_audit: Callable[[AuditFact], None] | None

    def __init__(
        self, inner: SQLiteUnitOfWork, *, with_audit: bool = True, with_guard: bool = False
    ) -> None:
        self._inner = inner

        def check_guard(guard: FreshnessGuard) -> None:
            inner.check_guard(guard)

        def record_audit(fact: AuditFact) -> None:
            inner.record_audit(fact)

        self.check_guard = check_guard if with_guard else None
        self.record_audit = record_audit if with_audit else None

    @property
    def transaction(self) -> str:
        return self._inner.transaction

    def apply(self, write: GuardedWrite) -> ApplyResult:
        return self._inner.apply(write)

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        return cast(LedgerUnitOfWork, self._inner).lookup(scope, request_key)

    def record(self, entry: LedgerEntry) -> None:
        cast(LedgerUnitOfWork, self._inner).record(entry)

    def commit(self) -> None:
        self._inner.commit()

    def rollback(self) -> None:
        self._inner.rollback()

    def close(self) -> None:
        self._inner.close()


class _UnguardedProvider:
    """Delegate every port except the commit port(s) withheld by the test."""

    def __init__(
        self, inner: SQLiteProvider, *, with_audit: bool = True, with_guard: bool = False
    ) -> None:
        self._inner = inner
        self.resources = inner.resources
        self._with_audit = with_audit
        self._with_guard = with_guard

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        return self._inner.resolve(ref, grant)

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        return self._inner.lookup(scope, request_key)

    def storage_binding(self, definition: DefinitionKey) -> StorageBinding | None:
        return self._inner.storage_binding(definition)

    def begin(self, plan: SessionPlan) -> _UnguardedUnit:
        return _UnguardedUnit(
            cast(SQLiteUnitOfWork, self._inner.begin(plan)),
            with_audit=self._with_audit,
            with_guard=self._with_guard,
        )


def test_unit_without_guard_port_refuses_commit_without_mutation(tmp_path: Path) -> None:
    database = build_database(tmp_path / "unguarded.sqlite3")
    provider = sqlite_provider(database)
    principal = alice()
    grants = grants_for(principal)
    refs = _refs(provider, principal, grants)

    result = _approve_with(
        provider=_UnguardedProvider(provider), principal=principal, grants=grants, refs=refs
    )

    # Storage that cannot enlist the guard in its transaction refuses the
    # commit outright (the audit port delegates, so only the guard port is
    # missing); no outside claim substitutes for the in-tx proof.
    assert result.attempt.code == "UNKNOWN"  # type: ignore[attr-defined]
    assert result.writes == ()  # type: ignore[attr-defined]
    assert _budget_row(database) == (100_000, 0, None, None, None, None, None, 1)
    assert _order_row(database) == ("PENDING_APPROVAL", None, 1)
    assert _ledger_count(database) == 0


def test_unit_without_audit_port_denied_without_mutation(tmp_path: Path) -> None:
    database = build_database(tmp_path / "auditless.sqlite3")
    provider = sqlite_provider(database)
    principal = alice()
    grants = grants_for(principal)
    refs = _refs(provider, principal, grants)

    # The guard port delegates, but no audit port is exposed: the audit
    # pre-check refuses before any write and maps fail-closed to DENIED.
    result = _approve_with(
        provider=_UnguardedProvider(provider, with_guard=True, with_audit=False),
        principal=principal,
        grants=grants,
        refs=refs,
    )

    assert result.attempt.code == "DENIED"  # type: ignore[attr-defined]
    assert result.writes == ()  # type: ignore[attr-defined]
    assert _budget_row(database) == (100_000, 0, None, None, None, None, None, 1)
    assert _order_row(database) == ("PENDING_APPROVAL", None, 1)
    assert _ledger_count(database) == 0


def test_field_layout_stale_source_refuses_and_physical_rows_unchanged(tmp_path: Path) -> None:
    database = build_field_database(tmp_path / "field-fresh.sqlite3")
    provider = field_provider(database)
    principal = alice()
    grants = grants_for(principal)
    refs = _refs(provider, principal, grants)
    _raw_set(
        database,
        "UPDATE limit_doc SET ceiling_minor = 80000, rev = 2 WHERE limit_row_key = 'BL-1'",
    )

    result = _approve_with(provider=provider, principal=principal, grants=grants, refs=refs)

    assert result.attempt.code == "StalePlan"  # type: ignore[attr-defined]
    with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as connection:
        budget = connection.execute(
            "SELECT ceiling_minor, reserved_minor, avail_after_minor, avail_src_key, "
            "avail_src_rev, avail_ceiling_minor, avail_reserved_minor, rev "
            "FROM budget_doc WHERE budget_key = 'B-1'"
        ).fetchone()
        order = connection.execute(
            "SELECT po_status, approved_amt, rev FROM po_doc WHERE po_key = 'PO-1'"
        ).fetchone()
        ledger = connection.execute(
            "SELECT COUNT(*) FROM ledger_entry WHERE request_key = ?", (APPROVE_REQUEST_KEY,)
        ).fetchone()
    assert budget == (100_000, 0, None, None, None, None, None, 1)
    assert order == ("PENDING_APPROVAL", None, 1)
    assert ledger == (0,)


def test_unmapped_field_source_refuses_without_mutation(tmp_path: Path) -> None:
    database = build_field_database(tmp_path / "field-unmapped.sqlite3")
    principal = alice()
    grants = grants_for(principal)
    refs = _refs(field_provider(database), principal, grants)
    unmapped = FieldMappedProvider(
        database=database,
        session="sqlite:approval",
        maps=tuple(item for item in FIELD_MAPS if item.identity != LIMIT_KEY.identity),
        ledger_table="ledger_entry",
    )

    result = _approve_with(provider=unmapped, principal=principal, grants=grants, refs=refs)

    assert result.attempt.code == "DENIED"  # type: ignore[attr-defined]
    with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as connection:
        row = connection.execute(
            "SELECT reserved_minor, avail_after_minor, rev FROM budget_doc WHERE budget_key = 'B-1'"
        ).fetchone()
        ledger = connection.execute(
            "SELECT COUNT(*) FROM ledger_entry WHERE request_key = ?", (APPROVE_REQUEST_KEY,)
        ).fetchone()
    assert row == (0, None, 1)
    assert ledger == (0,)


def test_missing_source_refuses_without_mutation(tmp_path: Path) -> None:
    database = build_database(tmp_path / "missing.sqlite3")
    provider = sqlite_provider(database)
    principal = alice()
    grants = grants_for(principal)
    refs = _refs(provider, principal, grants)
    _raw_set(database, "DELETE FROM budget_limits WHERE id = 'BL-1' AND tenant = ?", (TENANT_A,))

    result = _approve_with(provider=provider, principal=principal, grants=grants, refs=refs)

    assert result.attempt.code == "DENIED"  # type: ignore[attr-defined]
    assert _budget_row(database) == (100_000, 0, None, None, None, None, None, 1)
    assert _order_row(database) == ("PENDING_APPROVAL", None, 1)
    assert _ledger_count(database) == 0


def test_split_deployment_refuses_at_binding_without_touching_rows(tmp_path: Path) -> None:
    database = build_database(tmp_path / "split.sqlite3")

    with pytest.raises(NoSharedTransaction):
        bind_action(published_snapshot(), split_deployment(), APPROVE_KEY)

    assert _budget_row(database) == (100_000, 0, None, None, None, None, None, 1)
    assert _order_row(database) == ("PENDING_APPROVAL", None, 1)
    assert _limit_row(database) == (100_000, 1)
    assert _ledger_count(database) == 0


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-freshness" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False, reply.texts
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def _prepare_approved_wait(root: Path) -> tuple[Requester, str]:
    requester = open_requester(root)
    order_handle, budget_handle = requester.handles()
    invoked = _body(
        requester.dispatch(
            INVOKE_TOOL_NAME,
            {
                "order_handle": order_handle,
                "budget_handle": budget_handle,
                "limit_handle": requester.limit_handle(),
                "reason": "finance review required",
                "amount_minor": AMOUNT,
                "request_key": REQUEST_KEY,
            },
        )
    )
    assert invoked["status"] == "AWAITING_APPROVAL"
    execution_id = invoked["execution_id"]
    assert isinstance(execution_id, str)
    _approve_pending(requester, execution_id)
    requester.toolset.close()
    return requester, execution_id


def _approve_pending(requester: Requester, execution_id: str) -> None:
    approver, approver_grants = open_approver(requester.authority, requester.resume_provider)
    pending = _body(
        approver.dispatch(
            HostToolCall(
                "call-pending", "toolu-pending", PENDING_TOOL_NAME, {"execution_id": execution_id}
            ),
            approver_grants,
        )
    )
    fingerprint = pending["intent_fingerprint"]
    assert isinstance(fingerprint, str)
    decision = _body(
        approver.dispatch(
            HostToolCall(
                "call-decision",
                "toolu-decision",
                DECIDE_TOOL_NAME,
                {
                    "execution_id": execution_id,
                    "intent_fingerprint": fingerprint,
                    "decision": "approve",
                    "reason": "budget confirmed",
                },
            ),
            approver_grants,
        )
    )
    assert decision["decision"] == "APPROVE"
    approver.close()


def _resume(requester: Requester, execution_id: str) -> dict[str, object]:
    return _body(requester.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}))


def _host_budget_row(database: Path) -> tuple[object, ...]:
    row = _observe(
        database,
        "SELECT reserved, available_after_reservation, available_source_key, "
        "available_source_revision, available_source_ceiling_minor, "
        "available_reserved_after_minor, version FROM budgets "
        "WHERE id = 'B-1' AND tenant = 'tenant-a'",
    )
    assert row is not None
    return row


def _host_order_row(database: Path) -> tuple[object, ...]:
    row = _observe(
        database,
        "SELECT status, approved_amount, version FROM purchase_orders "
        "WHERE id = 'PO-1' AND tenant = 'tenant-a'",
    )
    assert row is not None
    return row


def _approve_ledger_status(database: Path) -> object:
    row = _observe(
        database, "SELECT status FROM request_ledger WHERE request_key = ?", (REQUEST_KEY,)
    )
    assert row is not None
    return row[0]


def test_resume_sufficient_source_change_requires_reapproval_then_commits_new_derived(
    root: Path,
) -> None:
    reset_handler_counts()
    requester, execution_id = _prepare_approved_wait(root)
    updated = _set_limit(requester.business, 90_000, "tenant-a:frank:set-limit:fresh-resume-001")
    assert updated.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    assert _limit_row(requester.business) == (90_000, 2)
    assert _host_budget_row(requester.business) == (0, None, None, None, None, None, 1)

    reopened = open_requester(root, authority=requester.authority, business=requester.business)
    first = _resume(reopened, execution_id)
    assert first == {"execution_id": execution_id, "status": "AWAITING_APPROVAL"}
    assert _host_order_row(reopened.business) == ("PENDING_APPROVAL", None, 1)
    assert _host_budget_row(reopened.business) == (0, None, None, None, None, None, 1)
    assert _approve_ledger_status(reopened.business) == "AWAITING_APPROVAL"
    assert outbox_state(reopened.business) == []

    _approve_pending(reopened, execution_id)
    second = _resume(reopened, execution_id)
    assert second == {"execution_id": execution_id, "status": "COMMITTED"}
    # 90_000 ceiling - 40_000 reserved after; provenance pins revision 2.
    assert _host_budget_row(reopened.business) == (40_000, 50_000, "BL-1", 2, 90_000, 40_000, 2)
    assert _host_order_row(reopened.business) == ("APPROVED", AMOUNT, 2)
    assert _approve_ledger_status(reopened.business) == "COMMITTED"
    assert outbox_state(reopened.business) == []
    reopened.toolset.close()


def test_resume_insufficient_source_change_rejects_without_mutation_or_intent(root: Path) -> None:
    reset_handler_counts()
    requester, execution_id = _prepare_approved_wait(root)
    updated = _set_limit(requester.business, 30_000, "tenant-a:frank:set-limit:fresh-resume-002")
    assert updated.attempt.code == "COMMITTED"  # type: ignore[attr-defined]

    reopened = open_requester(root, authority=requester.authority, business=requester.business)
    result = _resume(reopened, execution_id)

    assert result == {"execution_id": execution_id, "status": "REJECTED"}
    assert _host_order_row(reopened.business) == ("PENDING_APPROVAL", None, 1)
    assert _host_budget_row(reopened.business) == (0, None, None, None, None, None, 1)
    assert _approve_ledger_status(reopened.business) == "REJECTED"
    assert outbox_state(reopened.business) == []
    reopened.toolset.close()


def test_resume_commit_time_guard_fires_when_source_changes_after_recompute(root: Path) -> None:
    reset_handler_counts()
    requester, execution_id = _prepare_approved_wait(root)
    reopened = open_requester(root, authority=requester.authority, business=requester.business)
    updated: list[object] = []

    def change_source_after_recompute(run: int) -> None:
        if run == 2:
            updated.append(
                _set_limit(reopened.business, 90_000, "tenant-a:frank:set-limit:fresh-resume-003")
            )

    set_reserve_hook(change_source_after_recompute)
    try:
        result = _resume(reopened, execution_id)
    finally:
        set_reserve_hook(None)

    assert [item.attempt.code for item in updated] == ["COMMITTED"]  # type: ignore[attr-defined]
    assert result == {"execution_id": execution_id, "status": "StalePlan"}
    assert _host_order_row(reopened.business) == ("PENDING_APPROVAL", None, 1)
    assert _host_budget_row(reopened.business) == (0, None, None, None, None, None, 1)
    assert _approve_ledger_status(reopened.business) == "AWAITING_APPROVAL"
    assert outbox_state(reopened.business) == []

    # The execution was not half-claimed: a fresh resume recomputes under
    # the new source and mints the reapproval the material change requires.
    again = _resume(reopened, execution_id)
    assert again == {"execution_id": execution_id, "status": "AWAITING_APPROVAL"}
    assert _host_budget_row(reopened.business) == (0, None, None, None, None, None, 1)
    reopened.toolset.close()


def test_resume_budget_field_grant_revoked_at_commit_rolls_back(root: Path) -> None:
    reset_handler_counts()
    requester, execution_id = _prepare_approved_wait(root)
    seen = 0

    def revoke_after_plan() -> None:
        nonlocal seen
        seen += 1
        requester.authority.revoke_permission(
            SUBJECT,
            "tenant-a",
            "write",
            BUDGET_KEY.identity,
            "available_after_reservation",
            SCOPE,
            actor="operator",
        )

    reopened = open_requester(
        root,
        authority=requester.authority,
        business=requester.business,
        resume_unit_hook=revoke_after_plan,
    )
    result = _resume(reopened, execution_id)

    assert result == {"execution_id": execution_id, "status": "DENIED"}
    assert seen == 1
    assert _host_order_row(reopened.business) == ("PENDING_APPROVAL", None, 1)
    assert _host_budget_row(reopened.business) == (0, None, None, None, None, None, 1)
    assert _approve_ledger_status(reopened.business) == "AWAITING_APPROVAL"
    assert outbox_state(reopened.business) == []
    reopened.toolset.close()


def test_invoke_limit_read_revoked_after_handles_refuses_without_write(root: Path) -> None:
    reset_handler_counts()
    requester = open_requester(root)
    order_handle, budget_handle = requester.handles()
    limit_handle = requester.limit_handle()
    requester.authority.revoke_permission(
        SUBJECT, "tenant-a", "query", LIMIT_KEY.identity, "read", SCOPE, actor="operator"
    )

    reply = requester.dispatch(
        INVOKE_TOOL_NAME,
        {
            "order_handle": order_handle,
            "budget_handle": budget_handle,
            "limit_handle": limit_handle,
            "reason": "finance review required",
            "amount_minor": AMOUNT,
            "request_key": REQUEST_KEY,
        },
    )

    assert reply.is_error is True
    assert _host_order_row(requester.business) == ("PENDING_APPROVAL", None, 1)
    assert _host_budget_row(requester.business) == (0, None, None, None, None, None, 1)
    assert _ledger_count(requester.business, REQUEST_KEY) == 0
    requester.toolset.close()


def test_invoke_delegation_revoked_after_handles_refuses_without_write(root: Path) -> None:
    reset_handler_counts()
    requester = open_requester(root)
    order_handle, budget_handle = requester.handles()
    limit_handle = requester.limit_handle()
    requester.authority.revoke_permission(
        SUBJECT, "tenant-a", "invoke", RESERVE_KEY.identity, "reserve", SCOPE, actor="operator"
    )

    reply = requester.dispatch(
        INVOKE_TOOL_NAME,
        {
            "order_handle": order_handle,
            "budget_handle": budget_handle,
            "limit_handle": limit_handle,
            "reason": "finance review required",
            "amount_minor": AMOUNT,
            "request_key": REQUEST_KEY,
        },
    )

    assert reply.is_error is True
    assert _host_order_row(requester.business) == ("PENDING_APPROVAL", None, 1)
    assert _host_budget_row(requester.business) == (0, None, None, None, None, None, 1)
    assert _ledger_count(requester.business, REQUEST_KEY) == 0
    requester.toolset.close()


def test_invoke_pending_reauth_refuses_when_limit_read_revoked_during_planning(root: Path) -> None:
    reset_handler_counts()
    requester = open_requester(root)
    order_handle, budget_handle = requester.handles()
    limit_handle = requester.limit_handle()

    def revoke_limit_read(run: int) -> None:
        if run == 1:
            requester.authority.revoke_permission(
                SUBJECT,
                "tenant-a",
                "query",
                LIMIT_KEY.identity,
                "read",
                SCOPE,
                actor="operator",
            )

    set_reserve_hook(revoke_limit_read)
    try:
        reply = requester.dispatch(
            INVOKE_TOOL_NAME,
            {
                "order_handle": order_handle,
                "budget_handle": budget_handle,
                "limit_handle": limit_handle,
                "reason": "finance review required",
                "amount_minor": AMOUNT,
                "request_key": REQUEST_KEY,
            },
        )
    finally:
        set_reserve_hook(None)

    assert reply.is_error is True
    assert _host_order_row(requester.business) == ("PENDING_APPROVAL", None, 1)
    assert _host_budget_row(requester.business) == (0, None, None, None, None, None, 1)
    assert _ledger_count(requester.business, REQUEST_KEY) == 0
    assert outbox_state(requester.business) == []
    requester.toolset.close()
