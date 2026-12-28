"""Versioned field descriptor parsing for structural IR."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import re
from typing import cast

from codology.model._structural_ir_types import (
    DESCRIPTOR_FORMAT_V2,
    EnumFieldType,
    FieldType,
    InlineValueType,
    ScalarFieldType,
    StructuralField,
    StructuralIrError,
    StructuralKey,
    StructuralScalarName,
    ValueReferenceType,
    _array,
    _boolean,
    _fail,
    _object,
    _optional_bool,
    _PendingEdge,
    _pointer,
    _text,
)

_SCALAR_NAMES = frozenset({"bool", "bytes", "float", "int", "str"})
_V2_SCALAR_NAMES = frozenset({"int64", "decimal", "money", "date", "instant", "duration"})
_MAX_INLINE_VALUE_DEPTH = 128
_V2_SAFE_ACTUAL = frozenset(
    {
        "dict",
        "list",
        "str",
        "int",
        "bool",
        "float",
        "NoneType",
        "_JsonObject",
        "_JsonArray",
        "present",
        "missing",
    }
)


def parse_fields(
    raw: object,
    path: str,
    identity: str,
    version: str,
    owner: StructuralKey,
    pending: list[_PendingEdge],
    descriptor_format: str,
    inline_depth: int = 0,
) -> tuple[StructuralField, ...]:
    try:
        return _parse_fields(
            raw, path, identity, version, owner, pending, descriptor_format, inline_depth
        )
    except StructuralIrError as error:
        actual = error.actual
        safe_actual: object = (
            actual
            if isinstance(actual, str) and actual in _V2_SAFE_ACTUAL
            else type(actual).__name__
        )
        if safe_actual is actual:
            raise
        error.actual = safe_actual
        detail = str(error)
        tail = f", got {actual!r}"
        if detail.endswith(tail):
            error.args = (detail[: -len(tail)] + f", got {safe_actual!r}",)
        raise


def _parse_fields(
    raw: object,
    path: str,
    identity: str,
    version: str,
    owner: StructuralKey,
    pending: list[_PendingEdge],
    descriptor_format: str,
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
        if descriptor_format == DESCRIPTOR_FORMAT_V2:
            for fact in ("required", "nullable"):
                if fact not in item:
                    _descriptor_fail(
                        "descriptor v2 requires explicit presence and nullability facts.",
                        _pointer(item_path, fact),
                        identity,
                        version,
                        "explicit boolean",
                        "missing",
                    )
        field_type = parse_field_type(
            item["type"],
            _pointer(item_path, "type"),
            identity,
            version,
            owner,
            pending,
            descriptor_format,
            inline_depth,
        )
        if descriptor_format == DESCRIPTOR_FORMAT_V2:
            required = _descriptor_boolean(
                item["required"], _pointer(item_path, "required"), identity, version
            )
            nullable = _descriptor_boolean(
                item["nullable"], _pointer(item_path, "nullable"), identity, version
            )
        else:
            required = _optional_bool(item, "required", item_path, identity, version)
            nullable = _optional_bool(item, "nullable", item_path, identity, version)
        unit = (
            _text(item["unit"], _pointer(item_path, "unit"), identity, version)
            if "unit" in item
            else None
        )
        if (
            isinstance(field_type, ScalarFieldType)
            and field_type.name == "duration"
            and unit != "microsecond"
        ):
            _descriptor_fail(
                "Duration fields require the exact microsecond unit.",
                _pointer(item_path, "unit"),
                identity,
                version,
                "microsecond",
                unit,
            )
        fields.append(StructuralField(name, field_type, required, nullable, unit, item_path))
    return tuple(sorted(fields, key=lambda field_item: field_item.name))


def parse_field_type(
    raw: object,
    path: str,
    identity: str,
    version: str,
    owner: StructuralKey,
    pending: list[_PendingEdge],
    descriptor_format: str,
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
            expected=("scalar", "enum", "valueRef", "inlineValue"),
            actual=raw_kind,
        )
    if raw_kind == "scalar":
        return _parse_scalar(value, path, identity, version, descriptor_format)
    if raw_kind == "enum":
        return _parse_enum(value, path, identity, version, descriptor_format)
    if raw_kind == "valueRef":
        item = _object(
            value,
            path=path,
            required=frozenset({"kind", "target"}),
            identity=identity,
            version=version,
        )
        target_path = _pointer(path, "target")
        target_item = _object(
            item["target"],
            path=target_path,
            required=frozenset({"identity", "version"}),
            identity=identity,
            version=version,
        )
        target = StructuralKey(
            _text(target_item["identity"], _pointer(target_path, "identity"), identity, version),
            _text(target_item["version"], _pointer(target_path, "version"), identity, version),
        )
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
            parse_fields(
                item["fields"],
                _pointer(path, "fields"),
                identity,
                version,
                owner,
                pending,
                descriptor_format,
                inline_depth + 1,
            )
        )
    _fail(
        "invalid_document",
        "field type kind is not defined by the selected descriptor profile.",
        path=_pointer(path, "kind"),
        identity=identity,
        version=version,
        expected=("scalar", "enum", "valueRef", "inlineValue"),
        actual=raw_kind,
    )


def _parse_scalar(
    value: dict[str, object], path: str, identity: str, version: str, descriptor_format: str
) -> ScalarFieldType:
    item = _object(
        value,
        path=path,
        required=frozenset({"kind", "name"}),
        optional=frozenset({"constraints"}),
        identity=identity,
        version=version,
    )
    name = _text(item["name"], _pointer(path, "name"), identity, version)
    constraints = item.get("constraints")
    if name in _SCALAR_NAMES:
        if "constraints" in item:
            _descriptor_fail(
                "legacy scalar descriptors do not accept v2 constraint metadata.",
                _pointer(path, "constraints"),
                identity,
                version,
                "no constraints property",
                constraints,
            )
        return ScalarFieldType(cast(StructuralScalarName, name))
    if name not in _V2_SCALAR_NAMES:
        _fail(
            "unsupported_fact",
            "the field scalar has no faithful representation in the descriptor profile.",
            path=_pointer(path, "name"),
            identity=identity,
            version=version,
            expected=tuple(sorted(_SCALAR_NAMES | _V2_SCALAR_NAMES)),
            actual=name,
        )
    if descriptor_format != DESCRIPTOR_FORMAT_V2:
        _descriptor_fail(
            "typed scalar metadata requires descriptorFormat /2.",
            "/descriptorFormat",
            identity,
            version,
            DESCRIPTOR_FORMAT_V2,
            descriptor_format,
        )
    if name == "decimal":
        metadata = _constraint_object(
            constraints if "constraints" in item else {},
            _pointer(path, "constraints"),
            {"precision", "scale"},
            identity,
            version,
        )
        precision = _constraint_integer(
            metadata["precision"],
            _pointer(_pointer(path, "constraints"), "precision"),
            identity,
            version,
            1,
            38,
        )
        scale = _constraint_integer(
            metadata["scale"],
            _pointer(_pointer(path, "constraints"), "scale"),
            identity,
            version,
            0,
            38,
        )
        return ScalarFieldType("decimal", precision=precision, scale=scale)
    if name == "money":
        metadata = _constraint_object(
            constraints if "constraints" in item else {},
            _pointer(path, "constraints"),
            {"currency", "minor_unit_scale"},
            identity,
            version,
        )
        currency_path = _pointer(_pointer(path, "constraints"), "currency")
        currency = _text(metadata["currency"], currency_path, identity, version)
        if re.fullmatch(r"[A-Z]{3}", currency) is None:
            _descriptor_fail(
                "Money currency must be three uppercase ASCII letters.",
                currency_path,
                identity,
                version,
                "[A-Z]{3}",
                currency,
            )
        minor_unit_scale = _constraint_integer(
            metadata["minor_unit_scale"],
            _pointer(_pointer(path, "constraints"), "minor_unit_scale"),
            identity,
            version,
            0,
            38,
        )
        return ScalarFieldType("money", currency=currency, minor_unit_scale=minor_unit_scale)
    if "constraints" in item:
        _descriptor_fail(
            "this scalar descriptor does not define additional constraint metadata.",
            _pointer(path, "constraints"),
            identity,
            version,
            "no constraints property",
            constraints,
        )
    return ScalarFieldType(cast(StructuralScalarName, name))


def _parse_enum(
    value: dict[str, object], path: str, identity: str, version: str, descriptor_format: str
) -> EnumFieldType:
    if descriptor_format != DESCRIPTOR_FORMAT_V2:
        _descriptor_fail(
            "enum descriptors require descriptorFormat /2.",
            "/descriptorFormat",
            identity,
            version,
            DESCRIPTOR_FORMAT_V2,
            descriptor_format,
        )
    item = _constraint_object(value, path, {"kind", "open", "members"}, identity, version)
    open_value = _boolean(item["open"], _pointer(path, "open"), identity, version)
    raw_members = _array(item["members"], _pointer(path, "members"), identity, version)
    members = tuple(
        _text(member, _pointer(_pointer(path, "members"), index), identity, version)
        for index, member in enumerate(raw_members)
    )
    if len(set(members)) != len(members):
        _descriptor_fail(
            "enum member tokens must be unique.",
            _pointer(path, "members"),
            identity,
            version,
            "unique member tokens",
            members,
        )
    return EnumFieldType(open_value, members)


def _constraint_object(
    value: object,
    path: str,
    required: set[str],
    identity: str,
    version: str,
) -> dict[str, object]:
    if not isinstance(value, dict):
        _descriptor_fail(
            "required descriptor constraints are missing or malformed.",
            path,
            identity,
            version,
            "object",
            type(value).__name__,
        )
    item = cast(dict[str, object], value)
    unknown = sorted(set(item).difference(required))
    if unknown:
        _descriptor_fail(
            "descriptor constraints contain an unknown property.",
            _pointer(path, unknown[0]),
            identity,
            version,
            tuple(sorted(required)),
            unknown[0],
        )
    missing = sorted(required.difference(item))
    if missing:
        _descriptor_fail(
            "required descriptor constraint is missing.",
            _pointer(path, missing[0]),
            identity,
            version,
            "present constraint",
            "missing",
        )
    return item


def _constraint_integer(
    value: object,
    path: str,
    identity: str,
    version: str,
    minimum: int,
    maximum: int,
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        _descriptor_fail(
            "descriptor constraint is outside its supported exact range.",
            path,
            identity,
            version,
            f"integer from {minimum} through {maximum}",
            value,
        )
    return cast(int, value)


def _descriptor_boolean(
    value: object,
    path: str,
    identity: str,
    version: str,
) -> bool:
    if type(value) is not bool:
        _descriptor_fail(
            "descriptor presence metadata must be boolean.",
            path,
            identity,
            version,
            "boolean",
            value,
        )
    return cast(bool, value)


def _descriptor_fail(
    message: str,
    path: str,
    identity: str,
    version: str,
    expected: object,
    actual: object,
) -> None:
    _fail(
        "invalid_descriptor",
        message,
        path=path,
        identity=identity,
        version=version,
        expected=expected,
        actual=type(actual).__name__,
    )
