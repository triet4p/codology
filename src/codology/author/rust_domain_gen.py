"""Generate dependency-free Rust domain types from a validated minimal IR document.

Required, non-nullable members map to ``T``; members that are optional or nullable map
to ``Option<T>``. Optional nullable members are rejected because they need distinct
missing, null, and value states.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

from codology.model.ir import IR_FORMAT, canonical_ir_bytes

GENERATOR_VERSION: Final = "0.1.0"

_TYPE_NAME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
_FIELD_NAME: Final = re.compile(r"^[a-z_][a-z0-9_]*$")
_SCALAR_TYPES: Final = {"str": "String", "int": "i64", "bool": "bool"}
_RUST_KEYWORDS: Final = frozenset(
    {
        "abstract",
        "as",
        "async",
        "await",
        "become",
        "box",
        "break",
        "const",
        "continue",
        "crate",
        "do",
        "dyn",
        "else",
        "enum",
        "extern",
        "false",
        "final",
        "fn",
        "for",
        "gen",
        "if",
        "impl",
        "in",
        "let",
        "loop",
        "macro",
        "macro_rules",
        "match",
        "mod",
        "move",
        "mut",
        "override",
        "priv",
        "pub",
        "ref",
        "return",
        "self",
        "static",
        "struct",
        "super",
        "trait",
        "true",
        "try",
        "type",
        "typeof",
        "union",
        "unsafe",
        "unsized",
        "use",
        "virtual",
        "where",
        "while",
        "yield",
    }
)


class RustGenError(Exception):
    """A minimal IR document cannot be represented safely as domain Rust types."""


@dataclass(frozen=True, slots=True)
class _Field:
    name: str
    logical_type: str
    nullable: bool
    required: bool

    @property
    def rust_type(self) -> str:
        scalar = _SCALAR_TYPES[self.logical_type]
        return _rust_field_type(scalar, required=self.required, nullable=self.nullable)


@dataclass(frozen=True, slots=True)
class _Link:
    name: str
    target_identity: str
    target_version: str
    nullable: bool
    required: bool


@dataclass(frozen=True, slots=True)
class _ObjectType:
    identity: str
    version: str
    rust_name: str
    fields: tuple[_Field, ...]
    links: tuple[_Link, ...]


def generate(ir_doc: Mapping[str, object]) -> str:
    """Return deterministic, rustfmt-stable Rust definitions for ``ir_doc``."""
    document = _string_key_mapping(ir_doc, "IR document")
    if document.get("irFormat") != IR_FORMAT:
        raise RustGenError(f"irFormat must be {IR_FORMAT!r}.")

    raw_object_types = document.get("objectTypes")
    if not isinstance(raw_object_types, list):
        raise RustGenError("objectTypes must be a list.")
    object_type_values = cast(list[object], raw_object_types)

    object_types = tuple(
        _parse_object_type(value, f"objectTypes[{index}]")
        for index, value in enumerate(object_type_values)
    )
    by_key: dict[tuple[str, str], _ObjectType] = {}
    by_identity: dict[str, str] = {}
    by_rust_name: dict[str, str] = {}
    by_const_prefix: dict[str, str] = {}
    for object_type in object_types:
        prior_version = by_identity.get(object_type.identity)
        if prior_version is not None and prior_version != object_type.version:
            raise RustGenError(
                f"identity {object_type.identity!r} has multiple versions: "
                f"{prior_version!r} and {object_type.version!r}."
            )
        key = (object_type.identity, object_type.version)
        if key in by_key:
            raise RustGenError(
                f"duplicate object type {object_type.identity!r}@{object_type.version}."
            )
        prior_identity = by_rust_name.get(object_type.rust_name)
        if prior_identity is not None:
            raise RustGenError(
                f"Rust type name {object_type.rust_name!r} is shared by "
                f"{prior_identity!r} and {object_type.identity!r}."
            )
        const_prefix = _constant_prefix(object_type.rust_name)
        prior_const_identity = by_const_prefix.get(const_prefix)
        if prior_const_identity is not None:
            raise RustGenError(
                f"Rust constant prefix {const_prefix!r} is shared by "
                f"{prior_const_identity!r} and {object_type.identity!r}."
            )
        by_identity[object_type.identity] = object_type.version
        by_key[key] = object_type
        by_rust_name[object_type.rust_name] = object_type.identity
        by_const_prefix[const_prefix] = object_type.identity

    referenced: dict[tuple[str, str], _ObjectType] = {}
    for object_type in object_types:
        for link in object_type.links:
            key = (link.target_identity, link.target_version)
            target = by_key.get(key)
            if target is None:
                raise RustGenError(
                    f"link {object_type.identity}.{link.name} targets missing object type "
                    f"{link.target_identity!r}@{link.target_version}."
                )
            referenced[key] = target

    emitted_type_names: dict[str, str] = {}
    for object_type in object_types:
        _register_type_name(
            object_type.rust_name,
            f"{object_type.identity!r}@{object_type.version}",
            emitted_type_names,
        )
    for target in referenced.values():
        _register_type_name(
            f"{target.rust_name}Ref",
            f"reference to {target.identity!r}@{target.version}",
            emitted_type_names,
        )

    for target in referenced.values():
        if not any(field.logical_type == "str" and field.required for field in target.fields):
            raise RustGenError(
                f"reference target {target.identity!r}@{target.version} has no required text key."
            )

    try:
        source_digest = hashlib.sha256(canonical_ir_bytes(document)).hexdigest()
    except (TypeError, ValueError) as exc:
        raise RustGenError(f"IR document cannot be canonicalized: {exc}") from exc

    lines = [
        f"//! @generated by codology.author.rust_domain_gen {GENERATOR_VERSION}",
        f"//! Source IR: {IR_FORMAT} sha256:{source_digest}",
        "",
        "// Do not edit this file; regenerate it from the source IR.",
        "",
    ]

    for object_type in object_types:
        const_prefix = _constant_prefix(object_type.rust_name)
        lines.extend(
            [
                f"pub const {const_prefix}_IDENTITY: &str = {_rust_string(object_type.identity)};",
                f"pub const {const_prefix}_VERSION: &str = {_rust_string(object_type.version)};",
            ]
        )
    lines.append("")

    for target in sorted(referenced.values(), key=lambda item: item.identity):
        key_fields = tuple(
            field for field in target.fields if field.logical_type == "str" and field.required
        )
        lines.extend(
            [
                "#[derive(Debug, Clone, PartialEq, Eq)]",
                f"pub struct {target.rust_name}Ref {{",
            ]
        )
        lines.extend(f"    pub {field.name}: {field.rust_type}," for field in key_fields)
        lines.extend(["}", ""])

    for object_type in object_types:
        lines.extend(
            [
                "#[derive(Debug, Clone, PartialEq, Eq)]",
                f"pub struct {object_type.rust_name} {{",
            ]
        )
        lines.extend(f"    pub {field.name}: {field.rust_type}," for field in object_type.fields)
        for link in object_type.links:
            target = by_key[(link.target_identity, link.target_version)]
            ref_type = f"{target.rust_name}Ref"
            field_type = _rust_field_type(
                ref_type,
                required=link.required,
                nullable=link.nullable,
            )
            lines.append(f"    pub {link.name}: {field_type},")
        lines.extend(["}", ""])

    if lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines) + "\n"


def _parse_object_type(value: object, path: str) -> _ObjectType:
    definition = _string_key_mapping(value, path)
    identity = _required_text(definition, "identity", path)
    version = _required_text(definition, "version", path)
    rust_name = _rust_type_name(identity, path)

    raw_fields = definition.get("fields", [])
    if not isinstance(raw_fields, list):
        raise RustGenError(f"{path}.fields must be a list.")
    field_values = cast(list[object], raw_fields)
    fields = tuple(
        _parse_field(value, f"{path}.fields[{index}]") for index, value in enumerate(field_values)
    )

    raw_links = definition.get("links", [])
    if raw_links is None:
        raw_links = []
    if not isinstance(raw_links, list):
        raise RustGenError(f"{path}.links must be a list or null.")
    link_values = cast(list[object], raw_links)
    links = tuple(
        _parse_link(value, f"{path}.links[{index}]") for index, value in enumerate(link_values)
    )

    names: set[str] = set()
    for item in (*fields, *links):
        if item.name in names:
            raise RustGenError(f"{path} contains duplicate field or link name {item.name!r}.")
        names.add(item.name)
    return _ObjectType(identity, version, rust_name, fields, links)


def _parse_field(value: object, path: str) -> _Field:
    field = _string_key_mapping(value, path)
    name = _required_text(field, "name", path)
    _validate_field_name(name, path)
    logical_type = _required_text(field, "logicalType", path)
    if logical_type not in _SCALAR_TYPES:
        raise RustGenError(f"{path}.logicalType {logical_type!r} is unsupported.")
    nullable = _optional_bool(field, "nullable", False, path)
    required = _optional_bool(field, "required", True, path)
    if not required and nullable:
        raise RustGenError(
            f"{path} is optional and nullable; the generator cannot preserve the distinct "
            "missing, null, and value states."
        )
    return _Field(name, logical_type, nullable, required)


def _parse_link(value: object, path: str) -> _Link:
    link = _string_key_mapping(value, path)
    name = _required_text(link, "name", path)
    _validate_field_name(name, path)
    target = _string_key_mapping(link.get("target"), f"{path}.target")
    kind = _required_text(target, "kind", f"{path}.target")
    if kind != "ObjectType":
        raise RustGenError(f"{path}.target.kind must be 'ObjectType', got {kind!r}.")
    target_identity = _required_text(target, "identity", f"{path}.target")
    target_version = _required_text(target, "version", f"{path}.target")
    nullable = _optional_bool(link, "nullable", False, path)
    required = _optional_bool(link, "required", True, path)
    if not required and nullable:
        raise RustGenError(
            f"{path} is optional and nullable; the generator cannot preserve the distinct "
            "missing, null, and value states."
        )
    return _Link(name, target_identity, target_version, nullable, required)


def _string_key_mapping(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise RustGenError(f"{path} must be an object.")
    object_value = cast(Mapping[object, object], value)
    if any(not isinstance(key, str) for key in object_value):
        raise RustGenError(f"{path} contains a non-string object key.")
    return cast(Mapping[str, object], value)


def _required_text(mapping: Mapping[str, object], key: str, path: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise RustGenError(f"{path}.{key} must be a non-empty string.")
    return value


def _optional_bool(mapping: Mapping[str, object], key: str, default: bool, path: str) -> bool:
    value = mapping.get(key, default)
    if not isinstance(value, bool):
        raise RustGenError(f"{path}.{key} must be a boolean.")
    return value


def _rust_type_name(identity: str, path: str) -> str:
    final_segment = identity.rsplit(".", 1)[-1]
    parts = re.split(r"[^A-Za-z0-9]+", final_segment)
    rust_name = "".join(part[0].upper() + part[1:] for part in parts if part)
    if not _TYPE_NAME.fullmatch(rust_name):
        raise RustGenError(f"{path}.identity {identity!r} does not produce a valid Rust type name.")
    return rust_name


def _validate_field_name(name: str, path: str) -> None:
    if name == "_" or not _FIELD_NAME.fullmatch(name) or name in _RUST_KEYWORDS:
        raise RustGenError(f"{path}.name {name!r} is not a valid Rust field name.")


def _register_type_name(name: str, origin: str, emitted: dict[str, str]) -> None:
    if name in {"Option", "Self", "String"}:
        raise RustGenError(
            f"Rust type name {name!r} from {origin} shadows a prelude or reserved type."
        )
    prior_origin = emitted.get(name)
    if prior_origin is not None:
        raise RustGenError(
            f"Rust type name {name!r} is emitted for both {prior_origin} and {origin}."
        )
    emitted[name] = origin


def _constant_prefix(rust_name: str) -> str:
    separated = re.sub(r"(?<=[A-Z0-9])(?=[A-Z][a-z])|(?<=[a-z0-9])(?=[A-Z])", "_", rust_name)
    return separated.upper()


def _rust_field_type(base_type: str, *, required: bool, nullable: bool) -> str:
    return f"Option<{base_type}>" if not required or nullable else base_type


def _rust_string(value: str) -> str:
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
            escaped.append(f"\\u{{{codepoint:x}}}")
        else:
            escaped.append(character)
    escaped.append('"')
    return "".join(escaped)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the two-argument command-line generator."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ir_json", type=Path, help="minimal-IR JSON input")
    parser.add_argument("out_rs", type=Path, help="generated Rust source output")
    args = parser.parse_args(argv)
    try:
        document = cast(Mapping[str, object], json.loads(args.ir_json.read_text(encoding="utf-8")))
        generated = generate(document)
        args.out_rs.write_bytes(generated.encode("utf-8"))
    except (OSError, json.JSONDecodeError, RustGenError) as exc:
        print(f"rust-domain-gen: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
