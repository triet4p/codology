"""Encode and decode one object-instance payload from a minimal IR document.

Minimal IR fields do not identify key fields, so a typed reference key is
validated as a typed subset of its target's declared fields. Required target
fields must be present; optional target fields may be omitted.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, cast

WIRE_FORMAT: Final = "codology.wire.seed/1"
_I64_MIN: Final = -(2**63)
_I64_MAX: Final = 2**63 - 1
_INT64: Final = re.compile(r"-?(?:0|[1-9][0-9]*)\Z")


class WireSeedError(Exception):
    """A seed payload or its IR definition violates the wire contract."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"wire seed path {path!r}: {message}")
        self.path = path


class UnsupportedWireFormat(WireSeedError):
    """The payload declares a wire format this codec does not implement."""


class UnknownDefinition(WireSeedError):
    """The payload or link refers to an absent exact definition version."""


class UnknownField(WireSeedError):
    """The instance contains a field or link not declared by its object type."""


class MissingRequired(WireSeedError):
    """A required field, link, or payload member is absent."""


class NullNotAllowed(WireSeedError):
    """A present value is null where the IR does not permit null."""


class BadInt64Value(WireSeedError):
    """An integer is not canonical signed-64-bit wire data."""


class WrongValueType(WireSeedError):
    """A native or wire value has the wrong exact Python/JSON type."""


class RefMismatch(WireSeedError):
    """A typed reference does not match the link's exact target definition."""


class BadRefKey(WireSeedError):
    """A typed reference key is not a valid subset of its target fields."""


class UnsupportedLogicalType(WireSeedError):
    """A used field has a logical type without a seed wire representation."""


@dataclass(frozen=True, slots=True)
class SeedRef:
    """A typed reference to one exact definition and its immutable seed key."""

    kind: str
    identity: str
    version: str
    key: Mapping[str, object]

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", MappingProxyType(dict(self.key)))


@dataclass(frozen=True, slots=True)
class SeedInstance:
    """One decoded object instance with an immutable field-and-link mapping."""

    identity: str
    version: str
    values: Mapping[str, object]

    def __post_init__(self) -> None:
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))


def encode_payload(
    ir_doc: Mapping[str, object],
    identity: str,
    version: str,
    values: Mapping[str, object],
) -> dict[str, object]:
    """Encode one instance mapping as a JSON-ready wire seed payload."""
    definition = _object_type(ir_doc, identity, version, path="definition")

    fields = _named_entries(definition, "fields", f"{identity}@{version}.fields")
    links = _named_entries(definition, "links", f"{identity}@{version}.links")
    _validate_names(values, fields, links, "values")
    _validate_required(values, fields, "values", _field_required)
    _validate_required(values, links, "values", _link_required)

    wire_fields: dict[str, object] = {}
    for name, value in values.items():
        path = f"fields.{name}"
        if name in fields:
            wire_fields[name] = _encode_scalar(fields[name], value, path)
        else:
            wire_fields[name] = _encode_ref(ir_doc, links[name], value, path)

    return {
        "wireFormat": WIRE_FORMAT,
        "identity": identity,
        "version": version,
        "fields": wire_fields,
    }


def decode_payload(ir_doc: Mapping[str, object], payload: Mapping[str, object]) -> SeedInstance:
    """Decode one wire payload using the exact definition in ``ir_doc``."""
    allowed = {"wireFormat", "identity", "version", "fields"}
    for name in payload:
        if type(name) is not str or name not in allowed:
            raise UnknownField(f"payload.{name}", "unknown payload member")
    for name in allowed:
        if name not in payload:
            raise MissingRequired(f"payload.{name}", "required payload member is absent")

    if type(payload["wireFormat"]) is not str or payload["wireFormat"] != WIRE_FORMAT:
        raise UnsupportedWireFormat("wireFormat", "unsupported wire format")
    identity = payload["identity"]
    version = payload["version"]
    if type(identity) is not str or type(version) is not str:
        raise UnknownDefinition(
            "payload.identity/version", "definition identity and version must be strings"
        )
    definition = _object_type(ir_doc, identity, version, path="payload.identity/version")

    raw_wire_fields = payload["fields"]
    if not isinstance(raw_wire_fields, Mapping):
        raise WrongValueType("fields", "payload fields must be a mapping")
    wire_fields = cast(Mapping[str, object], raw_wire_fields)
    fields = _named_entries(definition, "fields", f"{identity}@{version}.fields")
    links = _named_entries(definition, "links", f"{identity}@{version}.links")
    _validate_names(wire_fields, fields, links, "fields")
    _validate_required(wire_fields, fields, "fields", _field_required)
    _validate_required(wire_fields, links, "fields", _link_required)

    values: dict[str, object] = {}
    for name, value in wire_fields.items():
        path = f"fields.{name}"
        if name in fields:
            values[name] = _decode_scalar(fields[name], value, path)
        else:
            values[name] = _decode_ref(ir_doc, links[name], value, path)
    return SeedInstance(identity, version, values)


