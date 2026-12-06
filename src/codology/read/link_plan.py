"""Plan caller-selected Link routes without executing relation reads."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, cast

from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLink, BoundLinkGraph

_REJECTED = "the selected Link route is not available."


class InvalidLinkRoute(ValueError):
    """The caller's selected Link sequence is discontinuous or repeats a node or edge."""


class LinkRouteRejected(PermissionError):
    """The selected route is unknown, hidden, unauthorized, or unsupported."""


class LinkRouteLimitExceeded(ValueError):
    """The selected route exceeds its caller-supplied hop limit."""


class LinkRouteAuthority(Protocol):
    """Request-scoped authority for exact definitions and directed Link edges."""

    def permits_definition(self, definition: DefinitionKey) -> bool: ...

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool: ...


class LinkRouteCapabilities(Protocol):
    """Metadata-only capability gate for one complete route plan."""

    def supports_route(self, plan: LinkRoutePlan) -> bool: ...


def _validate_route_shape(
    source: DefinitionKey, edges: tuple[BoundLink, ...], max_hops: int
) -> None:
    if type(source) is not DefinitionKey:
        raise TypeError("source must be a version-explicit DefinitionKey.")
    if type(max_hops) is not int or max_hops < 1:
        raise ValueError("max_hops must be a positive integer.")
    if not edges:
        raise InvalidLinkRoute("a Link route must contain at least one selected edge.")
    if len(edges) > max_hops:
        raise LinkRouteLimitExceeded("the selected route exceeds the configured hop limit.")

    seen_links: set[tuple[DefinitionKey, str]] = set()
    for edge in edges:
        if (
            not isinstance(cast(object, edge), BoundLink)
            or type(edge.source) is not DefinitionKey
            or type(edge.target) is not DefinitionKey
            or not isinstance(cast(object, edge.name), str)
            or not edge.name.strip()
        ):
            raise TypeError("selected route entries must be versioned BoundLink values.")
        identity = (edge.source, edge.name)
        if identity in seen_links:
            raise InvalidLinkRoute("a selected Link cannot appear more than once in a route.")
        seen_links.add(identity)

    visited_definitions = {source}
    expected_source = source
    for edge in edges:
        if edge.source != expected_source:
            raise InvalidLinkRoute("selected Links must join by exact source identity and version.")
        if edge.target in visited_definitions:
            raise InvalidLinkRoute("a selected route cannot repeat a definition or form a cycle.")
        visited_definitions.add(edge.target)
        expected_source = edge.target


@dataclass(frozen=True, slots=True)
class LinkRoutePlan:
    """Immutable ordered Link edges for one explicitly selected, versioned route.

    A plan is not a provider read, an execution result, a capability proof, or a
    reusable grant. The executor must enforce the saved hop bound and authorize
    the route again under the authority current for its request.
    """

    source: DefinitionKey
    edges: tuple[BoundLink, ...]
    max_hops: int

    def __post_init__(self) -> None:
        edges = tuple(self.edges)
        _validate_route_shape(self.source, edges, self.max_hops)
        object.__setattr__(self, "edges", edges)

    @property
    def target(self) -> DefinitionKey:
        """Return the exact target definition version at the route's last edge."""
        return self.edges[-1].target

    @property
    def hops(self) -> int:
        """Return the number of caller-selected edges in this plan."""
        return len(self.edges)


def _resolve_selected_edges(
    graph: BoundLinkGraph, selected: tuple[BoundLink, ...]
) -> tuple[BoundLink, ...]:
    resolved: list[BoundLink] = []
    for requested in selected:
        actual: BoundLink | None = None
        for edge in graph.outgoing(requested.source):
            if edge.name == requested.name:
                if actual is not None:
                    raise LinkRouteRejected(_REJECTED)
                actual = edge
        if actual is None or actual != requested or actual.visibility != "navigable":
            raise LinkRouteRejected(_REJECTED)
        resolved.append(actual)
    return tuple(resolved)


def plan_link_route(
    graph: BoundLinkGraph,
    source: DefinitionKey,
    selected: Sequence[BoundLink],
    *,
    authority: LinkRouteAuthority,
    capabilities: LinkRouteCapabilities,
    max_hops: int,
) -> LinkRoutePlan:
    """Normalize an explicit edge sequence after route-wide policy and capability checks.

    The caller must select every directed edge; this function does not search,
    rank, or infer routes. Unknown, hidden, denied, or unsupported graph state
    shares one denial message. Caller-owned discontinuities and limits remain
    distinguishable without returning graph details.
    """
    if not isinstance(cast(object, graph), BoundLinkGraph):
        raise TypeError("graph must be a BoundLinkGraph.")
    raw_selected = cast(object, selected)
    if isinstance(raw_selected, str | bytes) or not isinstance(raw_selected, Sequence):
        raise TypeError("selected must be a sequence of BoundLink values.")
    requested = tuple(cast(Sequence[BoundLink], raw_selected))
    _validate_route_shape(source, requested, max_hops)
    edges = _resolve_selected_edges(graph, requested)
    plan = LinkRoutePlan(source, edges, max_hops)

    try:
        permitted = authority.permits_definition(plan.source)
    except Exception:
        raise LinkRouteRejected(_REJECTED) from None
    if permitted is not True:
        raise LinkRouteRejected(_REJECTED)

    for edge in plan.edges:
        try:
            permitted = authority.permits_link(edge.source, edge.name, edge.target)
        except Exception:
            raise LinkRouteRejected(_REJECTED) from None
        if permitted is not True:
            raise LinkRouteRejected(_REJECTED)

        try:
            permitted = authority.permits_definition(edge.target)
        except Exception:
            raise LinkRouteRejected(_REJECTED) from None
        if permitted is not True:
            raise LinkRouteRejected(_REJECTED)

    try:
        supported = capabilities.supports_route(plan)
    except Exception:
        raise LinkRouteRejected(_REJECTED) from None
    if supported is not True:
        raise LinkRouteRejected(_REJECTED)
    return plan


__all__ = [
    "InvalidLinkRoute",
    "LinkRouteAuthority",
    "LinkRouteCapabilities",
    "LinkRouteLimitExceeded",
    "LinkRoutePlan",
    "LinkRouteRejected",
    "plan_link_route",
]
