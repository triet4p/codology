"""Focused checks for link binding, physical referential integrity and visibility.

The shipped Procurement/Finance declarations, handlers and consumer are reused.
Only the physical DDL, a link preflight and a fixture-only one-to-one relation
are added, so a passing case proves the binding and database boundary rather
than a rewritten business layer.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from codology.actions.binding import Capability, SessionPlan
from codology.actions.ledger import LedgerEntry, RequestScope
from codology.actions.ports import ApplyResult, Assignment, GuardedWrite
from codology.actions.uow import commit_guarded_writes
from codology.adapters.sqlite.provider import ConstraintViolation
from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import LinkMappingDrift
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding, OrderBy, UnsupportedSecureQuery, query
from conformance.fixtures import SCOPE_TEAM_1, TENANT_A, TENANT_B
from conformance.links import (
    ACCOUNT_BINDING,
    ACCOUNT_KEY,
    LINK_BINDINGS,
    LINK_BUDGET_BINDING,
    LINK_ORDER_BINDING,
    LINK_SCHEMA,
    LINK_SESSION,
    ONE_TO_ONE_BINDINGS,
    PROFILE_BINDING,
    PROFILE_KEY,
    LinkObserver,
    build_link_database,
    build_one_to_one_database,
    link_provider,
    one_to_one_links,
    one_to_one_provider,
    procurement_links,
    validate_link_bindings,
)
from examples.atomic_approval.wiring import APPROVE_KEY, BUDGET_KEY, ORDER_KEY, alice, grants_for
from examples.procurement_finance import runtime

ORDER_PLAN = SessionPlan(
    "link-db",
    LINK_SESSION,
    frozenset({Capability.ATOMIC_TRANSACTION}),
    (ORDER_KEY,),
)
ACCOUNT_PLAN = SessionPlan(
    "link-db",
    LINK_SESSION,
    frozenset({Capability.ATOMIC_TRANSACTION}),
    (ACCOUNT_KEY,),
)
LEDGER_SCOPE = RequestScope(TENANT_A, "alice", APPROVE_KEY.identity)
LEDGER_KEY = "link:request:001"


def _order_write(
    key: str,
    *,
    budget_id: str | None = None,
    status: str | None = None,
    version: int = 1,
) -> GuardedWrite:
    changes: list[Assignment] = []
    if budget_id is not None:
        changes.append(Assignment("budget_id", "set", budget_id))
    if status is not None:
        changes.append(Assignment("status", "set", status))
    return GuardedWrite(
        ORDER_KEY.identity,
        key,
        version,
        tuple(changes),
        tenant=TENANT_A,
        scopes=(SCOPE_TEAM_1,),
    )


def _account_write(key: str, profile_id: str | None, *, version: int = 1) -> GuardedWrite:
    return GuardedWrite(
        ACCOUNT_KEY.identity,
        key,
        version,
        (Assignment("profile_id", "set", profile_id),),
        tenant=TENANT_A,
        scopes=(SCOPE_TEAM_1,),
    )


def _ledger_entry() -> LedgerEntry:
    return LedgerEntry(
        LEDGER_SCOPE,
        LEDGER_KEY,
        "intent-fingerprint",
        "execution-link-001",
        APPROVE_KEY.version,
        "COMMITTED",
        "{}",
    )


def _references(rows: tuple[dict[str, object], ...], column: str) -> dict[str, int]:
    counted: dict[str, int] = {}
    for row in rows:
        value = row[column]
        if isinstance(value, str):
            counted[value] = counted.get(value, 0) + 1
    return counted


def test_link_bindings_match_declared_versions_visibility_and_constraints(
    tmp_path: Path,
) -> None:
    database = build_link_database(tmp_path / "many.sqlite3")
    validated = validate_link_bindings(procurement_links(), LINK_BINDINGS, database)
    assert [(edge.name, edge.target, edge.unique_target) for edge in validated.edges] == [
        ("budget", BUDGET_KEY, False)
    ]
    assert [(edge.cardinality, edge.optionality) for edge in validated.edges] == [
        ("one", "optional")
    ]

    with closing(sqlite3.connect(database)) as connection:
        foreign_keys = connection.execute("PRAGMA foreign_key_list(purchase_orders)").fetchall()
    assert {(str(row[2]), str(row[3]), str(row[4])) for row in foreign_keys} == {
        ("budgets", "tenant", "tenant"),
        ("budgets", "budget_id", "id"),
    }

    one_to_one = build_one_to_one_database(tmp_path / "one.sqlite3")
    validated = validate_link_bindings(one_to_one_links(), ONE_TO_ONE_BINDINGS, one_to_one)
    assert [(edge.name, edge.target, edge.unique_target) for edge in validated.edges] == [
        ("profile", PROFILE_KEY, True)
    ]
    assert [(edge.cardinality, edge.optionality) for edge in validated.edges] == [
        ("one", "optional")
    ]
    with closing(sqlite3.connect(one_to_one)) as connection:
        indexes = connection.execute("PRAGMA index_list(ledger_accounts)").fetchall()
        unique = {str(row[1]) for row in indexes if int(row[2]) == 1}
    assert "ledger_accounts_profile" in unique


@pytest.mark.parametrize(
    "binding",
    [
        replace(LINK_ORDER_BINDING, version="2.0.0"),
        replace(
            LINK_ORDER_BINDING,
            links=(LinkBinding("budget_view", BUDGET_KEY, "navigable", "budget_id"),),
        ),
        replace(
            LINK_ORDER_BINDING,
            links=(
                LinkBinding(
                    "budget",
                    DefinitionKey(BUDGET_KEY.identity, "2.0.0"),
                    "navigable",
                    "budget_id",
                ),
            ),
        ),
        replace(
            LINK_ORDER_BINDING,
            links=(LinkBinding("budget", BUDGET_KEY, "internal", "budget_id"),),
        ),
        replace(
            LINK_ORDER_BINDING,
            links=(LinkBinding("budget", BUDGET_KEY, "navigable", "budget_ref"),),
        ),
        replace(
            LINK_ORDER_BINDING,
            links=(
                LinkBinding("budget", BUDGET_KEY, "navigable", "budget_id", unique_target=True),
            ),
        ),
        replace(LINK_ORDER_BINDING, tenant_column="scope"),
        replace(
            LINK_ORDER_BINDING,
            links=(
                LinkBinding(
                    "budget",
                    DefinitionKey("finance.other_budget", "1.0.0"),
                    "navigable",
                    "budget_id",
                ),
            ),
        ),
    ],
)
def test_wrong_endpoint_visibility_or_constraint_claim_fails_closed(
    tmp_path: Path,
    binding: ResourceBinding,
) -> None:
    database = build_link_database(tmp_path / "wrong.sqlite3")
    with pytest.raises(LinkMappingDrift):
        validate_link_bindings(
            procurement_links(),
            (binding, LINK_BUDGET_BINDING),
            database,
        )


def test_missing_or_misdirected_foreign_key_fails_closed(tmp_path: Path) -> None:
    absent = LINK_SCHEMA.replace(
        ",\n    FOREIGN KEY (tenant, budget_id) REFERENCES budgets (tenant, id)",
        "",
    )
    misdirected = LINK_SCHEMA.replace(
        "REFERENCES budgets (tenant, id)",
        "REFERENCES purchase_orders (tenant, id)",
    )
    tenant_misdirected = LINK_SCHEMA.replace(
        "REFERENCES budgets (tenant, id)",
        "REFERENCES budgets (scope, id)",
    )
    for index, schema in enumerate((absent, misdirected, tenant_misdirected)):
        database = build_link_database(tmp_path / f"fk-{index}.sqlite3", schema=schema)
        with pytest.raises(LinkMappingDrift):
            validate_link_bindings(procurement_links(), LINK_BINDINGS, database)


@pytest.mark.parametrize(
    "binding",
    [
        replace(LINK_ORDER_BINDING, tenant_column="id"),
        replace(LINK_ORDER_BINDING, scope_column="tenant"),
    ],
)
def test_link_preflight_rejects_ambiguous_endpoint_columns(
    tmp_path: Path, binding: ResourceBinding
) -> None:
    database = build_link_database(tmp_path / "ambiguous.sqlite3")
    with pytest.raises(LinkMappingDrift, match="ambiguously"):
        validate_link_bindings(
            procurement_links(), (binding, LINK_BUDGET_BINDING), database
        )


def test_declared_internal_link_cannot_be_mapped_navigable(tmp_path: Path) -> None:
    database = build_one_to_one_database(tmp_path / "visibility.sqlite3")
    profile = replace(
        PROFILE_BINDING,
        columns=("tier", "account_id"),
        links=(LinkBinding("account", ACCOUNT_KEY, "navigable", "account_id"),),
    )
    with pytest.raises(LinkMappingDrift):
        validate_link_bindings(one_to_one_links(), (ACCOUNT_BINDING, profile), database)


def test_missing_destination_binding_fails_closed(tmp_path: Path) -> None:
    database = build_link_database(tmp_path / "missing.sqlite3")
    with pytest.raises(LinkMappingDrift):
        validate_link_bindings(procurement_links(), (LINK_ORDER_BINDING,), database)


def test_unclaimed_target_uniqueness_is_rejected(tmp_path: Path) -> None:
    database = build_one_to_one_database(tmp_path / "unclaimed.sqlite3")
    binding = replace(
        ACCOUNT_BINDING,
        links=(LinkBinding("profile", PROFILE_KEY, "navigable", "profile_id"),),
    )
    with pytest.raises(LinkMappingDrift):
        validate_link_bindings(one_to_one_links(), (binding, PROFILE_BINDING), database)


def test_declared_navigable_link_is_still_not_traversable(tmp_path: Path) -> None:
    database = build_link_database(tmp_path / "traverse.sqlite3")
    provider = link_provider(database)
    principal = alice()
    grants = grants_for(principal)
    before = LinkObserver(database).rows("purchase_orders")

    with pytest.raises(UnsupportedSecureQuery):
        query(
            provider=provider,
            principal=principal,
            grant=grants[ORDER_KEY],
            from_=ORDER_KEY,
            target=runtime.PurchaseOrder,
            order=OrderBy("created_at"),
            traverse="budget",
        )

    assert LinkObserver(database).rows("purchase_orders") == before


def test_many_to_one_accepts_several_sources_for_one_target(tmp_path: Path) -> None:
    database = build_link_database(tmp_path / "many-to-one.sqlite3")
    results = commit_guarded_writes(
        link_provider(database),
        ORDER_PLAN,
        (_order_write("PO-1", budget_id="B-1"), _order_write("PO-2", budget_id="B-1")),
    )

    assert len(results) == 2
    assert all(result.rowcount == 1 for result in results)
    assert len({result.transaction for result in results}) == 1
    observer = LinkObserver(database)
    orders = {
        str(row["id"]): row for row in observer.rows("purchase_orders") if row["tenant"] == TENANT_A
    }
    assert orders["PO-1"]["budget_id"] == orders["PO-2"]["budget_id"] == "B-1"
    assert orders["PO-1"]["version"] == orders["PO-2"]["version"] == 2
    assert observer.count("budgets") == 2


def test_dangling_reference_rolls_back_the_whole_unit_and_ledger(tmp_path: Path) -> None:
    database = build_link_database(tmp_path / "dangling.sqlite3")
    provider = link_provider(database)

    with pytest.raises(ConstraintViolation):
        commit_guarded_writes(
            provider,
            ORDER_PLAN,
            (
                _order_write("PO-2", status="APPROVED"),
                _order_write("PO-1", budget_id="B-DELETED"),
            ),
            entry=_ledger_entry(),
        )

    observer = LinkObserver(database)
    order = observer.row("purchase_orders", TENANT_A, "PO-2")
    assert order is not None
    assert (order["status"], order["version"], order["budget_id"]) == (
        "PENDING_APPROVAL",
        1,
        None,
    )
    target = observer.row("purchase_orders", TENANT_A, "PO-1")
    assert target is not None
    assert (target["budget_id"], target["version"]) == (None, 1)
    assert observer.count("request_ledger") == 0
    assert provider.lookup(LEDGER_SCOPE, LEDGER_KEY) is None


def test_cross_tenant_reference_is_rejected_by_the_composite_key(tmp_path: Path) -> None:
    database = build_link_database(tmp_path / "cross-tenant.sqlite3")
    with pytest.raises(ConstraintViolation):
        commit_guarded_writes(
            link_provider(database),
            ORDER_PLAN,
            (_order_write("PO-1", budget_id="B-9"),),
        )

    observer = LinkObserver(database)
    order = observer.row("purchase_orders", TENANT_A, "PO-1")
    assert order is not None
    assert (order["budget_id"], order["version"]) == (None, 1)
    other = observer.row("budgets", TENANT_B, "B-9")
    assert other is not None
    assert other["version"] == 1


def test_unique_target_rejects_a_second_source_for_one_target(tmp_path: Path) -> None:
    database = build_one_to_one_database(tmp_path / "one-to-one.sqlite3")
    committed = commit_guarded_writes(
        one_to_one_provider(database),
        ACCOUNT_PLAN,
        (_account_write("AC-1", "BP-1"),),
    )
    assert len(committed) == 1 and committed[0].rowcount == 1

    with pytest.raises(ConstraintViolation):
        commit_guarded_writes(
            one_to_one_provider(database),
            ACCOUNT_PLAN,
            (_account_write("AC-2", "BP-1"),),
        )

    observer = LinkObserver(database)
    accounts = tuple(
        {
            "id": str(row["id"]),
            "profile_id": row["profile_id"],
            "version": row["version"],
        }
        for row in observer.rows("ledger_accounts")
        if row["tenant"] == TENANT_A
    )
    first = next(row for row in accounts if row["id"] == "AC-1")
    second = next(row for row in accounts if row["id"] == "AC-2")
    assert (first["profile_id"], first["version"]) == ("BP-1", 2)
    assert (second["profile_id"], second["version"]) == (None, 1)
    assert _references(accounts, "profile_id") == {"BP-1": 1}


def test_concurrent_contenders_cannot_break_target_uniqueness(tmp_path: Path) -> None:
    database = build_one_to_one_database(tmp_path / "contended.sqlite3")
    barrier = threading.Barrier(2)
    outcomes: dict[str, tuple[ApplyResult, ...] | ConstraintViolation] = {}

    def run(key: str) -> None:
        provider = one_to_one_provider(database)
        barrier.wait()
        try:
            outcomes[key] = commit_guarded_writes(
                provider,
                ACCOUNT_PLAN,
                (_account_write(key, "BP-1"),),
            )
        except ConstraintViolation as error:
            outcomes[key] = error

    threads = [threading.Thread(target=run, args=(key,)) for key in ("AC-1", "AC-2")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
        assert not thread.is_alive()

    committed = [value for value in outcomes.values() if isinstance(value, tuple)]
    refused = [value for value in outcomes.values() if isinstance(value, ConstraintViolation)]
    assert len(committed) == 1
    assert len(refused) == 1

    observer = LinkObserver(database)
    accounts = tuple(
        {"id": str(row["id"]), "profile_id": row["profile_id"], "version": row["version"]}
        for row in observer.rows("ledger_accounts")
        if row["tenant"] == TENANT_A
    )
    assert _references(accounts, "profile_id") == {"BP-1": 1}
    assert sum(1 for row in accounts if row["version"] == 1) == 1
    assert observer.row("billing_profiles", TENANT_A, "BP-1") is not None
    assert observer.row("billing_profiles", TENANT_A, "BP-2") is not None
