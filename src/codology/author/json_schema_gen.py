"""Deterministic Draft 2020-12 JSON Schema generation from checked structural IR.

One exact definition revision is projected into a local, self-contained schema
plus a machine-readable scope manifest. The generator asserts only the declared
2020-12 subset of ``codology.json-schema.payload/1``; numeric/time domain facts
that the subset cannot prove are recorded as unproven instead of widened into a
claim of complete validation.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Final, cast
from urllib.parse import quote

from codology.author.json_schema_scope import (
    JSON_SCHEMA_DIALECT,
    JSON_SCHEMA_PROFILE,
    ScopeTracker,
)
from codology.model.structural_ir import (
    IR_FORMAT_V2,
    WIRE_FORMAT,
    EnumFieldType,
    FieldType,
    InlineValueType,
    InterfaceDefinition,
    ObjectTypeDefinition,
    ScalarFieldType,
    StructuralField,
    StructuralIrDocument,
    StructuralIrError,
    StructuralLink,
    ValueDefinition,
    read_structural_ir,
)

GENERATOR_VERSION: Final = "0.1.0"
SCHEMA_FILE: Final = "schema.json"
SCOPE_FILE: Final = "scope.json"

_ENVELOPE_KEYS: Final = ("fields", "identity", "version", "wireFormat")
_REF_KEYS: Final = ("identity", "key", "kind", "version")
_MONEY_KEYS: Final = ("currency", "minor_unit_scale", "minor_units")

_INT64_PATTERN: Final = r"^-?(0|[1-9][0-9]*)$"
_DECIMAL_PATTERN: Final = r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$"
_NEG_ZERO_PATTERN: Final = r"^-0(\.0+)?$"
_DATE_PATTERN: Final = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
_INSTANT_PATTERN: Final = (
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})$"
)
_CURRENCY_PATTERN: Final = r"^[A-Z]{3}$"
_UNSIGNED_PATTERN: Final = r"^(0|[1-9][0-9]*)$"

_SUPPORTED_SCALARS: Final[frozenset[str]] = frozenset(
    {"str", "bool", "int", "float", "int64", "decimal", "money", "date", "instant", "duration"}
)
_SCALAR_CONSTRAINTS: Final[dict[str, tuple[str, ...]]] = {
    "str": ("C27",),
    "bool": ("C26",),
    "int": ("C28",),
    "float": ("C29",),
    "int64": ("C30", "C31"),
    "decimal": ("C32", "C33", "C34"),
    "money": ("C35", "C36", "C37"),
    "date": ("C38", "C39"),
    "instant": ("C40", "C41"),
    "duration": ("C42", "C31"),
}
_ASSERTION_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "anyOf",
        "const",
        "enum",
        "items",
        "not",
        "pattern",
        "properties",
        "required",
        "type",
        "uniqueItems",
        "unevaluatedProperties",
    }
)
_MAX_VALUE_DEPTH: Final = 128

type _PayloadDefinition = ObjectTypeDefinition | ValueDefinition | InterfaceDefinition


def _empty_defs() -> dict[str, dict[str, object]]:
    return {}


class JsonSchemaGenerationError(ValueError):
    """A fail-closed projection failure with a value-free diagnostic code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _canonical_bytes(value: object) -> bytes:
    return (
        json.dumps(
            value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
        ).encode("ascii")
        + b"\n"
    )


def _fragment_token(text: str) -> str:
    return quote(text, safe="").replace("~", "%7E")


def _definition_key(identity: str, version: str) -> str:
    return _fragment_token(f"{identity}@{version}")


def _ref_for_key(key: str) -> str:
    """Address one local ``$defs`` key through URI-fragment + JSON Pointer escaping."""
    pointer = key.replace("~", "~0").replace("/", "~1")
    return f"#/$defs/{quote(pointer, safe='~')}"


def _schema_id(identity: str, version: str, descriptor_format: str) -> str:
    return (
        f"urn:codology:json-schema:payload:1:"
        f"{quote(identity, safe='')}:{quote(version, safe='')}"
        f":ir={quote(IR_FORMAT_V2, safe='')}"
        f":descriptor={quote(descriptor_format, safe='')}"
        f":schema={JSON_SCHEMA_PROFILE}"
    )


def _instance_definitions(document: StructuralIrDocument) -> list[_PayloadDefinition]:
    return [*document.object_types, *document.values, *document.interfaces]


