"""Focused checks for the issued-ref boundary: query row -> resolve -> invoke.

The fixture uses renamed physical key, revision, tenant and scope columns, so a
ref has to stay bound to the logical definition, key, tenant and scope of the
row that issued it. An independent observer reads committed state after each
case; nothing here claims a wire ref, a snapshot across requests or a sandbox.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from codology import DefinitionKey, Principal, ReadGrant
from codology.actions.engine import ScopedEngineProvider, invoke
from codology.money import MinorMoney
from codology.read.query import (
    OrderBy,
    UnsupportedSecureQuery,
    VersionedRef,
    is_issued_ref,
    query,
)
from conformance.canonical import (
    CANONICAL_BUDGET_FIELDS,
    CanonicalObserver,
    build_canonical_database,
    canonical_provider,
)
from conformance.fieldmap import FieldMappedProvider
from conformance.fixtures import SCOPE_TEAM_1, SCOPE_TEAM_2, TENANT_A, TENANT_B
from examples.atomic_approval import consumer
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    APPROVE_PERMISSION,
    BUDGET_KEY,
    LIMIT_KEY,
    ORDER_KEY,
    READ_BUDGET,
    READ_LIMIT,
    READ_ORDER,
    RESERVE_PERMISSION,
    SESSION,
    bound_approval,
    linked_graph,
)
from examples.procurement_finance import runtime

AMOUNT = MinorMoney.from_decimal(Decimal("40000"), "USD")
BOTH_SCOPES = (SCOPE_TEAM_1, SCOPE_TEAM_2)


def _principal(identity: str, tenant: str) -> Principal:
    return Principal(
        identity,
        tenant,
        frozenset({READ_ORDER, READ_BUDGET, READ_LIMIT, APPROVE_PERMISSION, RESERVE_PERMISSION}),
    )


def _grants(principal: Principal, scopes: tuple[str, ...]) -> dict[DefinitionKey, ReadGrant]:
    return {
        ORDER_KEY: ReadGrant(principal.identity, ORDER_KEY, principal.tenant, scopes, READ_ORDER),
        BUDGET_KEY: ReadGrant(
            principal.identity, BUDGET_KEY, principal.tenant, scopes, READ_BUDGET
        ),
        LIMIT_KEY: ReadGrant(principal.identity, LIMIT_KEY, principal.tenant, scopes, READ_LIMIT),
    }


def _invoke(
    provider: FieldMappedProvider,
    principal: Principal,
    grants: dict[DefinitionKey, ReadGrant],
    order: object,
    budget: object,
    request_key: str,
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
        provider=cast(ScopedEngineProvider, provider),
        principal=principal,
        grants=grants,
        parameters={
            "order": order,
            "budget": budget,
            "limit": limit_ref,
            "reason": "ref resolve check",
            "amount": AMOUNT,
        },
        request_key=request_key,
    )


def _order_ref(
    provider: FieldMappedProvider, principal: Principal, key: str = "PO-1"
) -> VersionedRef[object]:
    page = query(
        provider=provider,
        principal=principal,
        grant=_grants(principal, BOTH_SCOPES)[ORDER_KEY],
        from_=ORDER_KEY,
        target=runtime.PurchaseOrder,
        order=OrderBy("created_at"),
    )
    return next(row.as_ref() for row in page.rows if row.key == key)


def test_ref_resolves_logical_identity_across_renamed_columns(tmp_path: Path) -> None:
    database = build_canonical_database(tmp_path / "round-trip.sqlite3")
    provider = canonical_provider(database)
    principal = _principal("alice", TENANT_A)
    grants = _grants(principal, BOTH_SCOPES)
    ref = _order_ref(provider, principal)

    assert is_issued_ref(ref)
    assert (ref.definition, ref.key, ref.instance_version) == (ORDER_KEY, "PO-1", 1)
    resolved = provider.resolve(ref, grants[ORDER_KEY])
    assert resolved is not None
    assert (resolved.definition, resolved.key, resolved.instance_version) == (
        ORDER_KEY,
        "PO-1",
        1,
    )
    assert resolved.values["status"] == "PENDING_APPROVAL"
    assert "canonical_key" not in resolved.values and "rev" not in resolved.values
    again = resolved.as_ref()
    assert (again.definition, again.key, again.instance_version) == (
        ORDER_KEY,
        "PO-1",
        1,
    )

    with closing(sqlite3.connect(database)) as connection:
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(po_record)")}
    assert {"canonical_key", "rev"} <= columns
    assert not ({"po_key", "version"} & columns)


def test_same_key_in_another_scope_cannot_capture_a_ref(tmp_path: Path) -> None:
    database = build_canonical_database(tmp_path / "scope-capture.sqlite3")
    provider = canonical_provider(database)
    observer = CanonicalObserver(database)
    principal = _principal("alice", TENANT_A)
    grants = _grants(principal, BOTH_SCOPES)
    ref = _order_ref(provider, principal)

    # The same key and revision now live in the other scope; the ref still
    # carries the scope of the row it came from, not every granted scope.
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "DELETE FROM po_record WHERE canonical_key = 'PO-1' AND tenant_id = ?", (TENANT_A,)
        )
        connection.execute(
            "INSERT INTO po_record "
            "(canonical_key, tenant_id, scope_id, po_status, approved_amt, created_epoch, rev) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("PO-1", TENANT_A, SCOPE_TEAM_2, "PENDING_APPROVAL", None, 1, 1),
        )
        connection.commit()

    assert provider.resolve(ref, grants[ORDER_KEY]) is None
    budget = consumer.find_budget(provider, principal, grants, "B-1").as_ref()
    result = _invoke(provider, principal, grants, ref, budget, "ref:scope-capture:001")
    assert getattr(getattr(result, "attempt", None), "code", None) == "DENIED"
    assert getattr(result, "execution", None) is None
    assert observer.rows("order", TENANT_A, "PO-1")[0]["status"] == "PENDING_APPROVAL"
    assert observer.rows("budget", TENANT_A, "B-1")[0]["reserved"] == 0


def test_identical_keys_across_type_and_tenant_stay_separate(tmp_path: Path) -> None:
    database = build_canonical_database(tmp_path / "cross-identity.sqlite3")
    provider = canonical_provider(database)
    principal_a = _principal("alice-a", TENANT_A)
    grants_a = _grants(principal_a, BOTH_SCOPES)
    order_ref = _order_ref(provider, principal_a)
    budget_ref = consumer.find_budget(provider, principal_a, grants_a, "PO-1").as_ref()
    assert (budget_ref.definition, budget_ref.key, budget_ref.instance_version) == (
        BUDGET_KEY,
        "PO-1",
        7,
    )

    order_row = provider.resolve(order_ref, grants_a[ORDER_KEY])
    assert order_row is not None and order_row.values["status"] == "PENDING_APPROVAL"
    assert "ceiling" not in order_row.values
    assert provider.resolve(budget_ref, grants_a[ORDER_KEY]) is None
    assert provider.resolve(order_ref, grants_a[BUDGET_KEY]) is None

    principal_b = _principal("alice-b", TENANT_B)
    grants_b = _grants(principal_b, BOTH_SCOPES)
    order_b = _order_ref(provider, principal_b)
    assert (order_b.key, order_b.instance_version) == ("PO-1", 7)
    assert provider.resolve(order_ref, grants_b[ORDER_KEY]) is None

    budget_b = consumer.find_budget(provider, principal_b, grants_b, "B-1").as_ref()
    result = _invoke(provider, principal_a, grants_a, budget_ref, budget_b, "ref:wrong-type:001")
    assert getattr(getattr(result, "attempt", None), "code", None) == "DENIED"
    assert CanonicalObserver(database).count("order") == 5


def test_forged_unmapped_and_revoked_refs_fail_closed(tmp_path: Path) -> None:
    database = build_canonical_database(tmp_path / "refusals.sqlite3")
    provider = canonical_provider(database)
    observer = CanonicalObserver(database)
    principal = _principal("alice", TENANT_A)
    grants = _grants(principal, BOTH_SCOPES)
    ref = _order_ref(provider, principal)
    budget = consumer.find_budget(provider, principal, grants, "B-1").as_ref()

    unsigned = VersionedRef.issue(ORDER_KEY, "PO-1", 1)
    assert not is_issued_ref(unsigned)
    assert provider.resolve(unsigned, grants[ORDER_KEY]) is None
    retargeted = replace(ref, key="PO-2")
    assert not is_issued_ref(retargeted)
    assert provider.resolve(retargeted, grants[ORDER_KEY]) is None
    wrong_version = replace(ref, definition=DefinitionKey(ORDER_KEY.identity, "9.9.9"))
    assert provider.resolve(wrong_version, grants[ORDER_KEY]) is None
    with pytest.raises(ValueError, match="issued by authorized query rows"):
        VersionedRef(ORDER_KEY, "PO-1", 1, object())

    unmapped = FieldMappedProvider(
        database=database,
        session=SESSION,
        maps=(CANONICAL_BUDGET_FIELDS,),
        ledger_table="ledger_entry",
    )
    with pytest.raises(UnsupportedSecureQuery):
        unmapped.resolve(ref, grants[ORDER_KEY])
    denied = _invoke(unmapped, principal, grants, ref, budget, "ref:unmapped:001")
    assert getattr(getattr(denied, "attempt", None), "code", None) == "DENIED"

    viewer = Principal(principal.identity, principal.tenant, frozenset())
    revoked = _invoke(provider, viewer, grants, ref, budget, "ref:revoked:001")
    assert getattr(getattr(revoked, "attempt", None), "code", None) == "DENIED"
    no_grant = _invoke(
        provider, principal, {BUDGET_KEY: grants[BUDGET_KEY]}, ref, budget, "ref:no-grant:001"
    )
    assert getattr(getattr(no_grant, "attempt", None), "code", None) == "DENIED"
    assert observer.rows("order", TENANT_A, "PO-1")[0]["version"] == 1
    assert observer.rows("budget", TENANT_A, "B-1")[0]["reserved"] == 0


def test_revision_staleness_holds_at_read_and_write_without_second_write(tmp_path: Path) -> None:
    database = build_canonical_database(tmp_path / "revision.sqlite3")
    provider = canonical_provider(database)
    observer = CanonicalObserver(database)
    principal = _principal("alice", TENANT_A)
    grants = _grants(principal, BOTH_SCOPES)
    ref = _order_ref(provider, principal)

    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "UPDATE po_record SET rev = 2 WHERE canonical_key = 'PO-1' AND tenant_id = ?",
            (TENANT_A,),
        )
        connection.commit()
    current = provider.resolve(ref, grants[ORDER_KEY])
    assert current is not None and current.instance_version == 2
    assert current.definition == ORDER_KEY and current.key == "PO-1"

    budget = consumer.find_budget(provider, principal, grants, "B-1").as_ref()
    stale = _invoke(provider, principal, grants, ref, budget, "ref:stale:001")
    assert getattr(getattr(stale, "attempt", None), "code", None) == "StalePlan"
    assert observer.rows("order", TENANT_A, "PO-1")[0]["version"] == 2
    assert observer.rows("budget", TENANT_A, "B-1")[0]["reserved"] == 0

    committed = _invoke(provider, principal, grants, current.as_ref(), budget, "ref:fresh:001")
    assert getattr(getattr(committed, "attempt", None), "code", None) == "COMMITTED"
    assert observer.rows("order", TENANT_A, "PO-1")[0]["version"] == 3
    assert observer.rows("budget", TENANT_A, "B-1")[0]["reserved"] == 40000

    replay = _invoke(provider, principal, grants, ref, budget, "ref:stale:002")
    assert getattr(getattr(replay, "attempt", None), "code", None) == "StalePlan"
    assert observer.rows("order", TENANT_A, "PO-1")[0]["version"] == 3
    assert observer.rows("budget", TENANT_A, "B-1")[0]["reserved"] == 40000
