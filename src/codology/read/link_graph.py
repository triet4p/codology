"""Bind declared links to versioned host mappings without granting traversal.

The graph contains only explicitly bound, directed declaration edges. It is a
static input for later route planning; it carries no principal, permission or
provider capability, and it never discovers edges from physical foreign keys.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, cast

from codology.declarations import ObjectType
from codology.model.linking import LinkedDeclarations, LinkedDefinition
from codology.model.snapshot import DefinitionKey
from codology.read.mapping import ResourceBinding

type LinkCardinality = Literal["one", "many"]
type LinkOptionality = Literal["optional", "required"]
type LinkVisibility = Literal["navigable", "internal"]


class LinkMappingDrift(ValueError):
    """A host's versioned resource/link mapping disagrees with the linked graph."""


@dataclass(frozen=True, slots=True)
class BoundResource:
    """One exact object definition and its physical endpoint mapping."""

    definition: DefinitionKey
    owner: str
    exported: bool
    table: str
    key_column: str
    tenant_column: str | None
    scope_column: str | None


@dataclass(frozen=True, slots=True)
class BoundLink:
    """One explicit source-to-target Link and its mapped foreign-key endpoint."""

    source: DefinitionKey
    name: str
    target: DefinitionKey
    cardinality: LinkCardinality
    optionality: LinkOptionality
    visibility: LinkVisibility
    foreign_key: str
    unique_target: bool
    foreign_key_side: Literal["source", "target"] = "source"


