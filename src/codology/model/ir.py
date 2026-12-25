"""Project a linked declaration graph into the minimal IR document (S62).

The projection reads explicit identity/version/owner/kind from LoadedDefinition,
exact resolved targets from ResolvedReference, and the Link / FieldSpec facts
that Link does not copy into its references. It never serializes Snapshot or
Manifest, never invokes a handler, and never touches a backend, grant, or
credential.

Every edge in the exported closure must exist in the linked model, match the
exact ``(identity, version)``, have the declared kind, and satisfy the owning
module's export boundary. Unsupported or missing facts stop with a typed
:class:`IrError` instead of falling back to a generic type or a default.
"""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, cast

from codology.declarations import (
    Action,
    Composition,
    Declaration,
    Effect,
    FieldSpec,
    Function,
    Interface,
    ObjectType,
    Value,
)
from codology.model.linking import LinkedDeclarations, LinkedDefinition, ResolvedReference
from codology.model.loading import LoadedDefinition, LoadedModule
from codology.model.snapshot import DefinitionKey, definition_kind

IR_FORMAT: Final = "codology.ir.minimal/1"

_EMITTED_KINDS: Final = frozenset({"ObjectType", "Interface", "Composition"})
_SCALAR_TYPES: Final = frozenset({"bool", "bytes", "float", "int", "str"})
_UNSET: Final = object()


class IrError(ValueError):
    """A linked model cannot be projected into a minimal IR document."""

    def __init__(
        self,
        message: str,
        *,
        path: str,
        identity: str | None = None,
        version: str | None = None,
        expected: object = _UNSET,
        actual: object = _UNSET,
    ) -> None:
        label = (
            f"{identity}@{version}"
            if identity is not None and version is not None
            else (identity if identity is not None else "<anonymous>")
        )
        detail = f"IR path {path!r}, definition {label!r}: {message}"
        if expected is not _UNSET or actual is not _UNSET:
            detail += f" (expected {expected!r}, got {actual!r})"
        super().__init__(detail)
        self.path = path
        self.identity = identity
        self.version = version
        self.expected = expected
        self.actual = actual


class IrUnknownDefinition(IrError):
    """A root, target, or owning module is absent from the linked model."""


class IrDuplicateIdentity(IrError):
    """Two definitions in the export set claim the same identity/version."""


class IrNotExported(IrError):
    """A cross-module reference targets a definition its owner did not export."""


class IrWrongKind(IrError):
    """A resolved reference has a kind the declaring edge does not allow."""


class IrMissingFact(IrError):
    """A required fact or resolved edge is absent from the linked model."""


class IrUnsupportedFact(IrError):
    """A fact is present but has no faithful representation in minimal IR."""


class IrTargetMismatch(IrError):
    """A link's exact target disagrees with the caller's declared expectation."""


class IrNonCanonicalValue(IrError):
    """A document value has no byte-exact canonical JSON representation."""


@dataclass(frozen=True, slots=True)
class _Graph:
    """Immutable lookup tables built from one linked model."""

    linked: LinkedDeclarations
    definitions: Mapping[DefinitionKey, LinkedDefinition]
    by_loaded: Mapping[LoadedDefinition, LinkedDefinition]
    modules: Mapping[DefinitionKey, LoadedModule]
    owners: Mapping[str, LoadedModule]


def project_ir(
    linked: LinkedDeclarations,
    roots: Iterable[DefinitionKey],
    *,
    expected_links: Mapping[tuple[DefinitionKey, str], DefinitionKey] | None = None,
) -> dict[str, object]:
    """Project ``roots`` and their exact dependency closure into minimal IR shape.

    ``expected_links`` optionally pins ``(owner_key, link_name) -> target_key``
    so a retargeted link with an otherwise valid kind and shape cannot pass as
    the originally declared relationship.
    """
    if not isinstance(cast(object, linked), LinkedDeclarations):
        raise TypeError("project_ir() expects the LinkedDeclarations produced by link().")

    graph = _build_graph(linked)
    root_keys = _root_keys(graph, roots)
    closure = _collect_closure(graph, root_keys)
    if expected_links:
        _check_expected_links(graph, closure, expected_links)
    return _render(graph, closure)


