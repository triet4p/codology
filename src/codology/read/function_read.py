"""Governed read session for one Function call.

A Function is trusted Python, not a sandbox. This module removes the framework
write, Action, approval, effect and provider surfaces from the handler while
keeping the public query, issued-ref and Link-route reads available. Every read
target must belong to the Function's declared dependency set, and current
authority is asked for that exact definition on every operation.

Grants and policies are checked per call, not cached on a session. A missing
grant, a cross-tenant grant, a revoked policy or an unavailable authority
refuses the read with one static message; nothing exposes the reason.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import Literal, Protocol, cast

from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLink, BoundLinkGraph
from codology.read.link_plan import (
    LinkRouteCapabilities,
    plan_link_route,
)
from codology.read.link_traversal import (
    LinkNodeLifecycleProof,
    LinkTraversalAdapter,
    LinkTraversalLimits,
    LinkTraversalResult,
    execute_link_route,
    issue_link_node_lifecycle,
)
from codology.read.query import (
    ActiveSetFilter,
    OrderBy,
    Principal,
    QueryPage,
    QueryPredicate,
    QueryRow,
    ReadGrant,
    SecureQueryProvider,
    VersionedRef,
    authorize_read,
    is_issued_ref,
    issued_provenance,
    query,
)
from codology.read.query_policy import QueryPolicy, authorize_query_policy
from codology.read.typed_object import KeyAuthority

_DENIED = "the function read is not available under current authority."
_SYSTEM_FIELDS = frozenset({"id", "key", "version", "tenant", "scope"})


class FunctionReadRejected(PermissionError):
    """A governed read inside a Function failed a closed gate."""

    def __init__(self, message: str = _DENIED) -> None:
        super().__init__(message)


class FunctionReadAuthority(Protocol):
    """Current per-request read authority for a Function's declared dependencies.

    Implementations return the live grant and policy for the exact definition,
    or ``None`` when that authority is absent. Raising is treated exactly like
    absence: the read fails closed and the handler is interrupted.
    """

    def read_grant(self, definition: DefinitionKey) -> ReadGrant | None: ...

    def query_policy(self, definition: DefinitionKey) -> QueryPolicy | None: ...

    def permits_definition(self, definition: DefinitionKey) -> bool: ...

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool: ...


class FunctionReadProvider(SecureQueryProvider, Protocol):
    """Read-only provider port: scoped fetch plus issued-ref resolution."""

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None: ...


class FunctionReadObserver(Protocol):
    """Trusted lifecycle sink for one Function read session."""

    def session_opened(self, function: DefinitionKey) -> None: ...

    def session_closed(
        self, function: DefinitionKey, outcome: Literal["completed", "error", "cancelled"]
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class FunctionReads:
    """Host-pinned read binding for one Function call; it grants nothing itself.

    ``provider`` and the route executor are trusted host inputs and are never
    exposed to the handler. The authority is asked again for each operation, so
    a revocation between two reads inside one call is observed.
    When the host supplies ``keys``, each query and traverse carries that
    registry's active-set claim and resolve rechecks ``permits``, so retired
    rows leave the candidate set and missing lifecycle proof refuses.
    """

    provider: FunctionReadProvider
    authority: FunctionReadAuthority
    graph: BoundLinkGraph | None = None
    adapter: LinkTraversalAdapter | None = None
    limits: LinkTraversalLimits | None = None
    observer: FunctionReadObserver | None = None
    keys: KeyAuthority | None = None

    def __post_init__(self) -> None:
        if cast(object, self.provider) is None or cast(object, self.authority) is None:
            raise TypeError("FunctionReads needs a provider and a read authority.")
        for name in ("read_grant", "query_policy", "permits_definition", "permits_link"):
            if not callable(getattr(self.authority, name, None)):
                raise TypeError(f"FunctionReads authority must implement {name}().")
        if self.graph is not None and not isinstance(cast(object, self.graph), BoundLinkGraph):
            raise TypeError("FunctionReads.graph must be a BoundLinkGraph or None.")
        if self.adapter is not None and not callable(getattr(self.adapter, "execute_route", None)):
            raise TypeError("FunctionReads.adapter must be a LinkTraversalAdapter or None.")
        if self.limits is not None and not isinstance(
            cast(object, self.limits), LinkTraversalLimits
        ):
            raise TypeError("FunctionReads.limits must be LinkTraversalLimits or None.")
        if self.keys is not None and not callable(getattr(self.keys, "permits", None)):
            raise TypeError("FunctionReads.keys must implement permits().")


def _target_definition(target: object) -> DefinitionKey:
    identity = getattr(target, "identity", None)
    version = getattr(target, "version", None)
    if not isinstance(identity, str) or not identity:
        raise FunctionReadRejected()
    if not isinstance(version, str) or not version:
        raise FunctionReadRejected()
    return DefinitionKey(identity, version)


class _RouteAuthority:
    """Adapt a Function read authority to the Link route planning/execution port."""

    __slots__ = ("_authority",)

    def __init__(self, authority: FunctionReadAuthority) -> None:
        self._authority = authority

    def permits_definition(self, definition: DefinitionKey) -> bool:
        return self._authority.permits_definition(definition) is True

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return self._authority.permits_link(source, name, target) is True


class FunctionReadSession:
    """One open, dependency-scoped read session; always closed by the call gate."""

    __slots__ = ("_reads", "_principal", "_dependencies", "_function", "_closed")

    def __init__(
        self,
        reads: FunctionReads,
        principal: Principal,
        dependencies: Sequence[DefinitionKey],
        *,
        function: DefinitionKey,
    ) -> None:
        if not isinstance(cast(object, reads), FunctionReads):
            raise TypeError("a Function read session needs FunctionReads.")
        if not isinstance(cast(object, principal), Principal):
            raise TypeError("a Function read session needs a Principal.")
        if type(function) is not DefinitionKey:
            raise TypeError("a Function read session needs an exact DefinitionKey.")
        checked = tuple(dependencies)
        if not all(type(item) is DefinitionKey for item in checked):
            raise TypeError("Function dependencies must be exact DefinitionKeys.")
        self._reads = reads
        self._principal = principal
        self._dependencies = frozenset(checked)
        self._function = function
        self._closed = False
        self._notify_opened()

    def _notify_opened(self) -> None:
        observer = self._reads.observer
        if observer is not None:
            with suppress(Exception):
                observer.session_opened(self._function)

    @property
    def closed(self) -> bool:
        """Whether this session has already been closed."""
        return self._closed

    def close(self, outcome: Literal["completed", "error", "cancelled"] = "completed") -> None:
        """Close once; a second close is a no-op and never repeats observation."""
        if self._closed:
            return
        self._closed = True
        observer = self._reads.observer
        if observer is not None:
            with suppress(Exception):
                observer.session_closed(self._function, outcome)

    def _ensure_open(self) -> None:
        if self._closed:
            raise FunctionReadRejected()

    def _require(self, definition: DefinitionKey) -> None:
        if definition not in self._dependencies:
            raise FunctionReadRejected()

    def _ask(self, name: str, *arguments: object) -> object:
        method = getattr(self._reads.authority, name, None)
        if not callable(method):
            raise FunctionReadRejected()
        try:
            return method(*arguments)
        except Exception:
            raise FunctionReadRejected() from None

    def _grant(self, definition: DefinitionKey) -> ReadGrant:
        grant = self._ask("read_grant", definition)
        if type(grant) is not ReadGrant or grant.definition != definition:
            raise FunctionReadRejected()
        return grant

    def _policy(self, definition: DefinitionKey) -> QueryPolicy:
        policy = self._ask("query_policy", definition)
        if type(policy) is not QueryPolicy or policy.definition != definition:
            raise FunctionReadRejected()
        return policy

    def _active(self, definition: DefinitionKey) -> ActiveSetFilter | None:
        keys = self._reads.keys
        if keys is None:
            return None
        claim_method = getattr(keys, "active_set", None)
        if not callable(claim_method):
            raise FunctionReadRejected()
        try:
            claim = claim_method(definition)
        except Exception:
            raise FunctionReadRejected() from None
        if type(claim) is not ActiveSetFilter:
            raise FunctionReadRejected()
        return claim

    def query[T](
        self,
        target: type[T],
        *,
        order: OrderBy,
        predicate: QueryPredicate | None = None,
        cursor: str | None = None,
        limit: int = 20,
        count_requested: bool = False,
    ) -> QueryPage[T]:
        """Run the public typed query only over one declared dependency."""
        self._ensure_open()
        definition = _target_definition(target)
        self._require(definition)
        grant = self._grant(definition)
        policy = self._policy(definition)
        try:
            return query(
                provider=self._reads.provider,
                principal=self._principal,
                grant=grant,
                from_=definition,
                target=target,
                order=order,
                predicate=predicate,
                cursor=cursor,
                limit=limit,
                count_requested=count_requested,
                policy=policy,
                active=self._active(definition),
            )
        except FunctionReadRejected:
            raise
        except Exception:
            raise FunctionReadRejected() from None

    def resolve(self, ref: object) -> QueryRow[object] | None:
        """Resolve one issued ref of a declared dependency under live authority."""
        self._ensure_open()
        if not is_issued_ref(ref):
            raise FunctionReadRejected()
        typed = cast(VersionedRef[object], ref)
        self._require(typed.definition)
        grant = self._grant(typed.definition)
        policy = self._policy(typed.definition)
        try:
            authorize_read(self._principal, grant, typed.definition)
            authorize_query_policy(
                policy,
                principal=self._principal,
                grant=grant,
                definition=typed.definition,
                operations=("projection",),
                fields={},
            )
            seal = issued_provenance(typed)
            if (
                seal is None
                or seal.tenant != self._principal.tenant
                or not set(seal.scopes) <= set(grant.scopes)
            ):
                raise FunctionReadRejected()
            keys = self._reads.keys
            if keys is not None and (
                keys.permits(typed.definition, self._principal.tenant, typed.key) is not True
            ):
                raise FunctionReadRejected()
            row = self._reads.provider.resolve(typed, grant)
            if row is None:
                return None
            if (
                row.definition != typed.definition
                or row.key != typed.key
                or row.instance_version != typed.instance_version
            ):
                raise FunctionReadRejected()
            visible = set(policy.visible_fields("projection")) | _SYSTEM_FIELDS
            values = {name: value for name, value in row.values.items() if name in visible}
            if set(values) == set(row.values):
                return row
            return replace(row, values=values)
        except FunctionReadRejected:
            raise
        except Exception:
            raise FunctionReadRejected() from None

    def traverse[T](
        self,
        *,
        source: DefinitionKey,
        links: Sequence[str],
        target_type: type[T],
    ) -> LinkTraversalResult[T]:
        """Plan and execute one caller-selected route inside declared dependencies."""
        self._ensure_open()
        reads = self._reads
        if reads.graph is None or reads.adapter is None or reads.limits is None:
            raise FunctionReadRejected()
        if type(source) is not DefinitionKey or isinstance(links, str | bytes):
            raise FunctionReadRejected()
        requested = tuple(links)
        if not requested:
            raise FunctionReadRejected()
        self._require(source)
        try:
            selected: list[BoundLink] = []
            current = source
            for name in requested:
                if not name:
                    raise FunctionReadRejected()
                matches = tuple(edge for edge in reads.graph.outgoing(current) if edge.name == name)
                if len(matches) != 1:
                    raise FunctionReadRejected()
                edge = matches[0]
                selected.append(edge)
                current = edge.target
            plan = plan_link_route(
                reads.graph,
                source,
                tuple(selected),
                authority=_RouteAuthority(reads.authority),
                capabilities=cast(LinkRouteCapabilities, reads.adapter),
                max_hops=len(selected),
            )
        except FunctionReadRejected:
            raise
        except Exception:
            raise FunctionReadRejected() from None

        definitions = (plan.source, *(edge.target for edge in plan.edges))
        for definition in definitions:
            self._require(definition)
        try:
            grants = {definition: self._grant(definition) for definition in definitions}
            lifecycle: LinkNodeLifecycleProof | None = None
            if reads.keys is not None:
                route_claims: dict[DefinitionKey, ActiveSetFilter] = {}
                for definition in definitions:
                    claim = self._active(definition)
                    if claim is None:
                        raise FunctionReadRejected()
                    route_claims[definition] = claim
                lifecycle = issue_link_node_lifecycle(route_claims)
            policies = {definition: self._policy(definition) for definition in definitions}
            return execute_link_route(
                adapter=reads.adapter,
                plan=plan,
                principal=self._principal,
                grants=grants,
                policies=policies,
                target_type=target_type,
                authority=_RouteAuthority(reads.authority),
                limits=reads.limits,
                lifecycle=lifecycle,
            )
        except FunctionReadRejected:
            raise
        except Exception:
            raise FunctionReadRejected() from None


__all__ = [
    "FunctionReadAuthority",
    "FunctionReadObserver",
    "FunctionReadProvider",
    "FunctionReadRejected",
    "FunctionReadSession",
    "FunctionReads",
]
