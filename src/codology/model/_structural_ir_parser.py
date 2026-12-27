"""Strict JSON and record decoding for structural IR v2."""

# pyright: reportPrivateUsage=false
from __future__ import annotations

import json
import re
from types import MappingProxyType
from typing import Final, cast, overload

from codology.model._structural_ir_graph import validate_graph
from codology.model._structural_ir_json import (
    _decode_constant,
    _first_excess_json_container,
    _json_object,
    _validate_json_tree,
)
from codology.model._structural_ir_types import (
    IR_FORMAT_V2,
    CompositionDefinition,
    FieldType,
    InlineValueType,
    InterfaceDefinition,
    ObjectTypeDefinition,
    ScalarFieldType,
    ScalarName,
    StructuralDefinition,
    StructuralField,
    StructuralIrDocument,
    StructuralIrError,
    StructuralKey,
    StructuralKind,
    StructuralLink,
    StructuralModule,
    StructuralReference,
    ValueDefinition,
    ValueReferenceType,
    _array,
    _boolean,
    _fail,
    _object,
    _optional_bool,
    _ParsedModule,
    _PendingEdge,
    _pointer,
    _text,
)

_SUPPORTED_KINDS: Final = frozenset({"ObjectType", "Value", "Interface", "Composition"})
_SCALAR_NAMES: Final = frozenset({"bool", "bytes", "float", "int", "str"})
_EXTENSION_KEY: Final = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+/[0-9]+$"
)
_MAX_INLINE_VALUE_DEPTH: Final = 128


@overload
def read_structural_ir(payload: str) -> StructuralIrDocument: ...


@overload
def read_structural_ir(payload: bytes) -> StructuralIrDocument: ...


def read_structural_ir(payload: object) -> StructuralIrDocument:
    """Decode strict structural IR `/2` and validate every exact graph edge.

    Whitespace and JSON property ordering are not significant. Definition,
    module, field, link, export, implements, and composition-member arrays are
    sets; duplicate semantic keys are rejected. InlineValue nesting is bounded
    so excessive depth is rejected with a contextual diagnostic rather than a
    Python recursion error. No queryable document is returned until all owners,
    dependencies, kinds, and visibility are valid.
    """
    if isinstance(payload, bytes):
        try:
            source = payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise StructuralIrError(
                "invalid_json", "document bytes must be valid UTF-8.", path=""
            ) from exc
    elif isinstance(payload, str):
        source = payload
    else:
        raise TypeError("read_structural_ir() expects str or UTF-8 bytes.")

    try:
        decoded: object = json.loads(
            source,
            object_pairs_hook=_json_object,
            parse_constant=_decode_constant,
        )
    except StructuralIrError:
        raise
    except RecursionError as exc:
        excess = _first_excess_json_container(source)
        if excess is None:
            raise StructuralIrError("invalid_json", "document is not valid JSON.", path="") from exc
        path, depth = excess
        raise StructuralIrError(
            "invalid_json",
            "JSON nesting exceeds the supported depth",
            path=path,
            expected="at most 1024 JSON container levels",
            actual=str(depth),
        ) from exc
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        raise StructuralIrError("invalid_json", "document is not valid JSON.", path="") from exc
    _validate_json_tree(decoded)
    if not isinstance(decoded, dict):
        _fail(
            "invalid_document",
            "the document root must be a JSON object.",
            path="",
            expected="object",
            actual=type(decoded).__name__,
        )
    root = cast(dict[str, object], decoded)
    root_fields = _object(
        root,
        path="",
        required=frozenset(
            {"irFormat", "modules", "objectTypes", "values", "interfaces", "compositions"}
        ),
        optional=frozenset({"extensions"}),
    )
    ir_format = root_fields["irFormat"]
    if not isinstance(ir_format, str):
        _fail(
            "invalid_document",
            "irFormat must be a string.",
            path="/irFormat",
            expected=IR_FORMAT_V2,
            actual=ir_format,
        )
    if ir_format != IR_FORMAT_V2:
        _fail(
            "unsupported_ir_format",
            "the reader accepts only the exact structural IR v2 profile.",
            path="/irFormat",
            expected=IR_FORMAT_V2,
            actual=ir_format,
        )
    if "extensions" in root_fields:
        _parse_extensions(root_fields["extensions"])

    pending_edges: list[_PendingEdge] = []
    parsed_modules = _parse_modules(root_fields["modules"])
    parsed_objects = _parse_object_types(root_fields["objectTypes"], pending_edges)
    parsed_values = _parse_values(root_fields["values"], pending_edges)
    parsed_interfaces = _parse_interfaces(root_fields["interfaces"], pending_edges)
    parsed_compositions = _parse_compositions(root_fields["compositions"], pending_edges)
    parsed_definitions: list[tuple[StructuralDefinition, str]] = [
        *parsed_objects,
        *parsed_values,
        *parsed_interfaces,
        *parsed_compositions,
    ]
    modules, definitions = validate_graph(parsed_modules, parsed_definitions, pending_edges)
    return StructuralIrDocument(
        modules=tuple(sorted(modules.values(), key=lambda item: item.key)),
        object_types=tuple(sorted((item for item, _ in parsed_objects), key=lambda item: item.key)),
        values=tuple(sorted((item for item, _ in parsed_values), key=lambda item: item.key)),
        interfaces=tuple(
            sorted((item for item, _ in parsed_interfaces), key=lambda item: item.key)
        ),
        compositions=tuple(
            sorted((item for item, _ in parsed_compositions), key=lambda item: item.key)
        ),
        _definitions=MappingProxyType(definitions),
        _modules=MappingProxyType(modules),
    )


