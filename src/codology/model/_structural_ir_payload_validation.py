"""Constraint-only validation for values governed by structural descriptors."""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime
from typing import Never, cast

from codology.model._structural_ir_types import EnumFieldType, ScalarFieldType, StructuralIrError

_INT64 = re.compile(r"(?:0|[1-9][0-9]*|-[1-9][0-9]*)\Z")
_DECIMAL = re.compile(r"(-?)(0|[1-9][0-9]*)(?:\.([0-9]+))?\Z")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_INSTANT = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.([0-9]{1,6}))?(Z|[+-][0-9]{2}:[0-9]{2})\Z"
)


def validate_scalar_payload(
    field_type: ScalarFieldType | EnumFieldType,
    value: object,
    *,
    path: str,
) -> None:
    """Validate one JSON value against scalar/enum descriptor constraints.

    This does not encode, decode, normalize, or coerce the value. It exists so
    callers can distinguish a malformed IR descriptor from a value that
    violates an already-valid descriptor.
    """
    if isinstance(field_type, EnumFieldType):
        if not isinstance(value, str):
            _invalid(path, "enum value must be a string", "string", value)
        if not field_type.open and value not in field_type.members:
            _invalid(path, "closed enum value is not a declared member", field_type.members, value)
        return

    name = field_type.name
    if name == "int64":
        _int64(value, path)
        return
    if name == "decimal":
        _decimal(value, field_type.precision, field_type.scale, path)
        return
    if name == "money":
        _money(value, field_type.currency, field_type.minor_unit_scale, path)
        return
    if name == "date":
        _date(value, path)
        return
    if name == "instant":
        _instant(value, path)
        return
    if name == "duration":
        if not isinstance(value, dict):
            _invalid(path, "Duration requires value and unit members", "{value, unit}", value)
        duration = cast(dict[str, object], value)
        if set(duration) != {"value", "unit"}:
            _invalid(
                path,
                "Duration requires value and unit members",
                "{value, unit}",
                duration,
            )
        if duration.get("unit") != "microsecond":
            _invalid(f"{path}/unit", "Duration unit is exact", "microsecond", duration.get("unit"))
        _int64(duration.get("value"), f"{path}/value")
        return
    if name == "bool":
        if type(value) is not bool:
            _invalid(path, "boolean scalar has the wrong JSON type", "boolean", value)
        return
    if name == "str":
        if not isinstance(value, str):
            _invalid(path, "string scalar has the wrong JSON type", "string", value)
        return
    if name == "int":
        if type(value) is not int:
            _invalid(path, "integer scalar has the wrong JSON type", "integer", value)
        return
    if name == "float":
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            _invalid(
                path,
                "float scalar must be a finite JSON number",
                "finite number",
                value,
            )
        return
    _invalid(
        path, "scalar has no exact payload grammar in this validator", "supported scalar", name
    )


def _int64(value: object, path: str) -> None:
    if not isinstance(value, str) or _INT64.fullmatch(value) is None:
        _invalid(
            path,
            "Int64 requires canonical signed decimal text",
            "Int64 string",
            value,
        )
    try:
        number = int(value)
    except ValueError:
        _invalid(path, "Int64 value is out of range", "signed 64-bit integer", "too many digits")
    if not -(2**63) <= number <= 2**63 - 1:
        _invalid(path, "Int64 value is out of range", "signed 64-bit integer", value)


def _decimal(value: object, precision: int | None, scale: int | None, path: str) -> None:
    if not isinstance(value, str):
        _invalid(path, "Decimal requires exact decimal text", "Decimal string", value)
    match = _DECIMAL.fullmatch(value)
    if match is None:
        _invalid(
            path,
            "Decimal text is not in the exact profile grammar",
            "plain decimal text",
            value,
        )
    sign, integer, fraction = match.groups()
    fraction = fraction or ""
    if sign == "-" and not any(char != "0" for char in integer + fraction):
        _invalid(
            path,
            "negative zero is not an exact Decimal value",
            "non-negative zero spelling",
            value,
        )
    actual_scale = len(fraction)
    coefficient = (integer + fraction).lstrip("0") or "0"
    actual_precision = len(coefficient)
    max_precision = 38 if precision is None else precision
    scale_ok = actual_scale <= 38 if scale is None else actual_scale == scale
    if actual_precision > max_precision or not scale_ok:
        expected_scale = "scale <= 38" if scale is None else f"exact scale {scale}"
        _invalid(
            path,
            "Decimal value violates its declared precision or scale",
            f"precision <= {max_precision}, {expected_scale}",
            value,
        )


