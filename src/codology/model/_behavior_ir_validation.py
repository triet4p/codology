"""Shared fail-closed validation for behavior IR records and graph edges."""

# pyright: reportPrivateUsage=false
from __future__ import annotations

from collections.abc import Mapping
from typing import NoReturn, cast

from codology.model._behavior_ir_types import (
    ActionDefinition,
    BehaviorDefinition,
    BehaviorKind,
    BehaviorReference,
    BehaviorReferenceType,
    BehaviorScalarType,
    BehaviorTypeDescriptor,
    EffectDefinition,
    FunctionDefinition,
)
from codology.model._structural_ir_types import (
    FieldType,
    InlineValueType,
    ObjectTypeDefinition,
    ScalarFieldType,
    ScalarName,
    StructuralField,
    StructuralIrDocument,
    StructuralKey,
    StructuralReference,
    ValueDefinition,
    ValueReferenceType,
    _fail,
    _pointer,
)

_EXTENSION = "org.codology.behavior/1"


def validate_catalog(
    structural: StructuralIrDocument,
    exports: tuple[BehaviorReference, ...],
    functions: tuple[FunctionDefinition, ...],
    actions: tuple[ActionDefinition, ...],
    effects: tuple[EffectDefinition, ...],
    records: Mapping[BehaviorReference, BehaviorDefinition],
) -> None:
    export_set = set(exports)
    for record in (*functions, *actions, *effects):
        if record.key not in export_set:
            _fail(
                "behavior_export_mismatch",
                "every behavior definition must appear in behaviorExports.",
                path=record._path,
                identity=record.identity,
                version=record.version,
                kind=record.kind,
                owner=record.owner,
                expected="exact behaviorExports member",
                actual="missing",
            )
        if structural.module(record.owner.identity, record.owner.version) is None:
            _fail(
                "missing_behavior_owner",
                "behavior owner must be an exact module revision in the structural document.",
                path=_pointer(record._path, "owner"),
                identity=record.identity,
                version=record.version,
                kind=record.kind,
                owner=record.owner,
                expected="existing module revision",
                actual=record.owner,
            )
    for ref in exports:
        if ref not in records:
            _fail(
                "missing_behavior_definition",
                "every behaviorExports member must have exactly one behavior record.",
                path=f"/extensions/{_EXTENSION}/behaviorExports",
                kind=ref.kind,
                identity=ref.identity,
                version=ref.version,
                expected="exact behavior definition",
                actual="missing",
            )

    def validate_structural(
        ref: StructuralReference, owner: StructuralKey, path: str, source: BehaviorDefinition
    ) -> None:
        validate_structural_reference(ref, owner, structural, path, source)

    def validate_behavior(
        ref: BehaviorReference, owner: StructuralKey, path: str, source: BehaviorDefinition
    ) -> None:
        target = records.get(ref)
        if target is None:
            same_revision = next(
                (
                    item
                    for item in records
                    if item.identity == ref.identity and item.version == ref.version
                ),
                None,
            )
            if same_revision is not None:
                _fail(
                    "wrong_behavior_reference_kind",
                    "behavior edge target kind does not match the exact definition.",
                    path=path,
                    identity=source.identity,
                    version=source.version,
                    kind=source.kind,
                    owner=owner,
                    expected=ref.kind,
                    actual=same_revision.kind,
                )
            _fail(
                "missing_behavior_reference",
                "behavior edge must target an exact behavior definition revision.",
                path=path,
                identity=source.identity,
                version=source.version,
                kind=source.kind,
                owner=owner,
                expected=ref,
                actual="missing exact target",
            )
        if target.owner != owner and ref not in export_set:
            _fail(
                "behavior_target_not_exported",
                "cross-module behavior targets must be listed in behaviorExports.",
                path=path,
                identity=source.identity,
                version=source.version,
                kind=source.kind,
                owner=owner,
                expected="exported behavior target",
                actual=ref,
            )

    for record in functions:
        for index, param in enumerate(record.params):
            path = _pointer(_pointer(record._path, "params"), index) + "/type"
            validate_descriptor(param.type, structural, record.owner, path, record)
        validate_descriptor(
            record.result, structural, record.owner, _pointer(record._path, "result"), record
        )
        for ref in record.reads:
            validate_structural(ref, record.owner, _pointer(record._path, "reads"), record)
        for ref in record.calls:
            validate_behavior(ref, record.owner, _pointer(record._path, "calls"), record)
        if record.dependency is not None:
            validate_structural(
                record.dependency, record.owner, _pointer(record._path, "dependency"), record
            )
    for record in actions:
        for index, param in enumerate(record.params):
            path = _pointer(_pointer(record._path, "params"), index) + "/type"
            validate_descriptor(param.type, structural, record.owner, path, record)
        for field_name, refs in (("reads", record.reads), ("writes", record.writes)):
            for ref in refs:
                validate_structural(ref, record.owner, _pointer(record._path, field_name), record)
        for ref in record.calls:
            validate_behavior(ref, record.owner, _pointer(record._path, "calls"), record)
        for ref in record.effects:
            validate_behavior(ref, record.owner, _pointer(record._path, "effects"), record)
    for record in effects:
        validate_structural(record.payload, record.owner, _pointer(record._path, "payload"), record)
        payload = structural.value(record.payload.identity, record.payload.version)
        if payload is None:
            continue
        fields = {item.name for item in payload.fields}
        for index, name in enumerate(record.dedup_key):
            if name not in fields:
                _fail(
                    "invalid_dedup_key",
                    "dedupKey entries must name direct fields of the exact payload Value.",
                    path=_pointer(_pointer(record._path, "dedupKey"), index),
                    identity=record.identity,
                    version=record.version,
                    kind="Effect",
                    owner=record.owner,
                    expected=tuple(sorted(fields)),
                    actual=name,
                )