def _parse_extensions(raw: object) -> None:
    if not isinstance(raw, dict):
        _fail(
            "invalid_document",
            "extensions must be an object when present.",
            path="/extensions",
            expected="object",
            actual=type(raw).__name__,
        )
    for key in cast(dict[str, object], raw):
        if _EXTENSION_KEY.fullmatch(key) is None:
            _fail(
                "invalid_document",
                "extension keys must be reverse-DNS namespaces followed by a version.",
                path=_pointer("/extensions", key),
                expected="reverse-DNS namespace/version",
                actual=key,
            )


def _parse_modules(raw: object) -> list[_ParsedModule]:
    entries = _array(raw, "/modules")
    result: list[_ParsedModule] = []
    for index, value in enumerate(entries):
        path = _pointer("/modules", index)
        item = _object(
            value,
            path=path,
            required=frozenset({"identity", "version", "exports"}),
        )
        identity = _text(item["identity"], _pointer(path, "identity"))
        version = _text(item["version"], _pointer(path, "version"))
        exports_raw = _array(item["exports"], _pointer(path, "exports"))
        exports: list[StructuralReference] = []
        export_paths: dict[StructuralReference, str] = {}
        for export_index, export_raw in enumerate(exports_raw):
            export_path = _pointer(_pointer(path, "exports"), export_index)
            reference = _reference(export_raw, export_path)
            if reference in export_paths:
                _fail(
                    "invalid_document",
                    "module export sets must not contain duplicate references.",
                    path=export_path,
                    identity=reference.identity,
                    version=reference.version,
                    kind=reference.kind,
                )
            exports.append(reference)
            export_paths[reference] = export_path
        result.append(
            _ParsedModule(
                StructuralModule(identity, version, tuple(sorted(exports))),
                path,
                MappingProxyType(export_paths),
            )
        )
    return result


def _parse_object_types(
    raw: object, pending: list[_PendingEdge]
) -> list[tuple[ObjectTypeDefinition, str]]:
    entries = _array(raw, "/objectTypes")
    result: list[tuple[ObjectTypeDefinition, str]] = []
    for index, value in enumerate(entries):
        path = _pointer("/objectTypes", index)
        item = _object(
            value,
            path=path,
            required=frozenset(
                {"identity", "version", "kind", "owner", "fields", "links", "implements"}
            ),
            optional=frozenset({"keyType"}),
        )
        identity, version = _definition_identity(item, path, "ObjectType")
        owner = _key(item["owner"], _pointer(path, "owner"), identity, version)
        key_type = (
            _text(item["keyType"], _pointer(path, "keyType"), identity, version)
            if "keyType" in item
            else None
        )
        fields = _parse_fields(
            item["fields"], _pointer(path, "fields"), identity, version, owner, pending
        )
        links_raw = _array(item["links"], _pointer(path, "links"))
        links: list[StructuralLink] = []
        link_names: set[str] = set()
        for link_index, link_raw in enumerate(links_raw):
            link_path = _pointer(_pointer(path, "links"), link_index)
            link = _parse_link(link_raw, link_path, identity, version, owner, pending)
            if link.name in link_names:
                _fail(
                    "invalid_document",
                    "Link names must be unique within an ObjectType.",
                    path=_pointer(link_path, "name"),
                    identity=identity,
                    version=version,
                    kind="ObjectType",
                    owner=owner,
                    expected="unique Link name",
                    actual=link.name,
                )
            link_names.add(link.name)
            links.append(link)
        implements = _parse_key_set(
            item["implements"],
            _pointer(path, "implements"),
            identity,
            version,
            expected_kind="Interface",
            source_owner=owner,
            pending=pending,
        )
        result.append(
            (
                ObjectTypeDefinition(
                    identity,
                    version,
                    owner,
                    fields,
                    tuple(sorted(links, key=lambda link: link.name)),
                    implements,
                    key_type,
                ),
                path,
            )
        )
    return result