def _object_type(
    ir_doc: Mapping[str, object], identity: str, version: str, *, path: str
) -> Mapping[str, object]:
    definitions = ir_doc.get("objectTypes")
    if isinstance(definitions, list):
        for raw_definition in cast(list[object], definitions):
            if not isinstance(raw_definition, Mapping):
                continue
            definition = cast(Mapping[str, object], raw_definition)
            if (
                definition.get("kind") == "ObjectType"
                and definition.get("identity") == identity
                and definition.get("version") == version
            ):
                return definition
    raise UnknownDefinition(path, f"unknown object type {identity!r}@{version!r}")


def _named_entries(
    definition: Mapping[str, object], member: str, path: str
) -> dict[str, Mapping[str, object]]:
    raw_entries = definition.get(member, [])
    if not isinstance(raw_entries, list):
        raise UnknownDefinition(path, f"IR {member} must be a list")
    entries: dict[str, Mapping[str, object]] = {}
    for index, entry in enumerate(cast(list[object], raw_entries)):
        entry_path = f"{path}[{index}]"
        if not isinstance(entry, Mapping):
            raise UnknownDefinition(entry_path, "IR entry must have a string name")
        typed_entry = cast(Mapping[str, object], entry)
        if type(typed_entry.get("name")) is not str:
            raise UnknownDefinition(entry_path, "IR entry must have a string name")
        name = cast(str, typed_entry["name"])
        if name in entries:
            raise UnknownDefinition(f"{path}.{name}", "duplicate IR entry name")
        entries[name] = typed_entry
    return entries


def _validate_names(
    values: Mapping[str, object],
    fields: Mapping[str, Mapping[str, object]],
    links: Mapping[str, Mapping[str, object]],
    path: str,
) -> None:
    for name in values:
        if type(name) is not str or (name not in fields and name not in links):
            raise UnknownField(f"{path}.{name}", "unknown field or link")


def _validate_required(
    values: Mapping[str, object],
    definitions: Mapping[str, Mapping[str, object]],
    path: str,
    required: Callable[[Mapping[str, object], str], bool],
) -> None:
    for name, definition in definitions.items():
        if required(definition, f"{path}.{name}") and name not in values:
            raise MissingRequired(f"{path}.{name}", "required value is absent")


def _field_required(definition: Mapping[str, object], path: str) -> bool:
    value = definition.get("required", True)
    if type(value) is not bool:
        raise UnknownDefinition(path, "IR required marker must be a boolean")
    return value


def _link_required(definition: Mapping[str, object], path: str) -> bool:
    return _field_required(definition, path)


def _nullable(definition: Mapping[str, object], path: str) -> bool:
    value = definition.get("nullable", False)
    if type(value) is not bool:
        raise UnknownDefinition(path, "IR nullable marker must be a boolean")
    return value


def _logical_type(definition: Mapping[str, object], path: str) -> str:
    value = definition.get("logicalType")
    if type(value) is not str:
        raise UnsupportedLogicalType(path, "IR logical type is absent or not a string")
    if value not in {"int", "str", "bool"}:
        raise UnsupportedLogicalType(path, f"logical type {value!r} is unsupported")
    return value


def _encode_scalar(definition: Mapping[str, object], value: object, path: str) -> object:
    logical_type = _logical_type(definition, path)
    if value is None:
        if _nullable(definition, path):
            return None
        raise NullNotAllowed(path, "null is not allowed")
    if logical_type == "int":
        if type(value) is not int:
            raise WrongValueType(path, "INTEGER values must be exact Python int values")
        if not _I64_MIN <= value <= _I64_MAX:
            raise BadInt64Value(path, "integer is outside the signed 64-bit range")
        return str(value)
    if logical_type == "str":
        if type(value) is not str:
            raise WrongValueType(path, "TEXT values must be exact Python str values")
        return value
    if type(value) is not bool:
        raise WrongValueType(path, "BOOLEAN values must be exact Python bool values")
    return value