def _build_graph(linked: LinkedDeclarations) -> _Graph:
    definitions: dict[DefinitionKey, LinkedDefinition] = {}
    by_loaded: dict[LoadedDefinition, LinkedDefinition] = {}
    for item in linked.all_definitions:
        key = _key_of(item.definition, "all_definitions")
        if key in definitions:
            raise IrDuplicateIdentity(
                "two linked definitions claim the same identity and version.",
                path="all_definitions",
                identity=key.identity,
                version=key.version,
                actual=item.definition.declaration.__qualname__,
            )
        definitions[key] = item
        by_loaded[item.definition] = item

    modules: dict[DefinitionKey, LoadedModule] = {}
    owners: dict[str, LoadedModule] = {}
    for module in linked.source.modules.values():
        module_key = DefinitionKey(module.identity, module.version)
        modules[module_key] = module
        owners[module.identity] = module
    return _Graph(linked, definitions, by_loaded, modules, owners)


def _root_keys(graph: _Graph, roots: Iterable[DefinitionKey]) -> tuple[DefinitionKey, ...]:
    result: list[DefinitionKey] = []
    for root in roots:
        if not isinstance(cast(object, root), DefinitionKey):
            raise TypeError("project_ir() roots must be DefinitionKey instances.")
        if root not in graph.definitions:
            available = sorted(
                f"{key.identity}@{key.version}"
                for key in graph.definitions
                if key.identity == root.identity
            )
            raise IrUnknownDefinition(
                "root definition is absent from the linked model; version is exact, "
                f"available versions: {', '.join(available) if available else 'none'}.",
                path="roots",
                identity=root.identity,
                version=root.version,
            )
        if root not in result:
            result.append(root)
    if not result:
        raise IrMissingFact("at least one root DefinitionKey is required.", path="roots")
    return tuple(result)


def _key_of(definition: LoadedDefinition, path: str) -> DefinitionKey:
    identity = definition.identity
    version = definition.version
    if (
        not isinstance(identity, str)
        or not identity.strip()
        or not isinstance(version, str)
        or not version.strip()
    ):
        raise IrUnsupportedFact(
            "definition lacks an explicit identity and version; anonymous definitions "
            "have no stable place in a minimal IR document.",
            path=path,
            identity=identity,
            version=version,
        )
    return DefinitionKey(identity, version)


def _owner_key(graph: _Graph, item: LinkedDefinition, path: str) -> DefinitionKey:
    owner_name = item.definition.owner
    module = graph.owners.get(owner_name)
    if module is None or item.definition not in module.definitions:
        raise IrUnknownDefinition(
            f"owning module {owner_name!r} does not own this definition in the loaded model.",
            path=path,
            identity=item.definition.identity,
            version=item.definition.version,
            expected=owner_name,
        )
    return DefinitionKey(module.identity, module.version)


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
        return (ObjectType, Action, Function)
    return (ObjectType,)


def _validate_reference(
    graph: _Graph,
    item: LinkedDefinition,
    key: DefinitionKey,
    reference: ResolvedReference,
) -> DefinitionKey:
    label = f"{key.identity}@{key.version}"
    path = f"{definition_kind(item.definition.declaration)}[{label}].{reference.field}"
    if reference.owner != item.definition.owner or reference.identity != item.definition.identity:
        raise IrMissingFact(
            "resolved reference does not belong to this definition.",
            path=path,
            identity=key.identity,
            version=key.version,
            expected=f"{item.definition.owner}/{key.identity}",
            actual=f"{reference.owner}/{reference.identity}",
        )
    target = reference.target
    if graph.by_loaded.get(target) is None:
        raise IrUnknownDefinition(
            "resolved reference target is absent from the linked model.",
            path=path,
            identity=target.identity,
            version=target.version,
            actual=target.declaration.__qualname__,
        )
    kinds = _expected_kinds(reference.field)
    if not issubclass(target.declaration, kinds):
        raise IrWrongKind(
            "resolved reference has a kind the edge does not allow.",
            path=path,
            identity=target.identity,
            version=target.version,
            expected=" or ".join(definition_kind(kind) for kind in kinds),
            actual=definition_kind(target.declaration),
        )
    target_key = _key_of(target, path)
    _check_export(graph, item, target, path)
    return target_key


def _check_export(
    graph: _Graph,
    item: LinkedDefinition,
    target: LoadedDefinition,
    path: str,
) -> None:
    if target.owner == item.definition.owner:
        return
    owner = graph.owners.get(target.owner)
    if owner is None:
        raise IrUnknownDefinition(
            "cross-module target's owning module is absent from the loaded model.",
            path=path,
            identity=target.identity,
            version=target.version,
            expected=target.owner,
        )
    if not owner.declaration.is_exported(target.declaration):
        raise IrNotExported(
            "cross-module reference targets a definition its owner does not export.",
            path=path,
            identity=target.identity,
            version=target.version,
            expected=f"{target.owner}.exports",
            actual=target.declaration.__name__,
        )


