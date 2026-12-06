"""Execute governed Link edges against proven, file-backed providers.

A route plan proves that a caller-selected edge sequence passed authority and
capability checks. A mapping proof binds the declared graph to the exact file
a provider reads. `execute_link_edge` still executes one edge; the SQLite route
adapter uses the same proof to execute an entire route in one statement.
Neither path discovers edges, synthesizes inverse links, or claims provider
capability beyond its explicit mapping.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, cast

from codology.adapters.sqlite.provider import DuplicateKey
from codology.adapters.sqlite.storage import (
    StorageBinding,
    StorageIdentity,
    StorageIdentityError,
)
from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLink, BoundLinkGraph
from codology.read.link_plan import LinkRouteAuthority, LinkRouteCapabilities, LinkRoutePlan
from codology.read.mapping import ResourceBinding
from codology.read.query import (
    Comparison,
    OrderBy,
    Principal,
    QueryPage,
    QueryPolicy,
    QueryRequest,
    QueryRow,
    ReadGrant,
    authorize_read,
    issued_provenance,
    query,
)

_REJECTED = "the link edge cannot be executed."
_CORRUPT = "the link edge state is inconsistent."
_INVALID_SOURCE = "the link edge source is not an issued row for this route."
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SEAL = object()


class LinkExecutionRejected(PermissionError):
    """The plan, mapping proof, authority or provider gate refused this edge."""


class LinkSourceInvalid(ValueError):
    """The source row was not issued for this exact route and live grant."""


class LinkStateCorruption(ValueError):
    """The edge's stored state violates its declared cardinality or optionality."""


class GovernedLinkProvider(Protocol):
    """A read provider that can also declare the exact storage it opens."""

    def fetch(self, request: QueryRequest) -> QueryPage[object]: ...

    def storage_binding(self, definition: DefinitionKey) -> StorageBinding | None: ...


def _tables(graph: BoundLinkGraph) -> tuple[str, ...]:
    tables = {resource.table for resource in graph.resources.values()}
    for table in tables:
        if not _IDENTIFIER.fullmatch(table):
            raise LinkExecutionRejected(_REJECTED)
    return tuple(sorted(tables))