def _money(value: object, currency: str | None, minor_unit_scale: int | None, path: str) -> None:
    if not isinstance(value, dict):
        _invalid(
            path,
            "Money requires exactly its three profile members",
            "{minor_units, currency, minor_unit_scale}",
            value,
        )
    money = cast(dict[str, object], value)
    if set(money) != {"minor_units", "currency", "minor_unit_scale"}:
        _invalid(
            path,
            "Money requires exactly its three profile members",
            "{minor_units, currency, minor_unit_scale}",
            money,
        )
    _int64(money.get("minor_units"), f"{path}/minor_units")
    scale = money.get("minor_unit_scale")
    if not isinstance(scale, str) or not re.fullmatch(r"(?:0|[1-9][0-9]*)", scale):
        _invalid(
            f"{path}/minor_unit_scale",
            "Money scale is not canonical unsigned text",
            "0..38",
            scale,
        )
    currency_wire = money.get("currency")
    if currency is None:
        if not isinstance(currency_wire, str) or re.fullmatch(r"[A-Z]{3}", currency_wire) is None:
            _invalid(
                f"{path}/currency",
                "Money currency is not a three-letter uppercase ASCII code",
                "[A-Z]{3}",
                currency_wire,
            )
    elif currency_wire != currency:
        _invalid(
            path,
            "Money value does not match its exact currency and unit scale",
            f"{currency} / {minor_unit_scale}",
            "money value",
        )
    if minor_unit_scale is None:
        if len(scale) > 2 or int(scale) > 38:
            _invalid(
                f"{path}/minor_unit_scale",
                "Money scale is out of range",
                "0..38",
                scale,
            )
    elif scale != str(minor_unit_scale):
        _invalid(
            path,
            "Money value does not match its exact currency and unit scale",
            f"{currency} / {minor_unit_scale}",
            "money value",
        )


def _date(value: object, path: str) -> None:
    if not isinstance(value, str) or _DATE.fullmatch(value) is None:
        _invalid(path, "Date requires exact YYYY-MM-DD text", "YYYY-MM-DD", value)
    try:
        date.fromisoformat(value)
    except ValueError:
        _invalid(path, "Date is not a Gregorian calendar day", "valid YYYY-MM-DD", value)


def _safe_actual(value: object) -> str:
    return type(value).__name__


def _instant(value: object, path: str) -> None:
    if not isinstance(value, str):
        _invalid(
            path,
            "Instant requires offset-qualified timestamp text",
            "Instant string",
            value,
        )
    match = _INSTANT.fullmatch(value)
    if match is None:
        _invalid(
            path,
            "Instant text is outside the exact profile grammar",
            "offset-qualified microsecond timestamp",
            value,
        )
    day, hour, minute, second, _fraction, zone = match.groups()
    if zone != "Z":
        offset_hour = int(zone[1:3])
        offset_minute = int(zone[4:6])
        if (
            offset_hour > 14
            or offset_minute > 59
            or (offset_hour == 14 and offset_minute != 0)
            or zone == "-00:00"
        ):
            _invalid(
                path,
                "Instant offset is not a supported known offset",
                "offset up to ±14:00",
                zone,
            )
    try:
        date.fromisoformat(day)
        hour_value, minute_value, second_value = int(hour), int(minute), int(second)
        if hour_value > 23 or minute_value > 59 or second_value > 59:
            raise ValueError
        normalized = value.replace("Z", "+00:00")
        instant = datetime.fromisoformat(normalized)
        offset = instant.utcoffset()
        if offset is None or zone == "-00:00" or abs(offset.total_seconds()) > 14 * 60 * 60:
            raise ValueError
        zone_minutes = abs(offset.total_seconds()) / 60
        if zone_minutes == 14 * 60 and offset.total_seconds() % 3600 != 0:
            raise ValueError
        instant.astimezone(UTC)
    except (OverflowError, ValueError):
        _invalid(
            path,
            "Instant is not a supported known point in time",
            "valid UTC-normalizable timestamp",
            value,
        )


def _invalid(path: str, message: str, expected: object, actual: object) -> Never:
    raise StructuralIrError(
        "payload_invalid",
        message,
        path=path,
        expected=expected,
        actual=_safe_actual(actual),
    )
