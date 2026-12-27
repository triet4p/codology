"""Project linked module ownership and export boundaries for structural IR v2.

This is the module-boundary slice of the v2 exporter, not a complete IR document.
It resolves the selected roots' dependency closure from ``LinkedDeclarations``;
only exact exports in that closure are returned, while private same-owner
support definitions remain absent from the projected export lists.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import cast

from codology.declarations import (
    Action,
    Composition,
    Declaration,
    Effect,
    Function,
    Interface,
    ObjectType,
    Value,
)
from codology.model.ir import (
    IrDuplicateIdentity,
    IrError,
    IrMissingFact,
    IrNotExported,
    IrUnknownDefinition,
    IrUnsupportedFact,
    IrWrongKind,
)
from codology.model.linking import LinkedDeclarations, LinkedDefinition, ResolvedReference
from codology.model.loading import LoadedDefinition, LoadedModule
from codology.model.snapshot import DefinitionKey, definition_kind

IR_FORMAT_V2 = "codology.ir.minimal/2"
_SUPPORTED_KINDS = frozenset({"ObjectType", "Value", "Interface", "Composition"})


class IrInvalidExport(IrError):
    """A module export does not identify a definition owned by that module."""


@dataclass(frozen=True, slots=True)
class ProjectionGraph:
    definitions: dict[DefinitionKey, LinkedDefinition]
    by_loaded: dict[LoadedDefinition, LinkedDefinition]
    by_identity: dict[str, LinkedDefinition]
    modules: dict[DefinitionKey, LoadedModule]
    owners: dict[str, LoadedModule]


def project_module_boundaries(
    linked: LinkedDeclarations,
    roots: Iterable[DefinitionKey],
    *,
    additional_definitions: Iterable[DefinitionKey] = (),
) -> list[dict[str, object]]:
    """Project module records for selected roots and extra checked definitions.

    ``additional_definitions`` lets another structural projection add a resolved
    dependency, such as a named Value reached through a field. Selected roots
    remain subject to the public export rule; each added definition is validated
    with the combined closure before module exports are emitted.
    """
    if not isinstance(cast(object, linked), LinkedDeclarations):
        raise TypeError(
            "project_module_boundaries() expects the LinkedDeclarations produced by link()."
        )

    graph = build_projection_graph(linked)
    root_keys = projection_root_keys(graph, roots)
    closure = set(collect_projection_closure(graph, root_keys))
    for definition in additional_definitions:
        if not isinstance(cast(object, definition), DefinitionKey):
            raise TypeError(
                "project_module_boundaries() additional_definitions must be DefinitionKey values."
            )
        if definition not in graph.definitions:
            raise IrUnknownDefinition(
                "additional definition is absent from the linked model; version is exact.",
                path="additional_definitions",
                identity=definition.identity,
                version=definition.version,
            )
        closure.add(definition)
    closure_keys = frozenset(closure)
    exports_by_owner = validate_export_closure(graph, root_keys, closure_keys)
    module_keys = sorted(exports_by_owner)

    modules: list[dict[str, object]] = []
    for module_key in module_keys:
        module = graph.modules[module_key]
        exports = [
            {
                "kind": definition_kind(graph.definitions[key].definition.declaration),
                "identity": key.identity,
                "version": key.version,
            }
            for key in sorted(
                closure_keys & exports_by_owner[module_key],
                key=lambda candidate: (
                    definition_kind(graph.definitions[candidate].definition.declaration),
                    candidate.identity,
                    candidate.version,
                ),
            )
        ]
        modules.append({"identity": module.identity, "version": module.version, "exports": exports})
    return modules


def validate_export_closure(
    graph: ProjectionGraph,
    roots: tuple[DefinitionKey, ...],
    closure: frozenset[DefinitionKey],
) -> dict[DefinitionKey, frozenset[DefinitionKey]]:
    module_keys = sorted(
        {projection_owner_key(graph, graph.definitions[key], "owner") for key in closure}
    )
    exports_by_owner = {
        module_key: _module_export_keys(graph, module_key) for module_key in module_keys
    }
    for root in roots:
        owner_key = projection_owner_key(
            graph, graph.definitions[root], f"{projection_label(root)}.owner"
        )
        if root not in exports_by_owner[owner_key]:
            item = graph.definitions[root]
            raise IrNotExported(
                "a selected root is not exported by its owning module.",
                path=f"{projection_label(root)}.owner.exports",
                identity=root.identity,
                version=root.version,
                expected=f"{owner_key.identity}.exports",
                actual=item.definition.declaration.__qualname__,
            )

    for key in closure:
        item = graph.definitions[key]
        source_owner = projection_owner_key(graph, item, f"{projection_label(key)}.owner")
        for reference in item.references:
            if _is_inline_value_reference(reference):
                continue
            target_key = _validate_reference(graph, item, key, reference)
            target = graph.definitions[target_key]
            target_owner = projection_owner_key(
                graph, target, f"{projection_label(target_key)}.owner"
            )
            if source_owner != target_owner and target_key not in exports_by_owner[target_owner]:
                raise IrNotExported(
                    "cross-module reference targets a definition its owner does not export.",
                    path=f"{projection_label(key)}.{reference.field}",
                    identity=target_key.identity,
                    version=target_key.version,
                    expected=f"{target_owner.identity}.exports",
                    actual=target.definition.declaration.__qualname__,
                )
    return exports_by_owner


def build_projection_graph(linked: LinkedDeclarations) -> ProjectionGraph:
    definitions: dict[DefinitionKey, LinkedDefinition] = {}
    by_loaded: dict[LoadedDefinition, LinkedDefinition] = {}
    by_identity: dict[str, LinkedDefinition] = {}
    for item in linked.all_definitions:
        declaration = item.definition.declaration
        if (
            issubclass(declaration, Value)
            and item.definition.identity is None
            and item.definition.version is None
        ):
            continue
        key = projection_key_of(item.definition, "definitions")
        previous = by_identity.get(key.identity)
        if previous is not None:
            raise IrDuplicateIdentity(
                "two linked definitions claim the same identity in the definition namespace.",
                path="definitions",
                identity=key.identity,
                version=key.version,
                expected="one definition per identity in the linked model",
                actual=item.definition.declaration.__qualname__,
            )
        definitions[key] = item
        by_loaded[item.definition] = item
        by_identity[key.identity] = item

    modules: dict[DefinitionKey, LoadedModule] = {}
    owners: dict[str, LoadedModule] = {}
    for module_name, module in linked.source.modules.items():
        if module_name != module.identity:
            raise IrMissingFact(
                "loaded module mapping key does not match its declared identity.",
                path=f"modules[{module.identity}@{module.version}]",
                identity=module.identity,
                version=module.version,
                expected=module.identity,
                actual=module_name,
            )
        if module.identity in owners:
            raise IrDuplicateIdentity(
                "two loaded modules claim the same identity in the module namespace.",
                path="modules",
                identity=module.identity,
                version=module.version,
                expected="one module per identity in the linked model",
                actual=module.declaration.__qualname__,
            )
        if not module.identity.strip() or not module.version.strip():
            raise IrUnsupportedFact(
                "module lacks an explicit identity and version.",
                path="modules",
                identity=module.identity,
                version=module.version,
                expected="non-empty module identity and version",
                actual=module.declaration.__qualname__,
            )
        module_key = DefinitionKey(module.identity, module.version)
        modules[module_key] = module
        owners[module.identity] = module
    return ProjectionGraph(definitions, by_loaded, by_identity, modules, owners)


def projection_root_keys(
    graph: ProjectionGraph, roots: Iterable[DefinitionKey]
) -> tuple[DefinitionKey, ...]:
    result: list[DefinitionKey] = []
    for root in roots:
        if not isinstance(cast(object, root), DefinitionKey):
            raise TypeError("project_module_boundaries() roots must be DefinitionKey instances.")
        if root not in graph.definitions:
            raise IrUnknownDefinition(
                "root definition is absent from the linked model; version is exact.",
                path="roots",
                identity=root.identity,
                version=root.version,
            )
        if root not in result:
            result.append(root)
    if not result:
        raise IrMissingFact("at least one root DefinitionKey is required.", path="roots")
    return tuple(result)


def projection_key_of(definition: LoadedDefinition, path: str) -> DefinitionKey:
    identity = definition.identity
    version = definition.version
    if (
        not isinstance(identity, str)
        or not identity.strip()
        or not isinstance(version, str)
        or not version.strip()
    ):
        raise IrUnsupportedFact(
            "definition lacks an explicit identity and version.",
            path=path,
            identity=identity,
            version=version,
            expected="explicit non-empty identity and version",
            actual=definition.declaration.__qualname__,
        )
    return DefinitionKey(identity, version)


def projection_owner_key(
    graph: ProjectionGraph, item: LinkedDefinition, path: str
) -> DefinitionKey:
    owner = graph.owners.get(item.definition.owner)
    if owner is None or item.definition not in owner.definitions:
        raise IrUnknownDefinition(
            f"owning module {item.definition.owner!r} does not own this definition.",
            path=path,
            identity=item.definition.identity,
            version=item.definition.version,
            expected=item.definition.owner,
            actual=item.definition.declaration.__qualname__,
        )
    return DefinitionKey(owner.identity, owner.version)


def _is_inline_value_reference(reference: ResolvedReference) -> bool:
    target = reference.target
    return (
        issubclass(target.declaration, Value) and target.identity is None and target.version is None
    )


def _expected_kinds(field: str) -> tuple[type[Declaration], ...]:
    if field.startswith("links.") or field in ("member", "reads", "writes"):
        return (ObjectType,)
    if field in ("implements", "contract"):
        return (Interface,)
    if field == "dependency":
        return (Composition,)
    if field == "result":
        return (Value, ObjectType)
    if field == "payload":
        return (Value,)
    if field == "effects":
        return (Effect,)
    if field.startswith("params."):
        return (ObjectType, Action, Function, Value)
    return (ObjectType,)


def _validate_reference(
    graph: ProjectionGraph,
    item: LinkedDefinition,
    key: DefinitionKey,
    reference: ResolvedReference,
) -> DefinitionKey:
    path = f"{projection_label(key)}.{reference.field}"
    if reference.owner != item.definition.owner or reference.identity != item.definition.identity:
        raise IrMissingFact(
            "resolved reference does not belong to this definition.",
            path=path,
            identity=key.identity,
            version=key.version,
            expected=f"{item.definition.owner}/{key.identity}",
            actual=f"{reference.owner}/{reference.identity}",
        )
    linked_target = graph.by_loaded.get(reference.target)
    if linked_target is None:
        raise IrUnknownDefinition(
            "resolved reference target is absent from the linked model.",
            path=path,
            identity=reference.target.identity,
            version=reference.target.version,
            expected="resolved target in linked model",
            actual=reference.target.declaration.__qualname__,
        )
    kinds = _expected_kinds(reference.field)
    if not issubclass(linked_target.definition.declaration, kinds):
        raise IrWrongKind(
            "resolved reference has a kind the edge does not allow.",
            path=path,
            identity=linked_target.definition.identity,
            version=linked_target.definition.version,
            expected=" or ".join(definition_kind(kind) for kind in kinds),
            actual=definition_kind(linked_target.definition.declaration),
        )
    return projection_key_of(linked_target.definition, path)


def collect_projection_closure(
    graph: ProjectionGraph, roots: tuple[DefinitionKey, ...]
) -> frozenset[DefinitionKey]:
    closure: set[DefinitionKey] = set()
    queue: deque[DefinitionKey] = deque()
    for root in roots:
        if root not in closure:
            closure.add(root)
            queue.append(root)

    while queue:
        key = queue.popleft()
        item = graph.definitions[key]
        projection_owner_key(graph, item, f"{projection_label(key)}.owner")
        for reference in item.references:
            if _is_inline_value_reference(reference):
                continue
            target_key = _validate_reference(graph, item, key, reference)
            if target_key not in closure:
                closure.add(target_key)
                queue.append(target_key)
        member_keys = {(candidate.identity, candidate.version) for candidate in closure}
        for comp_key, comp in graph.definitions.items():
            if comp_key in closure or not issubclass(comp.definition.declaration, Composition):
                continue
            if any(
                ref.field == "member" and (ref.target.identity, ref.target.version) in member_keys
                for ref in comp.references
            ):
                projection_owner_key(graph, comp, f"{projection_label(comp_key)}.owner")
                for reference in comp.references:
                    target_key = _validate_reference(graph, comp, comp_key, reference)
                    if target_key not in closure:
                        closure.add(target_key)
                        queue.append(target_key)
                closure.add(comp_key)
                queue.append(comp_key)

    for key in sorted(closure):
        kind = definition_kind(graph.definitions[key].definition.declaration)
        if kind not in _SUPPORTED_KINDS:
            item = graph.definitions[key]
            raise IrUnsupportedFact(
                f"definition kind {kind!r} has no representation in structural IR v2.",
                path=projection_label(key),
                identity=key.identity,
                version=key.version,
                expected=" or ".join(sorted(_SUPPORTED_KINDS)),
                actual=item.definition.declaration.__qualname__,
            )
    return frozenset(closure)


def _module_export_keys(
    graph: ProjectionGraph, module_key: DefinitionKey
) -> frozenset[DefinitionKey]:
    module = graph.modules[module_key]
    export_path = f"modules[{module.identity}@{module.version}].exports"
    result: set[DefinitionKey] = set()
    seen: set[str] = set()
    for index, exported in enumerate(module.exports):
        path = f"{export_path}[{index}]"
        identity = getattr(exported, "identity", None)
        if not isinstance(identity, str) or not identity.strip():
            raise IrInvalidExport(
                "module export lacks an explicit identity.",
                path=path,
                identity=module.identity,
                version=module.version,
                expected="non-empty definition identity",
                actual=exported.__qualname__,
            )
        target_version = getattr(exported, "version", None)
        linked_target = graph.by_identity.get(identity)
        if linked_target is None:
            raise IrInvalidExport(
                "module export target is absent from the linked model.",
                path=path,
                identity=identity,
                version=target_version if isinstance(target_version, str) else None,
                expected="definition present in linked model",
                actual=exported.__qualname__,
            )
        target = linked_target.definition
        target_key = projection_key_of(target, path)
        if target.owner != module.identity:
            raise IrInvalidExport(
                "module export targets a definition owned by another module.",
                path=path,
                identity=target_key.identity,
                version=target_key.version,
                expected=module.identity,
                actual=target.owner,
            )
        if not isinstance(target_version, str) or target_version != target_key.version:
            raise IrInvalidExport(
                "module export does not pin the exact loaded definition version.",
                path=path,
                identity=target_key.identity,
                version=target_key.version,
                expected=target_key.version,
                actual=target_version,
            )
        if identity in seen:
            raise IrDuplicateIdentity(
                "module export set contains a duplicate definition identity.",
                path=path,
                identity=identity,
                version=target_version,
                expected="one export entry per definition identity",
                actual=exported.__qualname__,
            )
        seen.add(identity)
        result.add(target_key)
    return frozenset(result)


def projection_label(key: DefinitionKey) -> str:
    return f"{key.identity}@{key.version}"


__all__ = ["IR_FORMAT_V2", "IrInvalidExport", "project_module_boundaries"]