def _parse_values(raw: object, pending: list[_PendingEdge]) -> list[tuple[ValueDefinition, str]]:
    entries = _array(raw, "/values")
    result: list[tuple[ValueDefinition, str]] = []
    for index, value in enumerate(entries):
        path = _pointer("/values", index)
        item = _object(
            value,
            path=path,
            required=frozenset({"identity", "version", "kind", "owner", "fields"}),
        )
        identity, version = _definition_identity(item, path, "Value")
        owner = _key(item["owner"], _pointer(path, "owner"), identity, version)
        fields = _parse_fields(
            item["fields"], _pointer(path, "fields"), identity, version, owner, pending
        )
        result.append((ValueDefinition(identity, version, owner, fields), path))
    return result


def _parse_interfaces(
    raw: object, pending: list[_PendingEdge]
) -> list[tuple[InterfaceDefinition, str]]:
    entries = _array(raw, "/interfaces")
    result: list[tuple[InterfaceDefinition, str]] = []
    for index, value in enumerate(entries):
        path = _pointer("/interfaces", index)
        item = _object(
            value,
            path=path,
            required=frozenset({"identity", "version", "kind", "owner", "fields"}),
        )
        identity, version = _definition_identity(item, path, "Interface")
        owner = _key(item["owner"], _pointer(path, "owner"), identity, version)
        fields = _parse_fields(
            item["fields"], _pointer(path, "fields"), identity, version, owner, pending
        )
        result.append((InterfaceDefinition(identity, version, owner, fields), path))
    return result


def _parse_compositions(
    raw: object, pending: list[_PendingEdge]
) -> list[tuple[CompositionDefinition, str]]:
    entries = _array(raw, "/compositions")
    result: list[tuple[CompositionDefinition, str]] = []
    for index, value in enumerate(entries):
        path = _pointer("/compositions", index)
        item = _object(
            value,
            path=path,
            required=frozenset({"identity", "version", "kind", "owner", "contract", "members"}),
        )
        identity, version = _definition_identity(item, path, "Composition")
        owner = _key(item["owner"], _pointer(path, "owner"), identity, version)
        contract_path = _pointer(path, "contract")
        contract = _key(item["contract"], contract_path, identity, version)
        pending.append(
            _PendingEdge(
                contract,
                "Interface",
                owner,
                _pointer(contract_path, "version"),
                identity,
                version,
            )
        )
        members = _parse_key_set(
            item["members"],
            _pointer(path, "members"),
            identity,
            version,
            expected_kind="ObjectType",
            source_owner=owner,
            pending=pending,
        )
        result.append((CompositionDefinition(identity, version, owner, contract, members), path))
    return result


def _parse_fields(
    raw: object,
    path: str,
    identity: str,
    version: str,
    owner: StructuralKey,
    pending: list[_PendingEdge],
    inline_depth: int = 0,
) -> tuple[StructuralField, ...]:
    entries = _array(raw, path, identity, version)
    fields: list[StructuralField] = []
    names: set[str] = set()
    for index, value in enumerate(entries):
        item_path = _pointer(path, index)
        item = _object(
            value,
            path=item_path,
            required=frozenset({"name", "type"}),
            optional=frozenset({"required", "nullable", "unit"}),
            identity=identity,
            version=version,
        )
        name = _text(item["name"], _pointer(item_path, "name"), identity, version)
        if name in names:
            _fail(
                "invalid_document",
                "field names must be unique within their definition.",
                path=_pointer(item_path, "name"),
                identity=identity,
                version=version,
                expected="unique field name",
                actual=name,
            )
        names.add(name)
        field_type = _field_type(
            item["type"],
            _pointer(item_path, "type"),
            identity,
            version,
            owner,
            pending,
            inline_depth,
        )
        required = _optional_bool(item, "required", item_path, identity, version)
        nullable = _optional_bool(item, "nullable", item_path, identity, version)
        unit = (
            _text(item["unit"], _pointer(item_path, "unit"), identity, version)
            if "unit" in item
            else None
        )
        fields.append(StructuralField(name, field_type, required, nullable, unit, item_path))
    return tuple(sorted(fields, key=lambda field_item: field_item.name))


