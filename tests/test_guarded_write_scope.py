"""Guarded writes keep the authorized tenant/scope inside the UPDATE predicate.

The shipped Procurement/Finance approval action runs from an authorized read to
one commit. The fixture repeats the same key and revision in two tenants so the
cases separate a real scope guard from a write that merely happened to match
more than one row. Independent connections observe committed state; the adapter
statement log observes the predicate the driver actually received.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

import pytest

from codology import Principal
from codology.actions.binding import Capability, SessionPlan
from codology.actions.ports import Assignment, Condition, GuardedWrite, StalePlan
from codology.actions.uow import commit_guarded_writes
from codology.adapters.sqlite.guarded_sql import UnscopedWrite
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.read.mapping import ResourceBinding
from conformance.field_fixture import BUDGET_FIELDS, ORDER_FIELDS
from conformance.fixtures import AMOUNT, SCOPE_TEAM_1, SCOPE_TEAM_2, TENANT_A, TENANT_B
from conformance.guarded_writes import (
    PENDING,
    GuardObserver,
    WriteStatementLog,
    build_field_guarded_database,
    build_guarded_database,
    field_guarded_provider,
    guarded_provider,
)
from examples.atomic_approval.consumer import approve, find_budget, find_budget_limit, find_orders
from examples.atomic_approval.wiring import (
    APPROVE_PERMISSION,
    BUDGET_KEY,
    ORDER_KEY,
    READ_BUDGET,
    READ_LIMIT,
    READ_ORDER,
    RESERVE_PERMISSION,
    SESSION,
    alice,
    bound_approval,
    grants_for,
    linked_graph,
)

REQUEST_KEY = "tenant-a:alice:approve:PO-1:001"


def _plan() -> SessionPlan:
    bound = bound_approval()
    assert bound.session is not None
    return bound.session


def _order_plan() -> SessionPlan:
    return SessionPlan(
        "guard-db",
        SESSION,
        frozenset({Capability.ATOMIC_TRANSACTION}),
        (ORDER_KEY,),
    )


def _order_write(
    *,
    tenant: str = TENANT_A,
    scopes: tuple[str, ...] = (SCOPE_TEAM_1,),
    key: str = "PO-1",
    version: int = 1,
    condition: Condition | None = None,
) -> GuardedWrite:
    return GuardedWrite(
        ORDER_KEY.identity,
        key,
        version,
        (Assignment("status", "set", "APPROVED"),),
        (Condition("status", "==", PENDING),) if condition is None else (condition,),
        tenant=tenant,
        scopes=scopes,
    )


def _order_state(observer: GuardObserver, tenant: str) -> tuple[object, object, object]:
    row = observer.order(tenant)
    assert row is not None
    return row["status"], row["version"], row["approved_amount"]


def _budget_state(observer: GuardObserver, tenant: str) -> tuple[object, object]:
    row = observer.budget(tenant)
    assert row is not None
    return row["reserved"], row["version"]


def test_engine_write_carries_tenant_and_scope_into_the_predicate(tmp_path: Path) -> None:
    database = build_guarded_database(tmp_path / "native.sqlite3")
    log = WriteStatementLog()
    provider = guarded_provider(database, log=log)
    principal = alice()
    grants = grants_for(principal)
    order = find_orders(provider, principal, grants).rows[0].as_ref()
    budget = find_budget(provider, principal, grants).as_ref()

    result = approve(
        provider=provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order,
        budget=budget,
        limit=find_budget_limit(provider, principal, grants, "B-1").as_ref(),
        reason="within budget",
        amount=AMOUNT,
        request_key=REQUEST_KEY,
    )

    assert result.attempt.code == "COMMITTED"
    assert len(log.updates) == 2
    assert {write.resource for write in log.updates} == {ORDER_KEY.identity, BUDGET_KEY.identity}
    by_resource = {write.resource: write for write in log.updates}
    order_write = by_resource[ORDER_KEY.identity]
    for column in ("id = ?", "version = ?", "tenant = ?", "scope IN (?)", "status = ?"):
        assert column in order_write.statement
    budget_write = by_resource[BUDGET_KEY.identity]
    for column in (
        "id = ?",
        "version = ?",
        "tenant = ?",
        "scope IN (?)",
        "ceiling = ?",
        "reserved = ?",
    ):
        assert column in budget_write.statement
    for write in log.updates:
        assert write.statement.count("?") == len(write.parameters)
        assert TENANT_A in write.parameters
        assert SCOPE_TEAM_1 in write.parameters
        assert TENANT_B not in write.parameters
        assert SCOPE_TEAM_2 not in write.parameters
        start = write.parameters.index(write.key)
        assert write.parameters[start : start + 4] == (
            write.key,
            1,
            TENANT_A,
            SCOPE_TEAM_1,
        )
    transactions = {write.transaction for write in log.updates}
    assert transactions == {item.transaction for item in result.writes}
    assert all(item.rowcount == 1 for item in result.writes)

    observer = GuardObserver(database)
    assert _order_state(observer, TENANT_A) == ("APPROVED", 2, AMOUNT.minor)
    assert _order_state(observer, TENANT_B) == (PENDING, 1, None)
    assert _budget_state(observer, TENANT_A) == (AMOUNT.minor, 2)
    assert _budget_state(observer, TENANT_B) == (0, 1)


def test_same_key_and_revision_in_another_tenant_targets_one_row(tmp_path: Path) -> None:
    database = build_guarded_database(tmp_path / "other-tenant.sqlite3")
    log = WriteStatementLog()
    provider = guarded_provider(database, log=log)
    observer = GuardObserver(database)
    # The seed really repeats the key and the revision in both tenants.
    assert observer.order(TENANT_A) is not None and observer.order(TENANT_B) is not None
    assert _order_state(observer, TENANT_A) == _order_state(observer, TENANT_B)

    principal = Principal(
        "bob",
        TENANT_B,
        frozenset({READ_ORDER, READ_BUDGET, READ_LIMIT, APPROVE_PERMISSION, RESERVE_PERMISSION}),
    )
    grants = grants_for(principal, scopes=(SCOPE_TEAM_2,))
    order = find_orders(provider, principal, grants).rows[0].as_ref()
    budget = find_budget(provider, principal, grants).as_ref()

    result = approve(
        provider=provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order,
        budget=budget,
        limit=find_budget_limit(provider, principal, grants, "B-1").as_ref(),
        reason="tenant-b approval",
        amount=AMOUNT,
        request_key="tenant-b:bob:approve:PO-1:001",
    )

    assert result.attempt.code == "COMMITTED"
    assert len(log.updates) == 2
    for write in log.updates:
        assert TENANT_B in write.parameters
        assert SCOPE_TEAM_2 in write.parameters
        assert TENANT_A not in write.parameters
    assert _order_state(observer, TENANT_B) == ("APPROVED", 2, AMOUNT.minor)
    assert _order_state(observer, TENANT_A) == (PENDING, 1, None)
    assert _budget_state(observer, TENANT_B) == (AMOUNT.minor, 2)
    assert _budget_state(observer, TENANT_A) == (0, 1)


def test_rowcount_above_one_is_not_the_scope_guard(tmp_path: Path) -> None:
    database = build_guarded_database(tmp_path / "control.sqlite3")
    # A key/revision predicate alone matches two tenants; the resulting
    # rowcount error looks like protection but says nothing about scope.
    with closing(sqlite3.connect(database, isolation_level=None)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute(
            "UPDATE purchase_orders SET status = 'APPROVED', version = version + 1 "
            "WHERE id = 'PO-1' AND version = 1"
        )
        assert cursor.rowcount == 2
        connection.rollback()
    observer = GuardObserver(database)
    assert _order_state(observer, TENANT_A) == (PENDING, 1, None)
    assert _order_state(observer, TENANT_B) == (PENDING, 1, None)

    # With only the other tenant's row left, that same predicate matches exactly
    # one foreign row and would commit silently. This is the failure mode the
    # adapter's tenant/scope predicate must exclude.
    scratch = build_guarded_database(tmp_path / "control-scratch.sqlite3")
    with closing(sqlite3.connect(scratch)) as connection:
        connection.execute("DELETE FROM purchase_orders WHERE tenant = ?", (TENANT_A,))
        connection.commit()
        cursor = connection.execute(
            "UPDATE purchase_orders SET status = 'APPROVED', version = version + 1 "
            "WHERE id = 'PO-1' AND version = 1"
        )
        connection.commit()
        assert cursor.rowcount == 1
    scratch_observer = GuardObserver(scratch)
    foreign = _order_state(scratch_observer, TENANT_B)
    assert foreign == ("APPROVED", 2, None)

    log = WriteStatementLog()
    with pytest.raises(StalePlan) as caught:
        commit_guarded_writes(guarded_provider(scratch, log=log), _plan(), (_order_write(),))
    assert caught.value.rowcount == 0
    assert len(log.updates) == 1
    assert "tenant = ?" in log.updates[0].statement
    assert "scope IN (?)" in log.updates[0].statement
    assert _order_state(scratch_observer, TENANT_B) == foreign


def test_scope_changed_after_read_does_not_commit(tmp_path: Path) -> None:
    database = build_guarded_database(tmp_path / "scope-moved.sqlite3")
    provider = guarded_provider(database)
    principal = alice()
    grants = grants_for(principal)
    order = find_orders(provider, principal, grants).rows[0].as_ref()
    budget = find_budget(provider, principal, grants).as_ref()

    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "UPDATE purchase_orders SET scope = ? WHERE tenant = ? AND id = ?",
            (SCOPE_TEAM_2, TENANT_A, "PO-1"),
        )
        connection.commit()

    result = approve(
        provider=provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order,
        budget=budget,
        limit=find_budget_limit(provider, principal, grants, "B-1").as_ref(),
        reason="scope moved",
        amount=AMOUNT,
        request_key="tenant-a:alice:approve:PO-1:002",
    )
    assert result.attempt.code == "DENIED"
    observer = GuardObserver(database)
    row = observer.order(TENANT_A)
    assert row is not None
    assert (row["status"], row["version"], row["scope"]) == (PENDING, 1, SCOPE_TEAM_2)
    assert _budget_state(observer, TENANT_A) == (0, 1)

    # The predicate built from the pre-move read matches no row at all: the
    # guarantee is the scope in the UPDATE, not a previous filtered read.
    log = WriteStatementLog()
    with pytest.raises(StalePlan) as caught:
        commit_guarded_writes(guarded_provider(database, log=log), _plan(), (_order_write(),))
    assert caught.value.rowcount == 0
    assert "scope IN (?)" in log.updates[0].statement
    assert (row["status"], row["version"]) == (PENDING, 1)


def test_revoked_scope_after_read_denies_write(tmp_path: Path) -> None:
    database = build_guarded_database(tmp_path / "revoked.sqlite3")
    provider = guarded_provider(database)
    principal = alice()
    grants = grants_for(principal)
    order = find_orders(provider, principal, grants).rows[0].as_ref()
    budget = find_budget(provider, principal, grants).as_ref()

    revoked = grants_for(principal, scopes=(SCOPE_TEAM_2,))
    result = approve(
        provider=provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=revoked,
        order=order,
        budget=budget,
        limit=find_budget_limit(provider, principal, grants, "B-1").as_ref(),
        reason="revoked scope",
        amount=AMOUNT,
        request_key="tenant-a:alice:approve:PO-1:003",
    )
    assert result.attempt.code == "DENIED"
    observer = GuardObserver(database)
    assert _order_state(observer, TENANT_A) == (PENDING, 1, None)
    assert _budget_state(observer, TENANT_A) == (0, 1)

    # A write whose authorized scope no longer covers the row scope matches zero
    # rows even though key and revision still exist.
    with pytest.raises(StalePlan) as caught:
        commit_guarded_writes(
            guarded_provider(database),
            _plan(),
            (_order_write(scopes=(SCOPE_TEAM_2,)),),
        )
    assert caught.value.rowcount == 0
    assert _order_state(observer, TENANT_A) == (PENDING, 1, None)


@pytest.mark.parametrize(
    "write",
    [
        _order_write(version=2),
        _order_write(condition=Condition("status", "==", "APPROVED")),
        _order_write(scopes=(SCOPE_TEAM_2,)),
    ],
    ids=["stale-revision", "false-business-guard", "wrong-scope"],
)
def test_stale_guard_or_foreign_scope_changes_nothing(tmp_path: Path, write: GuardedWrite) -> None:
    database = build_guarded_database(tmp_path / "guards.sqlite3")
    observer = GuardObserver(database)

    with pytest.raises(StalePlan) as caught:
        commit_guarded_writes(guarded_provider(database), _plan(), (write,))

    assert caught.value.rowcount == 0
    assert _order_state(observer, TENANT_A) == (PENDING, 1, None)
    assert _order_state(observer, TENANT_B) == (PENDING, 1, None)


def test_unscoped_or_unmapped_write_fails_closed(tmp_path: Path) -> None:
    database = build_guarded_database(tmp_path / "unmapped.sqlite3")
    observer = GuardObserver(database)
    before = _order_state(observer, TENANT_A)

    unmapped = SQLiteProvider(
        database,
        SESSION,
        (
            ResourceBinding(
                ORDER_KEY.identity,
                ORDER_KEY.version,
                "purchase_orders",
                ("status", "approved_amount"),
            ),
        ),
    )
    with pytest.raises(UnscopedWrite):
        commit_guarded_writes(unmapped, _order_plan(), (_order_write(),))

    with pytest.raises(UnscopedWrite):
        commit_guarded_writes(
            guarded_provider(database),
            _order_plan(),
            (
                GuardedWrite(
                    ORDER_KEY.identity,
                    "PO-1",
                    1,
                    (Assignment("status", "set", "APPROVED"),),
                ),
            ),
        )

    with pytest.raises(ValueError):
        GuardedWrite(
            ORDER_KEY.identity,
            "PO-1",
            1,
            (Assignment("status", "set", "APPROVED"),),
            tenant=TENANT_A,
        )
    assert _order_state(observer, TENANT_A) == before
    assert _order_state(observer, TENANT_B) == (PENDING, 1, None)


def test_field_mapping_keeps_the_scope_guard_on_renamed_columns(tmp_path: Path) -> None:
    database = build_field_guarded_database(tmp_path / "field.sqlite3")
    log = WriteStatementLog()
    provider = field_guarded_provider(database, log=log)
    principal = alice()
    grants = grants_for(principal)
    order = find_orders(provider, principal, grants).rows[0].as_ref()
    budget = find_budget(provider, principal, grants).as_ref()

    result = approve(
        provider=provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order,
        budget=budget,
        limit=find_budget_limit(provider, principal, grants, "B-1").as_ref(),
        reason="renamed columns",
        amount=AMOUNT,
        request_key="tenant-a:alice:approve:PO-1:004",
    )

    assert result.attempt.code == "COMMITTED"
    assert len(log.updates) == 2
    statements = {write.resource: write for write in log.updates}
    order_statement = statements[ORDER_KEY.identity].statement
    assert order_statement.startswith("UPDATE po_doc SET")
    assert "po_key = ?" in order_statement
    assert "rev = ?" in order_statement
    assert "tenant_id = ?" in order_statement
    assert "scope_id IN (?)" in order_statement
    budget_statement = statements[BUDGET_KEY.identity].statement
    assert budget_statement.startswith("UPDATE budget_doc SET")
    assert "budget_key = ?" in budget_statement
    assert "tenant_id = ?" in budget_statement
    assert "scope_id IN (?)" in budget_statement
    for write in log.updates:
        assert TENANT_A in write.parameters
        assert SCOPE_TEAM_1 in write.parameters

    observer = GuardObserver(database, orders=ORDER_FIELDS, budgets=BUDGET_FIELDS)
    assert _order_state(observer, TENANT_A) == ("APPROVED", 2, AMOUNT.minor)
    assert _order_state(observer, TENANT_B) == (PENDING, 1, None)
    assert _budget_state(observer, TENANT_A) == (AMOUNT.minor, 2)
    assert _budget_state(observer, TENANT_B) == (0, 1)


def _ledger_rows(database: Path) -> tuple[Mapping[str, object], ...]:
    with closing(sqlite3.connect(database)) as connection:
        connection.row_factory = sqlite3.Row
        found = connection.execute("SELECT * FROM request_ledger ORDER BY request_key").fetchall()
    return tuple(dict(zip(row.keys(), row, strict=True)) for row in found)


def test_ledger_and_business_writes_share_the_scoped_transaction(tmp_path: Path) -> None:
    database = build_guarded_database(tmp_path / "ledger.sqlite3")
    log = WriteStatementLog()
    provider = guarded_provider(database, log=log)
    principal = alice()
    grants = grants_for(principal)
    order = find_orders(provider, principal, grants).rows[0].as_ref()
    budget = find_budget(provider, principal, grants).as_ref()

    result = approve(
        provider=provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order,
        budget=budget,
        limit=find_budget_limit(provider, principal, grants, "B-1").as_ref(),
        reason="ledger beside writes",
        amount=AMOUNT,
        request_key=REQUEST_KEY,
    )

    assert result.attempt.code == "COMMITTED"
    ledger = _ledger_rows(database)
    assert [(row["tenant"], row["request_key"]) for row in ledger] == [(TENANT_A, REQUEST_KEY)]
    assert {write.transaction for write in log.updates} == {
        item.transaction for item in result.writes
    }
