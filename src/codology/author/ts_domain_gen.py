"""Generate TypeScript domain interfaces and wire-seed bindings from minimal IR."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, cast

from codology.model.ir import IR_FORMAT, canonical_ir_bytes

GENERATOR_VERSION: Final = "0.1.0"

_TYPE_NAME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
_IDENTIFIER: Final = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
_UNSAFE_PROPERTY_NAMES: Final = frozenset({"__proto__", "constructor", "prototype"})
_SCALAR_TYPES: Final = {"str": "string", "int": "bigint", "bool": "boolean"}


class TsGenError(Exception):
    """A minimal IR document cannot be represented safely as domain TypeScript types."""


@dataclass(frozen=True, slots=True)
class _Field:
    name: str
    logical_type: str
    nullable: bool
    required: bool

    @property
    def ts_type(self) -> str:
        base_type = _SCALAR_TYPES[self.logical_type]
        return f"{base_type} | null" if self.nullable else base_type


@dataclass(frozen=True, slots=True)
class _Link:
    name: str
    target_identity: str
    target_version: str
    required: bool


@dataclass(frozen=True, slots=True)
class _ObjectType:
    identity: str
    version: str
    ts_name: str
    fields: tuple[_Field, ...]
    links: tuple[_Link, ...]


def generate(document: Mapping[str, object]) -> str:
    """Return deterministic TypeScript definitions for a minimal IR document."""
    ir_doc = _string_key_mapping(document, "IR document")
    if ir_doc.get("irFormat") != IR_FORMAT:
        raise TsGenError(f"irFormat must be {IR_FORMAT!r}.")

    raw_object_types = ir_doc.get("objectTypes")
    if not isinstance(raw_object_types, list):
        raise TsGenError("objectTypes must be a list.")
    object_types = tuple(
        _parse_object_type(value, f"objectTypes[{index}]")
        for index, value in enumerate(cast(list[object], raw_object_types))
    )

    by_key: dict[tuple[str, str], _ObjectType] = {}
    by_identity: dict[str, str] = {}
    by_ts_name: dict[str, str] = {}
    by_const_prefix: dict[str, str] = {}
    for object_type in object_types:
        prior_version = by_identity.get(object_type.identity)
        if prior_version is not None and prior_version != object_type.version:
            raise TsGenError(
                f"identity {object_type.identity!r} has multiple versions: "
                f"{prior_version!r} and {object_type.version!r}."
            )
        key = (object_type.identity, object_type.version)
        if key in by_key:
            raise TsGenError(
                f"duplicate object type {object_type.identity!r}@{object_type.version}."
            )
        prior_identity = by_ts_name.get(object_type.ts_name)
        if prior_identity is not None:
            raise TsGenError(
                f"TypeScript type name {object_type.ts_name!r} is shared by "
                f"{prior_identity!r} and {object_type.identity!r}."
            )
        const_prefix = _constant_prefix(object_type.ts_name)
        prior_const_identity = by_const_prefix.get(const_prefix)
        if prior_const_identity is not None:
            raise TsGenError(
                f"TypeScript constant prefix {const_prefix!r} is shared by "
                f"{prior_const_identity!r} and {object_type.identity!r}."
            )
        by_identity[object_type.identity] = object_type.version
        by_key[key] = object_type
        by_ts_name[object_type.ts_name] = object_type.identity
        by_const_prefix[const_prefix] = object_type.identity

    referenced: dict[tuple[str, str], _ObjectType] = {}
    for object_type in object_types:
        for link in object_type.links:
            key = (link.target_identity, link.target_version)
            target = by_key.get(key)
            if target is None:
                raise TsGenError(
                    f"link {object_type.identity}.{link.name} targets missing object type "
                    f"{link.target_identity!r}@{link.target_version}."
                )
            referenced[key] = target

    emitted_type_names: dict[str, str] = {}
    for object_type in object_types:
        _register_type_name(
            object_type.ts_name,
            f"{object_type.identity!r}@{object_type.version}",
            emitted_type_names,
        )
    for target in referenced.values():
        _register_type_name(
            f"{target.ts_name}Ref",
            f"reference to {target.identity!r}@{target.version}",
            emitted_type_names,
        )
        if not target.fields:
            raise TsGenError(
                f"reference target {target.identity!r}@{target.version} "
                "has no supported key fields."
            )

    source_digest = ""
    failure: TsGenError | None = None
    try:
        source_digest = hashlib.sha256(canonical_ir_bytes(ir_doc)).hexdigest()
    except (TypeError, ValueError) as exc:
        failure = TsGenError(f"IR document cannot be canonicalized: {exc}")
    if failure is not None:
        raise failure

    lines = [
        f"// @generated by codology.author.ts_domain_gen {GENERATOR_VERSION}",
        f"// Source IR: {IR_FORMAT} sha256:{source_digest}",
        "//",
        "// Do not edit this file; regenerate it from the source IR.",
        "",
        "import {",
        "  decode as _decodeSeedPayload,",
        "  encode as _encodeSeedPayload,",
        '} from "@codology/wire-seed";',
        "import type {",
        "  SeedInstance as _SeedInstance,",
        "  SeedRef as _SeedRef,",
        "  SeedScalar as _SeedScalar,",
        "  SeedValue as _SeedValue,",
        '} from "@codology/wire-seed";',
        'import type { IrDocument as _IrDocument } from "@codology/minimal-ir";',
        "",
    ]

    for object_type in object_types:
        const_prefix = _constant_prefix(object_type.ts_name)
        lines.extend(
            [
                f"export const {const_prefix}_IDENTITY =",
                f"  {_ts_string(object_type.identity)} as const;",
                f"export const {const_prefix}_VERSION =",
                f"  {_ts_string(object_type.version)} as const;",
            ]
        )
    lines.append("")

    for target in sorted(referenced.values(), key=lambda item: item.identity):
        lines.append(f"export interface {target.ts_name}Ref {{")
        lines.extend(_interface_field_lines(target.fields))
        lines.extend(["}", ""])

    for object_type in object_types:
        lines.append(f"export interface {object_type.ts_name} {{")
        lines.extend(_interface_field_lines(object_type.fields))
        for link in object_type.links:
            target = by_key[(link.target_identity, link.target_version)]
            field_type = f"{target.ts_name}Ref"
            optional = "?" if not link.required else ""
            lines.append(f"  {link.name}{optional}: {field_type};")
        lines.extend(["}", ""])

    lines.extend(_schema_validation_support())
    for object_type in object_types:
        _append_schema_validation(lines, object_type, by_key)

    for target in sorted(referenced.values(), key=lambda item: item.identity):
        _append_ref_codec(lines, target)

    for object_type in object_types:
        _append_object_codec(lines, object_type, by_key)

    if lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines) + "\n"


def _interface_field_lines(fields: tuple[_Field, ...]) -> list[str]:
    lines: list[str] = []
    for field in fields:
        optional = "?" if not field.required else ""
        lines.append(f"  {field.name}{optional}: {field.ts_type};")
    return lines


def _schema_validation_support() -> list[str]:
    return [
        "type _GeneratedFieldExpectation = {",
        "  name: string;",
        "  logicalType: string;",
        "  required: boolean;",
        "  nullable: boolean;",
        "};",
        "",
        "type _GeneratedLinkExpectation = {",
        "  name: string;",
        "  required: boolean;",
        "  targetKind: string;",
        "  targetIdentity: string;",
        "  targetVersion: string;",
        "};",
        "",
        "class _GeneratedSchemaMismatch extends Error {",
        "  constructor(readonly path: string, expected: string, actual: string) {",
        "    super(`GeneratedSchemaMismatch at ${path}: expected ${expected}; found ${actual}.`);",
        '    this.name = "GeneratedSchemaMismatch";',
        "  }",
        "}",
        "",
        "function _assertGeneratedSchema(",
        "  irDoc: _IrDocument,",
        "  identity: string,",
        "  version: string,",
        "  expectedFields: readonly _GeneratedFieldExpectation[],",
        "  expectedLinks: readonly _GeneratedLinkExpectation[],",
        "): void {",
        "  const definition = irDoc.findObjectType(identity, version);",
        "  if (definition === undefined) {",
        "    throw new _GeneratedSchemaMismatch(",
        "      `${identity}@${version}`,",
        "      `object type ${identity}@${version}`,",
        '      "missing",',
        "    );",
        "  }",
        "  const definitionPath = `${identity}@${version}`;",
        "  if (definition.fields.length !== expectedFields.length) {",
        "    throw new _GeneratedSchemaMismatch(",
        "      `${definitionPath}.fields`,",
        "      `${expectedFields.length} fields`,",
        "      `${definition.fields.length} fields`,",
        "    );",
        "  }",
        "  for (const expected of expectedFields) {",
        "    const path = `${definitionPath}.fields.${expected.name}`;",
        "    const field = definition.fields.find(",
        "      (candidate) => candidate.name === expected.name,",
        "    );",
        "    if (field === undefined) {",
        "      throw new _GeneratedSchemaMismatch(path, expected.name, `missing`);",
        "    }",
        "    if (field.logicalType !== expected.logicalType) {",
        "      throw new _GeneratedSchemaMismatch(",
        "        `${path}.logicalType`,",
        "        expected.logicalType,",
        "        field.logicalType,",
        "      );",
        "    }",
        "    if ((field.required ?? true) !== expected.required) {",
        "      throw new _GeneratedSchemaMismatch(",
        "        `${path}.required`,",
        "        String(expected.required),",
        "        String(field.required ?? true),",
        "      );",
        "    }",
        "    if ((field.nullable ?? false) !== expected.nullable) {",
        "      throw new _GeneratedSchemaMismatch(",
        "        `${path}.nullable`,",
        "        String(expected.nullable),",
        "        String(field.nullable ?? false),",
        "      );",
        "    }",
        "  }",
        "  if (definition.links.length !== expectedLinks.length) {",
        "    throw new _GeneratedSchemaMismatch(",
        "      `${definitionPath}.links`,",
        "      `${expectedLinks.length} links`,",
        "      `${definition.links.length} links`,",
        "    );",
        "  }",
        "  for (const expected of expectedLinks) {",
        "    const path = `${definitionPath}.links.${expected.name}`;",
        "    const link = definition.links.find(",
        "      (candidate) => candidate.name === expected.name,",
        "    );",
        "    if (link === undefined) {",
        "      throw new _GeneratedSchemaMismatch(path, expected.name, `missing`);",
        "    }",
        "    if (link.required !== expected.required) {",
        "      throw new _GeneratedSchemaMismatch(",
        "        `${path}.required`,",
        "        String(expected.required),",
        "        String(link.required),",
        "      );",
        "    }",
        "    if (link.target.kind !== expected.targetKind) {",
        "      throw new _GeneratedSchemaMismatch(",
        "        `${path}.target.kind`,",
        "        expected.targetKind,",
        "        link.target.kind,",
        "      );",
        "    }",
        "    if (link.target.identity !== expected.targetIdentity) {",
        "      throw new _GeneratedSchemaMismatch(",
        "        `${path}.target.identity`,",
        "        expected.targetIdentity,",
        "        link.target.identity,",
        "      );",
        "    }",
        "    if (link.target.version !== expected.targetVersion) {",
        "      throw new _GeneratedSchemaMismatch(",
        "        `${path}.target.version`,",
        "        expected.targetVersion,",
        "        link.target.version,",
        "      );",
        "    }",
        "  }",
        "}",
        "",
    ]


def _append_schema_validation(
    lines: list[str],
    object_type: _ObjectType,
    by_key: Mapping[tuple[str, str], _ObjectType],
) -> None:
    const_prefix = _constant_prefix(object_type.ts_name)
    lines.extend(
        [
            f"function assert{object_type.ts_name}Schema(irDoc: _IrDocument): void {{",
            "  _assertGeneratedSchema(",
            "    irDoc,",
            f"    {const_prefix}_IDENTITY,",
            f"    {const_prefix}_VERSION,",
            "    [",
        ]
    )
    for field in object_type.fields:
        lines.extend(
            [
                "      {",
                f"        name: {_ts_string(field.name)},",
                f"        logicalType: {_ts_string(field.logical_type)},",
                f"        required: {_ts_bool(field.required)},",
                f"        nullable: {_ts_bool(field.nullable)},",
                "      },",
            ]
        )
    lines.extend(["    ],", "    ["])
    for link in object_type.links:
        target = by_key[(link.target_identity, link.target_version)]
        target_prefix = _constant_prefix(target.ts_name)
        lines.extend(
            [
                "      {",
                f"        name: {_ts_string(link.name)},",
                f"        required: {_ts_bool(link.required)},",
                '        targetKind: "ObjectType",',
                f"        targetIdentity: {target_prefix}_IDENTITY,",
                f"        targetVersion: {target_prefix}_VERSION,",
                "      },",
            ]
        )
    lines.extend(["    ],", "  );", "}", ""])


def _append_ref_codec(lines: list[str], target: _ObjectType) -> None:
    const_prefix = _constant_prefix(target.ts_name)
    lines.extend(
        [
            f"function decode{target.ts_name}Ref(",
            "  irDoc: _IrDocument,",
            "  value: _SeedValue,",
            "  path: string,",
            f"): {target.ts_name}Ref {{",
            '  if (value === null || typeof value !== "object") {',
            "    throw new _GeneratedSchemaMismatch(path,",
            '      "typed ObjectType reference",',
            '      value === null ? "null" : typeof value,',
            "    );",
            "  }",
            "  if (",
            '    value.kind !== "ObjectType" ||',
            f"    value.identity !== {const_prefix}_IDENTITY ||",
            f"    value.version !== {const_prefix}_VERSION",
            "  ) {",
            "    throw new _GeneratedSchemaMismatch(",
            "      `${path}.target`,",
            "      JSON.stringify([",
            '        "ObjectType",',
            f"        {const_prefix}_IDENTITY,",
            f"        {const_prefix}_VERSION,",
            "      ]),",
            "      JSON.stringify([value.kind, value.identity, value.version]),",
            "    );",
            "  }",
            f"  assert{target.ts_name}Schema(irDoc);",
            "  return {",
        ]
    )
    lines.extend(_decode_members("value.key", target.fields, indentation="    "))
    lines.extend(
        [
            "  };",
            "}",
            "",
            f"function encode{target.ts_name}Ref(",
            "  irDoc: _IrDocument,",
            f"  value: {target.ts_name}Ref,",
            "): _SeedRef {",
            f"  assert{target.ts_name}Schema(irDoc);",
            "  const key: Record<string, _SeedScalar> = {};",
        ]
    )
    for field in target.fields:
        key_at = f"key[{_ts_string(field.name)}]"
        if field.required:
            lines.append(f"  {key_at} = value.{field.name};")
        else:
            lines.extend(
                [
                    f"  if (value.{field.name} !== undefined) {{",
                    f"    {key_at} = value.{field.name};",
                    "  }",
                ]
            )
    lines.extend(
        [
            "  return {",
            '    kind: "ObjectType",',
            f"    identity: {const_prefix}_IDENTITY,",
            f"    version: {const_prefix}_VERSION,",
            "    key,",
            "  };",
            "}",
            "",
        ]
    )


def _append_object_codec(
    lines: list[str],
    object_type: _ObjectType,
    by_key: Mapping[tuple[str, str], _ObjectType],
) -> None:
    const_prefix = _constant_prefix(object_type.ts_name)
    error_message = _ts_string(
        f"Wire payload does not match {object_type.identity}@{object_type.version}."
    )
    lines.extend(
        [
            f"export function decode{object_type.ts_name}(",
            "  irDoc: _IrDocument,",
            "  payloadText: string,",
            f"): {object_type.ts_name} {{",
            f"  assert{object_type.ts_name}Schema(irDoc);",
        ]
    )
    checked_targets: set[str] = set()
    for link in object_type.links:
        target = by_key[(link.target_identity, link.target_version)]
        if target.ts_name not in checked_targets:
            lines.append(f"  assert{target.ts_name}Schema(irDoc);")
            checked_targets.add(target.ts_name)
    lines.extend(
        [
            "  const decoded: _SeedInstance = _decodeSeedPayload(payloadText, irDoc);",
            "  if (",
            f"    decoded.identity !== {const_prefix}_IDENTITY",
            "    ||",
            f"    decoded.version !== {const_prefix}_VERSION",
            "  ) {",
            "    throw new Error(",
            f"      {error_message},",
            "    );",
            "  }",
            "  return {",
        ]
    )
    lines.extend(_decode_members("decoded.values", object_type.fields, indentation="    "))
    for link in object_type.links:
        target = by_key[(link.target_identity, link.target_version)]
        key_name = _ts_string(link.name)
        access = f"decoded.values[{key_name}]"
        ref_path = _ts_string(f"links.{link.name}")
        decoded_link = f"decode{target.ts_name}Ref(irDoc, {access} as _SeedValue, {ref_path})"
        if link.required:
            lines.append(f"    {link.name}: {decoded_link},")
        else:
            lines.extend(
                [
                    "    ...(Object.prototype.hasOwnProperty.call(",
                    "      decoded.values,",
                    f"      {key_name},",
                    "    )",
                    f"      ? {{{link.name}: {decoded_link}}}",
                    "      : {}),",
                ]
            )
    lines.extend(
        [
            "  };",
            "}",
            "",
            f"export function encode{object_type.ts_name}(",
            "  irDoc: _IrDocument,",
            f"  values: {object_type.ts_name},",
            "): string {",
            f"  assert{object_type.ts_name}Schema(irDoc);",
        ]
    )
    checked_targets.clear()
    for link in object_type.links:
        target = by_key[(link.target_identity, link.target_version)]
        if target.ts_name not in checked_targets:
            lines.append(f"  assert{target.ts_name}Schema(irDoc);")
            checked_targets.add(target.ts_name)
    lines.append("  const wireValues: Record<string, _SeedValue> = {};")
    for field in object_type.fields:
        key_at = f"wireValues[{_ts_string(field.name)}]"
        if field.required:
            lines.append(f"  {key_at} = values.{field.name};")
        else:
            lines.extend(
                [
                    f"  if (values.{field.name} !== undefined) {{",
                    f"    {key_at} = values.{field.name};",
                    "  }",
                ]
            )
    for link in object_type.links:
        target = by_key[(link.target_identity, link.target_version)]
        key_at = f"wireValues[{_ts_string(link.name)}]"
        encoded_link = f"encode{target.ts_name}Ref(irDoc, values.{link.name})"
        if link.required:
            lines.append(f"  {key_at} = {encoded_link};")
        else:
            lines.extend(
                [
                    f"  if (values.{link.name} !== undefined) {{",
                    f"    {key_at} = {encoded_link};",
                    "  }",
                ]
            )
    lines.extend(
        [
            "  const instance: _SeedInstance = {",
            f"    identity: {const_prefix}_IDENTITY,",
            f"    version: {const_prefix}_VERSION,",
            "    values: wireValues,",
            "  };",
            "  return _encodeSeedPayload(instance, irDoc);",
            "}",
            "",
        ]
    )


def _decode_members(source: str, fields: tuple[_Field, ...], *, indentation: str) -> list[str]:
    lines: list[str] = []
    for field in fields:
        access = f"{source}[{_ts_string(field.name)}]"
        if field.required:
            lines.append(f"{indentation}{field.name}: {access} as {field.ts_type},")
        else:
            lines.extend(
                [
                    f"{indentation}...(Object.prototype.hasOwnProperty.call(",
                    f"{indentation}  {source},",
                    f"{indentation}  {_ts_string(field.name)},",
                    f"{indentation})",
                    f"{indentation}  ? {{{field.name}: {access} as {field.ts_type}}}",
                    f"{indentation}  : {{}}),",
                ]
            )
    return lines


def _parse_object_type(value: object, path: str) -> _ObjectType:
    definition = _string_key_mapping(value, path)
    identity = _required_text(definition, "identity", path)
    version = _required_text(definition, "version", path)
    ts_name = _ts_type_name(identity, path)

    raw_fields = definition.get("fields", [])
    if not isinstance(raw_fields, list):
        raise TsGenError(f"{path}.fields must be a list.")
    fields = tuple(
        _parse_field(value, f"{path}.fields[{index}]")
        for index, value in enumerate(cast(list[object], raw_fields))
    )

    raw_links = definition.get("links", [])
    if raw_links is None:
        raw_links = []
    if not isinstance(raw_links, list):
        raise TsGenError(f"{path}.links must be a list or null.")
    links = tuple(
        _parse_link(value, f"{path}.links[{index}]")
        for index, value in enumerate(cast(list[object], raw_links))
    )

    names: set[str] = set()
    for item in (*fields, *links):
        if item.name in names:
            raise TsGenError(f"{path} contains duplicate field or link name {item.name!r}.")
        names.add(item.name)
    return _ObjectType(identity, version, ts_name, fields, links)


def _parse_field(value: object, path: str) -> _Field:
    field = _string_key_mapping(value, path)
    name = _required_text(field, "name", path)
    _validate_identifier(name, path)
    logical_type = _required_text(field, "logicalType", path)
    if logical_type not in _SCALAR_TYPES:
        raise TsGenError(f"{path}.logicalType {logical_type!r} is unsupported.")
    nullable = _optional_bool(field, "nullable", False, path)
    required = _optional_bool(field, "required", True, path)
    return _Field(name, logical_type, nullable, required)


def _parse_link(value: object, path: str) -> _Link:
    link = _string_key_mapping(value, path)
    name = _required_text(link, "name", path)
    _validate_identifier(name, path)
    target = _string_key_mapping(link.get("target"), f"{path}.target")
    kind = _required_text(target, "kind", f"{path}.target")
    if kind != "ObjectType":
        raise TsGenError(f"{path}.target.kind must be 'ObjectType', got {kind!r}.")
    target_identity = _required_text(target, "identity", f"{path}.target")
    target_version = _required_text(target, "version", f"{path}.target")
    nullable = _optional_bool(link, "nullable", False, path)
    if nullable:
        raise TsGenError(f"{path}.nullable links are unsupported by the wire-seed codec.")
    required = _optional_bool(link, "required", True, path)
    return _Link(name, target_identity, target_version, required)


def _string_key_mapping(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TsGenError(f"{path} must be an object.")
    object_value = cast(Mapping[object, object], value)
    if any(not isinstance(key, str) for key in object_value):
        raise TsGenError(f"{path} contains a non-string object key.")
    return cast(Mapping[str, object], value)


def _required_text(mapping: Mapping[str, object], key: str, path: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise TsGenError(f"{path}.{key} must be a non-empty string.")
    return value


def _optional_bool(mapping: Mapping[str, object], key: str, default: bool, path: str) -> bool:
    value = mapping.get(key, default)
    if not isinstance(value, bool):
        raise TsGenError(f"{path}.{key} must be a boolean.")
    return value


def _ts_type_name(identity: str, path: str) -> str:
    final_segment = identity.rsplit(".", 1)[-1]
    parts = re.split(r"[^A-Za-z0-9]+", final_segment)
    ts_name = "".join(part[0].upper() + part[1:] for part in parts if part)
    if not _TYPE_NAME.fullmatch(ts_name):
        raise TsGenError(
            f"{path}.identity {identity!r} does not produce a valid TypeScript type name."
        )
    return ts_name


def _validate_identifier(name: str, path: str) -> None:
    if name in _UNSAFE_PROPERTY_NAMES:
        raise TsGenError(f"{path}.name {name!r} is unsafe for generated object properties.")
    if not _IDENTIFIER.fullmatch(name):
        raise TsGenError(f"{path}.name {name!r} is not a valid TypeScript identifier.")


def _register_type_name(name: str, origin: str, emitted: dict[str, str]) -> None:
    prior_origin = emitted.get(name)
    if prior_origin is not None:
        raise TsGenError(
            f"TypeScript type name {name!r} is emitted for both {prior_origin} and {origin}."
        )
    emitted[name] = origin


def _constant_prefix(ts_name: str) -> str:
    separated = re.sub(r"(?<=[A-Z0-9])(?=[A-Z][a-z])|(?<=[a-z0-9])(?=[A-Z])", "_", ts_name)
    return separated.upper()


def _ts_bool(value: bool) -> str:
    return "true" if value else "false"


def _ts_string(value: str) -> str:
    escaped: list[str] = ['"']
    for character in value:
        codepoint = ord(character)
        if character == "\\":
            escaped.append("\\\\")
        elif character == '"':
            escaped.append('\\"')
        elif character == "\n":
            escaped.append("\\n")
        elif character == "\r":
            escaped.append("\\r")
        elif character == "\t":
            escaped.append("\\t")
        elif codepoint < 0x20 or codepoint == 0x7F:
            escaped.append(f"\\u{codepoint:04x}")
        else:
            escaped.append(character)
    escaped.append('"')
    return "".join(escaped)
