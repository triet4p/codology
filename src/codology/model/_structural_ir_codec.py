# pyright: reportUnusedFunction=false
# pyright: reportPrivateUsage=false
"""Portable decode/encode codec for ``codology.wire.structural/1`` payloads.

``decode_payload(wire, definition, document)`` reads a JSON value (or JSON text,
which also detects duplicate object members) into a native Python record whose
declared fields are present as ``MISSING``, ``None``, or exact native values.
``encode_payload(record, definition, document)`` validates the same native
record against the exact descriptor and writes a JSON-safe wire envelope
containing only strings, booleans, numbers, arrays and objects.

Both directions reuse ``validate_scalar_payload`` for wire grammar and domain
rules; native encode converts to canonical wire form first so no rounding,
coercion, defaulting, or scale loss can happen on write. Diagnostics are
``StructuralIrError`` with a stable code, JSON Pointer path, and expected domain
description; they never include a whole payload.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final, cast

from codology.model._structural_ir_codec_containers import (
    _decode_collection,
    _decode_link,
    _encode_collection,
    _encode_link,
)
from codology.model._structural_ir_codec_json import _fail, _loads_unique
from codology.model._structural_ir_codec_scalars import (
    _decode_enum,
    _decode_scalar,
    _encode_enum,
    _encode_scalar,
)
from codology.model._structural_ir_codec_types import (
    MISSING,
    UNDEFINED,
    WIRE_FORMAT,
    CodecCollectionType,
    CodecDefinition,
    CodecEnumType,
    CodecField,
    CodecFieldType,
    CodecKeyShape,
    CodecValueType,
    _pointer,
    codec_definition_from_structural,
)
from codology.model._structural_ir_types import (
    ScalarFieldType,
    StructuralDefinition,
    StructuralIrDocument,
    StructuralKey,
)

_ENVELOPE_KEYS: Final = frozenset({"wireFormat", "identity", "version", "fields"})

type CodecModel = CodecDefinition | StructuralDefinition


def decode_payload(
    payload: object,
    definition: CodecModel,
    document: StructuralIrDocument | None = None,
    *,
    key_shapes: Mapping[StructuralKey, CodecKeyShape] | None = None,
) -> dict[str, object]:
    """Decode one exact structural wire payload into a typed native record."""
    codec_def = _resolve(definition, document, key_shapes)
    wire = _loads_unique(payload) if isinstance(payload, (str, bytes)) else payload
    envelope = _check_envelope(wire, codec_def)
    fields = cast(Mapping[str, object], envelope["fields"])
    return _decode_record(fields, codec_def.fields, "/fields")


def encode_payload(
    record: Mapping[str, object],
    definition: CodecModel,
    document: StructuralIrDocument | None = None,
    *,
    key_shapes: Mapping[StructuralKey, CodecKeyShape] | None = None,
) -> dict[str, object]:
    """Validate a native record and write an exact JSON-safe wire envelope."""
    codec_def = _resolve(definition, document, key_shapes)
    fields = _encode_record(record, codec_def.fields, "/fields")
    return {
        "wireFormat": WIRE_FORMAT,
        "identity": codec_def.identity,
        "version": codec_def.version,
        "fields": fields,
    }


def _resolve(
    definition: CodecModel,
    document: StructuralIrDocument | None,
    key_shapes: Mapping[StructuralKey, CodecKeyShape] | None,
) -> CodecDefinition:
    if isinstance(definition, CodecDefinition):
        return definition
    return codec_definition_from_structural(definition, document, key_shapes=key_shapes)


def _check_envelope(payload: object, definition: CodecDefinition) -> dict[str, object]:
    if not isinstance(payload, Mapping):
        _fail("invalid_value", "payload must be a JSON object", "", "object", payload)
    envelope = cast(Mapping[str, object], payload)
    _check_unknown(envelope, _ENVELOPE_KEYS, "")
    if envelope.get("wireFormat") != WIRE_FORMAT:
        _fail(
            "unsupported_wire_format",
            "payload requires the exact structural wire format",
            "/wireFormat",
            WIRE_FORMAT,
            envelope.get("wireFormat", "missing"),
        )
    if envelope.get("identity") != definition.identity:
        _fail(
            "wrong_definition",
            "payload identity does not match the exact definition",
            "/identity",
            definition.identity,
            envelope.get("identity", "missing"),
        )
    if envelope.get("version") != definition.version:
        _fail(
            "wrong_definition",
            "payload version does not match the exact definition",
            "/version",
            definition.version,
            envelope.get("version", "missing"),
        )
    fields = envelope.get("fields")
    if not isinstance(fields, Mapping):
        _fail("invalid_value", "fields must be a JSON object", "/fields", "object", fields)
    return dict(envelope)


def _check_unknown(
    mapping: Mapping[str, object], declared: frozenset[str] | set[str], path: str
) -> None:
    for key in sorted(set(mapping) - declared):
        _fail(
            "unknown_field",
            "undeclared property is rejected under the strict unknown-field policy",
            _pointer(path, key),
            "declared property",
            key,
        )


def _decode_record(
    wire: Mapping[str, object], fields: Sequence[CodecField], path: str
) -> dict[str, object]:
    _check_unknown(wire, {item.name for item in fields}, path)
    result: dict[str, object] = {}
    for field in fields:
        field_path = _pointer(path, field.name)
        if field.required is None or field.nullable is None:
            _fail(
                "unsupported_descriptor",
                "required and nullable facts must be declared explicitly",
                field_path,
                "explicit required and nullable booleans",
                "missing",
            )
        present = field.name in wire
        value = wire.get(field.name)
        if not present or value is MISSING or value is UNDEFINED:
            if present and value is UNDEFINED:
                _fail(
                    "undefined_not_json",
                    "undefined is not a JSON value",
                    field_path,
                    "JSON value",
                    "UNDEFINED",
                )
            if present:
                _fail(
                    "invalid_value",
                    "host sentinel is not a wire value",
                    field_path,
                    "JSON value",
                    "MISSING",
                )
            if field.required:
                _fail(
                    "missing_required",
                    "required field is absent",
                    field_path,
                    "present value",
                    "missing",
                )
            result[field.name] = MISSING
        elif value is None:
            if not field.nullable:
                _fail(
                    "null_not_allowed", "field is not nullable", field_path, "non-null value", None
                )
            result[field.name] = None
        else:
            result[field.name] = _decode_field_type(field.type, value, field_path)
    return result


def _encode_record(
    record: Mapping[str, object], fields: Sequence[CodecField], path: str
) -> dict[str, object]:
    _check_unknown(record, {item.name for item in fields}, path)
    result: dict[str, object] = {}
    for field in fields:
        field_path = _pointer(path, field.name)
        if field.required is None or field.nullable is None:
            _fail(
                "unsupported_descriptor",
                "required and nullable facts must be declared explicitly",
                field_path,
                "explicit required and nullable booleans",
                "missing",
            )
        present = field.name in record
        value = record.get(field.name)
        if not present or value is MISSING:
            if field.required:
                _fail(
                    "missing_required",
                    "required field is absent",
                    field_path,
                    "present value",
                    "missing",
                )
            continue
        if value is UNDEFINED:
            _fail(
                "undefined_not_json",
                "undefined is not a JSON value",
                field_path,
                "JSON value",
                "UNDEFINED",
            )
        if value is None:
            if not field.nullable:
                _fail(
                    "null_not_allowed", "field is not nullable", field_path, "non-null value", None
                )
            result[field.name] = None
        else:
            result[field.name] = _encode_field_type(field.type, value, field_path)
    return result


def _decode_field_type(field_type: CodecFieldType, wire: object, path: str) -> object:
    if isinstance(field_type, CodecEnumType):
        return _decode_enum(field_type, wire, path)
    if isinstance(field_type, ScalarFieldType):
        return _decode_scalar(field_type, wire, path)
    if isinstance(field_type, CodecValueType):
        if not isinstance(wire, Mapping):
            _fail("invalid_value", "nested Value must be a JSON object", path, "object", wire)
        return _decode_record(cast(Mapping[str, object], wire), field_type.fields, path)
    if isinstance(field_type, CodecCollectionType):
        return _decode_collection(field_type, wire, path)
    return _decode_link(field_type, wire, path)


def _encode_field_type(field_type: CodecFieldType, native: object, path: str) -> object:
    if isinstance(field_type, CodecEnumType):
        return _encode_enum(field_type, native, path)
    if isinstance(field_type, ScalarFieldType):
        return _encode_scalar(field_type, native, path)
    if isinstance(field_type, CodecValueType):
        if not isinstance(native, Mapping):
            _fail(
                "invalid_value",
                "nested Value must be a native mapping",
                path,
                "mapping",
                native,
            )
        return _encode_record(cast(Mapping[str, object], native), field_type.fields, path)
    if isinstance(field_type, CodecCollectionType):
        return _encode_collection(field_type, native, path)
    return _encode_link(field_type, native, path)