def _reference_keys(
    graph: _Graph,
    item: LinkedDefinition,
    key: DefinitionKey,
    field: str,
    *,
    count: int | None = None,
) -> list[DefinitionKey]:
    path = f"{definition_kind(item.definition.declaration)}[{key.identity}@{key.version}].{field}"
    references = [ref for ref in item.references if ref.field == field]
    if count is not None and len(references) != count:
        raise IrMissingFact(
            f"expected {count} resolved {field!r} edge(s), found {len(references)}.",
            path=path,
            identity=key.identity,
            version=key.version,
            expected=count,
            actual=len(references),
        )
    return sorted(_validate_reference(graph, item, key, ref) for ref in references)


def _collect_closure(graph: _Graph, roots: Sequence[DefinitionKey]) -> frozenset[DefinitionKey]:
    closure: set[DefinitionKey] = set()
    queue: deque[DefinitionKey] = deque()
    for key in roots:
        if key not in closure:
            closure.add(key)
            queue.append(key)

    while queue:
        key = queue.popleft()
        item = graph.definitions[key]
        label = f"{key.identity}@{key.version}"
        _owner_key(graph, item, f"{definition_kind(item.definition.declaration)}[{label}].owner")
        for reference in item.references:
            target_key = _validate_reference(graph, item, key, reference)
            if target_key not in closure:
                closure.add(target_key)
                queue.append(target_key)
        # A composition pins exact membership of definitions already in the
        # closure; membership is a fact about its members, not inferred from shape.
        member_keys = {(m.identity, m.version) for m in closure}
        for comp_key, comp in graph.definitions.items():
            if comp_key in closure or not issubclass(comp.definition.declaration, Composition):
                continue
            touches = any(
                ref.field == "member" and (ref.target.identity, ref.target.version) in member_keys
                for ref in comp.references
            )
            if touches:
                _owner_key(
                    graph,
                    comp,
                    f"Composition[{comp_key.identity}@{comp_key.version}].owner",
                )
                for reference in comp.references:
                    _validate_reference(graph, comp, comp_key, reference)
                closure.add(comp_key)
                queue.append(comp_key)

    for key in sorted(closure):
        kind = definition_kind(graph.definitions[key].definition.declaration)
        if kind not in _EMITTED_KINDS:
            raise IrUnsupportedFact(
                f"definition kind {kind!r} has no representation in minimal IR (S68+).",
                path=f"{kind}[{key.identity}@{key.version}]",
                identity=key.identity,
                version=key.version,
                expected=" or ".join(sorted(_EMITTED_KINDS)),
                actual=kind,
            )
    return frozenset(closure)


def _check_expected_links(
    graph: _Graph,
    closure: frozenset[DefinitionKey],
    expected_links: Mapping[tuple[DefinitionKey, str], DefinitionKey],
) -> None:
    for (owner_key, name), expected_target in sorted(
        expected_links.items(), key=lambda pair: (pair[0][0], pair[0][1])
    ):
        path = f"objectTypes[{owner_key.identity}@{owner_key.version}].links.{name}"
        if owner_key not in closure:
            raise IrUnknownDefinition(
                "expected link owner is absent from the export closure.",
                path=path,
                identity=owner_key.identity,
                version=owner_key.version,
            )
        item = graph.definitions[owner_key]
        declaration = item.definition.declaration
        if not issubclass(declaration, ObjectType):
            raise IrWrongKind(
                "expected link owner is not an ObjectType.",
                path=path,
                identity=owner_key.identity,
                version=owner_key.version,
                expected="ObjectType",
                actual=definition_kind(declaration),
            )
        if name not in declaration.links:
            raise IrMissingFact(
                "expected link is not declared on the owner.",
                path=path,
                identity=owner_key.identity,
                version=owner_key.version,
                expected=name,
            )
        actual_key = _reference_keys(graph, item, owner_key, f"links.{name}", count=1)[0]
        if actual_key != expected_target:
            raise IrTargetMismatch(
                "link resolves to a different exact target than declared; a shared "
                "shape or name never substitutes for the pinned target.",
                path=path,
                identity=owner_key.identity,
                version=owner_key.version,
                expected=f"{expected_target.identity}@{expected_target.version}",
                actual=f"{actual_key.identity}@{actual_key.version}",
            )


