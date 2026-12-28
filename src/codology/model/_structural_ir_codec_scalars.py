# pyright: reportUnusedFunction=false
# pyright: reportPrivateUsage=false
"""Exact scalar and enum decode/encode conversions for structural payloads."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Final, cast

from codology.model._structural_ir_codec_json import (
    _exc_description,
    _fail,
    _recode,
)
from codology.model._structural_ir_codec_types import (
    _INT64_MAX,
    _INT64_MIN,
    CodecEnumType,
    Money,
)
from codology.model._structural_ir_payload_validation import validate_scalar_payload
from codology.model._structural_ir_types import (
    ScalarFieldType,
    StructuralIrError,
)

_CURRENCY: Final = re.compile(r"[A-Z]{3}\Z")


def _decode_enum(field_type: CodecEnumType, wire: object, path: str) -> str:
    if field_type.open is None or field_type.members is None:
        _fail(
            "unsupported_descriptor",
            "enum open/closed policy and member list are required",
            path,
            "explicit open boolean and member list",
            "missing",
        )
    if type(wire) is not str:
        _fail("invalid_value", "enum wire value must be a string", path, "string member", wire)
    if not field_type.open and wire not in field_type.members:
        _fail(
            "closed_enum_unknown_member",
            "closed enum does not declare this member",
            path,
            "declared enum member",
            wire,
        )
    return wire


def _encode_enum(field_type: CodecEnumType, native: object, path: str) -> str:
    if field_type.open is None or field_type.members is None:
        _fail(
            "unsupported_descriptor",
            "enum open/closed policy and member list are required",
            path,
            "explicit open boolean and member list",
            "missing",
        )
    if type(native) is not str:
        _fail(
            "invalid_value",
            "enum native value must be a string",
            path,
            "string member",
            native,
        )
    return _decode_enum(field_type, native, path)


def _validated_scalar(field_type: ScalarFieldType, wire: object, path: str) -> None:
    """Reuse scalar domain validation while reporting the wire diagnostic code."""
    try:
        validate_scalar_payload(field_type, wire, path=path)
    except StructuralIrError as exc:
        _recode(exc, "invalid_value", _exc_description(exc))


def _decode_scalar(field_type: ScalarFieldType, wire: object, path: str) -> object:
    name = _supported_scalar(field_type.name, path)
    _validated_scalar(field_type, wire, path)
    if name in ("str", "bool"):
        return wire
    if isinstance(wire, str):
        if name == "int64":
            return int(wire)
        if name == "decimal":
            return Decimal(wire)
        if name == "date":
            return date.fromisoformat(wire)
        if name == "instant":
            return datetime.fromisoformat(wire.replace("Z", "+00:00")).astimezone(UTC)
    if isinstance(wire, dict):
        record = cast(dict[str, object], wire)
        if name == "money":
            return Money(
                int(str(record["minor_units"])),
                str(record["currency"]),
                int(str(record["minor_unit_scale"])),
            )
        if name == "duration":
            return int(str(record["value"]))
    return cast(object, wire)


def _encode_scalar(field_type: ScalarFieldType, native: object, path: str) -> object:
    name = _supported_scalar(field_type.name, path)
    if name == "str":
        wire: object = _require_exact_type(native, str, path, "string")
    elif name == "bool":
        wire = _require_exact_type(native, bool, path, "boolean")
    elif name in ("int64", "duration"):
        count = _require_int64(native, path)
        wire = str(count) if name == "int64" else {"value": str(count), "unit": "microsecond"}
    elif name == "decimal":
        wire = _encode_decimal(native, path)
    elif name == "money":
        wire = _encode_money(native, path)
    elif name == "date":
        wire = _encode_date(native, path)
    elif name == "instant":
        wire = _encode_instant(native, path)
    else:
        _fail(
            "unsupported_descriptor",
            "scalar has no exact codec descriptor",
            path,
            "supported scalar",
            name,
        )
    _validated_scalar(field_type, wire, path)
    return wire


def _supported_scalar(name: str, path: str) -> str:
    supported = {"str", "bool", "int64", "decimal", "money", "date", "instant", "duration"}
    if name not in supported:
        _fail(
            "unsupported_descriptor",
            "scalar has no exact portable wire grammar",
            path,
            "supported scalar",
            name,
        )
    return name


def _require_exact_type(native: object, expected: type[object], path: str, domain: str) -> object:
    if type(native) is not expected:
        _fail(
            "invalid_value",
            f"{domain} requires exact native type {expected.__name__}",
            path,
            expected.__name__,
            native,
        )
    return native


def _require_int64(native: object, path: str) -> int:
    if type(native) is not int:
        _fail(
            "invalid_value",
            "Int64 requires an exact Python int",
            path,
            "signed 64-bit integer",
            native,
        )
    if not _INT64_MIN <= native <= _INT64_MAX:
        _fail(
            "invalid_value",
            "Int64 native value is outside the signed 64-bit domain",
            path,
            f"[{_INT64_MIN}, {_INT64_MAX}]",
            native,
        )
    return native


def _encode_decimal(native: object, path: str) -> str:
    if not isinstance(native, Decimal):
        _fail(
            "invalid_value",
            "Decimal requires a decimal.Decimal value",
            path,
            "Decimal",
            native,
        )
    if not native.is_finite():
        _fail("invalid_value", "Decimal must be finite", path, "finite Decimal", native)
    exponent = native.as_tuple().exponent
    if not isinstance(exponent, int) or exponent > 0:
        _fail(
            "invalid_value",
            "Decimal has a non-canonical positive exponent",
            path,
            "scale 0..38",
            exponent,
        )
    if exponent < -38:
        _fail(
            "invalid_value",
            "Decimal scale exceeds the profile domain",
            path,
            "scale <= 38",
            f"scale {-exponent}",
        )
    if native.is_signed() and native.is_zero():
        _fail(
            "invalid_value",
            "negative zero is not an exact Decimal value",
            path,
            "non-negative zero spelling",
            native,
        )
    return format(native, "f")


def _encode_money(native: object, path: str) -> dict[str, object]:
    if not isinstance(native, Money):
        _fail(
            "invalid_value",
            "Money requires a Money value",
            path,
            "Money(minor_units, currency, minor_unit_scale)",
            native,
        )
    minor_units = _require_int64(native.minor_units, f"{path}/minor_units")
    if type(native.currency) is not str or _CURRENCY.fullmatch(native.currency) is None:
        _fail(
            "invalid_value",
            "Money currency must be three uppercase ASCII letters",
            f"{path}/currency",
            "[A-Z]{3}",
            native.currency,
        )
    if type(native.minor_unit_scale) is not int or not 0 <= native.minor_unit_scale <= 38:
        _fail(
            "invalid_value",
            "Money minor_unit_scale is out of range",
            f"{path}/minor_unit_scale",
            "0..38",
            native.minor_unit_scale,
        )
    return {
        "minor_units": str(minor_units),
        "currency": native.currency,
        "minor_unit_scale": str(native.minor_unit_scale),
    }


def _encode_date(native: object, path: str) -> str:
    if not isinstance(native, date) or isinstance(native, datetime):
        _fail("invalid_value", "Date requires a datetime.date value", path, "date", native)
    return f"{native.year:04d}-{native.month:02d}-{native.day:02d}"


def _encode_instant(native: object, path: str) -> str:
    if not isinstance(native, datetime):
        _fail(
            "invalid_value",
            "Instant requires an aware datetime value",
            path,
            "aware UTC datetime",
            native,
        )
    if native.tzinfo is None or native.utcoffset() is None:
        _fail(
            "invalid_value",
            "Instant requires a known offset",
            path,
            "offset-qualified datetime",
            "naive datetime",
        )
    try:
        utc_value = native.astimezone(UTC)
    except OverflowError:
        _fail(
            "invalid_value",
            "Instant normalization leaves the supported year range",
            path,
            "year 0001..9999",
            native.year,
        )
    return (
        f"{utc_value.year:04d}-{utc_value.month:02d}-{utc_value.day:02d}"
        f"T{utc_value.hour:02d}:{utc_value.minute:02d}:{utc_value.second:02d}"
        f".{utc_value.microsecond:06d}Z"
    )
