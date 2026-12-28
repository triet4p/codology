"""Cross-record exact-reference validation for structural IR v2."""

# pyright: reportPrivateUsage=false
from __future__ import annotations

from collections.abc import Mapping, Sequence

from codology.model._structural_ir_types import (
    CompositionDefinition,
    EnumFieldType,
    FieldType,
    InlineValueType,
    InterfaceDefinition,
    ObjectTypeDefinition,
    StructuralDefinition,
    StructuralField,
    StructuralKey,
    StructuralModule,
    StructuralReference,
    Visibility,
    _fail,
    _ParsedModule,
    _PendingEdge,
    _pointer,
)


def validate_graph(
    parsed_modules: Sequence[_ParsedModule],
    parsed_definitions: Sequence[tuple[StructuralDefinition, str]],
    pending_edges: Sequence[_PendingEdge],
) -> tuple[dict[StructuralKey, StructuralModule], dict[StructuralKey, StructuralDefinition]]:
    modules = _unique_modules(parsed_modules)
    definitions = _unique_definitions(parsed_definitions)
    exports = _validate_exports(parsed_modules, definitions)
    _validate_owners(parsed_definitions, modules)
    _validate_edges(pending_edges, definitions, exports)
    _validate_interface_conformance(parsed_definitions, definitions)
    _validate_compositions(parsed_definitions, definitions, pending_edges)
    return modules, definitions


def _unique_modules(parsed: Sequence[_ParsedModule]) -> dict[StructuralKey, StructuralModule]:
    result: dict[StructuralKey, StructuralModule] = {}
    identities: dict[str, StructuralModule] = {}
    for parsed_module in parsed:
        module = parsed_module.module
        prior = identities.get(module.identity)
        if prior is not None:
            _fail(
                "duplicate_identity",
                "a structural document may contain only one revision of each module identity.",
                path=_pointer(parsed_module.path, "identity"),
                identity=module.identity,
                version=module.version,
                expected=prior.version,
                actual=module.version,
            )
        identities[module.identity] = module
        result[module.key] = module
    return result


def _unique_definitions(
    parsed: Sequence[tuple[StructuralDefinition, str]],
) -> dict[StructuralKey, StructuralDefinition]:
    result: dict[StructuralKey, StructuralDefinition] = {}
    identities: dict[str, StructuralDefinition] = {}
    for definition, path in parsed:
        prior = identities.get(definition.identity)
        if prior is not None:
            _fail(
                "duplicate_identity",
                "a structural document may contain only one definition revision per identity.",
                path=_pointer(path, "identity"),
                identity=definition.identity,
                version=definition.version,
                kind=definition.kind,
                owner=definition.owner,
                expected=f"unique identity (existing version {prior.version!r})",
                actual=definition.version,
            )
        identities[definition.identity] = definition
        result[definition.key] = definition
    return result


def _validate_exports(
    parsed_modules: Sequence[_ParsedModule],
    definitions: Mapping[StructuralKey, StructuralDefinition],
) -> dict[StructuralKey, frozenset[StructuralReference]]:
    exports: dict[StructuralKey, frozenset[StructuralReference]] = {}
    for parsed_module in parsed_modules:
        module = parsed_module.module
        module_exports: set[StructuralReference] = set()
        for reference in module.exports:
            target = definitions.get(reference.key)
            path = parsed_module.export_paths[reference]
            if target is None:
                _fail(
                    "missing_target",
                    "module export does not resolve to a definition in the document.",
                    path=path,
                    identity=reference.identity,
                    version=reference.version,
                    kind=reference.kind,
                    owner=module.key,
                    expected=reference.kind,
                    actual="missing definition",
                )
            if target.kind != reference.kind:
                _fail(
                    "wrong_kind",
                    "module export kind does not match its exact target definition.",
                    path=_pointer(path, "kind"),
                    identity=reference.identity,
                    version=reference.version,
                    kind=target.kind,
                    owner=module.key,
                    expected=reference.kind,
                    actual=target.kind,
                )
            if target.owner != module.key:
                _fail(
                    "invalid_document",
                    "a module can export only definitions it owns.",
                    path=path,
                    identity=reference.identity,
                    version=reference.version,
                    kind=target.kind,
                    owner=target.owner,
                    expected=module.key,
                    actual=target.owner,
                )
            module_exports.add(reference)
        exports[module.key] = frozenset(module_exports)
    return exports


def _validate_owners(
    parsed: Sequence[tuple[StructuralDefinition, str]],
    modules: Mapping[StructuralKey, StructuralModule],
) -> None:
    for definition, path in parsed:
        if definition.owner not in modules:
            _fail(
                "missing_target",
                "definition owner does not resolve to an exact module revision in the document.",
                path=_pointer(_pointer(path, "owner"), "version"),
                identity=definition.owner.identity,
                version=definition.owner.version,
                kind=definition.kind,
                owner=definition.owner,
                expected="module revision in document",
                actual="missing module",
            )