def _digest(database: Path, tables: tuple[str, ...]) -> str:
    """Digest the current DDL of the mapped tables, never their row contents."""
    placeholders = ", ".join("?" for _ in tables)
    try:
        with closing(sqlite3.connect(database)) as connection:
            found = connection.execute(
                "SELECT tbl_name, type, name, sql FROM sqlite_master "
                f"WHERE tbl_name IN ({placeholders}) ORDER BY tbl_name, type, name",
                tables,
            ).fetchall()
    except (sqlite3.Error, OSError):
        raise LinkExecutionRejected(_REJECTED) from None
    document = [[str(item) for item in row] for row in found]
    return hashlib.sha256(
        json.dumps(document, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class LinkMappingProof:
    """Evidence that a declared graph maps to one exact provider file.

    The proof is issued from a preflighted graph and a storage file; a provider
    that reads a different file, different table/columns or changed DDL does not
    match it. It carries no authority and grants no traversal by itself.
    """

    graph: BoundLinkGraph
    storage: StorageIdentity
    ddl_digest: str
    _seal: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _SEAL:
            raise LinkExecutionRejected(_REJECTED)
        if not isinstance(cast(object, self.graph), BoundLinkGraph):
            raise TypeError("a mapping proof needs a bound link graph.")
        if not isinstance(cast(object, self.storage), StorageIdentity):
            raise TypeError("a mapping proof needs an exact storage identity.")
        if type(self.ddl_digest) is not str or not self.ddl_digest:
            raise TypeError("a mapping proof needs a DDL digest.")

    def proves(self, edge: BoundLink) -> bool:
        """Whether this exact edge is one of the preflighted graph edges."""
        return isinstance(cast(object, edge), BoundLink) and any(
            claim == edge for claim in self.graph.edges
        )

    def binds(self, provider: object, edge: BoundLink) -> bool:
        """Whether the provider reads the proven file and columns for this edge."""
        if not self.proves(edge):
            return False
        method = getattr(provider, "storage_binding", None)
        if not callable(method):
            return False
        for definition in (edge.source, edge.target):
            resource = self.graph.resources.get(definition)
            if resource is None:
                return False
            try:
                binding = method(definition)
            except Exception:
                return False
            if not isinstance(binding, StorageBinding):
                return False
            if binding.identity != self.storage or (
                binding.mapping.table,
                binding.mapping.tenant_column,
                binding.mapping.key_column,
            ) != (resource.table, resource.tenant_column, resource.key_column):
                return False
        try:
            return _digest(Path(self.storage.path), _tables(self.graph)) == self.ddl_digest
        except (LinkExecutionRejected, OSError):
            return False

    def binds_route(self, provider: object, plan: LinkRoutePlan) -> bool:
        """Verify every route mapping against this file, provider and current DDL."""
        if (
            not isinstance(cast(object, plan), LinkRoutePlan)
            or not plan.edges
            or plan.hops > plan.max_hops
            or any(not self.proves(edge) for edge in plan.edges)
        ):
            return False
        method = getattr(provider, "storage_binding", None)
        mappings = getattr(provider, "resources", None)
        if not callable(method) or not isinstance(mappings, Mapping):
            return False
        definitions = (plan.source, *(edge.target for edge in plan.edges))
        resource_mappings = cast(Mapping[str, ResourceBinding], mappings)
        for definition in definitions:
            resource = self.graph.resources.get(definition)
            binding = resource_mappings.get(definition.identity)
            if (
                resource is None
                or not isinstance(binding, ResourceBinding)
                or binding.version != definition.version
                or (
                    binding.table,
                    binding.key_column,
                    binding.tenant_column,
                    binding.scope_column,
                )
                != (
                    resource.table,
                    resource.key_column,
                    resource.tenant_column,
                    resource.scope_column,
                )
            ):
                return False
            try:
                storage = method(definition)
            except Exception:
                return False
            if not isinstance(storage, StorageBinding) or (
                storage.identity != self.storage
                or (
                    storage.mapping.table,
                    storage.mapping.tenant_column,
                    storage.mapping.key_column,
                )
                != (resource.table, resource.tenant_column, resource.key_column)
            ):
                return False
        for edge in plan.edges:
            source_binding = resource_mappings.get(edge.source.identity)
            target_binding = resource_mappings.get(edge.target.identity)
            if not isinstance(source_binding, ResourceBinding) or not isinstance(
                target_binding, ResourceBinding
            ):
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
            mapped_fk = (
                source_binding.columns
                if edge.foreign_key_side == "source"
                else target_binding.columns
            )
            if edge.foreign_key not in mapped_fk:
                return False
        try:
            return _digest(Path(self.storage.path), _tables(self.graph)) == self.ddl_digest
        except (LinkExecutionRejected, OSError):
            return False


def issue_link_mapping_proof(
    graph: BoundLinkGraph, bindings: Sequence[ResourceBinding], database: object
) -> LinkMappingProof:
    """Seal a preflighted graph to the exact provider file and its current DDL.

    This is a trusted host/factory operation: callers obtain the graph only from
    the declaration/DDL preflight, never from a bare host binding. The proof is
    checked again against the provider at execution time.
    """
    if not isinstance(cast(object, graph), BoundLinkGraph):
        raise TypeError("a mapping proof needs a bound link graph.")
    if isinstance(bindings, str | bytes):
        raise TypeError("a mapping proof needs the preflighted resource bindings.")
    try:
        storage = StorageIdentity.of(database)
    except StorageIdentityError:
        raise LinkExecutionRejected(_REJECTED) from None

    by_definition: dict[DefinitionKey, ResourceBinding] = {}
    for binding in bindings:
        if not isinstance(cast(object, binding), ResourceBinding):
            raise TypeError("a mapping proof needs resource bindings.")
        definition = DefinitionKey(binding.identity, binding.version)
        if definition in by_definition:
            raise LinkExecutionRejected(_REJECTED)
        by_definition[definition] = binding

    for definition, resource in graph.resources.items():
        binding = by_definition.get(definition)
        if binding is None or (
            binding.table,
            binding.key_column,
            binding.tenant_column,
            binding.scope_column,
        ) != (
            resource.table,
            resource.key_column,
            resource.tenant_column,
            resource.scope_column,
        ):
            raise LinkExecutionRejected(_REJECTED)

    return LinkMappingProof(graph, storage, _digest(Path(storage.path), _tables(graph)), _SEAL)


@dataclass(frozen=True, slots=True)
class LinkEdgeResult[T]:
    """The authorized target set of one executed edge.

    ``present`` is false only for a legitimate optional absence. Targets are
    issued rows carrying their own provenance, so a later route executor can
    use any of them as the source of the next edge without re-reading raw data.
    """

    edge: BoundLink
    source: QueryRow[object]
    targets: tuple[QueryRow[T], ...]
    present: bool


def execute_link_edge[T](
    *,
    provider: GovernedLinkProvider,
    plan: LinkRoutePlan,
    proof: LinkMappingProof,
    source: QueryRow[object],
    principal: Principal,
    source_grant: ReadGrant,
    target_grant: ReadGrant,
    target_type: type[T],
    authority: LinkRouteAuthority,
    capabilities: LinkRouteCapabilities,
    policy: QueryPolicy | None = None,
    max_targets: int = 64,
) -> LinkEdgeResult[T]:
    """Execute exactly one edge of a plan, returning only authorized targets.

    Every gate (plan shape, mapping proof, current authority, capability and
    both endpoint grants) is checked before any target read. An optional null
    reference is absence; a non-null reference with no authorized target, a
    duplicate target for ``one``, and a missing required target are corruption.
    The two outcomes are distinct, and neither refusal carries target data.
    """
    if not isinstance(cast(object, plan), LinkRoutePlan) or not isinstance(
        cast(object, proof), LinkMappingProof
    ):
        raise TypeError("edge execution needs a route plan and a mapping proof.")
    if plan.hops != 1:
        raise LinkExecutionRejected(_REJECTED)
    edge = plan.edges[0]
    if not proof.binds(provider, edge):
        raise LinkExecutionRejected(_REJECTED)

    try:
        if authority.permits_definition(plan.source) is not True:
            raise LinkExecutionRejected(_REJECTED)
        if authority.permits_link(edge.source, edge.name, edge.target) is not True:
            raise LinkExecutionRejected(_REJECTED)
        if authority.permits_definition(edge.target) is not True:
            raise LinkExecutionRejected(_REJECTED)
        if capabilities.supports_route(plan) is not True:
            raise LinkExecutionRejected(_REJECTED)
    except Exception:
        raise LinkExecutionRejected(_REJECTED) from None

    try:
        authorize_read(principal, source_grant, plan.source)
        authorize_read(principal, target_grant, edge.target)
    except Exception:
        raise LinkExecutionRejected(_REJECTED) from None

    seal = issued_provenance(source)
    if (
        not isinstance(cast(object, source), QueryRow)
        or seal is None
        or source.definition != plan.source
        or seal.tenant != source_grant.tenant
        or not set(seal.scopes) <= set(source_grant.scopes)
    ):
        raise LinkSourceInvalid(_INVALID_SOURCE)
    if target_grant.tenant != seal.tenant or not set(target_grant.scopes) <= set(seal.scopes):
        raise LinkExecutionRejected(_REJECTED)
    if edge.foreign_key not in source.values:
        raise LinkExecutionRejected(_REJECTED)

    reference = source.values[edge.foreign_key]
    if reference is None:
        if edge.optionality == "optional":
            return LinkEdgeResult(edge, source, (), False)
        raise LinkStateCorruption(_CORRUPT)
    if type(reference) is not str or not reference:
        raise LinkStateCorruption(_CORRUPT)

    resource = proof.graph.resources.get(edge.target)
    if resource is None:
        raise LinkExecutionRejected(_REJECTED)
    key_field = resource.key_column
    if type(max_targets) is not int or max_targets < 1:
        raise ValueError("max_targets must be a positive integer.")
    limit = 2 if edge.cardinality == "one" else max_targets

    try:
        page = query(
            provider=provider,
            principal=principal,
            grant=target_grant,
            from_=edge.target,
            target=target_type,
            order=OrderBy(key_field),
            predicate=Comparison(key_field, "==", reference),
            limit=limit,
            count_requested=True,
            policy=policy,
        )
    except DuplicateKey:
        raise LinkStateCorruption(_CORRUPT) from None
    except Exception:
        raise LinkExecutionRejected(_REJECTED) from None

    count = page.count
    if type(count) is not int or count < 0 or len(page.rows) > limit:
        raise LinkStateCorruption(_CORRUPT)
    if edge.cardinality == "one":
        if count != 1 or len(page.rows) != 1:
            raise LinkStateCorruption(_CORRUPT)
    elif count > limit:
        raise LinkExecutionRejected(_REJECTED)

    return LinkEdgeResult(edge, source, page.rows, True)


__all__ = [
    "GovernedLinkProvider",
    "LinkEdgeResult",
    "LinkExecutionRejected",
    "LinkMappingProof",
    "LinkSourceInvalid",
    "LinkStateCorruption",
    "execute_link_edge",
    "issue_link_mapping_proof",
]