def _field_type(
    raw: object,
    path: str,
    identity: str,
    version: str,
    owner: StructuralKey,
    pending: list[_PendingEdge],
    inline_depth: int,
) -> FieldType:
    if not isinstance(raw, dict):
        _fail(
            "invalid_document",
            "field type must be an object.",
            path=path,
            identity=identity,
            version=version,
            expected="object",
            actual=type(raw).__name__,
        )
    value = cast(dict[str, object], raw)
    raw_kind = value.get("kind")
    if not isinstance(raw_kind, str):
        _fail(
            "invalid_document",
            "field type requires a string kind discriminator.",
            path=_pointer(path, "kind"),
            identity=identity,
            version=version,
            expected=("scalar", "valueRef", "inlineValue"),
            actual=raw_kind,
        )
    if raw_kind == "scalar":
        item = _object(
            value,
            path=path,
            required=frozenset({"kind", "name"}),
            identity=identity,
            version=version,
        )
        name = _text(item["name"], _pointer(path, "name"), identity, version)
        if name not in _SCALAR_NAMES:
            _fail(
                "unsupported_fact",
                "the field scalar has no faithful representation in structural IR v2.",
                path=_pointer(path, "name"),
                identity=identity,
                version=version,
                expected=tuple(sorted(_SCALAR_NAMES)),
                actual=name,
            )
        return ScalarFieldType(cast(ScalarName, name))
    if raw_kind == "valueRef":
        item = _object(
            value,
            path=path,
            required=frozenset({"kind", "target"}),
            identity=identity,
            version=version,
        )
        target_path = _pointer(path, "target")
        target = _key(item["target"], target_path, identity, version)
        pending.append(
            _PendingEdge(
                target,
                "Value",
                owner,
                _pointer(target_path, "version"),
                identity,
                version,
            )
        )
        return ValueReferenceType(target)
    if raw_kind == "inlineValue":
        if inline_depth >= _MAX_INLINE_VALUE_DEPTH:
            _fail(
                "invalid_document",
                "inlineValue nesting exceeds the reader's safety limit.",
                path=path,
                identity=identity,
                version=version,
                expected=f"at most {_MAX_INLINE_VALUE_DEPTH} inlineValue levels",
                actual=inline_depth + 1,
            )
        item = _object(
            value,
            path=path,
            required=frozenset({"kind", "fields"}),
            identity=identity,
            version=version,
        )
        return InlineValueType(
            _parse_fields(
                item["fields"],
                _pointer(path, "fields"),
                identity,
                version,
                owner,
                pending,
                inline_depth + 1,
            )
        )
    _fail(
        "invalid_document",
        "field type kind is not defined by structural IR v2.",
        path=_pointer(path, "kind"),
        identity=identity,
        version=version,
        expected=("scalar", "valueRef", "inlineValue"),
        actual=raw_kind,
    )