def _validate_edges(
    pending: Sequence[_PendingEdge],
    definitions: Mapping[StructuralKey, StructuralDefinition],
    exports: Mapping[StructuralKey, frozenset[StructuralReference]],
) -> None:
    for edge in pending:
        target = definitions.get(edge.target)
        if target is None:
            _fail(
                "missing_target",
                "structural dependency does not resolve to an exact definition revision.",
                path=edge.path,
                identity=edge.target.identity,
                version=edge.target.version,
                kind=edge.expected_kind,
                owner=edge.source_owner,
                expected=edge.expected_kind,
                actual="missing definition",
            )
        if target.kind != edge.expected_kind:
            _fail(
                "wrong_kind",
                "structural dependency resolves to a different definition kind.",
                path=edge.path,
                identity=edge.target.identity,
                version=edge.target.version,
                kind=target.kind,
                owner=target.owner,
                expected=edge.expected_kind,
                actual=target.kind,
            )
        target_ref = StructuralReference(target.kind, target.identity, target.version)
        is_exported = target_ref in exports[target.owner]
        if edge.source_owner != target.owner and not is_exported:
            _fail(
                "not_exported",
                "cross-module structural dependencies must target an exact owner export.",
                path=edge.path,
                identity=edge.target.identity,
                version=edge.target.version,
                kind=target.kind,
                owner=target.owner,
                expected="target in owner exports",
                actual="not exported",
            )
        if edge.visibility is not None:
            actual_visibility: Visibility = "exported" if is_exported else "internal"
            if edge.visibility != actual_visibility:
                _fail(
                    "invalid_document",
                    "Link visibility must agree with the target owner's export set.",
                    path=edge.visibility_path or edge.path,
                    identity=edge.target.identity,
                    version=edge.target.version,
                    kind=target.kind,
                    owner=target.owner,
                    expected=actual_visibility,
                    actual=edge.visibility,
                )


def _same_field_facts(left: StructuralField, right: StructuralField) -> bool:
    return (
        left.name == right.name
        and left.required == right.required
        and left.nullable == right.nullable
        and left.unit == right.unit
        and _same_field_type(left.type, right.type)
    )


def _same_field_type(left: FieldType, right: FieldType) -> bool:
    if isinstance(left, EnumFieldType) and isinstance(right, EnumFieldType):
        return left.open == right.open and set(left.members) == set(right.members)
    if isinstance(left, InlineValueType) and isinstance(right, InlineValueType):
        return len(left.fields) == len(right.fields) and all(
            _same_field_facts(left_field, right_field)
            for left_field, right_field in zip(left.fields, right.fields, strict=True)
        )
    return left == right


def _validate_interface_conformance(
    parsed: Sequence[tuple[StructuralDefinition, str]],
    definitions: Mapping[StructuralKey, StructuralDefinition],
) -> None:
    for definition, definition_path in parsed:
        if not isinstance(definition, ObjectTypeDefinition):
            continue
        object_fields = {item.name: item for item in definition.fields}
        object_links = {item.name: item for item in definition.links}
        for interface_key in definition.implements:
            interface = definitions[interface_key]
            assert isinstance(interface, InterfaceDefinition)
            for expected in interface.fields:
                link = object_links.get(expected.name)
                if link is not None:
                    _fail(
                        "invalid_document",
                        "an implemented Interface field conflicts with an ObjectType Link.",
                        path=link._path,
                        identity=definition.identity,
                        version=definition.version,
                        kind="ObjectType",
                        owner=definition.owner,
                        expected="field declaration",
                        actual="Link",
                    )
                actual = object_fields.get(expected.name)
                if actual is None:
                    _fail(
                        "invalid_document",
                        "an ObjectType implementing an Interface must declare each contract field.",
                        path=_pointer(definition_path, "fields"),
                        identity=definition.identity,
                        version=definition.version,
                        kind="ObjectType",
                        owner=definition.owner,
                        expected=expected.name,
                        actual="missing field",
                    )
                expected_facts = (
                    expected.type,
                    expected.required,
                    expected.nullable,
                    expected.unit,
                )
                actual_facts = (actual.type, actual.required, actual.nullable, actual.unit)
                if (
                    not _same_field_type(actual.type, expected.type)
                    or actual.required != expected.required
                    or actual.nullable != expected.nullable
                    or actual.unit != expected.unit
                ):
                    _fail(
                        "invalid_document",
                        "implemented Interface field type, requiredness, nullability, "
                        "and unit must match exactly.",
                        path=actual._path,
                        identity=definition.identity,
                        version=definition.version,
                        kind="ObjectType",
                        owner=definition.owner,
                        expected=expected_facts,
                        actual=actual_facts,
                    )


def _validate_compositions(
    parsed: Sequence[tuple[StructuralDefinition, str]],
    definitions: Mapping[StructuralKey, StructuralDefinition],
    pending: Sequence[_PendingEdge],
) -> None:
    for definition, path in parsed:
        if not isinstance(definition, CompositionDefinition):
            continue
        if not definition.members:
            _fail(
                "invalid_document",
                "a composition must declare a non-empty explicit member set.",
                path=_pointer(path, "members"),
                identity=definition.identity,
                version=definition.version,
                kind="Composition",
                owner=definition.owner,
                expected="one or more ObjectType members",
                actual="empty set",
            )
        for member_key in definition.members:
            member = definitions[member_key]
            assert isinstance(member, ObjectTypeDefinition)
            if definition.contract in member.implements:
                continue
            member_edge = next(
                (
                    edge
                    for edge in pending
                    if edge.source_identity == definition.identity
                    and edge.source_version == definition.version
                    and edge.target == member_key
                    and edge.expected_kind == "ObjectType"
                ),
                None,
            )
            _fail(
                "invalid_document",
                "a composition member must explicitly implement its exact pinned "
                "Interface contract.",
                path=(
                    member_edge.path
                    if member_edge is not None
                    else _pointer(_pointer(path, "members"), 0)
                ),
                identity=member.identity,
                version=member.version,
                kind="ObjectType",
                owner=member.owner,
                expected=f"implements {definition.contract.identity}@{definition.contract.version}",
                actual=member.implements,
            )
