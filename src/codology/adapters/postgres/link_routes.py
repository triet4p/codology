"""Product PostgreSQL execution for graph-bound, governed Link routes.

This executor runs only an already-planned route whose exact versioned
mappings and live catalog match a host binding. It shares the public route
planning, authorization, query and observer path with the file-backed adapter.
It never discovers edges, reverses a declared direction, infers a relation
from a foreign key, opens a write transaction or exposes an observer itself.
"""

# pyright: reportPrivateUsage=false
from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import suppress
from time import monotonic
from typing import Literal, Protocol, cast

from codology.model.snapshot import DefinitionKey
from codology.adapters.postgres.binding import (
    ConnectionLike,
    CursorLike,
    PostgresBindingRequest,
    PostgresCapability,
    PostgresLink,
    PostgresProof,
    PostgresResource,
    _qualified,
    _quoted,
    recheck,
    session_facts,
)
from codology.read.link_graph import BoundLink, BoundLinkGraph, BoundResource
from codology.read.link_plan import LinkRoutePlan
from codology.read.link_traversal import (
    LinkTraversalCancelled,
    LinkTraversalCorruption,
    LinkTraversalLimitExceeded,
    LinkTraversalLimits,
    LinkTraversalMeasurement,
    LinkTraversalObserver,
    LinkTraversalRejected,
    _AuthorizedRouteRequest,
)
from codology.read.query import QueryRow, authorize_read, issue_provenance
from codology.read.query_policy import authorize_query_policy

_REJECTED = "the selected Link route is not available."
_LIMIT = "the Link route exceeded its execution budget."
_CANCELLED = "the Link route was cancelled."
_CORRUPT = "the Link route state is inconsistent."


class RouteSession(Protocol):
    """The physical read session surface owned by the host binding."""

    @property
    def connection(self) -> ConnectionLike: ...

    @property
    def role(self) -> str: ...

    @property
    def closed(self) -> bool: ...

    def close(self) -> None: ...


class RouteBinding(Protocol):
    """The bound product entry needed to execute one read-only route."""

    @property
    def request(self) -> PostgresBindingRequest: ...

    @property
    def proof(self) -> PostgresProof: ...

    def require(self, capability: PostgresCapability) -> None: ...

    def resource(self, definition: DefinitionKey) -> PostgresResource: ...

    def declaration(self, source: DefinitionKey, name: str) -> PostgresLink: ...

    def open_session(self, *, writable: bool = True) -> RouteSession: ...


def _rows(
    connection: ConnectionLike, statement: str, params: Sequence[object] = ()
) -> list[tuple[object, ...]]:
    cursor: CursorLike = connection.execute(statement, tuple(params))
    return [tuple(row) for row in cursor.fetchall()]


def _cancelled(error: object) -> bool:
    """Recognize the optional driver's statement cancellation without importing it."""
    return type(error).__name__ == "QueryCanceled"


