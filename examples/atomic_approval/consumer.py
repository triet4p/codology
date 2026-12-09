"""The consumer path: authorized query, typed refs, one ``invoke`` call.

A caller owns a principal, host-issued read grants, a provider, the linked graph
and the bound deployment plan. It reads through ``query``, takes refs from the
returned rows with ``as_ref`` and hands them to ``invoke``. It does not check
permissions, inspect budgets, build SQL or resolve ids itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import cast

from codology import (
    AllOf,
    BoundAction,
    Comparison,
    DefinitionKey,
    LinkedDeclarations,
    MinorMoney,
    OrderBy,
    Principal,
    QueryPage,
    QueryRow,
    ReadGrant,
    ReadRequest,
    SecureQueryProvider,
    TypedPage,
    VersionedRef,
    query,
)
from codology.actions.engine import ActionResult, ScopedEngineProvider, invoke
from codology.adapters.sqlite.audit import recorder_for_provider
from codology.adapters.sqlite.storage import StorageBoundProvider
from codology.adapters.sqlite.typed_provider import ObjectReadGate
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    BUDGET_KEY,
    LIMIT_KEY,
    ORDER_KEY,
    budget_read_policy,
    typed_order_schema,
    typed_value_codecs,
    validate_budget_limit_binding,
)
from examples.procurement_finance import runtime


def find_orders(
    provider: SecureQueryProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    *,
    status: str = "PENDING_APPROVAL",
    cursor: str | None = None,
    limit: int = 20,
) -> QueryPage[runtime.PurchaseOrder]:
    """Read one policy-filtered page of orders in the given status."""
    return query(
        provider=provider,
        principal=principal,
        grant=grants[ORDER_KEY],
        from_=ORDER_KEY,
        target=runtime.PurchaseOrder,
        order=OrderBy("created_at"),
        predicate=Comparison("status", "==", status),
        cursor=cursor,
        limit=limit,
        count_requested=True,
    )


def find_budget(
    provider: SecureQueryProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    key: str = "B-1",
) -> QueryRow[runtime.Budget]:
    """Read one visible budget row; the key is a query predicate, not a bypass.

    The read runs under a fresh ``budget_read_policy`` so the returned row
    carries only the served budget fields. The persisted
    derived result and its provenance are mapped columns the provider
    selects, but they are not in the consumer grant, so the query redacts
    them before the row reaches the caller; a bare policy-free query would
    hand them back. Auditor reconciliation reads the raw row instead.
    """
    policy = budget_read_policy(principal)
    page = query(
        provider=provider,
        principal=principal,
        grant=grants[BUDGET_KEY],
        from_=BUDGET_KEY,
        target=runtime.Budget,
        order=OrderBy("id"),
        predicate=Comparison("id", "==", key),
        limit=1,
        count_requested=True,
        policy=policy,
    )
    if not page.rows:
        raise LookupError(f"budget {key!r} is not visible to {principal.identity!r}.")
    return page.rows[0]


def find_budget_limit(
    provider: SecureQueryProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    budget_key: str = "B-1",
) -> QueryRow[runtime.BudgetLimit]:
    """Read the one visible limit serving a budget; missing or duplicate refuses."""
    validate_budget_limit_binding(cast(StorageBoundProvider, provider))
    page = query(
        provider=provider,
        principal=principal,
        grant=grants[LIMIT_KEY],
        from_=LIMIT_KEY,
        target=runtime.BudgetLimit,
        order=OrderBy("id"),
        predicate=Comparison("budget_key", "==", budget_key),
        limit=1,
        count_requested=True,
    )
    if page.count != 1 or not page.rows:
        raise LookupError(
            f"budget limit for {budget_key!r} does not resolve to exactly one "
            f"visible row for {principal.identity!r}."
        )
    return page.rows[0]


def typed_settlement(row: QueryRow[runtime.PurchaseOrder]) -> tuple[MinorMoney, Decimal]:
    """Return the codec-bound amount and percent-point rate of an authorized row."""
    values = row.values
    return (
        cast(MinorMoney, values["settlement_amount"]),
        cast(Decimal, values["discount_rate"]),
    )


def typed_temporal(
    row: QueryRow[runtime.PurchaseOrder],
) -> tuple[datetime, date, timedelta]:
    """Return the authorized row's UTC instant, calendar date and elapsed span."""
    values = row.values
    return (
        cast(datetime, values["created_at"]),
        cast(date, values["effective_on"]),
        cast(timedelta, values["settlement_window"]),
    )


def find_orders_by_settlement(
    provider: SecureQueryProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    amount: MinorMoney,
    *,
    limit: int = 20,
) -> QueryPage[runtime.PurchaseOrder]:
    """Read authorized orders holding one exact pinned-currency amount."""
    return query(
        provider=provider,
        principal=principal,
        grant=grants[ORDER_KEY],
        from_=ORDER_KEY,
        target=runtime.PurchaseOrder,
        order=OrderBy("created_at"),
        predicate=AllOf(
            (
                Comparison("status", "==", "PENDING_APPROVAL"),
                Comparison("settlement_amount", "==", amount),
            )
        ),
        limit=limit,
        count_requested=True,
    )


def typed_objects(
    provider: SecureQueryProvider,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    *,
    gate: ObjectReadGate,
    status: str = "PENDING_APPROVAL",
    limit: int = 20,
) -> TypedPage[object]:
    """Read one authorized page through the host-bound typed read gate."""
    fields = tuple(typed_value_codecs()[0].fields)
    return gate.objects(
        provider=provider,
        principal=principal,
        grant=grants[ORDER_KEY],
        schema=typed_order_schema(),
        request=ReadRequest(fields),
        order=OrderBy("created_at"),
        predicate=Comparison("status", "==", status),
        limit=limit,
        count_requested=True,
    )


def approve(
    *,
    provider: ScopedEngineProvider,
    linked: LinkedDeclarations,
    bound: BoundAction,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    order: VersionedRef[runtime.PurchaseOrder],
    budget: VersionedRef[runtime.Budget],
    limit: VersionedRef[runtime.BudgetLimit],
    reason: str,
    amount: MinorMoney,
    request_key: str,
) -> ActionResult:
    """Invoke the tier-2 action with refs taken from authorized query rows."""
    return invoke(
        linked=linked,
        action=APPROVE_KEY,
        bound=bound,
        provider=provider,
        principal=principal,
        grants=grants,
        parameters={
            "order": order,
            "budget": budget,
            "limit": limit,
            "reason": reason,
            "amount": amount,
        },
        request_key=request_key,
        audit=recorder_for_provider(provider),
    )


__all__ = [
    "typed_objects",
    "approve",
    "find_budget",
    "find_budget_limit",
    "find_orders",
    "find_orders_by_settlement",
    "typed_settlement",
    "typed_temporal",
]