def validate_descriptor(
    descriptor: BehaviorTypeDescriptor,
    structural: StructuralIrDocument,
    owner: StructuralKey,
    path: str,
    source: BehaviorDefinition | None = None,
) -> None:
    if isinstance(descriptor, BehaviorReferenceType):
        validate_structural_reference(
            descriptor.target,
            owner,
            structural,
            _pointer(path, "target"),
            source,
        )


def validate_structural_reference(
    ref: StructuralReference,
    owner: StructuralKey,
    structural: StructuralIrDocument,
    path: str,
    source: BehaviorDefinition | None = None,
) -> None:
    definition = structural.lookup(ref.identity, ref.version)
    source_identity = None if source is None else source.identity
    source_version = None if source is None else source.version
    source_kind = None if source is None else source.kind
    if definition is None:
        _fail(
            "missing_structural_reference",
            "behavior edge must target an exact structural definition revision.",
            path=path,
            identity=source_identity,
            version=source_version,
            kind=source_kind,
            owner=owner,
            expected=ref,
            actual="missing exact target",
        )
    if definition.kind != ref.kind:
        _fail(
            "wrong_structural_reference_kind",
            "behavior edge target kind does not match the exact definition.",
            path=path,
            identity=source_identity,
            version=source_version,
            kind=source_kind,
            owner=owner,
            expected=ref.kind,
            actual=definition.kind,
        )
    target_owner = definition.owner
    if target_owner != owner:
        module = structural.module(target_owner.identity, target_owner.version)
        if module is None or ref not in module.exports:
            _fail(
                "structural_target_not_exported",
                "cross-module structural targets must be exported by their owner module.",
                path=path,
                identity=source_identity,
                version=source_version,
                kind=source_kind,
                owner=owner,
                expected="exported exact structural target",
                actual=ref,
            )


def record_header(
    record: Mapping[str, object], path: str, expected_kind: BehaviorKind
) -> tuple[str, str, StructuralKey]:
    identity = string(record["identity"], _pointer(path, "identity"))
    version = string(record["version"], _pointer(path, "version"))
    actual_kind = record["kind"]
    if actual_kind != expected_kind:
        _fail(
            "invalid_behavior_kind",
            "the record discriminator does not match its definition array.",
            path=_pointer(path, "kind"),
            kind=expected_kind,
            identity=identity,
            version=version,
            expected=expected_kind,
            actual=actual_kind,
        )
    owner = _owner(record["owner"], _pointer(path, "owner"))
    return identity, version, owner


def _owner(raw: object, path: str) -> StructuralKey:
    item = object_record(
        raw,
        path=path,
        required=frozenset({"identity", "version"}),
        description="behavior owner",
    )
    return StructuralKey(
        string(item["identity"], _pointer(path, "identity")),
        string(item["version"], _pointer(path, "version")),
    )


def array(raw: object, path: str, description: str) -> list[object]:
    if not isinstance(raw, list):
        invalid(f"{description} must be an array.", path, "array", type(raw).__name__)
    return cast(list[object], raw)


