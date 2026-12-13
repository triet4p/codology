"""Filtered, ordered and paged results of one governed multi-hop Link route.

A route already produces a bounded, fully authorized set of distinct target
objects. This module applies the public query shape to that set: the predicate
and order select from target fields the caller can project, count is taken over
the whole filtered set, and a keyset cursor continues from the last issued row.
Every cursor is bound to the exact route, live grants and policies, mapping
proof and query shape; a changed route, grant, binding or shape refuses the
cursor instead of returning another row.
"""

# pyright: reportPrivateUsage=false
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import cmp_to_key
from typing import Protocol, cast

from codology.model.snapshot import DefinitionKey
from codology.read.link_plan import LinkRouteAuthority, LinkRoutePlan
from codology.read.link_traversal import (
    LinkNodeLifecycleProof,
    LinkTraversalAdapter,
    LinkTraversalLimits,
    LinkTraversalObserver,
    LinkTraversalResult,
    execute_link_route,
)
from codology.read.query import (
    AllOf,
    AnyOf,
    Comparison,
    CursorPosition,
    OrderBy,
    Principal,
    QueryPolicy,
    QueryPredicate,
    QueryRow,
    ReadDenied,
    ReadGrant,
    UnsupportedSecureQuery,
    _canonical_predicate,
    _decode_cursor,
    issue_cursor,
    issued_provenance,
)
from codology.read.query_policy import authorize_query_policy, predicate_field_names

_REJECTED = "the link route query is not available."
_TYPED = (bool, Decimal, date, datetime, timedelta)


class RouteValueCodec(Protocol):
    """The bound target codec used to validate operands and decode issued rows."""

    @property
    def definition(self) -> DefinitionKey: ...

    @property
    def revision(self) -> int: ...

    @property
    def columns(self) -> Mapping[str, str]: ...

    def encode_predicate(self, predicate: QueryPredicate) -> QueryPredicate: ...

    def decode_values(self, values: Mapping[str, object]) -> dict[str, object]: ...


class _Comparable(Protocol):
    """The common ordering surface of decoded and cursor-safe scalar values."""

    def __eq__(self, other: object, /) -> bool: ...

    def __ne__(self, other: object, /) -> bool: ...

    def __gt__(self, other: object, /) -> bool: ...

    def __ge__(self, other: object, /) -> bool: ...

    def __lt__(self, other: object, /) -> bool: ...

    def __le__(self, other: object, /) -> bool: ...


@dataclass(frozen=True, slots=True)
class LinkRoutePage[T]:
    """One page of distinct authorized target rows with filtered count and cursor."""

    rows: tuple[QueryRow[T], ...]
    count: int | None
    next_cursor: str | None


def _definition_document(definition: DefinitionKey) -> list[str]:
    return [definition.identity, definition.version]


def _grant_document(grant: ReadGrant) -> object:
    return [
        _definition_document(grant.definition),
        grant.principal,
        grant.tenant,
        list(grant.scopes),
        grant.permission,
    ]


def _policy_document(policy: QueryPolicy) -> object:
    return [
        _definition_document(policy.definition),
        policy.revision,
        sorted(policy.operations),
        {operation: sorted(names) for operation, names in policy.fields.items()},
    ]


def _plan_document(plan: LinkRoutePlan) -> object:
    return [
        _definition_document(plan.source),
        [
            [
                _definition_document(edge.source),
                edge.name,
                _definition_document(edge.target),
                edge.cardinality,
                edge.optionality,
                edge.visibility,
                edge.foreign_key,
                edge.unique_target,
                edge.foreign_key_side,
            ]
            for edge in plan.edges
        ],
        plan.max_hops,
    ]


def _codec_document(codec: RouteValueCodec | None) -> object:
    if codec is None:
        return None
    if not isinstance(cast(object, codec.definition), DefinitionKey):
        raise UnsupportedSecureQuery(_REJECTED)
    return [
        _definition_document(codec.definition),
        codec.revision,
        sorted(codec.columns.items()),
    ]


def _lifecycle_document(lifecycle: LinkNodeLifecycleProof | None) -> object:
    return None if lifecycle is None else [list(scope) for scope in lifecycle.scope()]


