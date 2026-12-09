"""Focused checks for the derived budget result computed by ``ReserveBudget``.

The reserve decision reads the Finance-owned ``BudgetLimit`` ceiling, never
the legacy ``Budget.ceiling`` column. A committing approval persists
``reserved`` after the reservation together with the derived
``available_after_reservation`` and its provenance (source key, source
revision, ceiling used, reserved after) in the same guarded mutation.
Currency mismatch, a limit serving another budget, corrupt or out-of-range
source values, overflow and insufficient limit all refuse before any
mutation is registered, so order, budget and ledger stay unchanged. Expected
values below are computed by hand from the seed manifest and read back
through independent connections; no product compute function is called.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from codology import DefinitionKey, Principal, ReadGrant
from codology.actions.binding import bind_action
from codology.actions.engine import HandlerCtx, invoke
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.money import MinorMoney
from conformance.field_fixture import build_field_database, field_provider
from examples.atomic_approval import consumer
from examples.atomic_approval.database import build_database
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    LIMIT_KEY,
    RESERVE_KEY,
    SET_LIMIT_KEY,
    TENANT_A,
    alice,
    bound_approval,
    bound_set_budget_limit,
    deployment,
    finance_officer,
    grants_for,
    limit_grant,
    linked_graph,
    published_snapshot,
    sqlite_provider,
    typed_budget_schema,
)
from examples.procurement_finance import runtime

MAX_I64 = 9_223_372_036_854_775_807
DERIVED_FIELDS = (
    "available_after_reservation",
    "available_source_key",
    "available_source_revision",
    "available_source_ceiling_minor",
    "available_reserved_after_minor",
)


@dataclass(frozen=True, slots=True)
class _World:
    database: Path
    provider: SQLiteProvider
    principal: Principal
    grants: dict[DefinitionKey, ReadGrant]


def _world(tmp_path: Path, name: str = "reserve.sqlite3") -> _World:
    database = build_database(tmp_path / name)
    principal = alice()
    return _World(database, sqlite_provider(database), principal, grants_for(principal))


def _budget_row(database: Path, key: str = "B-1") -> tuple[object, ...]:
    with closing(sqlite3.connect(database)) as connection:
        return connection.execute(
            "SELECT ceiling, reserved, available_after_reservation, "
            "available_source_key, available_source_revision, "
            "available_source_ceiling_minor, available_reserved_after_minor, version "
            "FROM budgets WHERE id = ?",
            (key,),
        ).fetchone()


def _order_row(database: Path, key: str = "PO-1") -> tuple[object, ...]:
    with closing(sqlite3.connect(database)) as connection:
        return connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders WHERE id = ?",
            (key,),
        ).fetchone()


def _ledger_count(database: Path) -> int:
    with closing(sqlite3.connect(database)) as connection:
        row = connection.execute("SELECT COUNT(*) FROM request_ledger").fetchone()
    assert row is not None
    return int(row[0])


def _approve(world: _World, amount: MinorMoney, *, limit_budget_key: str = "B-1") -> object:
    order = next(
        row for row in consumer.find_orders(world.provider, world.principal, world.grants).rows
    )
    budget = consumer.find_budget(world.provider, world.principal, world.grants)
    limit = consumer.find_budget_limit(
        world.provider, world.principal, world.grants, limit_budget_key
    )
    return consumer.approve(
        provider=world.provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=world.principal,
        grants=world.grants,
        order=order.as_ref(),
        budget=budget.as_ref(),
        limit=limit.as_ref(),
        reason="derived budget check",
        amount=amount,
        request_key="tenant-a:alice:approve:PO-1:derived-001",
    )


def _raw_set(database: Path, statement: str, parameters: tuple[object, ...]) -> None:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(statement, parameters)
        connection.commit()


def test_commit_persists_derived_and_provenance_from_the_limit_source(tmp_path: Path) -> None:
    world = _world(tmp_path)
    # Finance lowers the limit to 90_000 (revision 2); the legacy Budget
    # ceiling stays 100_000 and must not feed the decision. Reserved before
    # is seeded at 10_000 by a raw manifest edit.
    officer = finance_officer()
    officer_grants = {LIMIT_KEY: limit_grant(officer)}
    limit_row = consumer.find_budget_limit(world.provider, officer, officer_grants, "B-1")  # type: ignore[arg-type]
    set_result = invoke(
        linked=linked_graph(),
        action=SET_LIMIT_KEY,
        bound=bound_set_budget_limit(),
        provider=world.provider,
        principal=officer,
        grants={LIMIT_KEY: limit_grant(officer)},
        parameters={
            "limit": limit_row.as_ref(),
            "ceiling": MinorMoney("USD", 90_000),
            "expectedVersion": limit_row.instance_version,
        },
        request_key="tenant-a:frank:set-limit:derived-001",
    )
    assert set_result.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    _raw_set(world.database, "UPDATE budgets SET reserved = 10000 WHERE id = 'B-1'", ())

    result = _approve(world, MinorMoney.from_decimal(Decimal("25000"), "USD"))

    assert result.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    # reserved_after = 10_000 + 25_000 = 35_000; derived = 90_000 - 35_000.
    assert _budget_row(world.database) == (
        100_000,
        35_000,
        55_000,
        "BL-1",
        2,
        90_000,
        35_000,
        2,
    )
    assert _order_row(world.database) == ("APPROVED", 25_000, 2)
    assert _ledger_count(world.database) == 2


def test_legacy_ceiling_does_not_authorize_when_the_limit_is_insufficient(
    tmp_path: Path,
) -> None:
    world = _world(tmp_path)
    _raw_set(world.database, "UPDATE budget_limits SET ceiling = 30000 WHERE id = 'BL-1'", ())
    _raw_set(world.database, "UPDATE budgets SET reserved = 10000 WHERE id = 'B-1'", ())
    before = (_budget_row(world.database), _order_row(world.database))

    result = _approve(world, MinorMoney.from_decimal(Decimal("25000"), "USD"))

    # 10_000 + 25_000 > 30_000 limit, although the legacy 100_000 ceiling
    # would have allowed it: the decision follows the limit source only.
    assert result.attempt.code == "REJECTED"  # type: ignore[attr-defined]
    assert result.attempt.detail == "budget_insufficient"  # type: ignore[attr-defined]
    assert (_budget_row(world.database), _order_row(world.database)) == before
    assert _ledger_count(world.database) == 0


def test_wrong_currency_amount_is_refused_without_coercion(tmp_path: Path) -> None:
    world = _world(tmp_path)
    before = (_budget_row(world.database), _order_row(world.database))

    result = _approve(world, MinorMoney("EUR", 25_000))

    assert result.attempt.code == "REJECTED"  # type: ignore[attr-defined]
    assert result.attempt.detail == "currency_mismatch"  # type: ignore[attr-defined]
    assert (_budget_row(world.database), _order_row(world.database)) == before
    assert _ledger_count(world.database) == 0


def test_limit_serving_another_budget_is_refused(tmp_path: Path) -> None:
    world = _world(tmp_path)
    _raw_set(
        world.database,
        "INSERT INTO budget_limits (id, tenant, scope, budget_key, ceiling, version) "
        "VALUES ('BL-2', ?, 'team-1', 'B-2', 100000, 1)",
        (TENANT_A,),
    )
    before = (_budget_row(world.database), _order_row(world.database))

    result = _approve(world, MinorMoney("USD", 25_000), limit_budget_key="B-2")

    assert result.attempt.code == "REJECTED"  # type: ignore[attr-defined]
    assert result.attempt.detail == "limit_source_mismatch"  # type: ignore[attr-defined]
    assert (_budget_row(world.database), _order_row(world.database)) == before
    assert _ledger_count(world.database) == 0


def test_reserved_after_overflow_is_refused_before_mutation(tmp_path: Path) -> None:
    world = _world(tmp_path)
    _raw_set(
        world.database,
        "UPDATE budget_limits SET ceiling = ? WHERE id = 'BL-1'",
        (MAX_I64,),
    )
    _raw_set(
        world.database,
        "UPDATE budgets SET reserved = ? WHERE id = 'B-1'",
        (MAX_I64 - 10,),
    )
    before = (_budget_row(world.database), _order_row(world.database))

    result = _approve(world, MinorMoney("USD", 100))

    assert result.attempt.code == "REJECTED"  # type: ignore[attr-defined]
    assert result.attempt.detail == "amount_out_of_range"  # type: ignore[attr-defined]
    assert (_budget_row(world.database), _order_row(world.database)) == before
    assert _ledger_count(world.database) == 0


@pytest.mark.parametrize(
    ("ceiling", "reason"),
    [
        (-5, "limit_ceiling_out_of_range"),
        ("not-a-number", "limit_ceiling_invalid"),
    ],
)
def test_corrupt_limit_ceiling_is_refused_without_coercion(
    tmp_path: Path, ceiling: object, reason: str
) -> None:
    world = _world(tmp_path, name=f"corrupt-{reason}.sqlite3")
    _raw_set(
        world.database,
        "UPDATE budget_limits SET ceiling = ? WHERE id = 'BL-1'",
        (ceiling,),
    )
    before = (_order_row(world.database), _ledger_count(world.database))

    result = _approve(world, MinorMoney("USD", 25_000))

    assert result.attempt.code == "REJECTED"  # type: ignore[attr-defined]
    assert result.attempt.detail == reason  # type: ignore[attr-defined]
    assert (_order_row(world.database), _ledger_count(world.database)) == before


def test_requester_cannot_supply_the_derived_value(tmp_path: Path) -> None:
    world = _world(tmp_path)
    order = next(
        row for row in consumer.find_orders(world.provider, world.principal, world.grants).rows
    )
    budget = consumer.find_budget(world.provider, world.principal, world.grants)
    limit = consumer.find_budget_limit(world.provider, world.principal, world.grants, "B-1")
    before = (_budget_row(world.database), _order_row(world.database))

    result = invoke(
        linked=linked_graph(),
        action=APPROVE_KEY,
        bound=bound_approval(),
        provider=world.provider,
        principal=world.principal,
        grants=world.grants,
        parameters={
            "order": order.as_ref(),
            "budget": budget.as_ref(),
            "limit": limit.as_ref(),
            "reason": "derived budget check",
            "amount": MinorMoney("USD", 25_000),
            "available_after_reservation": MinorMoney("USD", 1),
        },
        request_key="tenant-a:alice:approve:PO-1:derived-injected",
    )

    assert result.attempt.code == "DENIED"
    assert (_budget_row(world.database), _order_row(world.database)) == before
    assert _ledger_count(world.database) == 0


def test_typed_limit_ceiling_uses_the_same_formula(tmp_path: Path) -> None:
    """A typed ``MinorMoney`` ceiling from the codec path computes identically."""
    registered: dict[str, object] = {}

    guarded: list[object] = []

    class _UoW:
        def register_mutation(self, obj: object, **fields: object) -> None:
            registered.update(fields)

        def register_guard(self, obj: object) -> None:
            guarded.append(obj)

    class _Ctx:
        uow = _UoW()

        @staticmethod
        def require(condition: bool, *, reason: str) -> None:
            if not condition:
                raise AssertionError(reason)

    budget = SimpleNamespace(key="B-1", version=3, reserved=10_000)
    limit = SimpleNamespace(
        key="BL-1",
        version=2,
        budget_key="B-1",
        ceiling=MinorMoney("USD", 90_000),
    )
    runtime.ReserveBudget().handler(
        cast(HandlerCtx, _Ctx()),
        cast(runtime.Budget, budget),
        cast(runtime.BudgetLimit, limit),
        MinorMoney("USD", 25_000),
        3,
    )
    assert registered == {
        "reserved": 35_000,
        "available_after_reservation": MinorMoney("USD", 55_000),
        "available_source_key": "BL-1",
        "available_source_revision": 2,
        "available_source_ceiling_minor": 90_000,
        "available_reserved_after_minor": 35_000,
        "expectedVersion": 3,
    }
    assert guarded == [limit]


def test_field_layout_persists_derived_on_renamed_columns(tmp_path: Path) -> None:
    database = build_field_database(tmp_path / "field-reserve.sqlite3")
    provider = field_provider(database)
    principal = alice()
    grants = grants_for(principal)
    order = next(row for row in consumer.find_orders(provider, principal, grants).rows)  # type: ignore[arg-type]
    budget = consumer.find_budget(provider, principal, grants)  # type: ignore[arg-type]
    limit = consumer.find_budget_limit(provider, principal, grants, "B-1")  # type: ignore[arg-type]

    result = consumer.approve(
        provider=provider,  # type: ignore[arg-type]
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order.as_ref(),
        budget=budget.as_ref(),
        limit=limit.as_ref(),
        reason="field layout derived check",
        amount=MinorMoney("USD", 40_000),
        request_key="tenant-a:alice:approve:PO-1:field-derived-001",
    )

    assert result.attempt.code == "COMMITTED"
    with closing(sqlite3.connect(database)) as connection:
        row = connection.execute(
            "SELECT reserved_minor, avail_after_minor, avail_src_key, avail_src_rev, "
            "avail_ceiling_minor, avail_reserved_minor, rev FROM budget_doc "
            "WHERE budget_key = 'B-1'"
        ).fetchone()
    assert row == (40_000, 60_000, "BL-1", 1, 100_000, 40_000, 2)


def test_derived_group_is_not_in_the_typed_read_schema() -> None:
    # The approved contract serves no derived value through projection or
    # Function reads; the typed schema is the surface those reads project
    # from, so the group must stay out of it until a later read contract.
    assert all(name not in typed_budget_schema().fields for name in DERIVED_FIELDS)


def test_reserve_without_reserve_permission_is_denied(tmp_path: Path) -> None:
    world = _world(tmp_path)
    budget = consumer.find_budget(world.provider, world.principal, world.grants)
    limit = consumer.find_budget_limit(world.provider, world.principal, world.grants, "B-1")
    officer = finance_officer()
    before = _budget_row(world.database)

    result = invoke(
        linked=linked_graph(),
        action=RESERVE_KEY,
        bound=bind_action(published_snapshot(), deployment(), RESERVE_KEY),
        provider=world.provider,
        principal=officer,
        grants={
            LIMIT_KEY: limit_grant(officer),
            DefinitionKey("finance.budget", "1.0.0"): ReadGrant(
                officer.identity,
                DefinitionKey("finance.budget", "1.0.0"),
                officer.tenant,
                ("team-1",),
                "finance.budget.read",
            ),
        },
        parameters={
            "budget": budget.as_ref(),
            "limit": limit.as_ref(),
            "amount": MinorMoney("USD", 1_000),
            "expectedVersion": budget.instance_version,
        },
        request_key="tenant-a:frank:reserve:derived-001",
    )

    # A limit read (and even limit write) grant never implies reserve authority.
    assert result.attempt.code == "DENIED"
    assert _budget_row(world.database) == before
