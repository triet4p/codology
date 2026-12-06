"""Discover one authorized route between exact Link definition versions."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from threading import Event
from time import monotonic
from typing import cast

from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLink, BoundLinkGraph
from codology.read.link_plan import (
    LinkRouteAuthority,
    LinkRouteCapabilities,
    LinkRoutePlan,
    LinkRouteRejected,
    plan_link_route,
)

_NO_PATH = "no available Link route matches the requested endpoints."
_AMBIGUOUS = (
    "multiple available Link routes match the requested endpoints; "
    "select an explicit Link sequence."
)
_LIMIT = "Link route discovery exceeded its configured search budget."
_CANCELLED = "Link route discovery was cancelled."
_UNAVAILABLE = "Link route discovery could not complete."


class NoLinkRoute(LookupError):
    """No fully visible, authorized, supported route exists within the search bound."""


class AmbiguousLinkRoute(LookupError):
    """At least two fully authorized routes exist; the caller must select one."""


class LinkRouteDiscoveryLimitExceeded(ValueError):
    """Discovery could not finish within a caller-supplied search bound."""


class LinkRouteDiscoveryCancelled(ValueError):
    """The caller cancelled route discovery before it could finish."""


class LinkRouteDiscoveryUnavailable(PermissionError):
    """Authority or capability could not be evaluated safely."""


@dataclass(frozen=True, slots=True)
class LinkRouteDiscoveryLimits:
    """Mandatory bounds for route search; discovery has no implicit defaults."""

    max_depth: int
    max_expansions: int
    max_work_units: int
    timeout_seconds: float
    cancel: Event | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        for name in ("max_depth", "max_expansions", "max_work_units"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer.")
            if value >= 2**63 - 1:
                raise ValueError(f"{name} is outside the supported range.")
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


@dataclass(slots=True)
class _SearchBudget:
    limits: LinkRouteDiscoveryLimits
    started_at: float = field(init=False)
    deadline: float = field(init=False)
    expansions: int = 0
    work_units: int = 0

    def __post_init__(self) -> None:
        self.started_at = monotonic()
        self.deadline = self.started_at + self.limits.timeout_seconds

    def check(self) -> None:
        try:
            if self.limits.cancel is not None and self.limits.cancel.is_set():
                raise LinkRouteDiscoveryCancelled(_CANCELLED)
        except LinkRouteDiscoveryCancelled:
            raise
        except Exception:
            raise LinkRouteDiscoveryUnavailable(_UNAVAILABLE) from None
        if monotonic() >= self.deadline:
            raise LinkRouteDiscoveryLimitExceeded(_LIMIT)

    def spend(self, *, expansion: bool = False) -> None:
        self.check()
        if expansion:
            self.expansions += 1
            if self.expansions > self.limits.max_expansions:
                raise LinkRouteDiscoveryLimitExceeded(_LIMIT)
        self.work_units += 1
        if self.work_units > self.limits.max_work_units:
            raise LinkRouteDiscoveryLimitExceeded(_LIMIT)
        self.check()


@dataclass(slots=True)
class _Frame:
    definition: DefinitionKey
    edges: tuple[BoundLink, ...]
    index: int = 0


def _permits_definition(
    authority: LinkRouteAuthority, definition: DefinitionKey, budget: _SearchBudget
) -> bool:
    budget.spend()
    try:
        permitted = authority.permits_definition(definition)
    except Exception:
        raise LinkRouteDiscoveryUnavailable(_UNAVAILABLE) from None
    budget.check()
    if permitted is True:
        return True
    if permitted is False:
        return False
    raise LinkRouteDiscoveryUnavailable(_UNAVAILABLE)


def _permits_link_parts(
    authority: LinkRouteAuthority,
    source: DefinitionKey,
    name: str,
    target: DefinitionKey,
    budget: _SearchBudget,
) -> bool:
    budget.spend()
    try:
        permitted = authority.permits_link(source, name, target)
    except Exception:
        raise LinkRouteDiscoveryUnavailable(_UNAVAILABLE) from None
    budget.check()
    if permitted is True:
        return True
    if permitted is False:
        return False
    raise LinkRouteDiscoveryUnavailable(_UNAVAILABLE)


def _permits_link(authority: LinkRouteAuthority, edge: BoundLink, budget: _SearchBudget) -> bool:
    return _permits_link_parts(authority, edge.source, edge.name, edge.target, budget)


def _edge_is_available(
    graph: BoundLinkGraph,
    edge: BoundLink,
    authority: LinkRouteAuthority,
    budget: _SearchBudget,
) -> bool:
    if edge.visibility != "navigable":
        return False
    target = graph.resources.get(edge.target)
    if target is None or not target.exported:
        return False
    if not _permits_link(authority, edge, budget):
        return False
    return _permits_definition(authority, edge.target, budget)


def _has_available_continuation(
    graph: BoundLinkGraph,
    definition: DefinitionKey,
    visited: set[DefinitionKey],
    authority: LinkRouteAuthority,
    budget: _SearchBudget,
) -> bool:
    for edge in graph.outgoing(definition):
        budget.spend(expansion=True)
        if edge.target in visited:
            continue
        if _edge_is_available(graph, edge, authority, budget):
            return True
    return False


def _supports_route(
    capabilities: LinkRouteCapabilities, plan: LinkRoutePlan, budget: _SearchBudget
) -> bool:
    budget.spend()
    try:
        supported = capabilities.supports_route(plan)
    except Exception:
        raise LinkRouteDiscoveryUnavailable(_UNAVAILABLE) from None
    budget.check()
    if supported is True:
        return True
    if supported is False:
        return False
    raise LinkRouteDiscoveryUnavailable(_UNAVAILABLE)

@dataclass(slots=True)
class _PlanningGate:
    """Apply discovery bounds while the shared explicit route planner validates a candidate."""

    authority: LinkRouteAuthority
    capabilities: LinkRouteCapabilities
    budget: _SearchBudget
    failure: (
        LinkRouteDiscoveryUnavailable
        | LinkRouteDiscoveryLimitExceeded
        | LinkRouteDiscoveryCancelled
        | None
    ) = None

    def permits_definition(self, definition: DefinitionKey) -> bool:
        try:
            return _permits_definition(self.authority, definition, self.budget)
        except (
            LinkRouteDiscoveryUnavailable,
            LinkRouteDiscoveryLimitExceeded,
            LinkRouteDiscoveryCancelled,
        ) as exc:
            self.failure = exc
            raise

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        try:
            return _permits_link_parts(
                self.authority, source, name, target, self.budget
            )
        except (
            LinkRouteDiscoveryUnavailable,
            LinkRouteDiscoveryLimitExceeded,
            LinkRouteDiscoveryCancelled,
        ) as exc:
            self.failure = exc
            raise

    def supports_route(self, plan: LinkRoutePlan) -> bool:
        try:
            return _supports_route(self.capabilities, plan, self.budget)
        except (
            LinkRouteDiscoveryUnavailable,
            LinkRouteDiscoveryLimitExceeded,
            LinkRouteDiscoveryCancelled,
        ) as exc:
            self.failure = exc
            raise


def discover_link_route(
    graph: BoundLinkGraph,
    source: DefinitionKey,
    target: DefinitionKey,
    *,
    authority: LinkRouteAuthority,
    capabilities: LinkRouteCapabilities,
    limits: LinkRouteDiscoveryLimits,
) -> LinkRoutePlan:
    """Find a unique authorized simple route, without reading provider data.

    Hidden, internal, unexported, denied and unsupported paths are not
    candidates. Two supported paths are ambiguous even when they converge on
    the same target. Incomplete search raises a bounded error, never no-path or
    a unique plan. Completed candidates pass through the explicit route planner,
    and the returned plan goes to the same governed route executor.
    """
    if not isinstance(cast(object, graph), BoundLinkGraph):
        raise TypeError("graph must be a BoundLinkGraph.")
    if type(source) is not DefinitionKey or type(target) is not DefinitionKey:
        raise TypeError("source and target must be version-explicit DefinitionKey values.")
    if not isinstance(cast(object, limits), LinkRouteDiscoveryLimits):
        raise TypeError("limits must be LinkRouteDiscoveryLimits.")

    budget = _SearchBudget(limits)
    budget.check()
    source_resource = graph.resources.get(source)
    target_resource = graph.resources.get(target)
    if (
        source_resource is None
        or target_resource is None
        or not source_resource.exported
        or not target_resource.exported
    ):
        raise NoLinkRoute(_NO_PATH)
    if not _permits_definition(authority, source, budget):
        raise NoLinkRoute(_NO_PATH)

    frames = [_Frame(source, graph.outgoing(source))]
    route: list[BoundLink] = []
    visited = {source}
    unique: LinkRoutePlan | None = None

    while frames:
        budget.check()
        frame = frames[-1]
        if frame.index == len(frame.edges):
            frames.pop()
            if route:
                visited.remove(route.pop().target)
            continue

        edge = frame.edges[frame.index]
        frame.index += 1
        budget.spend(expansion=True)
        if edge.target in visited:
            continue
        if not _edge_is_available(graph, edge, authority, budget):
            continue

        route.append(edge)
        visited.add(edge.target)
        if edge.target == target:
            gate = _PlanningGate(authority, capabilities, budget)
            try:
                candidate = plan_link_route(
                    graph,
                    source,
                    tuple(route),
                    authority=gate,
                    capabilities=gate,
                    max_hops=limits.max_depth,
                )
            except LinkRouteRejected:
                if gate.failure is not None:
                    raise gate.failure
                candidate = None
            if candidate is not None:
                if unique is not None:
                    budget.check()
                    raise AmbiguousLinkRoute(_AMBIGUOUS)
                unique = candidate
            visited.remove(route.pop().target)
            continue

        if len(route) == limits.max_depth:
            has_continuation = _has_available_continuation(
                graph, edge.target, visited, authority, budget
            )
            visited.remove(route.pop().target)
            if has_continuation:
                raise LinkRouteDiscoveryLimitExceeded(_LIMIT)
            continue

        frames.append(_Frame(edge.target, graph.outgoing(edge.target)))

    budget.check()
    if unique is None:
        raise NoLinkRoute(_NO_PATH)
    return unique


__all__ = [
    "AmbiguousLinkRoute",
    "LinkRouteDiscoveryCancelled",
    "LinkRouteDiscoveryLimitExceeded",
    "LinkRouteDiscoveryLimits",
    "LinkRouteDiscoveryUnavailable",
    "NoLinkRoute",
    "discover_link_route",
]
