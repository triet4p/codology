"""Project linked ObjectType, Value, key, and field slices for structural IR v2."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from typing import cast

from codology.declarations import Composition, Declaration, FieldSpec, Interface, ObjectType, Value
from codology.model.ir import (
    IrMissingFact,
    IrNotExported,
    IrUnknownDefinition,
    IrUnsupportedFact,
    IrWrongKind,
)
from codology.model.linking import LinkedDeclarations, LinkedDefinition
from codology.model.module_projection import (
    ProjectionGraph,
    build_projection_graph,
    collect_projection_closure,
    projection_key_of,
    projection_label,
    projection_owner_key,
    projection_root_keys,
    validate_export_closure,
)
from codology.model.snapshot import DefinitionKey, definition_kind

_SCALAR_TYPES = frozenset({"bool", "bytes", "float", "int", "str"})


def project_object_values(
    linked: LinkedDeclarations,
    roots: Iterable[DefinitionKey],
    *,
    additional_definitions: Iterable[DefinitionKey] = (),
) -> dict[str, list[dict[str, object]]]:
    """Project linked ObjectType, Value, Interface, and Composition slices.

    Field and relationship edges come from declarations and their exact linked
    targets. Named Value types resolve by identity and version; anonymous Values
    are expanded at their field context without deduplication by class or shape.
    ``additional_definitions`` extends the closure without changing which selected
    roots must be exported by their owning modules.
    """
    if not isinstance(cast(object, linked), LinkedDeclarations):
        raise TypeError(
            "project_object_values() expects the LinkedDeclarations produced by link()."
        )

    graph = build_projection_graph(linked)
    root_keys = projection_root_keys(graph, roots)
    extra_definitions = tuple(additional_definitions)
    additional_keys = (
        projection_root_keys(graph, extra_definitions) if extra_definitions else ()
    )
    closure = set(collect_projection_closure(graph, (*root_keys, *additional_keys)))
    anonymous_values: dict[type[Declaration], LinkedDefinition] = {}
    for item in linked.all_definitions:
        declaration = item.definition.declaration
        if (
            issubclass(declaration, Value)
            and item.definition.identity is None
            and item.definition.version is None
        ):
            anonymous_values[cast(type[Declaration], declaration)] = item
    pending: deque[DefinitionKey] = deque(sorted(closure))
    processed: set[DefinitionKey] = set()
    value_edges: set[tuple[DefinitionKey, DefinitionKey, str]] = set()

    while pending:
        key = pending.popleft()
        if key in processed:
            continue
        processed.add(key)
        item = graph.definitions[key]
        declaration = item.definition.declaration
        if not issubclass(declaration, ObjectType | Interface | Value):
            continue
        for name, spec, hint, has_hint in _field_shapes(item):
            path = f"{_definition_path(key, declaration)}.fields.{name}.type"
            field_type = _resolved_field_type(spec, hint, has_hint, path=path, key=key)
            _collect_value_refs(
                field_type,
                graph=graph,
                anonymous_values=anonymous_values,
                source_key=key,
                path=path,
                anonymous_stack=(),
                closure=closure,
                pending=pending,
                value_edges=value_edges,
            )

    final_closure = frozenset(closure)
    exports_by_owner = validate_export_closure(graph, root_keys, final_closure)
    for source_key, target_key, path in sorted(value_edges):
        source = graph.definitions[source_key]
        target = graph.definitions[target_key]
        source_owner = projection_owner_key(graph, source, f"{projection_label(source_key)}.owner")
        target_owner = projection_owner_key(graph, target, f"{projection_label(target_key)}.owner")
        if source_owner != target_owner and target_key not in exports_by_owner[target_owner]:
            raise IrNotExported(
                "field Value reference targets a definition its owner does not export.",
                path=path,
                identity=target_key.identity,
                version=target_key.version,
                expected=f"{target_owner.identity}.exports",
                actual=target.definition.declaration.__qualname__,
            )

    object_types = [
        _project_object_type(graph, key, anonymous_values)
        for key in sorted(final_closure)
        if issubclass(graph.definitions[key].definition.declaration, ObjectType)
    ]
    values = [
        _project_named_value(graph, key, anonymous_values)
        for key in sorted(final_closure)
        if issubclass(graph.definitions[key].definition.declaration, Value)
    ]
    interfaces = [
        _project_interface(graph, key, anonymous_values)
        for key in sorted(final_closure)
        if issubclass(graph.definitions[key].definition.declaration, Interface)
    ]
    compositions = [
        _project_composition(graph, key)
        for key in sorted(final_closure)
        if issubclass(graph.definitions[key].definition.declaration, Composition)
    ]
    return {
        "objectTypes": object_types,
        "values": values,
        "interfaces": interfaces,
        "compositions": compositions,
    }


def _field_shapes(
    item: LinkedDefinition,
) -> tuple[tuple[str, FieldSpec | None, object, bool], ...]:
    declaration = item.definition.declaration
    if issubclass(declaration, ObjectType):
        specs: Mapping[str, FieldSpec] = declaration.fieldSpecs
    else:
        specs = {
            name: value
            for name, value in declaration.__dict__.items()
            if isinstance(value, FieldSpec)
        }
    names = set(declaration.properties) | set(specs)
    return tuple(
        (name, specs.get(name), item.hints.get(name), name in item.hints) for name in sorted(names)
    )


def _definition_path(key: DefinitionKey, declaration: type[Declaration]) -> str:
    if issubclass(declaration, ObjectType):
        section = "objectTypes"
    elif issubclass(declaration, Interface):
        section = "interfaces"
    elif issubclass(declaration, Composition):
        section = "compositions"
    else:
        section = "values"
    return f"{section}[{projection_label(key)}]"


def _resolved_field_type(
    spec: FieldSpec | None,
    hint: object,
    has_hint: bool,
    *,
    path: str,
    key: DefinitionKey,
) -> type[object]:
    if spec is None and not has_hint:
        raise IrMissingFact(
            "field has neither a resolved annotation nor an explicit FieldSpec.",
            path=path,
            identity=key.identity,
            version=key.version,
            expected="annotation or FieldSpec",
        )
    hint_type: type[object] | None = None
    if has_hint:
        _field_type_kind(hint, path=path, key=key)
        hint_type = cast(type[object], hint)
    if spec is not None:
        _field_type_kind(spec.logical_type, path=path, key=key)
    if spec is not None and hint_type is not None and spec.logical_type is not hint_type:
        raise IrUnsupportedFact(
            "field annotation and FieldSpec disagree on the exact logical type.",
            path=path,
            identity=key.identity,
            version=key.version,
            expected=_type_name(spec.logical_type),
            actual=_type_name(hint_type),
        )
    return spec.logical_type if spec is not None else cast(type[object], hint_type)


def _type_name(value: object) -> str:
    if isinstance(value, type):
        return cast(type[object], value).__qualname__
    return repr(value)


def _field_type_kind(value: object, *, path: str, key: DefinitionKey) -> str:
    if (
        isinstance(value, type)
        and value.__module__ == "builtins"
        and value.__name__ in _SCALAR_TYPES
    ):
        return "scalar"
    if isinstance(value, type) and issubclass(value, Value):
        return "value"
    raise IrUnsupportedFact(
        "field annotation has no faithful structural IR v2 representation; it is never "
        "generalized to a broader type.",
        path=path,
        identity=key.identity,
        version=key.version,
        expected="a supported scalar or Value declaration",
        actual=_type_name(cast(object, value)),
    )


def _collect_value_refs(
    value_type: type[object],
    *,
    graph: ProjectionGraph,
    anonymous_values: Mapping[type[Declaration], LinkedDefinition],
    source_key: DefinitionKey,
    path: str,
    anonymous_stack: tuple[type[Declaration], ...],
    closure: set[DefinitionKey],
    pending: deque[DefinitionKey],
    value_edges: set[tuple[DefinitionKey, DefinitionKey, str]],
) -> None:
    if _field_type_kind(value_type, path=path, key=source_key) == "scalar":
        return
    declaration = cast(type[Declaration], value_type)
    identity = declaration.identity
    version = declaration.version
    if identity is None and version is None:
        if declaration in anonymous_stack:
            raise IrUnsupportedFact(
                "an anonymous Value cycle cannot be addressed in structural IR v2.",
                path=path,
                identity=source_key.identity,
                version=source_key.version,
                expected="a named Value identity/version reference",
                actual=declaration.__qualname__,
            )
        item = anonymous_values.get(declaration)
        if item is None:
            raise IrUnknownDefinition(
                "anonymous Value annotation is not present in the linked model.",
                path=path,
                identity=source_key.identity,
                version=source_key.version,
                expected="anonymous Value in LinkedDeclarations",
                actual=declaration.__qualname__,
            )
        for name, spec, hint, has_hint in _field_shapes(item):
            nested_path = f"{path}.fields.{name}.type"
            nested_type = _resolved_field_type(
                spec, hint, has_hint, path=nested_path, key=source_key
            )
            _collect_value_refs(
                nested_type,
                graph=graph,
                anonymous_values=anonymous_values,
                source_key=source_key,
                path=nested_path,
                anonymous_stack=(*anonymous_stack, declaration),
                closure=closure,
                pending=pending,
                value_edges=value_edges,
            )
        return

    target_key = _named_value_key(declaration, graph, source_key, path)
    value_edges.add((source_key, target_key, path))
    if target_key not in closure:
        closure.add(target_key)
        pending.append(target_key)


def _named_value_key(
    declaration: type[Declaration],
    graph: ProjectionGraph,
    source_key: DefinitionKey,
    path: str,
) -> DefinitionKey:
    identity = declaration.identity
    version = declaration.version
    if (
        not isinstance(identity, str)
        or not identity.strip()
        or not isinstance(version, str)
        or not version.strip()
    ):
        raise IrUnsupportedFact(
            "named Value annotation lacks an exact identity and version.",
            path=path,
            identity=source_key.identity,
            version=source_key.version,
            expected="explicit non-empty Value identity and version",
            actual=f"{identity!r}@{version!r}",
        )
    linked_target = graph.by_identity.get(identity)
    if linked_target is None:
        raise IrUnknownDefinition(
            "named Value annotation is absent from the linked model; revision lookup is exact.",
            path=path,
            identity=identity,
            version=version,
            expected="named Value definition in LinkedDeclarations",
            actual="missing",
        )
    target_key = projection_key_of(linked_target.definition, path)
    if target_key.version != version or linked_target.definition.declaration is not declaration:
        raise IrUnknownDefinition(
            "named Value annotation does not identify the exact linked declaration revision.",
            path=path,
            identity=identity,
            version=version,
            expected=f"{identity}@{version}",
            actual=f"{target_key.identity}@{target_key.version}",
        )
    if not issubclass(linked_target.definition.declaration, Value):
        raise IrWrongKind(
            "field Value reference resolves to another definition kind.",
            path=path,
            identity=target_key.identity,
            version=target_key.version,
            expected="Value",
            actual=definition_kind(linked_target.definition.declaration),
        )
    if target_key not in graph.definitions:
        raise IrUnknownDefinition(
            "named Value definition is absent from the linked definition graph.",
            path=path,
            identity=source_key.identity,
            version=source_key.version,
            expected=f"{target_key.identity}@{target_key.version}",
        )
    return target_key


def _project_object_type(
    graph: ProjectionGraph,
    key: DefinitionKey,
    anonymous_values: Mapping[type[Declaration], LinkedDefinition],
) -> dict[str, object]:
    item = graph.definitions[key]
    declaration = cast(ObjectType, item.definition.declaration)
    result = _definition_base(graph, key)
    key_type = cast(str | None, getattr(declaration, "keyType", None))
    if key_type is not None:
        result["keyType"] = key_type
    result["fields"] = _project_fields(graph, item, key, anonymous_values, ())
    result["links"] = _project_links(graph, item, key)
    implements = _project_pinned_reference_keys(
        graph,
        item,
        key,
        "implements",
        declaration.implements,
        Interface,
    )
    result["implements"] = [_reference_document(target) for target in sorted(implements)]
    return result


def _project_interface(
    graph: ProjectionGraph,
    key: DefinitionKey,
    anonymous_values: Mapping[type[Declaration], LinkedDefinition],
) -> dict[str, object]:
    item = graph.definitions[key]
    result = _definition_base(graph, key)
    result["fields"] = _project_fields(graph, item, key, anonymous_values, ())
    return result


def _project_composition(graph: ProjectionGraph, key: DefinitionKey) -> dict[str, object]:
    item = graph.definitions[key]
    declaration = cast(Composition, item.definition.declaration)
    contracts = _project_pinned_reference_keys(
        graph,
        item,
        key,
        "contract",
        (declaration.contract,),
        Interface,
    )
    members = _project_pinned_reference_keys(
        graph,
        item,
        key,
        "member",
        declaration.members,
        ObjectType,
    )
    result = _definition_base(graph, key)
    result["contract"] = _reference_document(contracts[0])
    result["members"] = [_reference_document(member) for member in sorted(members)]
    return result


def _project_pinned_reference_keys(
    graph: ProjectionGraph,
    item: LinkedDefinition,
    source_key: DefinitionKey,
    field: str,
    declared: tuple[object, ...],
    expected_kind: type[Declaration],
) -> list[DefinitionKey]:
    references = tuple(reference for reference in item.references if reference.field == field)
    section = _definition_path(source_key, item.definition.declaration).partition("[")[0]
    output_field = "members" if field == "member" else field
    path = f"{section}[{projection_label(source_key)}].{output_field}"
    if len(references) != len(declared):
        raise IrMissingFact(
            f"expected {len(declared)} resolved {field!r} edge(s), found {len(references)}.",
            path=path,
            identity=source_key.identity,
            version=source_key.version,
            expected=len(declared),
            actual=len(references),
        )

    target_keys: list[DefinitionKey] = []
    for raw, reference in zip(declared, references, strict=True):
        if reference.raw != raw:
            raise IrUnsupportedFact(
                "resolved edge does not match the authoritative declaration.",
                path=path,
                identity=source_key.identity,
                version=source_key.version,
                expected=_type_name(raw),
                actual=_type_name(reference.raw),
            )
        target_item = graph.by_loaded.get(reference.target)
        if target_item is None:
            raise IrUnknownDefinition(
                "resolved edge target is absent from the linked model.",
                path=path,
                identity=reference.target.identity,
                version=reference.target.version,
                expected="exact target in linked model",
                actual=reference.target.declaration.__qualname__,
            )
        target_declaration = target_item.definition.declaration
        if not issubclass(target_declaration, expected_kind):
            raise IrWrongKind(
                "resolved edge target has the wrong definition kind.",
                path=path,
                identity=target_item.definition.identity,
                version=target_item.definition.version,
                expected=definition_kind(expected_kind),
                actual=definition_kind(target_declaration),
            )
        target_key = projection_key_of(target_item.definition, path)
        pin_matches = (
            raw == f"{target_key.identity}@{target_key.version}"
            if isinstance(raw, str)
            else raw is target_declaration
        )
        if not pin_matches:
            raise IrUnsupportedFact(
                "declared exact pin disagrees with its resolved target.",
                path=path,
                identity=source_key.identity,
                version=source_key.version,
                expected=f"{target_key.identity}@{target_key.version}",
                actual=_type_name(raw),
            )
        target_keys.append(target_key)
    return target_keys


def _reference_document(key: DefinitionKey) -> dict[str, str]:
    return {"identity": key.identity, "version": key.version}


def _project_links(
    graph: ProjectionGraph,
    item: LinkedDefinition,
    source_key: DefinitionKey,
) -> list[dict[str, object]]:
    declaration = cast(ObjectType, item.definition.declaration)
    links: list[dict[str, object]] = []
    for name, spec in sorted(declaration.links.items()):
        path = f"objectTypes[{projection_label(source_key)}].links.{name}"
        if spec.optionality not in ("optional", "required"):
            raise IrMissingFact(
                "Link declaration has no explicit optionality; requiredness must be declared.",
                path=path,
                identity=source_key.identity,
                version=source_key.version,
                expected="'optional' or 'required'",
                actual=spec.optionality,
            )

        reference_field = f"links.{name}"
        references = [
            reference for reference in item.references if reference.field == reference_field
        ]
        if len(references) != 1:
            raise IrMissingFact(
                f"expected one resolved {reference_field!r} edge, found {len(references)}.",
                path=path,
                identity=source_key.identity,
                version=source_key.version,
                expected=1,
                actual=len(references),
            )

        reference = references[0]
        target_item = graph.by_loaded.get(reference.target)
        if target_item is None:
            raise IrUnknownDefinition(
                "resolved Link target is absent from the linked model.",
                path=path,
                identity=reference.target.identity,
                version=reference.target.version,
                expected="resolved target in linked model",
                actual=reference.target.declaration.__qualname__,
            )
        target_key = projection_key_of(target_item.definition, path)
        target_declaration = target_item.definition.declaration
        if not issubclass(target_declaration, ObjectType):
            raise IrWrongKind(
                "resolved Link target is not an ObjectType.",
                path=path,
                identity=target_key.identity,
                version=target_key.version,
                expected="ObjectType",
                actual=definition_kind(target_declaration),
            )
        string_target_matches = (
            isinstance(spec.target, str)
            and reference.raw == spec.target
            and (spec.target == target_key.identity or spec.target == target_declaration.__name__)
        )
        if spec.target != target_declaration and not string_target_matches:
            raise IrUnsupportedFact(
                "Link declaration's target disagrees with its resolved target.",
                path=path,
                identity=source_key.identity,
                version=source_key.version,
                expected=target_declaration.__qualname__,
                actual=spec.target,
            )

        target_owner_key = projection_owner_key(graph, target_item, path)
        target_owner = graph.modules[target_owner_key]
        links.append(
            {
                "name": name,
                "target": {
                    "kind": definition_kind(target_declaration),
                    "identity": target_key.identity,
                    "version": target_key.version,
                },
                "cardinality": spec.cardinality,
                "required": spec.optionality == "required",
                "navigable": spec.traversal == "navigable",
                "visibility": (
                    "exported" if target_declaration in target_owner.exports else "internal"
                ),
            }
        )
    return links


def _project_named_value(
    graph: ProjectionGraph,
    key: DefinitionKey,
    anonymous_values: Mapping[type[Declaration], LinkedDefinition],
) -> dict[str, object]:
    item = graph.definitions[key]
    result = _definition_base(graph, key)
    result["fields"] = _project_fields(graph, item, key, anonymous_values, ())
    return result


def _definition_base(graph: ProjectionGraph, key: DefinitionKey) -> dict[str, object]:
    item = graph.definitions[key]
    declaration = item.definition.declaration
    owner = projection_owner_key(graph, item, f"{projection_label(key)}.owner")
    return {
        "identity": key.identity,
        "version": key.version,
        "kind": definition_kind(declaration),
        "owner": {"identity": owner.identity, "version": owner.version},
    }


def _project_fields(
    graph: ProjectionGraph,
    item: LinkedDefinition,
    source_key: DefinitionKey,
    anonymous_values: Mapping[type[Declaration], LinkedDefinition],
    anonymous_stack: tuple[type[Declaration], ...],
) -> list[dict[str, object]]:
    fields: list[dict[str, object]] = []
    for name, spec, hint, has_hint in _field_shapes(item):
        path = f"{_definition_path(source_key, item.definition.declaration)}.fields.{name}"
        value_type = _resolved_field_type(spec, hint, has_hint, path=path, key=source_key)
        field: dict[str, object] = {
            "name": name,
            "type": _project_field_type(
                value_type,
                graph=graph,
                source_key=source_key,
                path=f"{path}.type",
                anonymous_values=anonymous_values,
                anonymous_stack=anonymous_stack,
            ),
        }
        if spec is not None:
            field["required"] = spec.required
            field["nullable"] = spec.nullable
            if spec.unit is not None:
                field["unit"] = spec.unit
        fields.append(field)
    return fields


def _project_field_type(
    value_type: type[object],
    *,
    graph: ProjectionGraph,
    source_key: DefinitionKey,
    path: str,
    anonymous_values: Mapping[type[Declaration], LinkedDefinition],
    anonymous_stack: tuple[type[Declaration], ...],
) -> dict[str, object]:
    kind = _field_type_kind(value_type, path=path, key=source_key)
    if kind == "scalar":
        return {"kind": "scalar", "name": value_type.__name__}
    declaration = cast(type[Declaration], value_type)
    if declaration.identity is not None or declaration.version is not None:
        target_key = _named_value_key(declaration, graph, source_key, path)
        return {
            "kind": "valueRef",
            "target": {"identity": target_key.identity, "version": target_key.version},
        }
    if declaration in anonymous_stack:
        raise IrUnsupportedFact(
            "an anonymous Value cycle cannot be addressed in structural IR v2.",
            path=path,
            identity=source_key.identity,
            version=source_key.version,
            expected="a named Value identity/version reference",
            actual=declaration.__qualname__,
        )
    item = anonymous_values.get(declaration)
    if item is None:
        raise IrUnknownDefinition(
            "anonymous Value annotation is not present in the linked model.",
            path=path,
            identity=source_key.identity,
            version=source_key.version,
            expected="anonymous Value in LinkedDeclarations",
            actual=declaration.__qualname__,
        )
    fields = _project_fields(
        graph,
        item,
        source_key,
        anonymous_values,
        (*anonymous_stack, declaration),
    )
    return {"kind": "inlineValue", "fields": fields}


__all__ = ["project_object_values"]