def _select_definition(
    document: StructuralIrDocument, definition: str | None
) -> _PayloadDefinition:
    if definition is None:
        candidates = _instance_definitions(document)
        if len(candidates) != 1:
            raise JsonSchemaGenerationError(
                "ambiguous_definition",
                "checked IR does not identify one payload definition; select an exact definition",
            )
        return candidates[0]
    identity, separator, version = definition.rpartition("@")
    if not separator or not identity.strip() or not version.strip():
        raise JsonSchemaGenerationError(
            "invalid_definition", "definition is not an exact identity@version token"
        )
    selected = document.lookup(identity, version)
    if selected is None:
        raise JsonSchemaGenerationError(
            "missing_definition", "selected definition is absent from the checked IR"
        )
    if not isinstance(selected, (ObjectTypeDefinition, ValueDefinition, InterfaceDefinition)):
        raise JsonSchemaGenerationError(
            "unsupported_definition_kind", "selected definition has no instance payload fields"
        )
    return selected


def _int64_grammar() -> dict[str, object]:
    return {
        "type": "string",
        "pattern": _INT64_PATTERN,
        "not": {"const": "-0"},
        "$comment": "C30 grammar asserted; C31 signed 64-bit range outside schema (CE-1)",
    }


def _object_schema(properties: dict[str, object], required: list[str]) -> dict[str, object]:
    schema: dict[str, object] = {
        "type": "object",
        "properties": dict(sorted(properties.items())),
        "unevaluatedProperties": False,
    }
    if required:
        schema["required"] = sorted(required)
    return schema


def _decimal_grammar(scale: int | None) -> dict[str, object]:
    if scale is None:
        pattern = _DECIMAL_PATTERN
    elif scale == 0:
        pattern = _INT64_PATTERN
    else:
        pattern = rf"^-?(0|[1-9][0-9]*)\.[0-9]{{{scale}}}$"
    return {
        "type": "string",
        "pattern": pattern,
        "not": {"pattern": _NEG_ZERO_PATTERN},
        "$comment": "C32/C33 grammar asserted; C34 precision/scale preservation codec-owned",
    }


def _money_grammar(currency: str | None, minor_unit_scale: int | None) -> dict[str, object]:
    currency_schema: dict[str, object] = {"type": "string", "pattern": _CURRENCY_PATTERN}
    if currency is not None:
        currency_schema["const"] = currency
    scale_schema: dict[str, object] = {"type": "string", "pattern": _UNSIGNED_PATTERN}
    if minor_unit_scale is not None:
        scale_schema["const"] = str(minor_unit_scale)
    return {
        "type": "object",
        "properties": {
            "currency": currency_schema,
            "minor_unit_scale": scale_schema,
            "minor_units": _int64_grammar(),
        },
        "required": list(_MONEY_KEYS),
        "unevaluatedProperties": False,
        "$comment": "C35/C36 shape asserted; C37 <=38 bound codec-owned",
    }


def _collect_keywords(value: object, found: set[str]) -> None:
    if isinstance(value, dict):
        for key, item in cast(dict[str, object], value).items():
            if key in _ASSERTION_KEYWORDS:
                found.add(key)
            _collect_keywords(item, found)
    elif isinstance(value, list):
        for item in cast(list[object], value):
            _collect_keywords(item, found)


