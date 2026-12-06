"""PostgreSQL execution for proven, governed Link routes (conformance only).

The shipped route executor is the SQLite adapter. This module provides the
role-separated PostgreSQL counterpart used by cross-backend acceptance: it
executes only an already-authorized route plan whose declared mappings and
catalog fingerprint match one private schema. It never discovers edges,
synthesizes inverse Links, or turns a physical foreign key into a relation.
"""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import hashlib
import json
import re
from collections.abc import Sequence
from contextlib import closing, suppress
from pathlib import Path
from time import monotonic
from typing import Literal, cast

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLink, BoundLinkGraph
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
from codology.read.mapping import ResourceBinding
from codology.read.query import QueryRow, authorize_read, issue_provenance
from codology.read.query_policy import authorize_query_policy
from conformance.postgres import PostgresConfig, schema_for

_REJECTED = "the selected Link route is not available."
_LIMIT = "the Link route exceeded its execution budget."
_CANCELLED = "the Link route was cancelled."
_CORRUPT = "the Link route state is inconsistent."
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SYSTEM_FIELDS = frozenset({"id", "key", "version", "tenant", "scope"})


def _identifier(value: str, label: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise LinkTraversalRejected(f"{_REJECTED} ({label})")
    return value


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    raw = psycopg.connect(dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
    return cast(psycopg.Connection[DictRow], raw)


def _catalog_fingerprint(dsn: str, schema: str, tables: Sequence[str]) -> str:
    """Digest only the mapped tables' columns and constraints in one schema."""
    with closing(_connect(dsn)) as connection:
        connection.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
        columns = connection.execute(
            "SELECT table_name, column_name, data_type, is_nullable "
            "FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = ANY(%s) "
            "ORDER BY table_name, ordinal_position",
            (schema, list(tables)),
        ).fetchall()
        constraints = connection.execute(
            "SELECT t.relname AS table_name, c.conname, c.contype, "
            "pg_get_constraintdef(c.oid) AS definition "
            "FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "WHERE n.nspname = %s AND t.relname = ANY(%s) "
            "ORDER BY t.relname, c.conname",
            (schema, list(tables)),
        ).fetchall()
    document = {
        "columns": [
            [
                str(row["table_name"]),
                str(row["column_name"]),
                str(row["data_type"]),
                str(row["is_nullable"]),
            ]
            for row in columns
        ],
        "constraints": [
            [
                str(row["table_name"]),
                str(row["conname"]),
                str(row["contype"]),
                str(row["definition"]),
            ]
            for row in constraints
        ],
    }
    return hashlib.sha256(
        json.dumps(document, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


class PostgresLinkRouteAdapter:
    """Execute only graph-bound PostgreSQL routes with an exact catalog proof."""

    def __init__(
        self,
        *,
        config: PostgresConfig,
        case: Path,
        bindings: Sequence[ResourceBinding],
        graph: BoundLinkGraph,
    ) -> None:
        if not isinstance(cast(object, graph), BoundLinkGraph):
            raise TypeError("PostgresLinkRouteAdapter needs a BoundLinkGraph.")
        if isinstance(cast(object, bindings), str | bytes) or not isinstance(
            cast(object, bindings), Sequence
        ):
            raise TypeError("PostgresLinkRouteAdapter needs resource bindings.")
        self.dsn = config.reader_dsn
        self.observer_dsn = config.observer_dsn
        self.schema = schema_for(case, config)
        self.graph = graph
        self.bindings = tuple(bindings)
        self._by_identity = {binding.identity: binding for binding in self.bindings}
        if len(self._by_identity) != len(self.bindings):
            raise ValueError("a route mapping cannot bind one resource twice.")
        self.tables = tuple(sorted({resource.table for resource in self.graph.resources.values()}))
        for table in self.tables:
            _identifier(table, "table")
        self._check_mapping()
        self.mapping_fingerprint = self._fingerprint()

    def _fingerprint(self) -> str:
        try:
            return _catalog_fingerprint(self.observer_dsn, self.schema, self.tables)
        except Exception:
            raise LinkTraversalRejected(_REJECTED) from None

    def _binding(self, definition: DefinitionKey) -> ResourceBinding | None:
        binding = self._by_identity.get(definition.identity)
        if binding is None or binding.version != definition.version:
            return None
        return binding

    def _resource_matches(self, definition: DefinitionKey, binding: ResourceBinding) -> bool:
        resource = self.graph.resources.get(definition)
        return resource is not None and (
            binding.table,
            binding.key_column,
            binding.tenant_column,
            binding.scope_column,
        ) == (
            resource.table,
            resource.key_column,
            resource.tenant_column,
            resource.scope_column,
        )

    def _edge_matches(self, edge: BoundLink) -> bool:
        source_binding = self._binding(edge.source)
        target_binding = self._binding(edge.target)
        if source_binding is None or target_binding is None:
            return False
        if not self._resource_matches(edge.source, source_binding):
            return False
        if not self._resource_matches(edge.target, target_binding):
            return False
        expected = (
            edge.name,
            edge.target,
            edge.visibility,
            edge.foreign_key,
            edge.unique_target,
            edge.foreign_key_side,
        )
        if not any(
            (
                link.name,
                link.target,
                link.traversal,
                link.foreign_key,
                link.unique_target,
                link.foreign_key_side,
            )
            == expected
            for link in source_binding.links
        ):
            return False
        mapped = (
            source_binding.columns if edge.foreign_key_side == "source" else target_binding.columns
        )
        return edge.foreign_key in mapped

    def _check_mapping(self) -> None:
        for definition, resource in self.graph.resources.items():
            binding = self._binding(definition)
            if (
                binding is None
                or resource.tenant_column is None
                or resource.scope_column is None
                or not self._resource_matches(definition, binding)
            ):
                raise LinkTraversalRejected(_REJECTED)
        if not self.graph.edges:
            raise LinkTraversalRejected(_REJECTED)
        for edge in self.graph.edges:
            if not self._edge_matches(edge):
                raise LinkTraversalRejected(_REJECTED)

    def _catalog_is_current(self) -> bool:
        try:
            return (
                _catalog_fingerprint(self.observer_dsn, self.schema, self.tables)
                == self.mapping_fingerprint
            )
        except Exception:
            return False

    def supports_route(self, plan: LinkRoutePlan) -> bool:
        """Check the exact declared profile and current catalog fingerprint."""
        if not isinstance(cast(object, plan), LinkRoutePlan) or plan.hops > plan.max_hops:
            return False
        for edge in plan.edges:
            if edge.visibility != "navigable":
                return False
            if edge.unique_target:
                # The conformance adapter proves the source-FK one and
                # target-FK many profile; it does not claim a unique-target
                # one-to-one route without a dedicated uniqueness proof.
                return False
            if edge.foreign_key_side == "source" and edge.cardinality != "one":
                return False
            if edge.foreign_key_side == "target" and edge.cardinality != "many":
                return False
            if not any(edge == known for known in self.graph.edges):
                return False
            if not self._edge_matches(edge):
                return False
        return self._catalog_is_current()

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
        self, request: _AuthorizedRouteRequest
    ) -> tuple[
        sql.Composed,
        tuple[object, ...],
        tuple[dict[str, str], ...],
        dict[int, str],
        tuple[tuple[str, str], ...],
    ]:
        plan = request.plan
        resources = self.graph.resources
        definitions = (plan.source, *(edge.target for edge in plan.edges))
        columns: list[sql.Composable] = []
        node_indexes: list[dict[str, str]] = []
        reference_indexes: dict[int, str] = {}

        def select(expression: sql.Composable, alias: str) -> str:
            columns.append(sql.SQL("{} AS {}").format(expression, sql.Identifier(alias)))
            return alias

        for index, definition in enumerate(definitions):
            resource = resources[definition]
            binding = self._binding(definition)
            assert binding is not None
            alias = sql.Identifier(f"n{index}")
            node_indexes.append(
                {
                    "key": select(
                        sql.SQL("{}.{}").format(alias, sql.Identifier(binding.key_column)),
                        f"node_{index}_key",
                    ),
                    "version": select(
                        sql.SQL("{}.{}").format(alias, sql.Identifier(binding.version_column)),
                        f"node_{index}_version",
                    ),
                    "tenant": select(
                        sql.SQL("{}.{}").format(
                            alias, sql.Identifier(cast(str, resource.tenant_column))
                        ),
                        f"node_{index}_tenant",
                    ),
                    "scope": select(
                        sql.SQL("{}.{}").format(
                            alias, sql.Identifier(cast(str, resource.scope_column))
                        ),
                        f"node_{index}_scope",
                    ),
                }
            )
            if index < plan.hops and plan.edges[index].foreign_key_side == "source":
                edge = plan.edges[index]
                reference_indexes[index] = select(
                    sql.SQL("{}.{}").format(alias, sql.Identifier(edge.foreign_key)),
                    f"edge_{index}_reference",
                )

        final_definition = plan.target
        final_binding = self._binding(final_definition)
        assert final_binding is not None
        final_policy = request.policies[final_definition]
        allowed = set(final_policy.visible_fields("projection")) | _SYSTEM_FIELDS
        final_columns = tuple(
            dict.fromkeys(
                (
                    final_binding.key_column,
                    final_binding.version_column,
                    *final_binding.columns,
                    final_binding.tenant_column or "tenant",
                    final_binding.scope_column or "scope",
                )
            )
        )
        output_indexes: list[tuple[str, str]] = []
        final_alias = sql.Identifier(f"n{plan.hops}")
        for name in final_columns:
            if name in allowed:
                output_indexes.append(
                    (
                        name,
                        select(
                            sql.SQL("{}.{}").format(final_alias, sql.Identifier(name)),
                            f"result_{len(output_indexes)}",
                        ),
                    )
                )

        source = resources[plan.source]
        source_grant = request.grants[plan.source]
        source_alias = sql.Identifier("n0")
        clauses: list[sql.Composable] = [
            sql.SQL("{}.{} = %s").format(
                source_alias, sql.Identifier(cast(str, source.tenant_column))
            ),
            sql.SQL("{}.{} IN ({})").format(
                source_alias,
                sql.Identifier(cast(str, source.scope_column)),
                sql.SQL(", ").join(sql.Placeholder() for _ in source_grant.scopes),
            ),
        ]
        where_parameters: list[object] = [source_grant.tenant, *source_grant.scopes]
        join_parameters: list[object] = []
        joins: list[sql.Composable] = []

        for index, edge in enumerate(plan.edges):
            current = resources[edge.source]
            target = resources[edge.target]
            current_binding = self._binding(edge.source)
            target_binding = self._binding(edge.target)
            assert current_binding is not None and target_binding is not None
            current_alias = sql.Identifier(f"n{index}")
            target_alias = sql.Identifier(f"n{index + 1}")
            current_tenant = sql.Identifier(cast(str, current.tenant_column))
            current_scope = sql.Identifier(cast(str, current.scope_column))
            target_tenant = sql.Identifier(cast(str, target.tenant_column))
            target_scope = sql.Identifier(cast(str, target.scope_column))
            target_grant = request.grants[edge.target]
            if edge.foreign_key_side == "source":
                relation = sql.SQL("{}.{} = {}.{}").format(
                    target_alias,
                    sql.Identifier(target_binding.key_column),
                    current_alias,
                    sql.Identifier(edge.foreign_key),
                )
            else:
                relation = sql.SQL("{}.{} = {}.{}").format(
                    target_alias,
                    sql.Identifier(edge.foreign_key),
                    current_alias,
                    sql.Identifier(current_binding.key_column),
                )
            joins.append(
                sql.SQL(
                    "LEFT JOIN {} AS {} ON {}.{} = {}.{} AND {}.{} = {}.{} "
                    "AND {}.{} = %s AND {}.{} IN ({}) AND {}"
                ).format(
                    sql.Identifier(target.table),
                    target_alias,
                    target_alias,
                    target_tenant,
                    current_alias,
                    current_tenant,
                    target_alias,
                    target_scope,
                    current_alias,
                    current_scope,
                    target_alias,
                    target_tenant,
                    target_alias,
                    target_scope,
                    sql.SQL(", ").join(sql.Placeholder() for _ in target_grant.scopes),
                    relation,
                )
            )
            join_parameters.append(target_grant.tenant)
            join_parameters.extend(target_grant.scopes)

        statement = sql.SQL(
            "SELECT {} FROM {} AS n0 {} WHERE {} ORDER BY {}.{} ASC LIMIT %s"
        ).format(
            sql.SQL(", ").join(columns),
            sql.Identifier(cast(ResourceBinding, self._binding(plan.source)).table),
            sql.SQL(" ").join(joins),
            sql.SQL(" AND ").join(clauses),
            final_alias,
            sql.Identifier(final_binding.key_column),
        )
        parameters = [
            *join_parameters,
            *where_parameters,
            request.limits.max_expansions + 1,
        ]
        return (
            statement,
            tuple(parameters),
            tuple(node_indexes),
            reference_indexes,
            tuple(output_indexes),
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
            statement, parameters, node_indexes, reference_indexes, output_indexes = (
                self._statement(request)
            )
            remaining = request.deadline - monotonic()
            if remaining <= 0:
                raise LinkTraversalLimitExceeded(_LIMIT)
            timeout_ms = max(1, int(remaining * 1000))
            with closing(_connect(self.dsn)) as connection, connection.transaction():
                connection.execute(
                    sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema))
                )
                connection.execute(
                    "SELECT set_config('statement_timeout', %s, true)",
                    (str(timeout_ms),),
                )
                read_statements = 1
                try:
                    found = connection.execute(statement, parameters).fetchall()
                except psycopg.errors.QueryCanceled:
                    stop_reason[0] = "time"
                    raise LinkTraversalLimitExceeded(_LIMIT) from None
            if monotonic() >= request.deadline:
                stop_reason[0] = "time"
                raise LinkTraversalLimitExceeded(_LIMIT)
            if request.limits.cancel is not None and request.limits.cancel.is_set():
                stop_reason[0] = "cancel"
                raise LinkTraversalCancelled(_CANCELLED)
            expansions = len(found)
            if expansions > request.limits.max_expansions:
                stop_reason[0] = "work"
                raise LinkTraversalLimitExceeded(_LIMIT)
            if expansions > request.limits.max_work_units:
                stop_reason[0] = "work"
                raise LinkTraversalLimitExceeded(_LIMIT)
            work_units = expansions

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


__all__ = ["PostgresLinkRouteAdapter"]