def _parse_link(
    raw: object,
    path: str,
    identity: str,
    version: str,
    owner: StructuralKey,
    pending: list[_PendingEdge],
) -> StructuralLink:
    item = _object(
        raw,
        path=path,
        required=frozenset(
            {"name", "target", "cardinality", "required", "navigable", "visibility"}
        ),
        identity=identity,
        version=version,
    )
    name = _text(item["name"], _pointer(path, "name"), identity, version)
    target_path = _pointer(path, "target")
    target = _reference(
        item["target"],
        target_path,
        identity=identity,
        version=version,
        expected_kind="ObjectType",
    )
    cardinality_raw = _text(item["cardinality"], _pointer(path, "cardinality"), identity, version)
    if cardinality_raw not in ("one", "many"):
        _fail(
            "invalid_document",
            "Link cardinality must be one or many.",
            path=_pointer(path, "cardinality"),
            identity=identity,
            version=version,
            kind="ObjectType",
            owner=owner,
            expected=("one", "many"),
            actual=cardinality_raw,
        )
    required = _boolean(item["required"], _pointer(path, "required"), identity, version)
    navigable = _boolean(item["navigable"], _pointer(path, "navigable"), identity, version)
    visibility_raw = _text(item["visibility"], _pointer(path, "visibility"), identity, version)
    if visibility_raw not in ("exported", "internal"):
        _fail(
            "invalid_document",
            "Link visibility must be exported or internal.",
            path=_pointer(path, "visibility"),
            identity=identity,
            version=version,
            kind="ObjectType",
            owner=owner,
            expected=("exported", "internal"),
            actual=visibility_raw,
        )
    pending.append(
        _PendingEdge(
            target.key,
            "ObjectType",
            owner,
            _pointer(target_path, "version"),
            identity,
            version,
            visibility_raw,
            _pointer(path, "visibility"),
        )
    )
    return StructuralLink(
        name,
        target,
        cardinality_raw,
        required,
        navigable,
        visibility_raw,
        path,
    )


def _parse_key_set(
    raw: object,
    path: str,
    identity: str,
    version: str,
    *,
    expected_kind: StructuralKind,
    source_owner: StructuralKey,
    pending: list[_PendingEdge],
) -> tuple[StructuralKey, ...]:
    entries = _array(raw, path, identity, version)
    result: list[StructuralKey] = []
    seen: set[StructuralKey] = set()
    for index, value in enumerate(entries):
        item_path = _pointer(path, index)
        target = _key(value, item_path, identity, version)
        if target in seen:
            _fail(
                "invalid_document",
                "reference sets must not contain duplicate identity/version pairs.",
                path=item_path,
                identity=target.identity,
                version=target.version,
                expected="unique reference",
                actual=target,
            )
        seen.add(target)
        pending.append(
            _PendingEdge(
                target,
                expected_kind,
                source_owner,
                _pointer(item_path, "version"),
                identity,
                version,
            )
        )
        result.append(target)
    return tuple(sorted(result))


def _definition_identity(
    item: dict[str, object], path: str, expected_kind: StructuralKind
) -> tuple[str, str]:
    identity = _text(item["identity"], _pointer(path, "identity"))
    version = _text(item["version"], _pointer(path, "version"), identity)
    kind_raw = item["kind"]
    if not isinstance(kind_raw, str) or kind_raw != expected_kind:
        _fail(
            "wrong_kind",
            "definition kind does not match its structural collection.",
            path=_pointer(path, "kind"),
            identity=identity,
            version=version,
            kind=kind_raw if isinstance(kind_raw, str) else None,
            expected=expected_kind,
            actual=kind_raw,
        )
    return identity, version


def _reference(
    raw: object,
    path: str,
    *,
    identity: str | None = None,
    version: str | None = None,
    expected_kind: StructuralKind | None = None,
) -> StructuralReference:
    item = _object(
        raw,
        path=path,
        required=frozenset({"kind", "identity", "version"}),
        identity=identity,
        version=version,
    )
    actual_kind = item["kind"]
    if not isinstance(actual_kind, str) or actual_kind not in _SUPPORTED_KINDS:
        _fail(
            "invalid_document",
            "reference kind is not a structural IR v2 definition kind.",
            path=_pointer(path, "kind"),
            identity=identity,
            version=version,
            expected=tuple(sorted(_SUPPORTED_KINDS)),
            actual=actual_kind,
        )
    if expected_kind is not None and actual_kind != expected_kind:
        _fail(
            "wrong_kind",
            "reference kind is not permitted for this edge.",
            path=_pointer(path, "kind"),
            identity=identity,
            version=version,
            kind=actual_kind,
            expected=expected_kind,
            actual=actual_kind,
        )
    target_identity = _text(item["identity"], _pointer(path, "identity"), identity, version)
    target_version = _text(item["version"], _pointer(path, "version"), identity, version)
    return StructuralReference(cast(StructuralKind, actual_kind), target_identity, target_version)


def _key(
    raw: object, path: str, identity: str | None = None, version: str | None = None
) -> StructuralKey:
    item = _object(
        raw,
        path=path,
        required=frozenset({"identity", "version"}),
        identity=identity,
        version=version,
    )
    return StructuralKey(
        _text(item["identity"], _pointer(path, "identity"), identity, version),
        _text(item["version"], _pointer(path, "version"), identity, version),
    )