@dataclass(slots=True)
class _Builder:
    document: StructuralIrDocument
    defs: dict[str, dict[str, object]] = field(default_factory=_empty_defs)
    scope: ScopeTracker = field(default_factory=ScopeTracker)

    def named_value(self, identity: str, version: str, depth: int) -> dict[str, object]:
        self.scope.activate("C11", "valueRef")
        self.scope.activate("C46", "$ref")
        self.scope.activate("C47", "identity@version")
        key = _definition_key(identity, version)
        if key in self.defs:
            return {"$ref": _ref_for_key(key)}
        target = self.document.value(identity, version)
        if target is None:
            raise JsonSchemaGenerationError(
                "missing_value_target", "named Value target is absent from the checked IR"
            )
        self.defs[key] = {}
        self.defs[key] = self._record_fields(target.fields, (), key, depth + 1)
        return {"$ref": _ref_for_key(key)}

    def inline_value(
        self,
        fields: tuple[StructuralField, ...],
        def_key: str,
        path: tuple[str, ...],
        depth: int,
    ) -> dict[str, object]:
        self.scope.activate("C11", "inlineValue")
        self.scope.activate("C46", "object/$ref")
        key = "/".join([def_key, _fragment_token(path[-1])])
        self.defs[key] = self._record_fields(fields, path, key, depth + 1)
        return {"$ref": _ref_for_key(key)}

    def _record_fields(
        self, fields: tuple[StructuralField, ...], path: tuple[str, ...], def_key: str, depth: int
    ) -> dict[str, object]:
        if depth > _MAX_VALUE_DEPTH:
            raise JsonSchemaGenerationError(
                "nested_value_too_deep", "nested Value depth exceeds the supported bound"
            )
        self.scope.activate("C53", "unevaluatedProperties")
        self.scope.activate("C22", "required")
        self.scope.activate("C23", "type/anyOf null")
        self.scope.activate("C24", "type")
        properties: dict[str, object] = {}
        required: list[str] = []
        for item in sorted(fields, key=lambda entry: entry.name):
            properties[item.name] = self._field_schema(item, def_key, path, depth)
            if item.required is True:
                required.append(item.name)
        return _object_schema(properties, required)

    def _field_schema(
        self, field: StructuralField, def_key: str, path: tuple[str, ...], depth: int
    ) -> dict[str, object]:
        if field.required is None or field.nullable is None:
            raise JsonSchemaGenerationError(
                "unsupported_presence", "field presence facts must be declared explicitly"
            )
        core = self._field_type_schema(field.type, def_key, (*path, field.name), depth)
        if field.nullable:
            return {"anyOf": [core, {"type": "null"}]}
        return core

    def _field_type_schema(
        self, field_type: FieldType, def_key: str, path: tuple[str, ...], depth: int
    ) -> dict[str, object]:
        if isinstance(field_type, ScalarFieldType):
            return self.scalar(field_type)
        if isinstance(field_type, EnumFieldType):
            return self.enum(field_type)
        if isinstance(field_type, InlineValueType):
            return self.inline_value(field_type.fields, def_key, path, depth)
        return self.named_value(field_type.target.identity, field_type.target.version, depth)

    def scalar(self, scalar: ScalarFieldType) -> dict[str, object]:
        name = scalar.name
        if name not in _SUPPORTED_SCALARS:
            raise JsonSchemaGenerationError(
                "unsupported_scalar", "scalar has no exact asserted schema subset"
            )
        for number in _SCALAR_CONSTRAINTS[name]:
            self.scope.activate(number)
        if name == "str":
            self.scope.activate("C27", "type")
            return {"type": "string"}
        if name == "bool":
            self.scope.activate("C26", "type")
            return {"type": "boolean"}
        if name == "int":
            self.scope.activate("C28", "type")
            return {"type": "integer"}
        if name == "float":
            self.scope.activate("C29", "type")
            return {"type": "number"}
        if name == "int64":
            self.scope.activate("C30", "pattern/not.const")
            return _int64_grammar()
        if name == "decimal":
            self.scope.activate("C32", "pattern")
            self.scope.activate("C33", "not.pattern")
            if scalar.scale is not None:
                self.scope.activate("C34", "pattern(scale)")
            return _decimal_grammar(scalar.scale)
        if name == "money":
            self.scope.activate("C35", "required/unevaluatedProperties")
            self.scope.activate("C36", "pattern/const")
            if scalar.currency is not None and scalar.minor_unit_scale is not None:
                self.scope.activate("C37", "const")
            return _money_grammar(scalar.currency, scalar.minor_unit_scale)
        if name == "date":
            self.scope.activate("C38", "pattern")
            return {
                "type": "string",
                "pattern": _DATE_PATTERN,
                "$comment": "C38 grammar asserted; C39 calendar validity outside schema (CE-2)",
            }
        if name == "instant":
            self.scope.activate("C40", "pattern")
            return {
                "type": "string",
                "pattern": _INSTANT_PATTERN,
                "$comment": "C40 grammar asserted; C41 semantics outside schema (CE-3)",
            }
        self.scope.activate("C42", "required/const")
        return {
            "type": "object",
            "properties": {"unit": {"const": "microsecond"}, "value": _int64_grammar()},
            "required": ["unit", "value"],
            "unevaluatedProperties": False,
            "$comment": "C42 object shape asserted; C31 value range outside schema",
        }

    def enum(self, enum: EnumFieldType) -> dict[str, object]:
        self.scope.activate("C45")
        if enum.open:
            self.scope.activate("C44", "type")
            return {
                "type": "string",
                "$comment": (
                    "C44 string type asserted; verbatim retention on re-encode is codec-owned"
                ),
            }
        self.scope.activate("C43", "type/enum")
        return {"type": "string", "enum": sorted(set(enum.members))}

    def link_schema(self, link: StructuralLink) -> dict[str, object]:
        self.scope.activate("C48", "const/key")
        self.scope.activate("C49", "type/required")
        target = link.target
        if target.kind != "ObjectType":
            raise JsonSchemaGenerationError(
                "unsupported_key_shape", "link target has no declared scalar key shape"
            )
        target_definition = self.document.object_type(target.identity, target.version)
        if target_definition is None or target_definition.key_type is None:
            raise JsonSchemaGenerationError(
                "unsupported_key_shape", "link target has no declared scalar key shape"
            )
        ref_schema = _object_schema(
            {
                "identity": {"const": target.identity},
                "key": {"type": "string"},
                "kind": {"const": target.kind},
                "version": {"const": target.version},
            },
            list(_REF_KEYS),
        )
        if link.cardinality == "many":
            self.scope.activate("C50", "uniqueItems")
            self.scope.activate("C51")
            return {"type": "array", "items": ref_schema, "uniqueItems": True}
        return ref_schema

    def root_fields(
        self,
        fields: tuple[StructuralField, ...],
        links: tuple[StructuralLink, ...],
        def_key: str,
    ) -> dict[str, object]:
        schema = self._record_fields(fields, (), def_key, 0)
        properties = cast(dict[str, object], schema["properties"])
        required = cast(list[str], schema["required"])
        for link in sorted(links, key=lambda entry: entry.name):
            properties[link.name] = self.link_schema(link)
            if link.required:
                required.append(link.name)
        required.sort()
        return schema