@dataclass(frozen=True, slots=True)
class BoundLinkGraph:
    """Immutable versioned graph of explicit Link declarations and mappings.

    Edges point from their declared source to target. Reverse edges exist only
    when a target declares and the host separately maps that Link.
    """

    resources: Mapping[DefinitionKey, BoundResource]
    edges: tuple[BoundLink, ...]
    _outgoing: Mapping[DefinitionKey, tuple[BoundLink, ...]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        resources = MappingProxyType(dict(self.resources))
        edges = tuple(self.edges)
        outgoing: dict[DefinitionKey, list[BoundLink]] = {}
        seen: set[tuple[DefinitionKey, str]] = set()
        for edge in edges:
            if edge.source not in resources or edge.target not in resources:
                raise ValueError(
                    "a bound link graph edge must name mapped source and target versions."
                )
            identity = (edge.source, edge.name)
            if identity in seen:
                raise ValueError("a bound link graph cannot contain a duplicate source link name.")
            seen.add(identity)
            outgoing.setdefault(edge.source, []).append(edge)
        object.__setattr__(self, "resources", resources)
        object.__setattr__(self, "edges", edges)
        object.__setattr__(
            self,
            "_outgoing",
            MappingProxyType({key: tuple(found) for key, found in outgoing.items()}),
        )

    def outgoing(self, source: DefinitionKey) -> tuple[BoundLink, ...]:
        """Return every mapped outgoing edge from this exact definition version."""
        return self._outgoing.get(source, ())


def bind_link_graph(
    linked: LinkedDeclarations,
    bindings: Sequence[ResourceBinding],
) -> BoundLinkGraph:
    """Bind explicit Link declarations to exact resource and column mappings.

    This is static validation only. Source-side FKs support ``one`` edges;
    target-side FKs support ``many`` edges. Both require exact endpoint
    versions, tenant/scope mappings and a declared Link. No inverse or FK is
    inferred from the schema.
    """
    if not isinstance(cast(object, linked), LinkedDeclarations):
        raise TypeError("bind_link_graph() expects the LinkedDeclarations produced by link().")

    resources: dict[DefinitionKey, BoundResource] = {}
    definitions: dict[str, LinkedDefinition] = {}
    object_declarations: dict[str, type[ObjectType]] = {}
    bindings_by_identity: dict[str, ResourceBinding] = {}
    for binding in bindings:
        if not isinstance(cast(object, binding), ResourceBinding):
            raise TypeError("bind_link_graph() bindings must be ResourceBinding instances.")
        if binding.identity in bindings_by_identity:
            raise LinkMappingDrift(f"resource {binding.identity!r} is mapped twice.")
        entry = linked.definitions.get(binding.identity)
        if (
            entry is None
            or entry.definition.identity != binding.identity
            or entry.definition.version != binding.version
        ):
            raise LinkMappingDrift(
                f"no linked resource at {binding.identity!r}@{binding.version!r}."
            )
        declaration = entry.definition.declaration
        if not issubclass(declaration, ObjectType):
            raise LinkMappingDrift(f"resource {binding.identity!r} is not a declared object type.")
        object_declaration = declaration
        definition = DefinitionKey(binding.identity, binding.version)
        module = entry.definition.module
        resources[definition] = BoundResource(
            definition=definition,
            owner=entry.definition.owner,
            exported=module.is_exported(object_declaration),
            table=binding.table,
            key_column=binding.key_column,
            tenant_column=binding.tenant_column,
            scope_column=binding.scope_column,
        )
        definitions[binding.identity] = entry
        object_declarations[binding.identity] = object_declaration
        bindings_by_identity[binding.identity] = binding

    edges: list[BoundLink] = []
    for binding in bindings:
        source_key = DefinitionKey(binding.identity, binding.version)
        source = resources[source_key]
        entry = definitions[binding.identity]
        declaration = object_declarations[binding.identity]
        for link_binding in binding.links:
            spec = declaration.links.get(link_binding.name)
            if spec is None:
                raise LinkMappingDrift(
                    f"link {link_binding.name!r} is not declared on {binding.identity!r}."
                )
            if spec.traversal != link_binding.traversal:
                raise LinkMappingDrift(
                    f"link {link_binding.name!r} maps visibility {link_binding.traversal!r} "
                    f"but is declared {spec.traversal!r}."
                )
            if spec.optionality is None:
                raise LinkMappingDrift(f"link {link_binding.name!r} must declare optionality.")
            if link_binding.foreign_key_side == "source":
                if spec.cardinality != "one":
                    raise LinkMappingDrift(
                        f"link {link_binding.name!r} uses cardinality "
                        f"{spec.cardinality!r}; a source-side foreign key only supports "
                        "cardinality 'one'."
                    )
                if link_binding.foreign_key not in binding.columns:
                    raise LinkMappingDrift(
                        f"link {link_binding.name!r} maps an unmapped source foreign key."
                    )
            elif link_binding.foreign_key_side == "target":
                if spec.cardinality != "many" or link_binding.unique_target:
                    raise LinkMappingDrift(
                        f"link {link_binding.name!r} target-side foreign keys require "
                        "cardinality 'many' without unique_target."
                    )
            else:
                raise LinkMappingDrift(
                    f"link {link_binding.name!r} has an unsupported foreign-key side."
                )

            field_name = f"links.{link_binding.name}"
            reference = next(
                (item for item in entry.references if item.field == field_name),
                None,
            )
            if (
                reference is None
                or reference.target.identity != link_binding.target.identity
                or reference.target.version != link_binding.target.version
            ):
                raise LinkMappingDrift(
                    f"link {link_binding.name!r} does not point at the declared destination "
                    f"{link_binding.target.identity!r}@{link_binding.target.version!r}."
                )
            target_entry = linked.definitions.get(link_binding.target.identity)
            if (
                target_entry is None
                or target_entry.definition.identity != link_binding.target.identity
                or target_entry.definition.version != link_binding.target.version
            ):
                raise LinkMappingDrift(
                    f"no linked target at {link_binding.target.identity!r}"
                    f"@{link_binding.target.version!r}."
                )
            if not issubclass(target_entry.definition.declaration, ObjectType):
                raise LinkMappingDrift(
                    f"link {link_binding.name!r} target is not a declared object type."
                )
            target = resources.get(link_binding.target)
            if target is None:
                raise LinkMappingDrift(
                    f"link {link_binding.name!r} has no mapped destination resource."
                )
            target_binding = bindings_by_identity[link_binding.target.identity]
            if (
                link_binding.foreign_key_side == "target"
                and link_binding.foreign_key not in target_binding.columns
            ):
                raise LinkMappingDrift(
                    f"link {link_binding.name!r} maps an unmapped target foreign key."
                )
            if source.owner != target.owner and not target.exported:
                raise LinkMappingDrift(
                    f"cross-module link {link_binding.name!r} targets an unexported definition."
                )
            if source.tenant_column is None or target.tenant_column is None:
                raise LinkMappingDrift(
                    f"link {link_binding.name!r} needs tenant mappings at both endpoints."
                )
            if source.scope_column is None or target.scope_column is None:
                raise LinkMappingDrift(
                    f"link {link_binding.name!r} needs scope mappings at both endpoints."
                )
            edges.append(
                BoundLink(
                    source=source_key,
                    name=link_binding.name,
                    target=link_binding.target,
                    cardinality=spec.cardinality,
                    optionality=cast(LinkOptionality, spec.optionality),
                    visibility=cast(LinkVisibility, spec.traversal),
                    foreign_key=link_binding.foreign_key,
                    unique_target=link_binding.unique_target,
                    foreign_key_side=link_binding.foreign_key_side,
                )
            )

    return BoundLinkGraph(resources=resources, edges=tuple(edges))


__all__ = [
    "BoundLink",
    "BoundLinkGraph",
    "BoundResource",
    "LinkCardinality",
    "LinkMappingDrift",
    "LinkOptionality",
    "LinkVisibility",
    "bind_link_graph",
]
