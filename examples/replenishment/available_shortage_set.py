"""Shortage for a whole authorized candidate set, through the Function gate.

The caller never hands this module rows, pages, cursors or product values:
the candidate selection is resolved here, under the wiring's current
binding and read grant, through the governed typed query. Pagination is
driven internally over the single initial request — each continuation
cursor is the one the previous page of this same request issued, bound by
the query layer to the same predicate, order, grant, policy revision and
binding fingerprint — so pages can never be spliced across revisions, and
the caller cannot supply a cursor from another query. Every page is
checked against the first page's filtered count: the count must stay
identical, keys must stay distinct, and the collected membership must end
exactly at that count before any result is returned. A set whose
completeness cannot be verified this way refuses as a whole instead of
returning a partial membership.

Each verified member then runs the exact single-object computation of
``available_shortage.shortage_for_projection``: the derived available
stock and the target come from one authorized typed projection of the
issued row, and the shortage is decided by the pinned
``AvailableStockShortage`` Function through its gate. The gate's invoke
permission is verified before the selection is even read, so a caller
whose permission was revoked receives no result at all — not even the
empty result, which is itself a membership fact. Any member that refuses
— a source field denied by the caller's field authority, a mistyped or
invariant-breaking stock figure, a gate denial — aborts the whole set:
no tuple, count or summary escapes. Nothing here writes.
"""

from __future__ import annotations

from typing import cast

from codology.actions.function_call import FunctionCallDenied
from codology.read.query import (
    OrderBy,
    QueryPolicy,
    QueryPredicate,
    QueryRow,
)
from codology.read.schema import FieldAuthority, ReadRequest, project_row
from examples.replenishment.available_shortage import (
    AvailableShortageGate,
    bind_available_shortage_gate,
    shortage_for_projection,
)
from examples.replenishment.available_stock import (
    AVAILABLE_STOCK,
    product_stock_schema,
)
from examples.replenishment.binding import FixtureWiring
from examples.replenishment.model import Product

_SELECTED = (AVAILABLE_STOCK.on_hand_field, AVAILABLE_STOCK.reserved_field, "target_stock")

# Mirrors the portable gate's own static denial so a set-level refusal is
# indistinguishable from a single-object one; it carries no values.
_GATE_DENIED = "the function call was refused by the read gate."


class ShortageSetRefused(ValueError):
    """The authorized candidate set could not be verified as complete.

    The message is static: a refusal never carries a key, a count, a
    cursor or a partial member, so it cannot leak what was withheld.
    """


def verified_selection_rows(
    wiring: FixtureWiring,
    gate: AvailableShortageGate | None = None,
    *,
    predicate: QueryPredicate | None = None,
    order: OrderBy | None = None,
    policy: QueryPolicy | None = None,
    limit: int = 20,
) -> tuple[QueryRow[Product], ...]:
    """Rows of one authorized selection, verified complete before use.

    The selection is the membership of ``predicate`` (or every readable
    product) under the wiring's current grant, paged internally at
    ``limit`` rows per page until the issued cursor terminates. The
    filtered count is requested on every page and must agree throughout;
    the returned rows are exactly that many, in query order, with
    distinct keys. A valid empty selection returns ``()``.

    Raises:
        FunctionCallDenied: The gate's caller lacks the invoke permission
            (checked before any row is read, so not even an empty result
            is issued to a revoked caller).
        ShortageSetRefused: Pagination could not be verified complete —
            the count changed or was not reported, a key repeated, a
            page overran the count, or the cursor did not terminate.
        ReadDenied: The query or policy refuses the selection shape.
    """
    resolved = gate if gate is not None else bind_available_shortage_gate()
    if resolved.bound.permission not in resolved.principal.permissions:
        raise FunctionCallDenied(_GATE_DENIED)
    rows: list[QueryRow[Product]] = []
    seen_keys: set[str] = set()
    seen_cursors: set[str] = set()
    expected_count: int | None = None
    cursor: str | None = None
    while True:
        page = wiring.query_products(
            predicate=predicate,
            order=order,
            cursor=cursor,
            limit=limit,
            count_requested=True,
            policy=policy,
        )
        if page.count is None or page.count < 0:
            raise ShortageSetRefused("the candidate set count was not reported.")
        if expected_count is None:
            expected_count = page.count
        elif page.count != expected_count:
            raise ShortageSetRefused("the candidate set changed size between pages.")
        if len(rows) + len(page.rows) > expected_count:
            raise ShortageSetRefused("the candidate set overran its reported count.")
        for row in page.rows:
            if row.key in seen_keys:
                raise ShortageSetRefused("the candidate set repeated a member key.")
            seen_keys.add(row.key)
            rows.append(row)
        if page.next_cursor is None:
            break
        if not page.rows or page.next_cursor in seen_cursors:
            raise ShortageSetRefused("the candidate set cursor did not terminate.")
        seen_cursors.add(page.next_cursor)
        cursor = page.next_cursor
    if len(rows) != expected_count:
        raise ShortageSetRefused("the candidate set membership is incomplete.")
    return tuple(rows)


def shortages_for_selection(
    wiring: FixtureWiring,
    authority: FieldAuthority | None,
    gate: AvailableShortageGate | None = None,
    *,
    predicate: QueryPredicate | None = None,
    order: OrderBy | None = None,
    policy: QueryPolicy | None = None,
    limit: int = 20,
) -> tuple[tuple[str, int], ...]:
    """Units every product of one authorized selection still needs.

    The selection is verified complete by ``verified_selection_rows``;
    the result holds exactly that many ``(key, shortage)`` pairs, in query
    order, each decided by the single-object Function computation. A
    valid empty selection returns ``()``.

    Raises:
        FunctionCallDenied: The gate's caller lacks the invoke permission.
        ProjectionRefused: The field authority denies a needed source.
        AvailableStockRefused: A member's typed sources refuse derivation.
        ShortageSetRefused: Pagination could not be verified complete.
        ReadDenied: The query or policy refuses the selection shape.
    """
    resolved = gate if gate is not None else bind_available_shortage_gate()
    rows = verified_selection_rows(
        wiring,
        resolved,
        predicate=predicate,
        order=order,
        policy=policy,
        limit=limit,
    )
    schema = product_stock_schema()
    request = ReadRequest(selected=_SELECTED)
    results: list[tuple[str, int]] = []
    for row in rows:
        projection = project_row(schema, cast(QueryRow[object], row), request, authority)
        results.append((row.key, shortage_for_projection(resolved, projection)))
    return tuple(results)


__all__ = [
    "ShortageSetRefused",
    "shortages_for_selection",
    "verified_selection_rows",
]
