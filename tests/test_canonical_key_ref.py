"""Focused checks for canonical keys, ref provenance and fail-closed duplicates.

The shipped declarations, handlers, wiring and consumer are reused. Only the
physical key columns and the duplicate DDL vary, so a passing case proves the
read boundary rather than a rewritten business layer.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from codology import DefinitionKey, Principal, ReadGrant
from codology.actions.engine import invoke
from codology.adapters.sqlite.provider import DuplicateKey
from codology.money import MinorMoney
from codology.read.query import Comparison, OrderBy, query
from conformance.canonical import (
    CANONICAL_BUDGET_FIELDS,
    CANONICAL_ORDER_FIELDS,
    DUPLICATE_ORDERS,
    DUPLICATE_SCHEMA,
    CanonicalObserver,
    build_canonical_database,
    canonical_provider,
)
from conformance.fieldmap import FieldMappedProvider, MappingDrift
from conformance.fixtures import SCOPE_TEAM_1, SCOPE_TEAM_2, TENANT_A, TENANT_B
from examples.atomic_approval import consumer
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    APPROVE_PERMISSION,
    BUDGET_KEY,
    ORDER_KEY,
    READ_BUDGET,
    READ_ORDER,
    RESERVE_PERMISSION,
    SESSION,
    alice,
    bound_approval,
    grants_for,
    linked_graph,
)
from examples.procurement_finance import runtime

AMOUNT = MinorMoney.from_decimal(Decimal("40000"), "USD")


def _principal(identity: str, tenant: str) -> Principal:
    return Principal(
        identity,
        tenant,
        frozenset({READ_ORDER, READ_BUDGET, APPROVE_PERMISSION, RESERVE_PERMISSION}),
    )


def _grants(principal: Principal, scopes: tuple[str, ...]) -> dict[DefinitionKey, ReadGrant]:
    return {
        ORDER_KEY: ReadGrant(principal.identity, ORDER_KEY, principal.tenant, scopes, READ_ORDER),
        BUDGET_KEY: ReadGrant(
            principal.identity, BUDGET_KEY, principal.tenant, scopes, READ_BUDGET
        ),
    }


def _invoke(
    provider: FieldMappedProvider,
    principal: Principal,
    grants: dict[DefinitionKey, ReadGrant],
    order: object,
    budget: object,
    *,
    request_key: str = "canonical:approve:001",
) -> object:
    try:
        limit_ref: object = consumer.find_budget_limit(
            provider, principal, grants, str(getattr(budget, "key", "B-1"))
        ).as_ref()
    except Exception:
        limit_ref = budget

    return invoke(
        linked=linked_graph(),
        action=APPROVE_KEY,
        bound=bound_approval(),
        provider=provider,
        principal=principal,
        grants=grants,
        parameters={
            "order": order,
            "budget": budget,
            "limit": limit_ref,
            "reason": "canonical key check",
            "amount": AMOUNT,
        },
        request_key=request_key,
    )


def test_canonical_key_survives_key_column_rename_and_ref_round_trip(tmp_path: Path) -> None:
    database = build_canonical_database(tmp_path / "rename.sqlite3")
    provider = canonical_provider(database)
    principal = alice()
    order = next(
        row
        for row in consumer.find_orders(provider, principal, grants_for(principal)).rows
        if row.key == "PO-1"
    )
    ref = order.as_ref()

    assert (ref.definition, ref.key, ref.instance_version) == (ORDER_KEY, "PO-1", 1)
    resolved = provider.resolve(ref, grants_for(principal)[ORDER_KEY])
    assert resolved is not None
    assert (resolved.definition, resolved.key, resolved.instance_version) == (
        ORDER_KEY,
        "PO-1",
        1,
    )
    assert (
        resolved.as_ref().definition,
        resolved.as_ref().key,
        resolved.as_ref().instance_version,
    ) == (ORDER_KEY, "PO-1", 1)

    physical = set(CANONICAL_ORDER_FIELDS.fields.values())
    assert not (set(order.values) & physical)
    with closing(sqlite3.connect(database)) as connection:
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(po_record)")}
    assert "canonical_key" in columns and "po_key" not in columns
    assert "rev" in columns and "version" not in columns


def test_same_key_is_valid_across_tenant_and_type_but_not_twice_in_one_tenant(
    tmp_path: Path,
) -> None:
    database = build_canonical_database(tmp_path / "scope.sqlite3")
    observer = CanonicalObserver(database)
    assert len(observer.rows("order", TENANT_A, "PO-1")) == 1
    assert len(observer.rows("order", TENANT_B, "PO-1")) == 1
    assert len(observer.rows("budget", TENANT_A, "PO-1")) == 1

    provider = canonical_provider(database)
    principal_a = _principal("alice-a", TENANT_A)
    page_a = query(
        provider=provider,
        principal=principal_a,
        grant=_grants(principal_a, (SCOPE_TEAM_1,))[ORDER_KEY],
        from_=ORDER_KEY,
        target=runtime.PurchaseOrder,
        order=OrderBy("created_at"),
        count_requested=True,
    )
    assert [row.key for row in page_a.rows] == ["PO-1", "PO-2"]
    assert page_a.count == 2

    principal_b = _principal("alice-b", TENANT_B)
    page_b = query(
        provider=provider,
        principal=principal_b,
        grant=_grants(principal_b, (SCOPE_TEAM_2,))[ORDER_KEY],
        from_=ORDER_KEY,
        target=runtime.PurchaseOrder,
        order=OrderBy("created_at"),
        predicate=Comparison("id", "==", "PO-1"),
        count_requested=True,
    )
    assert [(row.key, row.instance_version) for row in page_b.rows] == [("PO-1", 7)]
    assert page_b.count == 1

    # A second row with the same key and type in tenant A, in another scope,
    # is rejected by the normal DDL rather than silently permitted.
    with closing(sqlite3.connect(database)) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO po_record "
                "(canonical_key, tenant_id, scope_id, po_status, approved_amt, created_epoch, rev) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("PO-1", TENANT_A, SCOPE_TEAM_2, "PENDING_APPROVAL", None, 9, 1),
            )
        connection.rollback()
    assert len(observer.rows("order", TENANT_A, "PO-1")) == 1


def test_duplicate_without_constraint_refuses_before_page_count_and_ref(
    tmp_path: Path,
) -> None:
    database = build_canonical_database(
        tmp_path / "duplicate.sqlite3", schema=DUPLICATE_SCHEMA, orders=DUPLICATE_ORDERS
    )
    observer = CanonicalObserver(database)
    assert len(observer.rows("order", TENANT_A, "PO-1")) == 2
    provider = canonical_provider(database)
    principal = alice()
    grant = grants_for(principal)[ORDER_KEY]

    with pytest.raises(DuplicateKey, match="duplicate canonical key"):
        query(
            provider=provider,
            principal=principal,
            grant=grant,
            from_=ORDER_KEY,
            target=runtime.PurchaseOrder,
            order=OrderBy("created_at"),
            predicate=Comparison("id", "==", "PO-1"),
            count_requested=True,
        )

    # A ref issued from clean state must not resolve against the duplicate.
    clean = build_canonical_database(tmp_path / "clean.sqlite3")
    clean_ref = (
        consumer.find_orders(canonical_provider(clean), principal, grants_for(principal))
        .rows[0]
        .as_ref()
    )
    assert provider.resolve(clean_ref, grant) is None
    assert observer.count("order") == len(DUPLICATE_ORDERS)


def test_missing_key_and_bad_key_mapping_fail_closed(tmp_path: Path) -> None:
    database = build_canonical_database(tmp_path / "missing.sqlite3")
    provider = canonical_provider(database)
    principal = alice()
    grants = grants_for(principal)
    order = next(
        row for row in consumer.find_orders(provider, principal, grants).rows if row.key == "PO-2"
    )
    ref = order.as_ref()
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("DELETE FROM po_record WHERE canonical_key = 'PO-2'")
        connection.commit()
    assert provider.resolve(ref, grants[ORDER_KEY]) is None

    bad_fields = dict(CANONICAL_ORDER_FIELDS.fields)
    bad_fields["id"] = "no_such_key_column"
    with pytest.raises(MappingDrift):
        FieldMappedProvider(
            database=database,
            session=SESSION,
            maps=(
                replace(CANONICAL_ORDER_FIELDS, fields=bad_fields),
                CANONICAL_BUDGET_FIELDS,
            ),
        )
    assert CanonicalObserver(database).count("order") == 4


def test_ref_from_tenant_a_cannot_resolve_or_invoke_in_tenant_b(tmp_path: Path) -> None:
    database = build_canonical_database(tmp_path / "cross-tenant.sqlite3")
    provider = canonical_provider(database)
    observer = CanonicalObserver(database)
    owner = alice()
    ref_a = consumer.find_orders(provider, owner, grants_for(owner)).rows[0].as_ref()

    caller_b = _principal("bob-b", TENANT_B)
    grants_b = _grants(caller_b, (SCOPE_TEAM_2,))
    assert provider.resolve(ref_a, grants_b[ORDER_KEY]) is None
    budget_b = consumer.find_budget(provider, caller_b, grants_b, "B-1").as_ref()
    assert budget_b.key == "B-1"

    result = _invoke(provider, caller_b, grants_b, ref_a, budget_b, request_key="cross:tenant:001")

    assert getattr(getattr(result, "attempt", None), "code", None) == "DENIED"

    assert getattr(result, "execution", None) is None
    assert len(observer.rows("order", TENANT_A, "PO-1")) == 1
    assert observer.rows("order", TENANT_A, "PO-1")[0]["status"] == "PENDING_APPROVAL"
    assert observer.rows("budget", TENANT_B, "B-1")[0]["reserved"] == 0


def test_scope_and_type_mismatched_refs_are_denied(tmp_path: Path) -> None:
    database = build_canonical_database(tmp_path / "mismatch.sqlite3")
    provider = canonical_provider(database)
    principal = alice()
    grants_a = grants_for(principal)
    ref_team_1 = consumer.find_orders(provider, principal, grants_a).rows[0].as_ref()
    grant_team_2 = grants_for(principal, scopes=(SCOPE_TEAM_2,))[ORDER_KEY]
    assert provider.resolve(ref_team_1, grant_team_2) is None

    budget_team_2 = consumer.find_budget(
        provider, principal, grants_for(principal, scopes=(SCOPE_TEAM_2,)), "PO-1"
    ).as_ref()
    result = _invoke(
        provider,
        principal,
        grants_for(principal, scopes=(SCOPE_TEAM_2,)),
        ref_team_1,
        budget_team_2,
        request_key="cross:scope:001",
    )

    assert getattr(getattr(result, "attempt", None), "code", None) == "DENIED"

    budget_ref = consumer.find_budget(provider, principal, grants_a, "B-1").as_ref()
    wrong_type = _invoke(
        provider, principal, grants_a, budget_ref, budget_ref, request_key="wrong:type:001"
    )

    assert getattr(getattr(wrong_type, "attempt", None), "code", None) == "DENIED"


def test_valid_refs_still_commit_through_the_shared_consumer(tmp_path: Path) -> None:
    database = build_canonical_database(tmp_path / "valid.sqlite3")
    provider = canonical_provider(database)
    principal = alice()
    grants = grants_for(principal)
    order = next(
        row for row in consumer.find_orders(provider, principal, grants).rows if row.key == "PO-1"
    )
    budget = consumer.find_budget(provider, principal, grants, "B-1")
    result = consumer.approve(
        provider=provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order.as_ref(),
        budget=budget.as_ref(),
        limit=consumer.find_budget_limit(provider, principal, grants, "B-1").as_ref(),
        reason="canonical key round trip",
        amount=AMOUNT,
        request_key="canonical:commit:001",
    )
    assert result.attempt.code == "COMMITTED"

    observer = CanonicalObserver(database)
    assert observer.rows("order", TENANT_A, "PO-1")[0]["version"] == 2
    assert observer.rows("budget", TENANT_A, "B-1")[0]["reserved"] == 40000