def _render(graph: _Graph, closure: frozenset[DefinitionKey]) -> dict[str, object]:
    keys = sorted(closure)
    module_keys = sorted({_owner_key(graph, graph.definitions[key], "owner") for key in keys})

    modules: list[dict[str, object]] = []
    for module_key in module_keys:
        exports = [
            {
                "identity": key.identity,
                "version": key.version,
                "kind": definition_kind(graph.definitions[key].definition.declaration),
            }
            for key in keys
            if _owner_key(graph, graph.definitions[key], "owner") == module_key
        ]
        modules.append(
            {
                "identity": module_key.identity,
                "version": module_key.version,
                "exports": exports,
            }
        )

    object_types = [
        _object_type(graph, key)
        for key in keys
        if issubclass(graph.definitions[key].definition.declaration, ObjectType)
    ]
    interfaces = [
        _interface(graph, key)
        for key in keys
        if issubclass(graph.definitions[key].definition.declaration, Interface)
    ]
    compositions = [
        _composition(graph, key)
        for key in keys
        if issubclass(graph.definitions[key].definition.declaration, Composition)
    ]
    return {
        "irFormat": IR_FORMAT,
        "modules": modules,
        "objectTypes": object_types,
        "interfaces": interfaces,
        "compositions": compositions,
    }


def _base(graph: _Graph, key: DefinitionKey) -> dict[str, object]:
    item = graph.definitions[key]
    declaration = item.definition.declaration
    owner = graph.owners[item.definition.owner]
    return {
        "identity": key.identity,
        "version": key.version,
        "kind": definition_kind(declaration),
        "owner": {"identity": owner.identity, "version": owner.version},
        "exported": bool(owner.declaration.is_exported(declaration)),
    }


def _logical_type_name(value: object, *, path: str, key: DefinitionKey) -> str:
    if (
        isinstance(value, type)
        and value.__module__ == "builtins"
        and value.__name__ in _SCALAR_TYPES
    ):
        return value.__name__
    name = getattr(value, "__qualname__", repr(value))
    raise IrUnsupportedFact(
        "field logical type has no faithful minimal-IR representation; unsupported "
        "or anonymous structural types are never generalized to a generic type.",
        path=path,
        identity=key.identity,
        version=key.version,
        expected=" or ".join(sorted(_SCALAR_TYPES)),
        actual=name,
    )


def _field_entry(
    name: str,
    spec: FieldSpec | None,
    hint: object,
    *,
    path: str,
    key: DefinitionKey,
    has_hint: bool,
) -> dict[str, object]:
    if spec is None and not has_hint:
        raise IrMissingFact(
            "field has neither a resolved annotation nor an explicit FieldSpec.",
            path=path,
            identity=key.identity,
            version=key.version,
            expected="annotation or FieldSpec",
        )
    from_spec = (
        _logical_type_name(spec.logical_type, path=f"{path}.logicalType", key=key)
        if spec is not None
        else None
    )
    from_hint = _logical_type_name(hint, path=f"{path}.logicalType", key=key) if has_hint else None
    if from_spec is not None and from_hint is not None and from_spec != from_hint:
        raise IrUnsupportedFact(
            "field annotation and FieldSpec disagree on the logical type.",
            path=f"{path}.logicalType",
            identity=key.identity,
            version=key.version,
            expected=from_spec,
            actual=from_hint,
        )
    logical_type = from_spec if from_spec is not None else from_hint
    assert logical_type is not None
    entry: dict[str, object] = {"name": name, "logicalType": logical_type}
    if spec is not None:
        entry["required"] = spec.required
        entry["nullable"] = spec.nullable
        if spec.unit is not None:
            entry["unit"] = spec.unit
    return entry


def _object_type(graph: _Graph, key: DefinitionKey) -> dict[str, object]:
    document = _base(graph, key)
    item = graph.definitions[key]
    declaration = cast(ObjectType, item.definition.declaration)
    prefix = f"objectTypes[{key.identity}@{key.version}]"

    fields = [
        _field_entry(
            name,
            declaration.fieldSpecs.get(name),
            item.hints.get(name),
            path=f"{prefix}.fields.{name}",
            key=key,
            has_hint=name in item.hints,
        )
        for name in sorted(set(declaration.properties) | set(declaration.fieldSpecs))
    ]
    document["fields"] = fields

    links: list[dict[str, object]] = []
    for name in sorted(declaration.links):
        path = f"{prefix}.links.{name}"
        spec = declaration.links[name]
        if spec.optionality not in ("optional", "required"):
            raise IrMissingFact(
                "Link declaration has no explicit optionality; requiredness must be declared.",
                path=path,
                identity=key.identity,
                version=key.version,
                expected="'optional' or 'required'",
                actual=spec.optionality,
            )
        target_key = _reference_keys(graph, item, key, f"links.{name}", count=1)[0]
        target_item = graph.definitions[target_key]
        target = target_item.definition
        if spec.target != target.declaration and not (
            isinstance(spec.target, str)
            and spec.target == f"{target_key.identity}@{target_key.version}"
        ):
            raise IrUnsupportedFact(
                "link declaration's target disagrees with its resolved target.",
                path=path,
                identity=key.identity,
                version=key.version,
                expected=target.declaration.__qualname__,
                actual=spec.target,
            )
        visibility = (
            "exported"
            if graph.owners[target.owner].declaration.is_exported(target.declaration)
            else "internal"
        )
        links.append(
            {
                "name": name,
                "target": {
                    "kind": definition_kind(target.declaration),
                    "identity": target_key.identity,
                    "version": target_key.version,
                },
                "cardinality": spec.cardinality,
                "required": spec.optionality == "required",
                "navigable": spec.traversal == "navigable",
                "visibility": visibility,
            }
        )
    if links:
        document["links"] = links
    implements = [
        {"identity": impl.identity, "version": impl.version}
        for impl in _reference_keys(
            graph, item, key, "implements", count=len(declaration.implements)
        )
    ]
    if implements:
        document["implements"] = implements
    return document