def generate_json_schema_package(
    canonical_ir: bytes, *, definition: str | None = None
) -> dict[str, bytes]:
    """Generate the deterministic schema and scope sidecar from canonical IR bytes."""
    try:
        document = read_structural_ir(canonical_ir.decode("utf-8"))
    except (UnicodeDecodeError, StructuralIrError) as error:
        raise JsonSchemaGenerationError(
            "invalid_source_ir", "checked IR is not readable"
        ) from error
    selected = _select_definition(document, definition)
    builder = _Builder(document)
    root_key = _definition_key(selected.identity, selected.version)
    links = selected.links if isinstance(selected, ObjectTypeDefinition) else ()
    builder.defs[root_key] = builder.root_fields(selected.fields, links, root_key)

    schema_id = _schema_id(selected.identity, selected.version, document.descriptor_format)
    unproven_hint = "C31/CE-1, C39/CE-2, C41/CE-3, C54/CE-4; see scope.json"
    schema: dict[str, object] = {
        "$schema": JSON_SCHEMA_DIALECT,
        "$id": schema_id,
        "$comment": (
            f"{JSON_SCHEMA_PROFILE}: asserted 2020-12 subset; schema PASS is not "
            f"portable validation; unproven constraints: {unproven_hint}"
        ),
        "type": "object",
        "properties": {
            "fields": {"$ref": _ref_for_key(root_key)},
            "identity": {"const": selected.identity},
            "version": {"const": selected.version},
            "wireFormat": {"const": WIRE_FORMAT},
        },
        "required": list(_ENVELOPE_KEYS),
        "unevaluatedProperties": False,
        "$defs": dict(sorted(builder.defs.items())),
    }
    builder.scope.activate("C19", "const")
    builder.scope.activate("C20", "const")
    builder.scope.activate("C21", "type/required/unevaluatedProperties")
    keywords: set[str] = set()
    _collect_keywords(schema, keywords)

    scope = builder.scope.build(asserted_keywords=frozenset(keywords))
    scope.update(
        {
            "irFormat": IR_FORMAT_V2,
            "descriptorFormat": document.descriptor_format,
            "wireFormat": WIRE_FORMAT,
            "definition": {"identity": selected.identity, "version": selected.version},
            "schemaId": schema_id,
            "schemaFile": SCHEMA_FILE,
            "generatorVersion": GENERATOR_VERSION,
            "counterexamples": ["CE-1", "CE-2", "CE-3", "CE-4"],
        }
    )
    return {
        SCHEMA_FILE: _canonical_bytes(schema),
        SCOPE_FILE: _canonical_bytes(scope),
    }


__all__ = ["GENERATOR_VERSION", "SCHEMA_FILE", "SCOPE_FILE", "generate_json_schema_package"]