def _decode_scalar(definition: Mapping[str, object], value: object, path: str) -> object:
    logical_type = _logical_type(definition, path)
    if value is None:
        if _nullable(definition, path):
            return None
        raise NullNotAllowed(path, "null is not allowed")
    if logical_type == "int":
        if type(value) is not str or _INT64.fullmatch(value) is None or value == "-0":
            raise BadInt64Value(path, "wire INTEGER must be a canonical decimal string")
        integer = int(value)
        if not _I64_MIN <= integer <= _I64_MAX:
            raise BadInt64Value(path, "wire INTEGER is outside the signed 64-bit range")
        return integer
    if logical_type == "str":
        if type(value) is not str:
            raise WrongValueType(path, "wire TEXT values must be JSON strings")
        return value
    if type(value) is not bool:
        raise WrongValueType(path, "wire BOOLEAN values must be JSON booleans")
    return value


def _link_target(definition: Mapping[str, object], path: str) -> tuple[str, str, str]:
    raw_target = definition.get("target")
    if not isinstance(raw_target, Mapping):
        raise UnknownDefinition(path, "IR link target must be an object")
    target = cast(Mapping[str, object], raw_target)
    kind = target.get("kind")
    identity = target.get("identity")
    version = target.get("version")
    if type(kind) is not str or type(identity) is not str or type(version) is not str:
        raise UnknownDefinition(path, "IR link target must declare kind, identity, and version")
    return kind, identity, version


def _encode_ref(
    ir_doc: Mapping[str, object], link: Mapping[str, object], value: object, path: str
) -> dict[str, object]:
    if not isinstance(value, SeedRef):
        raise WrongValueType(path, "link values must be SeedRef instances")
    expected = _link_target(link, path)
    actual = (value.kind, value.identity, value.version)
    if actual != expected:
        raise RefMismatch(path, f"reference target {actual!r} does not match {expected!r}")
    target = _object_type(ir_doc, expected[1], expected[2], path=f"{path}.target")
    key = _encode_key(target, value.key, f"{path}.key")
    return {"kind": value.kind, "identity": value.identity, "version": value.version, "key": key}


def _decode_ref(
    ir_doc: Mapping[str, object], link: Mapping[str, object], value: object, path: str
) -> SeedRef:
    if not isinstance(value, Mapping):
        raise BadRefKey(path, "wire reference must be an object")
    reference = cast(Mapping[str, object], value)
    expected_keys = {"kind", "identity", "version", "key"}
    if set(reference) != expected_keys:
        raise BadRefKey(path, "wire reference must have exactly kind, identity, version, and key")
    expected = _link_target(link, path)
    actual = (reference["kind"], reference["identity"], reference["version"])
    if actual != expected:
        raise RefMismatch(path, f"reference target {actual!r} does not match {expected!r}")
    target = _object_type(ir_doc, expected[1], expected[2], path=f"{path}.target")
    key = reference["key"]
    if not isinstance(key, Mapping):
        raise BadRefKey(f"{path}.key", "wire reference key must be an object")
    native_key = _decode_key(target, cast(Mapping[str, object], key), f"{path}.key")
    return SeedRef(expected[0], expected[1], expected[2], native_key)


def _target_fields(definition: Mapping[str, object], path: str) -> dict[str, Mapping[str, object]]:
    return _named_entries(definition, "fields", path)


def _validate_key_names(
    key: Mapping[str, object], fields: Mapping[str, Mapping[str, object]], path: str
) -> None:
    for name in key:
        if type(name) is not str or name not in fields:
            raise BadRefKey(f"{path}.{name}", "reference key name is not a target field")
    for name, definition in fields.items():
        if _field_required(definition, f"{path}.{name}") and name not in key:
            raise BadRefKey(f"{path}.{name}", "required target field is absent from reference key")


def _encode_key(
    target: Mapping[str, object],
    key: Mapping[str, object],
    path: str,
) -> dict[str, object]:
    fields = _target_fields(target, f"{path}.target.fields")
    _validate_key_names(key, fields, path)
    return {
        name: _encode_scalar(fields[name], value, f"{path}.{name}") for name, value in key.items()
    }


def _decode_key(
    target: Mapping[str, object],
    key: Mapping[str, object],
    path: str,
) -> dict[str, object]:
    fields = _target_fields(target, f"{path}.target.fields")
    _validate_key_names(key, fields, path)
    return {
        name: _decode_scalar(fields[name], value, f"{path}.{name}") for name, value in key.items()
    }


__all__ = [
    "BadInt64Value",
    "BadRefKey",
    "MissingRequired",
    "NullNotAllowed",
    "RefMismatch",
    "SeedInstance",
    "SeedRef",
    "UnknownDefinition",
    "UnknownField",
    "UnsupportedLogicalType",
    "UnsupportedWireFormat",
    "WIRE_FORMAT",
    "WireSeedError",
    "WrongValueType",
    "decode_payload",
    "encode_payload",
]