def _interface(graph: _Graph, key: DefinitionKey) -> dict[str, object]:
    document = _base(graph, key)
    declaration = cast(Interface, graph.definitions[key].definition.declaration)
    prefix = f"interfaces[{key.identity}@{key.version}]"
    document["fieldSpecs"] = [
        _field_entry(
            name,
            spec,
            None,
            path=f"{prefix}.fieldSpecs.{name}",
            key=key,
            has_hint=False,
        )
        for name, spec in sorted(declaration.fieldSpecs.items())
    ]
    return document


def _composition(graph: _Graph, key: DefinitionKey) -> dict[str, object]:
    document = _base(graph, key)
    item = graph.definitions[key]
    declaration = cast(Composition, item.definition.declaration)
    contract = _reference_keys(graph, item, key, "contract", count=1)[0]
    members = _reference_keys(graph, item, key, "member", count=len(declaration.members))
    document["contract"] = {"identity": contract.identity, "version": contract.version}
    document["members"] = [
        {"identity": member.identity, "version": member.version} for member in members
    ]
    return document


def canonical_ir_bytes(document: Mapping[str, object]) -> bytes:
    """Encode a minimal IR document into deterministic UTF-8 JSON bytes.

    Canonical rules:

    * UTF-8 without BOM, compact separators ``(",", ":")``, ``ensure_ascii=False``,
      and no trailing newline.
    * Object keys sorted lexicographically; arrays keep their projected order
      (the projection sorts meaningful sets before rendering).
    * Only JSON-native values are accepted: ``None``, ``bool``, ``int``, ``str``,
      ``list``, and string-keyed ``Mapping``. Floats, bytes, tuples, sets,
      non-string keys, and custom objects fail closed with
      :class:`IrNonCanonicalValue`, whose ``path`` locates the offending value in
      JSON-path notation (e.g. ``$.objectTypes[0].fields[1].logicalType``).
    * No build timestamp, absolute path, or environment provenance is added to
      the bytes; the result depends only on the document's facts.
    """
    normalized = _canonical_value(document, "$")
    return json.dumps(normalized, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _canonical_path(path: str, key: object) -> str:
    if type(key) is str and key.isidentifier():
        return f"{path}.{key}"
    return f"{path}[{key!r}]"


def _canonical_value(value: object, path: str) -> object:
    if value is None or type(value) is bool or type(value) is int or type(value) is str:
        return value
    if isinstance(value, Mapping):
        members = cast(Mapping[object, object], value)
        entries: dict[str, object] = {}
        for key in members:
            if type(key) is not str:
                raise IrNonCanonicalValue(
                    "object key is not a string; canonical IR requires string keys.",
                    path=_canonical_path(path, key),
                    expected="str",
                    actual=type(key).__name__,
                )
            entries[key] = _canonical_value(members[key], _canonical_path(path, key))
        return {key: entries[key] for key in sorted(entries)}
    if type(value) is list:
        items = cast(list[object], value)
        return [_canonical_value(item, f"{path}[{index}]") for index, item in enumerate(items)]
    raise IrNonCanonicalValue(
        "value has no byte-exact canonical JSON form.",
        path=path,
        expected="None, bool, int, str, list or string-keyed Mapping",
        actual=type(value).__name__,
    )


__all__ = [
    "IR_FORMAT",
    "IrDuplicateIdentity",
    "IrError",
    "IrMissingFact",
    "IrNonCanonicalValue",
    "IrNotExported",
    "IrTargetMismatch",
    "IrUnknownDefinition",
    "IrUnsupportedFact",
    "IrWrongKind",
    "canonical_ir_bytes",
    "project_ir",
]
