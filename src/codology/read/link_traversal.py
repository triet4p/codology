"""Governed consumer boundary for one complete, explicitly selected Link route."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from math import isfinite
from threading import Event
from time import monotonic
from types import MappingProxyType
from typing import Literal, Protocol, cast

from codology.model.snapshot import DefinitionKey
from codology.read.link_plan import LinkRouteAuthority, LinkRoutePlan
from codology.read.query import (
    ActiveSetFilter,
    Principal,
    QueryRow,
    ReadGrant,
    authorize_read,
    issued_provenance,
)
from codology.read.query_policy import QueryPolicy, authorize_query_policy

_REJECTED = "the selected Link route is not available."
_LIMIT = "the Link route exceeded its execution budget."
_CANCELLED = "the Link route was cancelled."
_LIFECYCLE_SEAL = object()
_REQUEST_SEAL = object()
_SYSTEM_FIELDS = frozenset({"id", "key", "version", "tenant", "scope"})


class LinkTraversalRejected(PermissionError):
    """The route, authority, provider capability or mapping proof was refused."""


class LinkTraversalLimitExceeded(ValueError):
    """The requested route exceeded a caller-supplied execution limit."""


class LinkTraversalCancelled(ValueError):
    """The caller cancelled route execution."""


class LinkTraversalCorruption(ValueError):
    """Stored relationships violate the declared cardinality or optionality."""


@dataclass(frozen=True, slots=True)
class LinkTraversalLimits:
    """Mandatory per-request bounds; the profile supplies no implicit defaults."""

    max_depth: int
    max_expansions: int
    max_rows: int
    max_work_units: int
    timeout_seconds: float
    cancel: Event | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        for name in ("max_depth", "max_expansions", "max_rows", "max_work_units"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer.")
        if self.max_expansions >= 2**63 - 1:
            raise ValueError("max_expansions is outside the supported range.")
        timeout = cast(object, self.timeout_seconds)
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, int | float)
            or not isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError("timeout_seconds must be positive and finite.")
        if self.cancel is not None and not isinstance(cast(object, self.cancel), Event):
            raise TypeError("cancel must be a threading.Event or None.")
        object.__setattr__(self, "timeout_seconds", float(timeout))


@dataclass(frozen=True, slots=True)
class LinkTraversalMeasurement:
    """Trusted host telemetry; measurements are not included in consumer results."""

    depth: int
    expansions: int | None
    rows: int | None
    work_units: int
    read_statements: int
    elapsed_seconds: float
    outcome: Literal["completed", "budget_exhausted", "cancelled", "corrupt", "refused"]


class LinkTraversalObserver(Protocol):
    """Trusted instrumentation sink called after the adapter session is closed."""

    def observe(self, measurement: LinkTraversalMeasurement) -> None: ...


@dataclass(frozen=True, slots=True)
class LinkTraversalResult[T]:
    """The distinct, authorized target objects of a route, without path metadata."""

    rows: tuple[QueryRow[T], ...]


@dataclass(frozen=True, slots=True)
class LinkNodeLifecycleProof:
    """One host lifecycle claim for every node of one exact route.

    Claims are portable evidence; the adapter binds each one to its own
    storage file and registry schema before any path is admitted.
    """

    claims: Mapping[DefinitionKey, ActiveSetFilter]
    _seal: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _LIFECYCLE_SEAL:
            raise LinkTraversalRejected(_REJECTED)
        if not isinstance(cast(object, self.claims), Mapping) or any(
            type(definition) is not DefinitionKey or type(claim) is not ActiveSetFilter
            for definition, claim in self.claims.items()
        ):
            raise LinkTraversalRejected(_REJECTED)
        object.__setattr__(self, "claims", MappingProxyType(dict(self.claims)))

    def scope(self) -> tuple[tuple[object, ...], ...]:
        """Cursor-safe identity of every claim; never carries row data."""
        return tuple(
            self.claims[definition].scope()
            for definition in sorted(self.claims, key=lambda key: (key.identity, key.version))
        )


def issue_link_node_lifecycle(
    claims: Mapping[DefinitionKey, ActiveSetFilter],
) -> LinkNodeLifecycleProof:
    """Seal host-supplied lifecycle claims for one route execution."""
    return LinkNodeLifecycleProof(claims, _LIFECYCLE_SEAL)


@dataclass(frozen=True, slots=True)
class _AuthorizedRouteRequest:
    plan: LinkRoutePlan
    principal: Principal
    grants: Mapping[DefinitionKey, ReadGrant]
    policies: Mapping[DefinitionKey, QueryPolicy]
    limits: LinkTraversalLimits
    started_at: float
    deadline: float
    lifecycle: LinkNodeLifecycleProof | None = None
    _seal: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _REQUEST_SEAL:
            raise LinkTraversalRejected(_REJECTED)
        object.__setattr__(self, "grants", MappingProxyType(dict(self.grants)))
        object.__setattr__(self, "policies", MappingProxyType(dict(self.policies)))


class LinkTraversalAdapter(Protocol):
    """Backend executor with a route capability tied to its mapping proof."""

    def supports_route(self, plan: LinkRoutePlan) -> bool: ...

    def execute_route(
        self,
        request: _AuthorizedRouteRequest,
        observer: LinkTraversalObserver | None,
    ) -> tuple[QueryRow[object], ...]: ...


def _request_mapping[T](
    mapping: Mapping[DefinitionKey, T], definitions: tuple[DefinitionKey, ...]
) -> bool:
    return isinstance(cast(object, mapping), Mapping) and set(mapping) == set(definitions)


def _observe_preflight(
    observer: LinkTraversalObserver | None,
    plan: LinkRoutePlan,
    started_at: float,
    outcome: Literal["budget_exhausted", "cancelled"],
) -> None:
    if observer is None:
        return
    measurement = LinkTraversalMeasurement(
        depth=plan.hops,
        expansions=None,
        rows=None,
        work_units=0,
        read_statements=0,
        elapsed_seconds=max(0.0, monotonic() - started_at),
        outcome=outcome,
    )
    with suppress(Exception):
        observer.observe(measurement)


def _check_deadline(
    limits: LinkTraversalLimits,
    deadline: float,
    observer: LinkTraversalObserver | None,
    plan: LinkRoutePlan,
    started_at: float,
) -> None:
    try:
        if limits.cancel is not None and limits.cancel.is_set():
            raise LinkTraversalCancelled(_CANCELLED)
        if monotonic() >= deadline:
            raise LinkTraversalLimitExceeded(_LIMIT)
    except LinkTraversalCancelled:
        _observe_preflight(observer, plan, started_at, "cancelled")
        raise
    except LinkTraversalLimitExceeded:
        _observe_preflight(observer, plan, started_at, "budget_exhausted")
        raise


def execute_link_route[T](
    *,
    adapter: LinkTraversalAdapter,
    plan: LinkRoutePlan,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    policies: Mapping[DefinitionKey, QueryPolicy],
    target_type: type[T],
    authority: LinkRouteAuthority,
    limits: LinkTraversalLimits,
    observer: LinkTraversalObserver | None = None,
    lifecycle: LinkNodeLifecycleProof | None = None,
) -> LinkTraversalResult[T]:
    """Execute all selected edges in one governed adapter request.

    A route produces a set of target objects keyed by exact definition, tenant
    and canonical key; multiple branches reaching one object do not duplicate
    it. Each definition and edge is reauthorized before adapter access, and
    every definition has a separate live read grant and query policy.
    """
    if not isinstance(cast(object, plan), LinkRoutePlan):
        raise TypeError("plan must be a LinkRoutePlan.")
    if not isinstance(cast(object, limits), LinkTraversalLimits):
        raise TypeError("limits must be LinkTraversalLimits.")
    if (
        not isinstance(cast(object, target_type), type)
        or getattr(target_type, "identity", None) != plan.target.identity
        or getattr(target_type, "version", None) != plan.target.version
    ):
        raise TypeError("target_type must match the route's exact target definition.")
    started_at = monotonic()
    deadline = started_at + limits.timeout_seconds
    if plan.hops > limits.max_depth:
        _observe_preflight(observer, plan, started_at, "budget_exhausted")
        raise LinkTraversalLimitExceeded(_LIMIT)
    _check_deadline(limits, deadline, observer, plan, started_at)
    definitions = (plan.source, *(edge.target for edge in plan.edges))
    if not _request_mapping(grants, definitions) or not _request_mapping(policies, definitions):
        raise LinkTraversalRejected(_REJECTED)
    for definition in definitions:
        _check_deadline(limits, deadline, observer, plan, started_at)
        grant = grants[definition]
        policy = policies[definition]
        try:
            if authority.permits_definition(definition) is not True:
                raise LinkTraversalRejected(_REJECTED)
            authorize_read(principal, grant, definition)
            authorize_query_policy(
                policy,
                principal=principal,
                grant=grant,
                definition=definition,
                operations=("projection",),
                fields={},
            )
        except Exception:
            raise LinkTraversalRejected(_REJECTED) from None

    for edge in plan.edges:
        _check_deadline(limits, deadline, observer, plan, started_at)
        source_grant = grants[edge.source]
        target_grant = grants[edge.target]
        if target_grant.tenant != source_grant.tenant or not set(target_grant.scopes) <= set(
            source_grant.scopes
        ):
            raise LinkTraversalRejected(_REJECTED)
        try:
            if authority.permits_link(edge.source, edge.name, edge.target) is not True:
                raise LinkTraversalRejected(_REJECTED)
        except Exception:
            raise LinkTraversalRejected(_REJECTED) from None

    _check_deadline(limits, deadline, observer, plan, started_at)
    try:
        supported = adapter.supports_route(plan)
    except Exception:
        raise LinkTraversalRejected(_REJECTED) from None
    if supported is not True:
        raise LinkTraversalRejected(_REJECTED)
    _check_deadline(limits, deadline, observer, plan, started_at)
    if lifecycle is not None and (
        not isinstance(cast(object, lifecycle), LinkNodeLifecycleProof)
        or set(lifecycle.claims) != set(definitions)
    ):
        raise LinkTraversalRejected(_REJECTED)
    request = _AuthorizedRouteRequest(
        plan=plan,
        principal=principal,
        grants=grants,
        policies=policies,
        limits=limits,
        started_at=started_at,
        deadline=deadline,
        lifecycle=lifecycle,
        _seal=_REQUEST_SEAL,
    )
    try:
        rows = adapter.execute_route(request, observer)
    except (LinkTraversalLimitExceeded, LinkTraversalCancelled, LinkTraversalCorruption):
        raise
    except Exception:
        raise LinkTraversalRejected(_REJECTED) from None

    target_grant = grants[plan.target]
    target_policy = policies[plan.target]
    allowed_fields = set(target_policy.visible_fields("projection")) | _SYSTEM_FIELDS
    seen: set[tuple[DefinitionKey, str, str]] = set()
    for row in rows:
        if type(row) is not QueryRow or row.definition != plan.target:
            raise LinkTraversalRejected(_REJECTED)
        provenance = issued_provenance(row)
        if (
            provenance is None
            or provenance.tenant != target_grant.tenant
            or len(provenance.scopes) != 1
            or provenance.scopes[0] not in target_grant.scopes
            or not set(row.values) <= allowed_fields
        ):
            raise LinkTraversalRejected(_REJECTED)
        identity = (row.definition, provenance.tenant, row.key)
        if identity in seen:
            raise LinkTraversalCorruption("the Link route returned a duplicate target object.")
        seen.add(identity)
    if len(rows) > limits.max_rows:
        raise LinkTraversalLimitExceeded(_LIMIT)
    return LinkTraversalResult(cast(tuple[QueryRow[T], ...], rows))


__all__ = [
    "LinkTraversalAdapter",
    "LinkTraversalCancelled",
    "LinkTraversalCorruption",
    "LinkTraversalLimits",
    "LinkTraversalMeasurement",
    "LinkTraversalObserver",
    "LinkTraversalRejected",
    "LinkTraversalResult",
    "LinkTraversalLimitExceeded",
    "execute_link_route",
    "LinkNodeLifecycleProof",
    "issue_link_node_lifecycle",
]
