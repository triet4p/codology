"""Single-statement SQLite execution for proven, governed Link routes."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import re
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from time import monotonic
from typing import Literal, cast

from codology.adapters.sqlite.link_execution import LinkMappingProof
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.set_read_active import validate_active_set_claim
from codology.read.link_plan import LinkRoutePlan
from codology.read.link_traversal import (
    LinkTraversalCancelled,
    LinkTraversalCorruption,
    LinkTraversalLimitExceeded,
    LinkTraversalMeasurement,
    LinkTraversalObserver,
    LinkTraversalRejected,
    _AuthorizedRouteRequest,
)
from codology.read.query import (
    ActiveSetFilter,
    QueryRow,
    authorize_read,
    issue_provenance,
)
from codology.read.query_policy import authorize_query_policy

_REJECTED = "the selected Link route is not available."
_LIMIT = "the Link route exceeded its execution budget."
_CANCELLED = "the Link route was cancelled."
_CORRUPT = "the Link route state is inconsistent."
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SYSTEM_FIELDS = frozenset({"id", "key", "version", "tenant", "scope"})
_PROGRESS_INTERVAL = 1000

_Statement = tuple[
    str,
    tuple[object, ...],
    tuple[dict[str, int], ...],
    dict[int, int],
    tuple[tuple[str, int], ...],
    tuple[ActiveSetFilter | None, ...],
]


def _quote(identifier: str) -> str:
    if not _IDENTIFIER.fullmatch(identifier):
        raise LinkTraversalRejected(_REJECTED)
    return f'"{identifier}"'


def _placeholders(count: int) -> str:
    return ", ".join("?" for _ in range(count))


@dataclass
class _RouteRun:
    """Mutable state shared by the named phases of one route execution."""

    request: _AuthorizedRouteRequest
    connection: sqlite3.Connection | None = None
    work_units: int = 0
    read_statements: int = 0
    expansions: int | None = None
    result_count: int | None = None
    outcome: Literal["completed", "budget_exhausted", "cancelled", "corrupt", "refused"] = "refused"
    stop_reason: Literal["work", "time", "cancel"] | None = None

    def progress(self) -> int:
        self.work_units += 1
        if self.request.limits.cancel is not None and self.request.limits.cancel.is_set():
            self.stop_reason = "cancel"
            return 1
        if monotonic() >= self.request.deadline:
            self.stop_reason = "time"
            return 1
        if self.work_units >= self.request.limits.max_work_units:
            self.stop_reason = "work"
            return 1
        return 0

    def check_cancel_then_deadline(self) -> None:
        if self.request.limits.cancel is not None and self.request.limits.cancel.is_set():
            self.stop_reason = "cancel"
            raise LinkTraversalCancelled(_CANCELLED)
        if monotonic() >= self.request.deadline:
            self.stop_reason = "time"
            raise LinkTraversalLimitExceeded(_LIMIT)


def _has_retired_node(
    node_values: Sequence[Mapping[str, object]],
    lifecycle_claims: Sequence[ActiveSetFilter | None],
) -> bool:
    for index, node in enumerate(node_values):
        if node["key"] is None:
            continue
        claim = lifecycle_claims[index]
        if claim is None:
            raise LinkTraversalRejected(_REJECTED)
        state = node["lifecycle"]
        if type(state) is not str or state not in claim.known_states:
            raise LinkTraversalRejected(_REJECTED)
        if state != claim.active_state:
            return True
    return False


def _validate_node_values(
    request: _AuthorizedRouteRequest,
    node_values: Sequence[Mapping[str, object]],
) -> None:
    for index, node in enumerate(node_values):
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


def _validate_edge_references(
    request: _AuthorizedRouteRequest,
    record: Sequence[object],
    reference_indexes: Mapping[int, int],
    node_values: Sequence[Mapping[str, object]],
) -> None:
    for index, edge in enumerate(request.plan.edges):
        source_key = node_values[index]["key"]
        if source_key is None:
            continue
        target_key = node_values[index + 1]["key"]
        if edge.foreign_key_side == "source":
            reference = record[reference_indexes[index]]
            if reference is None:
                if edge.optionality == "required":
                    raise LinkTraversalCorruption(_CORRUPT)
                continue
            if type(reference) is not str or not reference:
                raise LinkTraversalCorruption(_CORRUPT)
            if target_key is None:
                raise LinkTraversalCorruption(_CORRUPT)
        elif target_key is None and edge.optionality == "required":
            raise LinkTraversalCorruption(_CORRUPT)


def _append_target_row(
    request: _AuthorizedRouteRequest,
    record: Sequence[object],
    output_indexes: Sequence[tuple[str, int]],
    node_values: Sequence[Mapping[str, object]],
    seen: set[tuple[str, str]],
    targets: list[QueryRow[object]],
    run: _RouteRun,
) -> None:
    final = node_values[-1]
    key = final["key"]
    if key is None:
        return
    tenant = cast(str, final["tenant"])
    scope = cast(str, final["scope"])
    identity = (tenant, cast(str, key))
    if identity in seen:
        return
    if len(targets) >= request.limits.max_rows:
        run.result_count = len(targets) + 1
        raise LinkTraversalLimitExceeded(_LIMIT)
    seen.add(identity)
    values = {name: record[column] for name, column in output_indexes}
    targets.append(
        QueryRow.issue(
            request.plan.target,
            cast(str, key),
            cast(int, final["version"]),
            values,
            provenance=issue_provenance(tenant, (scope,)),
        )
    )


class SQLiteLinkRouteAdapter:
    """Execute only graph-bound routes whose proof matches this SQLite file."""

    def __init__(self, provider: SQLiteProvider, proof: LinkMappingProof) -> None:
        if not isinstance(cast(object, provider), SQLiteProvider) or not isinstance(
            cast(object, proof), LinkMappingProof
        ):
            raise TypeError("SQLiteLinkRouteAdapter needs a SQLiteProvider and LinkMappingProof.")
        self.provider = provider
        self.proof = proof

    def supports_route(self, plan: LinkRoutePlan) -> bool:
        """Check exact mappings and the source-FK-one/target-FK-many profile."""
        if not isinstance(cast(object, plan), LinkRoutePlan) or plan.hops > plan.max_hops:
            return False
        for edge in plan.edges:
            if edge.visibility != "navigable":
                return False
            if edge.foreign_key_side == "source" and edge.cardinality != "one":
                return False
            if edge.foreign_key_side == "target" and edge.cardinality != "many":
                return False
        return self.proof.binds_route(self.provider, plan)

    def _authorize_request(self, request: _AuthorizedRouteRequest) -> None:
        if not isinstance(cast(object, request), _AuthorizedRouteRequest):
            raise LinkTraversalRejected(_REJECTED)
        if not self.supports_route(request.plan):
            raise LinkTraversalRejected(_REJECTED)
        for definition in (request.plan.source, *(edge.target for edge in request.plan.edges)):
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
            source_grant = request.grants[edge.source]
            target_grant = request.grants[edge.target]
            if target_grant.tenant != source_grant.tenant or not set(target_grant.scopes) <= set(
                source_grant.scopes
            ):
                raise LinkTraversalRejected(_REJECTED)

    def _statement(
        self, request: _AuthorizedRouteRequest, connection: sqlite3.Connection
    ) -> _Statement:
        plan = request.plan
        resources = self.proof.graph.resources
        bindings = self.provider.resources
        definitions = (plan.source, *(edge.target for edge in plan.edges))
        columns: list[str] = []
        node_indexes: list[dict[str, int]] = []
        reference_indexes: dict[int, int] = {}

        def select(expression: str, alias: str) -> int:
            index = len(columns)
            columns.append(f"{expression} AS {alias}")
            return index

        claims = None if request.lifecycle is None else request.lifecycle.claims
        if claims is not None and set(claims) != set(definitions):
            raise LinkTraversalRejected(_REJECTED)
        lifecycle_claims: list[ActiveSetFilter | None] = [None] * len(definitions)
        lifecycle_joins: dict[int, str] = {}
        lifecycle_join_parameters: dict[int, object] = {}
        lifecycle_clauses: list[str] = []
        lifecycle_where_parameters: list[object] = []

        for index, definition in enumerate(definitions):
            resource = resources[definition]
            binding = bindings[definition.identity]
            alias = f"n{index}"
            node_indexes.append(
                {
                    "key": select(f"{alias}.{_quote(binding.key_column)}", f"node_{index}_key"),
                    "version": select(
                        f"{alias}.{_quote(binding.version_column)}", f"node_{index}_version"
                    ),
                    "tenant": select(
                        f"{alias}.{_quote(cast(str, resource.tenant_column))}",
                        f"node_{index}_tenant",
                    ),
                    "scope": select(
                        f"{alias}.{_quote(cast(str, resource.scope_column))}",
                        f"node_{index}_scope",
                    ),
                }
            )
            if claims is not None:
                claim = claims[definition]
                try:
                    validate_active_set_claim(
                        connection=connection,
                        database=self.provider.database,
                        claim=claim,
                        definition=definition,
                    )
                except Exception:
                    raise LinkTraversalRejected(_REJECTED) from None
                state_alias = f"state_{index}"
                tenant_expression = f"{alias}.{_quote(cast(str, resource.tenant_column))}"
                key_expression = f"{alias}.{_quote(binding.key_column)}"
                state_column = _quote(claim.state_column)
                lifecycle_claims[index] = claim
                node_indexes[index]["lifecycle"] = select(
                    f"{state_alias}.{state_column}", f"lifecycle_{index}"
                )
                lifecycle_joins[index] = (
                    f"LEFT JOIN {_quote(claim.state_table)} AS {state_alias} ON "
                    f"{state_alias}.{_quote(claim.definition_column)} = ? AND "
                    f"{state_alias}.{_quote(claim.tenant_column)} = {tenant_expression} AND "
                    f"{state_alias}.{_quote(claim.key_column)} = {key_expression}"
                )
                lifecycle_join_parameters[index] = claim.definition_identity
                lifecycle_clauses.append(
                    f"({key_expression} IS NULL OR {state_alias}.{state_column} = ? "
                    f"OR {state_alias}.{state_column} IS NULL "
                    f"OR {state_alias}.{state_column} NOT IN "
                    f"({_placeholders(len(claim.known_states))}))"
                )
                lifecycle_where_parameters.append(claim.active_state)
                lifecycle_where_parameters.extend(claim.known_states)
            if index < plan.hops and plan.edges[index].foreign_key_side == "source":
                edge = plan.edges[index]
                reference_indexes[index] = select(
                    f"{alias}.{_quote(edge.foreign_key)}", f"edge_{index}_reference"
                )

        edge_parameter_counts: list[int] = []

        final_definition = plan.target
        final_binding = bindings[final_definition.identity]
        final_policy = request.policies[final_definition]
        allowed = set(final_policy.visible_fields("projection")) | _SYSTEM_FIELDS
        final_columns = tuple(
            dict.fromkeys(
                (
                    final_binding.key_column,
                    final_binding.version_column,
                    *final_binding.columns,
                    cast(str, final_binding.tenant_column),
                    cast(str, final_binding.scope_column),
                )
            )
        )
        output_indexes: list[tuple[str, int]] = []
        for name in final_columns:
            if name in allowed:
                output_indexes.append(
                    (
                        name,
                        select(
                            f"n{plan.hops}.{_quote(name)}",
                            f"result_{len(output_indexes)}",
                        ),
                    )
                )

        source = resources[plan.source]
        source_grant = request.grants[plan.source]
        source_tenant = cast(str, source.tenant_column)
        source_scope = cast(str, source.scope_column)
        clauses = [f"n0.{_quote(source_tenant)} = ?"]
        clauses.append(f"n0.{_quote(source_scope)} IN ({_placeholders(len(source_grant.scopes))})")
        where_parameters: list[object] = [source_grant.tenant, *source_grant.scopes]
        join_parameters: list[object] = []
        joins: list[str] = []

        for index, edge in enumerate(plan.edges):
            current = resources[edge.source]
            target = resources[edge.target]
            current_binding = bindings[edge.source.identity]
            target_binding = bindings[edge.target.identity]
            current_alias = f"n{index}"
            target_alias = f"n{index + 1}"
            current_tenant = _quote(cast(str, current.tenant_column))
            current_scope = _quote(cast(str, current.scope_column))
            target_tenant = _quote(cast(str, target.tenant_column))
            target_scope = _quote(cast(str, target.scope_column))
            target_grant = request.grants[edge.target]
            if edge.foreign_key_side == "source":
                relation = (
                    f"{target_alias}.{_quote(target_binding.key_column)} = "
                    f"{current_alias}.{_quote(edge.foreign_key)}"
                )
            else:
                relation = (
                    f"{target_alias}.{_quote(edge.foreign_key)} = "
                    f"{current_alias}.{_quote(current_binding.key_column)}"
                )
            joins.append(
                f"LEFT JOIN {_quote(target.table)} AS {target_alias} ON "
                f"{target_alias}.{target_tenant} = {current_alias}.{current_tenant} AND "
                f"{target_alias}.{target_scope} = {current_alias}.{current_scope} AND "
                f"{target_alias}.{target_tenant} = ? AND "
                f"{target_alias}.{target_scope} IN "
                f"({_placeholders(len(target_grant.scopes))}) AND {relation}"
            )
            count = len(join_parameters)
            join_parameters.append(target_grant.tenant)
            join_parameters.extend(target_grant.scopes)
            edge_parameter_counts.append(len(join_parameters) - count)

        ordered_joins: list[str] = []
        ordered_join_parameters: list[object] = []
        if 0 in lifecycle_joins:
            ordered_joins.append(lifecycle_joins[0])
            ordered_join_parameters.append(lifecycle_join_parameters[0])
        offset = 0
        for index, join in enumerate(joins, start=1):
            ordered_joins.append(join)
            count = edge_parameter_counts[index - 1]
            ordered_join_parameters.extend(join_parameters[offset : offset + count])
            offset += count
            if index in lifecycle_joins:
                ordered_joins.append(lifecycle_joins[index])
                ordered_join_parameters.append(lifecycle_join_parameters[index])
        clauses.extend(lifecycle_clauses)
        statement = (
            f"SELECT {', '.join(columns)} FROM {_quote(source.table)} AS n0 "
            f"{' '.join(ordered_joins)} WHERE {' AND '.join(clauses)} "
            f"ORDER BY n{plan.hops}.{_quote(final_binding.key_column)} ASC LIMIT ?"
        )
        parameters = [
            *ordered_join_parameters,
            *where_parameters,
            *lifecycle_where_parameters,
            request.limits.max_expansions + 1,
        ]
        return (
            statement,
            tuple(parameters),
            tuple(node_indexes),
            reference_indexes,
            tuple(output_indexes),
            tuple(lifecycle_claims),
        )

    def execute_route(
        self,
        request: _AuthorizedRouteRequest,
        observer: LinkTraversalObserver | None,
    ) -> tuple[QueryRow[object], ...]:
        """Run one bounded JOIN statement and return only complete target rows."""
        run = _RouteRun(request)
        try:
            prepared = self._prepare(run)
            found = self._fetch(run, prepared)
            rows = self._collect(run, prepared, found)
            run.outcome = "completed"
            return rows
        except LinkTraversalCancelled:
            run.outcome = "cancelled"
            raise
        except LinkTraversalLimitExceeded:
            run.outcome = "budget_exhausted"
            raise
        except LinkTraversalCorruption:
            run.outcome = "corrupt"
            raise
        except LinkTraversalRejected:
            run.outcome = "refused"
            raise
        except Exception:
            run.outcome = "refused"
            raise LinkTraversalRejected(_REJECTED) from None
        finally:
            self._finish(run, observer)

    def _prepare(self, run: _RouteRun) -> _Statement:
        request = run.request
        if not isinstance(cast(object, request), _AuthorizedRouteRequest):
            raise LinkTraversalRejected(_REJECTED)
        self._authorize_request(request)
        if request.plan.hops > request.limits.max_depth:
            raise LinkTraversalLimitExceeded(_LIMIT)
        run.check_cancel_then_deadline()
        remaining = request.deadline - monotonic()
        if remaining <= 0:
            raise LinkTraversalLimitExceeded(_LIMIT)
        connection = sqlite3.connect(
            self.provider.database,
            timeout=min(self.provider.timeout, remaining),
            isolation_level=None,
        )
        run.connection = connection
        connection.execute("PRAGMA query_only = ON")
        prepared = self._statement(request, connection)
        connection.set_progress_handler(run.progress, _PROGRESS_INTERVAL)
        run.check_cancel_then_deadline()
        return prepared

    def _fetch(self, run: _RouteRun, prepared: _Statement) -> tuple[tuple[object, ...], ...]:
        request = run.request
        connection = cast(sqlite3.Connection, run.connection)
        run.read_statements = 1
        try:
            found = connection.execute(prepared[0], prepared[1]).fetchall()
        except sqlite3.OperationalError:
            if run.stop_reason == "cancel":
                raise LinkTraversalCancelled(_CANCELLED) from None
            if run.stop_reason in ("time", "work"):
                raise LinkTraversalLimitExceeded(_LIMIT) from None
            raise LinkTraversalRejected(_REJECTED) from None
        run.expansions = len(found)
        if run.expansions > request.limits.max_expansions:
            raise LinkTraversalLimitExceeded(_LIMIT)
        if monotonic() >= request.deadline:
            raise LinkTraversalLimitExceeded(_LIMIT)
        if request.limits.cancel is not None and request.limits.cancel.is_set():
            raise LinkTraversalCancelled(_CANCELLED)
        return tuple(found)

    def _collect(
        self,
        run: _RouteRun,
        prepared: _Statement,
        found: Sequence[Sequence[object]],
    ) -> tuple[QueryRow[object], ...]:
        request = run.request
        _, _, node_indexes, reference_indexes, output_indexes, lifecycle_claims = prepared
        targets: list[QueryRow[object]] = []
        seen: set[tuple[str, str]] = set()
        for record in found:
            run.check_cancel_then_deadline()
            node_values = [
                {name: record[column] for name, column in indexes.items()}
                for indexes in node_indexes
            ]
            if lifecycle_claims[0] is not None and _has_retired_node(node_values, lifecycle_claims):
                continue
            _validate_node_values(request, node_values)
            _validate_edge_references(request, record, reference_indexes, node_values)
            _append_target_row(request, record, output_indexes, node_values, seen, targets, run)
        run.result_count = len(targets)
        return tuple(targets)

    def _finish(self, run: _RouteRun, observer: LinkTraversalObserver | None) -> None:
        connection = run.connection
        if connection is not None:
            try:
                connection.set_progress_handler(None, 0)
            finally:
                connection.close()
        if observer is not None:
            measurement = LinkTraversalMeasurement(
                depth=run.request.plan.hops,
                expansions=run.expansions,
                rows=run.result_count,
                work_units=run.work_units,
                read_statements=run.read_statements,
                elapsed_seconds=max(0.0, monotonic() - run.request.started_at),
                outcome=run.outcome,
            )
            with suppress(Exception):
                observer.observe(measurement)


__all__ = ["SQLiteLinkRouteAdapter"]