def route_query_scope(
    *,
    plan: LinkRoutePlan,
    grants: Mapping[DefinitionKey, ReadGrant],
    policies: Mapping[DefinitionKey, QueryPolicy],
    filter_node: DefinitionKey,
    predicate: QueryPredicate | None,
    order: OrderBy,
    limit: int,
    count_requested: bool,
    mapping_fingerprint: str,
    codec: RouteValueCodec | None = None,
    lifecycle: LinkNodeLifecycleProof | None = None,
) -> str:
    """Hash every input whose change must invalidate an outstanding cursor."""
    definitions = (plan.source, *(edge.target for edge in plan.edges))
    payload = json.dumps(
        [
            _plan_document(plan),
            [_grant_document(grants[definition]) for definition in definitions],
            [_policy_document(policies[definition]) for definition in definitions],
            _definition_document(filter_node),
            _canonical_predicate(predicate),
            [order.field, order.direction],
            limit,
            count_requested,
            mapping_fingerprint,
            _codec_document(codec),
            _lifecycle_document(lifecycle),
        ],
        separators=(",", ":"),
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _comparisons(predicate: QueryPredicate) -> tuple[Comparison, ...]:
    if type(predicate) is Comparison:
        return (predicate,)
    if type(predicate) is AllOf or type(predicate) is AnyOf:
        found: list[Comparison] = []
        for part in predicate.parts:
            found.extend(_comparisons(part))
        return tuple(found)
    raise UnsupportedSecureQuery(_REJECTED)


def _validate_shape(
    *,
    plan: LinkRoutePlan,
    target_type: type[object],
    filter_node: DefinitionKey,
    predicate: QueryPredicate | None,
    order: OrderBy,
    limit: int,
    mapping_fingerprint: str,
    codec: RouteValueCodec | None,
    policy: QueryPolicy,
) -> None:
    if not isinstance(cast(object, plan), LinkRoutePlan):
        raise TypeError("plan must be a LinkRoutePlan.")
    if (
        not isinstance(cast(object, target_type), type)
        or getattr(target_type, "identity", None) != plan.target.identity
        or getattr(target_type, "version", None) != plan.target.version
    ):
        raise TypeError("target_type must match the route's exact target definition.")
    if not isinstance(cast(object, filter_node), DefinitionKey) or filter_node != plan.target:
        raise UnsupportedSecureQuery(_REJECTED)
    if not isinstance(cast(object, order), OrderBy):
        raise TypeError("order must be an OrderBy.")
    if type(limit) is not int or limit < 1:
        raise UnsupportedSecureQuery("limit must be a positive integer.")
    if not isinstance(cast(object, mapping_fingerprint), str) or not mapping_fingerprint:
        raise UnsupportedSecureQuery(_REJECTED)

    comparison_fields = () if predicate is None else predicate_field_names(predicate)
    needed = {order.field, *comparison_fields}
    projectable = set(policy.visible_fields("projection")) | {"key"}
    if not needed <= projectable:
        raise UnsupportedSecureQuery(_REJECTED)
    if codec is None:
        if predicate is not None and any(
            isinstance(item.value, _TYPED) for item in _comparisons(predicate)
        ):
            raise UnsupportedSecureQuery("a typed route predicate needs an exact codec binding.")
    else:
        if codec.definition != plan.target:
            raise UnsupportedSecureQuery(_REJECTED)
        if predicate is not None:
            try:
                codec.encode_predicate(predicate)
            except UnsupportedSecureQuery:
                raise
            except Exception:
                raise UnsupportedSecureQuery(_REJECTED) from None


def _field_value(field: str, row: QueryRow[object], logical: Mapping[str, object]) -> object:
    if field == "key":
        return row.key
    return logical.get(field)


def _logical_values(row: QueryRow[object], codec: RouteValueCodec | None) -> dict[str, object]:
    """Decode issued row values through the pinned target codec when one is bound."""
    return codec.decode_values(row.values) if codec is not None else dict(row.values)


def _matches(
    predicate: QueryPredicate, row: QueryRow[object], logical: Mapping[str, object]
) -> bool:
    if type(predicate) is AllOf:
        return all(_matches(part, row, logical) for part in predicate.parts)
    if type(predicate) is AnyOf:
        return any(_matches(part, row, logical) for part in predicate.parts)
    if type(predicate) is not Comparison:
        raise UnsupportedSecureQuery(_REJECTED)
    value = _field_value(predicate.field, row, logical)
    operand = predicate.value
    if operand is None:
        return value is None if predicate.op == "==" else value is not None
    if value is None or isinstance(value, bool):
        return False
    comparable = cast(_Comparable, value)
    other = operand
    try:
        if predicate.op == "==":
            return bool(comparable == other)
        if predicate.op == "!=":
            return bool(comparable != other)
        if predicate.op == ">":
            return bool(comparable > other)
        if predicate.op == ">=":
            return bool(comparable >= other)
        if predicate.op == "<":
            return bool(comparable < other)
        return bool(comparable <= other)
    except TypeError:
        raise UnsupportedSecureQuery(_REJECTED) from None


def _cursor_value(value: object) -> str | int | None:
    """Convert an order value to the exact scalar carried by an opaque cursor."""
    if value is None:
        return None
    if type(value) in (str, int):
        return cast(str | int, value)
    if isinstance(value, (date, datetime, Decimal)):
        return value.isoformat() if isinstance(value, (date, datetime)) else str(value)
    if isinstance(value, timedelta):
        return value.days * 86_400_000_000 + value.seconds * 1_000_000 + value.microseconds
    raise UnsupportedSecureQuery(_REJECTED)


def _compare_order(
    left: tuple[str | int | None, str, QueryRow[object]],
    right: tuple[str | int | None, str, QueryRow[object]],
    direction: str,
) -> int:
    left_value, left_key, _ = left
    right_value, right_key, _ = right
    if left_value is None and right_value is None:
        return (left_key > right_key) - (left_key < right_key)
    if left_value is None:
        return 1
    if right_value is None:
        return -1
    left_comparable = cast(_Comparable, left_value)
    right_comparable = cast(_Comparable, right_value)
    by_value = (left_comparable > right_comparable) - (left_comparable < right_comparable)
    if by_value:
        return by_value if direction == "asc" else -by_value
    return (left_key > right_key) - (left_key < right_key)


def _keyset(
    ordered: list[tuple[str | int | None, str, QueryRow[object]]],
    after: CursorPosition,
    direction: str,
) -> list[tuple[str | int | None, str, QueryRow[object]]]:
    kept: list[tuple[str | int | None, str, QueryRow[object]]] = []
    for order_value, key, row in ordered:
        if after.order_value is None:
            if order_value is None and key > after.key:
                kept.append((order_value, key, row))
            continue
        if order_value is None:
            kept.append((order_value, key, row))
            continue
        position = cast(_Comparable, order_value)
        boundary = cast(_Comparable, after.order_value)
        if direction == "asc":
            forward = position > boundary or (position == boundary and key > after.key)
        else:
            forward = position < boundary or (position == boundary and key > after.key)
        if forward:
            kept.append((order_value, key, row))
    return kept


def query_link_route[T](
    *,
    adapter: LinkTraversalAdapter,
    plan: LinkRoutePlan,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    policies: Mapping[DefinitionKey, QueryPolicy],
    target_type: type[T],
    authority: LinkRouteAuthority,
    limits: LinkTraversalLimits,
    mapping_fingerprint: str,
    observer: LinkTraversalObserver | None = None,
    predicate: QueryPredicate | None = None,
    order: OrderBy | None = None,
    cursor: str | None = None,
    limit: int = 20,
    count_requested: bool = False,
    filter_node: DefinitionKey | None = None,
    codec: RouteValueCodec | None = None,
    lifecycle: LinkNodeLifecycleProof | None = None,
) -> LinkRoutePage[T]:
    """Filter, order and page the distinct authorized targets of one route."""
    effective_order = order if order is not None else OrderBy("key", "asc")
    effective_node = filter_node if filter_node is not None else plan.target
    definitions = (plan.source, *(edge.target for edge in plan.edges))
    if not isinstance(cast(object, grants), Mapping) or not isinstance(
        cast(object, policies), Mapping
    ):
        raise ReadDenied(_REJECTED)
    target_policy = policies[plan.target]
    _validate_shape(
        plan=plan,
        target_type=cast(type[object], target_type),
        filter_node=effective_node,
        predicate=predicate,
        order=effective_order,
        limit=limit,
        mapping_fingerprint=mapping_fingerprint,
        codec=codec,
        policy=target_policy,
    )

    operations: list[str] = ["projection", "order"]
    fields: dict[str, tuple[str, ...]] = {}
    order_fields = tuple(name for name in (effective_order.field,) if name != "key")
    if order_fields:
        fields["order"] = order_fields
    if predicate is not None:
        operations.append("predicate")
        predicate_fields = tuple(name for name in predicate_field_names(predicate) if name != "key")
        if predicate_fields:
            fields["predicate"] = predicate_fields
    if cursor is not None:
        operations.append("cursor")
    if count_requested:
        operations.append("count")
    try:
        authorize_query_policy(
            target_policy,
            principal=principal,
            grant=grants[plan.target],
            definition=plan.target,
            operations=operations,
            fields=fields,
        )
    except PermissionError as exc:
        raise ReadDenied(str(exc)) from None

    scope = route_query_scope(
        plan=plan,
        grants=grants,
        policies=policies,
        filter_node=effective_node,
        predicate=predicate,
        order=effective_order,
        limit=limit,
        count_requested=count_requested,
        mapping_fingerprint=mapping_fingerprint,
        codec=codec,
        lifecycle=lifecycle,
    )
    after = _decode_cursor(cursor, scope) if cursor is not None else None
    if set(grants) != set(definitions) or set(policies) != set(definitions):
        raise ReadDenied(_REJECTED)
    result: LinkTraversalResult[object] = execute_link_route(
        adapter=adapter,
        plan=plan,
        principal=principal,
        grants=grants,
        policies=policies,
        target_type=cast(type[object], target_type),
        authority=authority,
        limits=limits,
        observer=observer,
        lifecycle=lifecycle,
    )

    selected: list[tuple[str | int | None, str, QueryRow[object]]] = []
    for row in result.rows:
        logical = _logical_values(row, codec)
        if predicate is not None and not _matches(predicate, row, logical):
            continue
        value = _cursor_value(_field_value(effective_order.field, row, logical))
        if isinstance(value, bool):
            raise UnsupportedSecureQuery(_REJECTED)
        selected.append((value, row.key, row))

    selected.sort(key=cmp_to_key(lambda a, b: _compare_order(a, b, effective_order.direction)))
    count = len(selected) if count_requested else None
    if after is not None:
        selected = _keyset(selected, after, effective_order.direction)
    window = selected[: limit + 1]
    page_rows = window[:limit]
    next_cursor: str | None = None
    if len(window) > limit and page_rows:
        last = page_rows[-1]
        next_cursor = issue_cursor(scope, last[0], last[1])

    allowed = set(target_policy.visible_fields("projection")) | {
        "key",
        "version",
        "tenant",
        "scope",
    }
    rows: list[QueryRow[T]] = []
    for _, _, row in page_rows:
        logical = _logical_values(row, codec)
        visible = {name: value for name, value in logical.items() if name in allowed}
        rows.append(
            cast(
                QueryRow[T],
                QueryRow.issue(
                    row.definition,
                    row.key,
                    row.instance_version,
                    visible,
                    provenance=issued_provenance(row),
                ),
            )
        )
    return LinkRoutePage(tuple(rows), count, next_cursor)


def link_route_aggregate[T](
    *,
    operation: str,
    adapter: LinkTraversalAdapter,
    plan: LinkRoutePlan,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    policies: Mapping[DefinitionKey, QueryPolicy],
    target_type: type[T],
    authority: LinkRouteAuthority,
    limits: LinkTraversalLimits,
    mapping_fingerprint: str,
    observer: LinkTraversalObserver | None = None,
    predicate: QueryPredicate | None = None,
    order: OrderBy | None = None,
    filter_node: DefinitionKey | None = None,
    codec: RouteValueCodec | None = None,
    lifecycle: LinkNodeLifecycleProof | None = None,
) -> int:
    """Compute the profile's only aggregate, ``count``, over the whole route set."""
    if type(operation) is not str or operation != "count":
        raise UnsupportedSecureQuery("unsupported aggregate operation.")
    page = query_link_route(
        adapter=adapter,
        plan=plan,
        principal=principal,
        grants=grants,
        policies=policies,
        target_type=target_type,
        authority=authority,
        limits=limits,
        mapping_fingerprint=mapping_fingerprint,
        observer=observer,
        predicate=predicate,
        order=order,
        filter_node=filter_node,
        codec=codec,
        lifecycle=lifecycle,
        limit=1,
        count_requested=True,
    )
    if type(page.count) is not int:
        raise UnsupportedSecureQuery("the aggregate result is not usable.")
    return page.count


__all__ = [
    "LinkRoutePage",
    "RouteValueCodec",
    "link_route_aggregate",
    "query_link_route",
    "route_query_scope",
]