class PostgresLinkRoutes:
    """Execute explicit and discovered routes on one bound PostgreSQL schema.

    The mapping fingerprint is the host binding's secret-free catalog proof.
    Planning and execution recheck the live catalog before a row is read, so a
    dropped constraint, renamed column or changed role refuses the route.
    """

    def __init__(self, bound: RouteBinding, graph: BoundLinkGraph) -> None:
        if not isinstance(cast(object, graph), BoundLinkGraph):
            raise LinkTraversalRejected(_REJECTED)
        bound.require(PostgresCapability.LINK)
        if not graph.edges:
            raise LinkTraversalRejected(_REJECTED)
        self._bound = bound
        self._resources: Mapping[DefinitionKey, BoundResource] = graph.resources
        self._graph = graph
        self.mapping_fingerprint = bound.proof.catalog_digest
        for definition, resource in graph.resources.items():
            mapped = bound.resource(definition)
            if (
                mapped.table != resource.table
                or mapped.key_column != resource.key_column
                or mapped.tenant_column != resource.tenant_column
                or mapped.scope_column != resource.scope_column
                or resource.tenant_column is None
                or resource.scope_column is None
            ):
                raise LinkTraversalRejected(_REJECTED)
        for edge in graph.edges:
            declared = self._declared(edge)
            if (
                declared.name != edge.name
                or declared.target != edge.target
                or declared.cardinality != edge.cardinality
                or declared.optional != (edge.optionality == "optional")
                or declared.foreign_key_side != edge.foreign_key_side
                or declared.foreign_key_columns[-1] != edge.foreign_key
            ):
                raise LinkTraversalRejected(_REJECTED)
            # A one-to-one claim needs the host's declared uniqueness proof;
            # otherwise the route is refused instead of being read from a FK.
            if declared.unique_target != edge.unique_target or not self._profile(edge):
                raise LinkTraversalRejected(_REJECTED)

    def _declared(self, edge: BoundLink) -> PostgresLink:
        return self._bound.declaration(edge.source, edge.name)

    @staticmethod
    def _profile(edge: BoundLink) -> bool:
        """Only the proven source-side one and target-side many profile runs."""
        if edge.foreign_key_side == "source":
            return edge.cardinality == "one"
        return edge.cardinality == "many" and not edge.unique_target

    def _current(self) -> bool:
        """Recheck the live catalog on an independent read session."""
        session = self._bound.open_session(writable=False)
        try:
            problem = recheck(
                session.connection,
                self._bound.request,
                self._bound.proof,
                role=session.role,
                writable=False,
            )
            return problem is None and session_facts(session.connection)["read_only"] is not True
        except Exception:
            return False
        finally:
            session.close()

    def supports_route(self, plan: LinkRoutePlan) -> bool:
        """Allow only the exact declared direction, cardinality and live proof."""
        if not isinstance(cast(object, plan), LinkRoutePlan) or plan.hops > plan.max_hops:
            return False
        known = self._graph.edges
        for edge in plan.edges:
            if edge.visibility != "navigable" or not any(edge == item for item in known):
                return False
            if not self._profile(edge) or self._declared(edge).unique_target != edge.unique_target:
                return False
        return self._current()

    def _authorize(self, request: _AuthorizedRouteRequest) -> None:
        if not isinstance(cast(object, request), _AuthorizedRouteRequest):
            raise LinkTraversalRejected(_REJECTED)
        if not self.supports_route(request.plan):
            raise LinkTraversalRejected(_REJECTED)
        definitions = (request.plan.source, *(edge.target for edge in request.plan.edges))
        for definition in definitions:
            grant = request.grants[definition]
            authorize_read(request.principal, grant, definition)
            authorize_query_policy(
                request.policies[definition],
                principal=request.principal,
                grant=grant,
                definition=definition,
                operations=("projection",),
                fields={},
            )
        for edge in request.plan.edges:
            source = request.grants[edge.source]
            target = request.grants[edge.target]
            if source.tenant != target.tenant or not set(target.scopes) <= set(source.scopes):
                raise LinkTraversalRejected(_REJECTED)

    def _statement(
        self, request: _AuthorizedRouteRequest
    ) -> tuple[
        str,
        tuple[object, ...],
        tuple[dict[str, int], ...],
        dict[int, int],
        tuple[tuple[str, int], ...],
    ]:
        plan = request.plan
        definitions = (plan.source, *(edge.target for edge in plan.edges))
        columns: list[str] = []
        node_indexes: list[dict[str, int]] = []
        reference_indexes: dict[int, int] = {}

        def select(expression: str, alias: str) -> int:
            columns.append(f"{expression} AS {_quoted(alias)}")
            return len(columns) - 1

        for index, definition in enumerate(definitions):
            resource = self._resources[definition]
            mapped = self._bound.resource(definition)
            alias = _quoted(f"n{index}")
            tenant = cast(str, resource.tenant_column)
            scope = cast(str, resource.scope_column)
            node_indexes.append(
                {
                    "key": select(f"{alias}.{_quoted(mapped.key_column)}", f"node_{index}_key"),
                    "version": select(
                        f"{alias}.{_quoted(mapped.revision_column)}", f"node_{index}_version"
                    ),
                    "tenant": select(f"{alias}.{_quoted(tenant)}", f"node_{index}_tenant"),
                    "scope": select(f"{alias}.{_quoted(scope)}", f"node_{index}_scope"),
                }
            )
            if index < plan.hops and plan.edges[index].foreign_key_side == "source":
                edge = plan.edges[index]
                reference_indexes[index] = select(
                    f"{alias}.{_quoted(edge.foreign_key)}", f"edge_{index}_reference"
                )

        target_mapped = self._bound.resource(plan.target)
        visible = set(request.policies[plan.target].visible_fields("projection"))
        output_indexes: list[tuple[str, int]] = []
        final_alias = _quoted(f"n{plan.hops}")
        for name, column in sorted(target_mapped.codec.columns.items()):
            if name in visible:
                alias = f"result_{len(output_indexes)}"
                output_indexes.append((name, select(f"{final_alias}.{_quoted(column)}", alias)))

        source = self._resources[plan.source]
        source_grant = request.grants[plan.source]
        source_alias = _quoted("n0")
        clauses = [
            f"{source_alias}.{_quoted(cast(str, source.tenant_column))} = %s",
            f"{source_alias}.{_quoted(cast(str, source.scope_column))} IN "
            f"({', '.join('%s' for _ in source_grant.scopes)})",
        ]
        source_parameters: list[object] = [source_grant.tenant, *source_grant.scopes]
        joins: list[str] = []
        join_parameters: list[object] = []
        next_mapped = self._bound.resource(plan.target)
        for index, edge in enumerate(plan.edges):
            current = self._resources[edge.source]
            following = self._resources[edge.target]
            current_mapped = self._bound.resource(edge.source)
            next_mapped = self._bound.resource(edge.target)
            alias = _quoted(f"n{index}")
            next_alias = _quoted(f"n{index + 1}")
            current_tenant = _quoted(cast(str, current.tenant_column))
            current_scope = _quoted(cast(str, current.scope_column))
            next_tenant = _quoted(cast(str, following.tenant_column))
            next_scope = _quoted(cast(str, following.scope_column))
            grant = request.grants[edge.target]
            if edge.foreign_key_side == "source":
                relation = (
                    f"{next_alias}.{_quoted(next_mapped.key_column)} = "
                    f"{alias}.{_quoted(edge.foreign_key)}"
                )
            else:
                relation = (
                    f"{next_alias}.{_quoted(edge.foreign_key)} = "
                    f"{alias}.{_quoted(current_mapped.key_column)}"
                )
            joins.append(
                f"LEFT JOIN "
                f"{_qualified(self._bound.proof.schema, following.table)} AS {next_alias} "
                f"ON {next_alias}.{next_tenant} = {alias}.{current_tenant} "
                f"AND {next_alias}.{next_scope} = {alias}.{current_scope} "
                f"AND {next_alias}.{next_tenant} = %s "
                f"AND {next_alias}.{next_scope} IN "
                f"({', '.join('%s' for _ in grant.scopes)}) AND {relation}"
            )
            join_parameters.extend([grant.tenant, *grant.scopes])

        statement = (
            f"SELECT {', '.join(columns)} FROM "
            f"{_qualified(self._bound.proof.schema, source.table)} AS {source_alias} "
            f"{' '.join(joins)} WHERE {' AND '.join(clauses)} "
            f"ORDER BY {final_alias}.{_quoted(next_mapped.key_column)} ASC LIMIT %s"
        )
        parameters = (*join_parameters, *source_parameters, request.limits.max_expansions + 1)
        return statement, parameters, tuple(node_indexes), reference_indexes, tuple(output_indexes)

    def execute_route(
        self,
        request: _AuthorizedRouteRequest,
        observer: LinkTraversalObserver | None,
    ) -> tuple[QueryRow[object], ...]:
        """Run one bounded SELECT and return only complete, distinct target rows."""
        expansions: int | None = None
        result_count: int | None = None
        work_units = 0
        read_statements = 0
        outcome: Literal["completed", "budget_exhausted", "cancelled", "corrupt", "refused"] = (
            "refused"
        )
        session = self._bound.open_session(writable=False)
        try:
            limits: LinkTraversalLimits = request.limits
            try:
                self._authorize(request)
                if request.plan.hops > limits.max_depth:
                    raise LinkTraversalLimitExceeded(_LIMIT)
                if limits.cancel is not None and limits.cancel.is_set():
                    raise LinkTraversalCancelled(_CANCELLED)
                if monotonic() >= request.deadline:
                    raise LinkTraversalLimitExceeded(_LIMIT)
                statement, parameters, node_indexes, reference_indexes, output_indexes = (
                    self._statement(request)
                )
                remaining = request.deadline - monotonic()
                if remaining <= 0:
                    raise LinkTraversalLimitExceeded(_LIMIT)
                session.connection.execute(
                    "SELECT set_config('statement_timeout', %s, true)",
                    (str(max(1, int(remaining * 1000))),),
                )
                read_statements = 1
                found = _rows(session.connection, statement, parameters)
            except Exception as error:
                if _cancelled(error):
                    raise LinkTraversalLimitExceeded(_LIMIT) from None
                if isinstance(error, (LinkTraversalCancelled, LinkTraversalLimitExceeded)):
                    raise
                raise LinkTraversalRejected(_REJECTED) from None
            finally:
                session.connection.rollback()

            if monotonic() >= request.deadline:
                raise LinkTraversalLimitExceeded(_LIMIT)
            if limits.cancel is not None and limits.cancel.is_set():
                raise LinkTraversalCancelled(_CANCELLED)
            expansions = len(found)
            if expansions > limits.max_expansions or expansions > limits.max_work_units:
                raise LinkTraversalLimitExceeded(_LIMIT)
            work_units = expansions

            targets: list[QueryRow[object]] = []
            seen: set[tuple[str, str]] = set()
            for record in found:
                if limits.cancel is not None and limits.cancel.is_set():
                    raise LinkTraversalCancelled(_CANCELLED)
                if monotonic() >= request.deadline:
                    raise LinkTraversalLimitExceeded(_LIMIT)
                nodes = [
                    {name: record[index] for name, index in indexes.items()}
                    for indexes in node_indexes
                ]
                for index, node in enumerate(nodes):
                    key = node["key"]
                    if key is None:
                        if index == 0:
                            raise LinkTraversalCorruption(_CORRUPT)
                        continue
                    grant = (
                        request.grants[request.plan.source]
                        if index == 0
                        else request.grants[request.plan.edges[index - 1].target]
                    )
                    if (
                        type(key) is not str
                        or not key
                        or type(node["version"]) is not int
                        or node["tenant"] != grant.tenant
                        or type(node["scope"]) is not str
                        or node["scope"] not in grant.scopes
                    ):
                        raise LinkTraversalCorruption(_CORRUPT)
                for index, edge in enumerate(request.plan.edges):
                    source_key = nodes[index]["key"]
                    if source_key is None:
                        continue
                    target_key = nodes[index + 1]["key"]
                    if edge.foreign_key_side == "source":
                        reference = record[reference_indexes[index]]
                        if reference is None:
                            if edge.optionality == "required":
                                raise LinkTraversalCorruption(_CORRUPT)
                            continue
                        if type(reference) is not str or not reference or target_key is None:
                            raise LinkTraversalCorruption(_CORRUPT)
                    elif target_key is None and edge.optionality == "required":
                        raise LinkTraversalCorruption(_CORRUPT)
                final = nodes[-1]
                key = final["key"]
                if key is None:
                    continue
                tenant = cast(str, final["tenant"])
                scope = cast(str, final["scope"])
                identity = (tenant, cast(str, key))
                if identity in seen:
                    continue
                if len(targets) >= limits.max_rows:
                    result_count = len(targets) + 1
                    raise LinkTraversalLimitExceeded(_LIMIT)
                seen.add(identity)
                targets.append(
                    QueryRow.issue(
                        request.plan.target,
                        cast(str, key),
                        cast(int, final["version"]),
                        {name: record[index] for name, index in output_indexes},
                        provenance=issue_provenance(tenant, (scope,)),
                    )
                )
            result_count = len(targets)
            outcome = "completed"
            return tuple(targets)
        except Exception as error:
            outcome = (
                "cancelled"
                if isinstance(error, LinkTraversalCancelled)
                else "budget_exhausted"
                if isinstance(error, LinkTraversalLimitExceeded)
                else "corrupt"
                if isinstance(error, LinkTraversalCorruption)
                else "refused"
            )
            raise
        finally:
            session.close()
            if observer is not None:
                measurement = LinkTraversalMeasurement(
                    depth=request.plan.hops,
                    expansions=expansions,
                    rows=result_count,
                    work_units=work_units,
                    read_statements=read_statements,
                    elapsed_seconds=max(0.0, monotonic() - request.started_at),
                    outcome=outcome,
                )
                with suppress(Exception):
                    observer.observe(measurement)


__all__ = ["PostgresLinkRoutes"]