def object_record(
    raw: object,
    *,
    path: str,
    required: frozenset[str],
    description: str,
    identity: str | None = None,
    version: str | None = None,
    kind: str | None = None,
    owner: StructuralKey | None = None,
) -> dict[str, object]:
    if not isinstance(raw, dict):
        _fail(
            "invalid_behavior_document",
            f"{description} must be an object.",
            path=path,
            identity=identity,
            version=version,
            kind=kind,
            owner=owner,
            expected="object",
            actual=type(raw).__name__,
        )
    item = cast(dict[str, object], raw)
    unknown = sorted(set(item).difference(required))
    if unknown:
        key = unknown[0]
        _fail(
            "unknown_behavior_field",
            f"unknown property in {description}.",
            path=_pointer(path, key),
            identity=identity,
            version=version,
            kind=kind,
            owner=owner,
            expected=tuple(sorted(required)),
            actual=key,
        )
    missing = sorted(required.difference(item))
    if missing:
        key = missing[0]
        _fail(
            "missing_behavior_field",
            f"required property is missing from {description}.",
            path=_pointer(path, key),
            identity=identity,
            version=version,
            kind=kind,
            owner=owner,
            expected="present property",
            actual="missing",
        )
    return item


def string(
    raw: object,
    path: str,
    identity: str | None = None,
    version: str | None = None,
    kind: str | None = None,
    owner: StructuralKey | None = None,
) -> str:
    if not isinstance(raw, str) or not raw.strip():
        _fail(
            "invalid_behavior_value",
            "behavior strings must be non-empty.",
            path=path,
            identity=identity,
            version=version,
            kind=kind,
            owner=owner,
            expected="non-empty string",
            actual=raw,
        )
    return raw


def string_sequence(raw: object, path: str) -> tuple[str, ...]:
    values = array(raw, path, "ordered string sequence")
    return tuple(string(value, _pointer(path, index)) for index, value in enumerate(values))


def boolean(
    raw: object,
    path: str,
    identity: str,
    version: str,
    owner: StructuralKey,
) -> bool:
    if not isinstance(raw, bool):
        invalid("selfApproval must be a boolean.", path, "boolean", raw, identity, version, owner)
    return raw


def invalid(
    message: str,
    path: str,
    expected: object,
    actual: object,
    identity: str | None = None,
    version: str | None = None,
    owner: StructuralKey | None = None,
) -> NoReturn:
    _fail(
        "invalid_behavior_value",
        message,
        path=path,
        identity=identity,
        version=version,
        kind="Action" if identity is not None else None,
        owner=owner,
        expected=expected,
        actual=actual,
    )


def resolve_parameter_scalar(
    descriptor: BehaviorTypeDescriptor,
    path_parts: tuple[str, ...],
    structural: StructuralIrDocument,
    path: str,
    identity: str,
    version: str,
    owner: StructuralKey,
) -> ScalarName:
    if isinstance(descriptor, BehaviorScalarType):
        if path_parts:
            invalid(
                "approval field path continues through a scalar.",
                _pointer(path, "path"),
                "empty path for scalar parameter",
                path_parts,
                identity,
                version,
                owner,
            )
        return descriptor.name
    current_fields = fields_for_behavior_type(descriptor, structural)
    for index, segment in enumerate(path_parts):
        if current_fields is None:
            invalid(
                "approval field path continues through a scalar.",
                _pointer(path, "path"),
                "structured field",
                segment,
                identity,
                version,
                owner,
            )
        found = next((field for field in current_fields if field.name == segment), None)
        if found is None:
            invalid(
                "approval field path names no declared field.",
                _pointer(path, "path"),
                tuple(field.name for field in current_fields),
                segment,
                identity,
                version,
                owner,
            )
        if index == len(path_parts) - 1:
            if isinstance(found.type, ScalarFieldType):
                return found.type.name
            invalid(
                "approval field path must resolve to a scalar.",
                _pointer(path, "path"),
                "scalar field",
                type(found.type).__name__,
                identity,
                version,
                owner,
            )
        current_fields = fields_for_field_type(found.type, structural)
    invalid(
        "approval field path must resolve to a scalar.",
        _pointer(path, "path"),
        "non-empty scalar field path",
        path_parts,
        identity,
        version,
        owner,
    )


def fields_for_behavior_type(
    descriptor: BehaviorReferenceType, structural: StructuralIrDocument
) -> tuple[StructuralField, ...] | None:
    definition = structural.lookup(descriptor.target.identity, descriptor.target.version)
    if descriptor.target.kind == "ObjectType" and isinstance(definition, ObjectTypeDefinition):
        return definition.fields
    if descriptor.target.kind == "Value" and isinstance(definition, ValueDefinition):
        return definition.fields
    return None


def fields_for_field_type(
    field_type: FieldType, structural: StructuralIrDocument
) -> tuple[StructuralField, ...] | None:
    if isinstance(field_type, InlineValueType):
        return field_type.fields
    if isinstance(field_type, ValueReferenceType):
        value = structural.value(field_type.target.identity, field_type.target.version)
        return None if value is None else value.fields
    return None
