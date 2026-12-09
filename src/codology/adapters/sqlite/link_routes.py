"""Single-statement SQLite execution for proven, governed Link routes."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import re
import sqlite3
from contextlib import suppress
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


def _quote(identifier: str) -> str:
    if not _IDENTIFIER.fullmatch(identifier):
        raise LinkTraversalRejected(_REJECTED)
    return f'"{identifier}"'


def _placeholders(count: int) -> str:
    return ", ".join("?" for _ in range(count))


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
    ) -> tuple[
        str,
        tuple[object, ...],
        tuple[dict[str, int], ...],
        dict[int, int],
        tuple[tuple[str, int], ...],
        tuple[ActiveSetFilter | None, ...],
    ]:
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
        expansions: int | None = None
        result_count: int | None = None
        work_units = 0
        read_statements = 0
        outcome: Literal["completed", "budget_exhausted", "cancelled", "corrupt", "refused"] = (
            "refused"
        )
        connection: sqlite3.Connection | None = None
        stop_reason: list[Literal["work", "time", "cancel"] | None] = [None]
        try:
            if not isinstance(cast(object, request), _AuthorizedRouteRequest):
                raise LinkTraversalRejected(_REJECTED)
            self._authorize_request(request)
            if request.plan.hops > request.limits.max_depth:
                raise LinkTraversalLimitExceeded(_LIMIT)
            if request.limits.cancel is not None and request.limits.cancel.is_set():
                raise LinkTraversalCancelled(_CANCELLED)
            if monotonic() >= request.deadline:
                raise LinkTraversalLimitExceeded(_LIMIT)
            remaining = request.deadline - monotonic()
            if remaining <= 0:
                raise LinkTraversalLimitExceeded(_LIMIT)
            connection = sqlite3.connect(
                self.provider.database,
                timeout=min(self.provider.timeout, remaining),
                isolation_level=None,
            )
            connection.execute("PRAGMA query_only = ON")
            (
                statement,
                parameters,
                node_indexes,
                reference_indexes,
                output_indexes,
                lifecycle_claims,
            ) = self._statement(request, connection)

            def progress() -> int:
                nonlocal work_units
                work_units += 1
                if request.limits.cancel is not None and request.limits.cancel.is_set():
                    stop_reason[0] = "cancel"
                    return 1
                if monotonic() >= request.deadline:
                    stop_reason[0] = "time"
                    return 1
                if work_units >= request.limits.max_work_units:
                    stop_reason[0] = "work"
                    return 1
                return 0

            connection.set_progress_handler(progress, _PROGRESS_INTERVAL)
            if request.limits.cancel is not None and request.limits.cancel.is_set():
                stop_reason[0] = "cancel"
                raise LinkTraversalCancelled(_CANCELLED)
            if monotonic() >= request.deadline:
                stop_reason[0] = "time"
                raise LinkTraversalLimitExceeded(_LIMIT)
            read_statements = 1
            try:
                found = connection.execute(statement, parameters).fetchall()
            except sqlite3.OperationalError:
                if stop_reason[0] == "cancel":
                    raise LinkTraversalCancelled(_CANCELLED) from None
                if stop_reason[0] in ("time", "work"):
                    raise LinkTraversalLimitExceeded(_LIMIT) from None
                raise LinkTraversalRejected(_REJECTED) from None
            expansions = len(found)
            if expansions > request.limits.max_expansions:
                raise LinkTraversalLimitExceeded(_LIMIT)
            if monotonic() >= request.deadline:
                raise LinkTraversalLimitExceeded(_LIMIT)
            if request.limits.cancel is not None and request.limits.cancel.is_set():
                raise LinkTraversalCancelled(_CANCELLED)

            targets: list[QueryRow[object]] = []
            seen: set[tuple[str, str]] = set()
            for record in found:
                if request.limits.cancel is not None and request.limits.cancel.is_set():
                    stop_reason[0] = "cancel"
                    raise LinkTraversalCancelled(_CANCELLED)
                if monotonic() >= request.deadline:
                    stop_reason[0] = "time"
                    raise LinkTraversalLimitExceeded(_LIMIT)
                node_values = [
                    {name: record[column] for name, column in indexes.items()}
                    for indexes in node_indexes
                ]
                if lifecycle_claims[0] is not None:
                    retired_path = False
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
                            retired_path = True
                            break
                    if retired_path:
                        continue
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

                final = node_values[-1]
                key = final["key"]
                if key is None:
                    continue
                tenant = cast(str, final["tenant"])
                scope = cast(str, final["scope"])
                identity = (tenant, key)
                if identity in seen:
                    continue
                if len(targets) >= request.limits.max_rows:
                    result_count = len(targets) + 1
                    raise LinkTraversalLimitExceeded(_LIMIT)
                seen.add(identity)
                values = {name: record[column] for name, column in output_indexes}
                targets.append(
                    QueryRow.issue(
                        request.plan.target,
                        key,
                        cast(int, final["version"]),
                        values,
                        provenance=issue_provenance(tenant, (scope,)),
                    )
                )
            result_count = len(targets)
            outcome = "completed"
            return tuple(targets)
        except LinkTraversalCancelled:
            outcome = "cancelled"
            raise
        except LinkTraversalLimitExceeded:
            outcome = "budget_exhausted"
            raise
        except LinkTraversalCorruption:
            outcome = "corrupt"
            raise
        except LinkTraversalRejected:
            outcome = "refused"
            raise
        except Exception:
            outcome = "refused"
            raise LinkTraversalRejected(_REJECTED) from None
        finally:
            if connection is not None:
                try:
                    connection.set_progress_handler(None, 0)
                finally:
                    connection.close()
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


__all__ = ["SQLiteLinkRouteAdapter"]
