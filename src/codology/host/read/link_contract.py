"""Host-fixed contract values for governed Link reads.

The host declares one exact route graph, resource set, traversal limits, order
and mapping fingerprint here. A callback cannot replace or extend any of it,
and the toolset accepts only this contract type.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, cast

from codology.host.read.authority import HostReadAuthority
from codology.model.snapshot import DefinitionKey
from codology.read.link_discovery import LinkRouteDiscoveryLimits
from codology.read.link_graph import BoundLinkGraph
from codology.read.link_query import RouteValueCodec
from codology.read.link_traversal import (
    LinkTraversalAdapter,
    LinkTraversalLimits,
    LinkTraversalObserver,
)
from codology.read.query import OrderBy, QueryRow, ReadGrant, VersionedRef
from codology.read.typed_object import KeyAuthority

_MAX_NAME_LENGTH = 256


class RowResolver(Protocol):
    """The narrow provider port used by one definition-bound handle read."""

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        """Return the authorized row, or ``None``."""
        ...


def _name(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > _MAX_NAME_LENGTH:
        raise ValueError("projection must hold bounded property names.")
    if value.strip() != value or any(ord(character) < 32 for character in value):
        raise ValueError("projection must hold bounded property names.")
    return value


@dataclass(frozen=True, slots=True)
class LinkReadResource:
    """One exact route node with its target type and host-selected projection."""

    definition: DefinitionKey
    target: type[object]
    projection: tuple[str, ...]

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise TypeError("definition must be a version-explicit DefinitionKey.")
        if not isinstance(cast(object, self.target), type):
            raise TypeError("target must be a declared object type.")
        identity = getattr(self.target, "identity", None)
        version = getattr(self.target, "version", None)
        if identity != self.definition.identity or version != self.definition.version:
            raise ValueError("target does not match the pinned definition.")
        projection = tuple(_name(name) for name in self.projection)
        if not projection or len(set(projection)) != len(projection):
            raise ValueError("projection must hold distinct property names.")
        object.__setattr__(self, "projection", projection)


@dataclass(frozen=True, slots=True)
class LinkReadContract:
    """Host-fixed route wiring; a callback cannot replace any of it."""

    authority: HostReadAuthority
    keys: KeyAuthority
    provider: RowResolver
    graph: BoundLinkGraph
    adapter: LinkTraversalAdapter
    resources: tuple[LinkReadResource, ...]
    limits: LinkTraversalLimits
    discovery_limits: LinkRouteDiscoveryLimits
    order: OrderBy
    mapping_fingerprint: str
    codec: RouteValueCodec | None = None
    observer: LinkTraversalObserver | None = None

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.authority), HostReadAuthority):
            raise TypeError("authority must be a HostReadAuthority.")
        if not callable(getattr(self.keys, "permits", None)):
            raise TypeError("keys must implement permits().")
        if not callable(getattr(self.provider, "resolve", None)):
            raise TypeError("provider must implement resolve().")
        if not isinstance(cast(object, self.graph), BoundLinkGraph):
            raise TypeError("graph must be a BoundLinkGraph.")
        if not callable(getattr(self.adapter, "execute_route", None)):
            raise TypeError("adapter must implement execute_route().")
        resources = tuple(self.resources)
        if not resources or any(type(resource) is not LinkReadResource for resource in resources):
            raise TypeError("resources must hold at least one LinkReadResource.")
        identities = tuple(resource.definition for resource in resources)
        if len(set(identities)) != len(identities):
            raise ValueError("each definition may be registered once.")
        if not isinstance(cast(object, self.limits), LinkTraversalLimits):
            raise TypeError("limits must be LinkTraversalLimits.")
        if not isinstance(cast(object, self.discovery_limits), LinkRouteDiscoveryLimits):
            raise TypeError("discovery_limits must be LinkRouteDiscoveryLimits.")
        if not isinstance(cast(object, self.order), OrderBy):
            raise TypeError("order must be an OrderBy.")
        if (
            not isinstance(cast(object, self.mapping_fingerprint), str)
            or not self.mapping_fingerprint
        ):
            raise ValueError("mapping_fingerprint must be a non-empty string.")
        if self.codec is not None and not callable(getattr(self.codec, "decode_values", None)):
            raise TypeError("codec must implement decode_values().")
        object.__setattr__(self, "resources", resources)

    def resource(self, definition: DefinitionKey) -> LinkReadResource | None:
        """Return the exact registered node, or ``None``."""
        for resource in self.resources:
            if resource.definition == definition:
                return resource
        return None


__all__ = ["LinkReadContract", "LinkReadResource", "RowResolver"]
