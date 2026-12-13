"""Read-only provider for the reference layout, over the published SDK.

The provider is built by the factory the host passes to
``bind_external_adapter``. It reads only through the mapping the host
declared in the binding request — physical table and column names come
from that mapping, never from this module's defaults — and it opens its
SQLite source read-only. There is deliberately no write, transaction or
ledger surface here: a host that needs the order Action must refuse at
its own binding gate, and this provider can never become that gate's
fallback.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Protocol, cast

from codology.adapter_sdk import AdapterBindingRequest, AdapterResource
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType
from codology.read.link_plan import LinkRoutePlan
from codology.read.query import (
    Comparison,
    QueryPage,
    QueryRequest,
    QueryRow,
    ReadGrant,
    UnsupportedSecureQuery,
    VersionedRef,
    issue_cursor,
    issue_provenance,
    issued_provenance,
)


class _AuthorizedRouteRequest(Protocol):
    plan: LinkRoutePlan
    grants: Mapping[DefinitionKey, ReadGrant]


class ReplenishmentProvider:
    """Typed reads and one-hop declared-link routes over the reference layout."""

    def __init__(self, request: AdapterBindingRequest, connection: sqlite3.Connection) -> None:
        self._by_definition = {resource.definition: resource for resource in request.resources}
        self._connection = connection
        self.fetch_calls = 0
        self.resolve_calls = 0
        self.route_calls = 0
        self._closed = False

    def _row(
        self, resource: AdapterResource, raw: Mapping[str, object], tenant: str, scope: str
    ) -> QueryRow[object]:
        logical = {name: raw[physical] for name, physical in resource.codec.columns.items()}
        decoded = resource.codec.decode_values(logical)
        return QueryRow.issue(
            resource.definition,
            str(raw[resource.key_column]),
            int(cast(int, raw[resource.revision_column])),
            decoded,
            provenance=issue_provenance(tenant, (scope,)),
        )

    def _select(
        self, resource: AdapterResource, tenant: str, scopes: tuple[str, ...]
    ) -> list[dict[str, object]]:
        placeholders = ", ".join("?" for _ in scopes)
        cursor = self._connection.execute(
            f'SELECT * FROM "{resource.table}" WHERE "{resource.tenant_column}" = ? '
            f'AND "{resource.scope_column}" IN ({placeholders})',
            (tenant, *scopes),
        )
        columns = [str(description[0]) for description in cursor.description]
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        """Return granted rows only, typed through the pinned codec.

        Tenant and scopes come from the request's grant and are enforced
        in the physical query. Only equality predicates on mapped fields
        are supported; anything else refuses instead of being approximated.
        ``after`` continues a page in the same sort order and a truncated
        page issues the next cursor; an active-set claim refuses, because
        this layout carries no lifecycle state that could prove one.
        """
        self.fetch_calls += 1
        if request.active is not None:
            raise UnsupportedSecureQuery(
                "the reference layout carries no lifecycle state to prove an active set."
            )
        resource = self._by_definition[request.definition]
        rows = self._select(resource, request.grant.tenant, request.grant.scopes)
        if request.predicate is not None:
            if not isinstance(request.predicate, Comparison) or request.predicate.op != "==":
                raise UnsupportedSecureQuery("the reference provider supports equality only.")
            field = request.predicate.field
            if field not in resource.codec.fields:
                raise UnsupportedSecureQuery("the predicate field is not mapped.")
            expected = resource.codec.encode_value(field, request.predicate.value)
            physical = resource.codec.columns[field]
            rows = [row for row in rows if row[physical] == expected]
        if request.order.field not in resource.codec.fields:
            raise UnsupportedSecureQuery("the order field is not mapped.")
        order_physical = resource.codec.columns[request.order.field]
        order_logical = resource.codec.fields[request.order.field].logical_type

        def typed_key(value: object, key: object) -> tuple[int, str | int | None, str]:
            # Compare the order value in its mapped type — an INTEGER field
            # orders numerically, never lexicographically. Stored values
            # that do not match the pinned type refuse instead of sorting.
            if value is None:
                return (1, None, str(key))
            if order_logical is LogicalType.INTEGER and type(value) is int:
                return (0, value, str(key))
            if order_logical is LogicalType.TEXT and type(value) is str:
                return (0, value, str(key))
            raise UnsupportedSecureQuery("the order value does not match the mapped field type.")

        rows.sort(
            key=lambda row: typed_key(row[order_physical], row[resource.key_column]),
            reverse=request.order.direction == "desc",
        )
        total = len(rows)
        if request.after is not None:
            if request.after.order_value is None:
                raise UnsupportedSecureQuery(
                    "the reference provider needs a non-null cursor order value."
                )
            position = typed_key(request.after.order_value, request.after.key)
            if request.order.direction == "desc":
                rows = [
                    row
                    for row in rows
                    if typed_key(row[order_physical], row[resource.key_column]) < position
                ]
            else:
                rows = [
                    row
                    for row in rows
                    if typed_key(row[order_physical], row[resource.key_column]) > position
                ]
        page = rows[: request.limit]
        next_cursor: str | None = None
        if len(rows) > request.limit and page:
            last = page[-1]
            next_cursor = issue_cursor(
                request.cursor_scope,
                last[order_physical],
                str(last[resource.key_column]),
            )
        return QueryPage(
            tuple(
                self._row(resource, row, request.grant.tenant, str(row[resource.scope_column]))
                for row in page
            ),
            total if request.count_requested else None,
            next_cursor,
        )

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        """Resolve an issued reference only under its issuing grant."""
        self.resolve_calls += 1
        provenance = issued_provenance(ref)
        if (
            provenance is None
            or ref.definition != grant.definition
            or grant.tenant != provenance.tenant
        ):
            return None
        if not set(provenance.scopes) <= set(grant.scopes):
            return None
        resource = self._by_definition.get(ref.definition)
        if resource is None:
            return None
        for row in self._select(resource, provenance.tenant, provenance.scopes):
            if str(row[resource.key_column]) == ref.key:
                return self._row(resource, row, provenance.tenant, str(row[resource.scope_column]))
        return None

    def supports_route(self, plan: LinkRoutePlan) -> bool:
        """Accept exactly the one-hop routes this layout declares."""
        if len(plan.edges) != 1:
            return False
        edge = plan.edges[0]
        source = self._by_definition.get(edge.source)
        if source is None or edge.target not in self._by_definition:
            return False
        return any(link.name == edge.name and link.target == edge.target for link in source.links)

    def execute_route(
        self, request: object, observer: object | None
    ) -> tuple[QueryRow[object], ...]:
        """Return the distinct granted targets of one declared link edge."""
        self.route_calls += 1
        authorized = cast(_AuthorizedRouteRequest, request)
        edge = authorized.plan.edges[0]
        source = self._by_definition[edge.source]
        target = self._by_definition[edge.target]
        link = next(item for item in source.links if item.name == edge.name)
        source_grant = authorized.grants[edge.source]
        target_grant = authorized.grants[edge.target]
        keys = {
            str(row[link.foreign_key])
            for row in self._select(source, source_grant.tenant, source_grant.scopes)
            if row[link.foreign_key] is not None
        }
        rows = [
            self._row(target, row, target_grant.tenant, str(row[target.scope_column]))
            for row in self._select(target, target_grant.tenant, target_grant.scopes)
            if str(row[target.key_column]) in keys
        ]
        rows.sort(key=lambda row: row.key)
        return tuple(rows)

    def close(self) -> None:
        """Close the read-only connection once; safe to call twice."""
        if self._closed:
            return
        self._closed = True
        self._connection.close()


def sqlite_readonly_factory(
    database: str | Path,
) -> Callable[[AdapterBindingRequest], ReplenishmentProvider]:
    """Build the SDK adapter factory for one host-owned SQLite source.

    The returned factory opens the source through a read-only URI on each
    bind, so the provider physically cannot write to it. The host owns
    the path; this package reads no environment and supplies no default
    endpoint, role or schema.
    """
    target = Path(database)

    def factory(request: AdapterBindingRequest) -> ReplenishmentProvider:
        connection = sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True)
        return ReplenishmentProvider(request, connection)

    return factory


__all__ = [
    "ReplenishmentProvider",
    "sqlite_readonly_factory",
]
