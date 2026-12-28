"""Shared Rust conversion declarations emitted into every generated codec adapter."""

from __future__ import annotations

from typing import Final

SUPPORT_RUST: Final[str] = """\
fn codec_fail(
    code: &'static str, path: String, expected: &'static str, actual: &'static str,
) -> StructuralIrError {
    StructuralIrError {
        code: code.to_owned(), path, identity: None, version: None, kind: None,
        owner: None, expected: Some(expected.to_owned()),
        actual: Some(actual.to_owned()),
        message: "generated domain conversion rejects a mismatched native value".to_owned(),
    }
}

fn codec_field_path(path: &str, name: &str) -> String {
    format!("{}/{}", path, name.replace('~', "~0").replace('/', "~1"))
}

fn codec_native_tag(native: &NativeValue) -> &'static str {
    match native {
        NativeValue::Str(_) | NativeValue::Enum(_) => "string",
        NativeValue::Bool(_) => "boolean",
        NativeValue::Int64(_) => "integer",
        NativeValue::Decimal(_) => "decimal",
        NativeValue::Money(_) => "money",
        NativeValue::Date(_) => "date",
        NativeValue::Instant(_) => "instant",
        NativeValue::Duration(_) => "duration",
        NativeValue::Value(_) => "object",
        NativeValue::Collection { .. } => "array",
        NativeValue::Ref(_) => "WireRef",
    }
}

fn codec_required<'a>(
    state: Option<&'a FieldState<NativeValue>>, path: &str,
) -> Result<&'a NativeValue, StructuralIrError> {
    match state {
        Some(FieldState::Value(value)) => Ok(value),
        None | Some(FieldState::Missing) => Err(codec_fail(
            "missing_required", path.to_owned(), "present value", "missing")),
        Some(FieldState::Null) => Err(codec_fail(
            "null_not_allowed", path.to_owned(), "non-null value", "null")),
    }
}

pub fn codec_definition(
    identity: &str, version: &str,
) -> Result<CodecDefinition, StructuralIrError> {
    let document = StructuralIrDocument::load_str(SOURCE_IR)?;
    let key_shapes: BTreeMap<StructuralKey, CodecKeyShape> = document
        .object_types()
        .iter()
        .filter(|item| item.key_type.is_some())
        .map(|item| (item.key(), CodecKeyShape::Scalar(CodecScalarType::Str)))
        .collect();
    let reference = document.lookup(identity, version).ok_or_else(|| {
        codec_fail("wrong_definition", "/identity".to_owned(), "declared definition", "missing")
    })?;
    codec_definition_from_structural(reference, Some(&document), &key_shapes)
}

pub fn codec_canonical_wire_bytes(wire: &Value) -> Vec<u8> {
    canonical_wire_bytes(wire)
}

fn codec_scalar_str_from_native(
    native: &NativeValue, path: &str,
) -> Result<String, StructuralIrError> {
    let NativeValue::Str(value) = native else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "string", codec_native_tag(native)));
    };
    Ok(value.clone())
}

fn codec_scalar_str_to_native(
    value: &String, _path: &str,
) -> Result<NativeValue, StructuralIrError> {
    Ok(NativeValue::Str(value.to_owned()))
}

fn codec_scalar_bool_from_native(
    native: &NativeValue, path: &str,
) -> Result<bool, StructuralIrError> {
    let NativeValue::Bool(value) = native else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "boolean", codec_native_tag(native)));
    };
    Ok(*value)
}

fn codec_scalar_bool_to_native(
    value: &bool, _path: &str,
) -> Result<NativeValue, StructuralIrError> {
    Ok(NativeValue::Bool(*value))
}

fn codec_scalar_int64_from_native(
    native: &NativeValue, path: &str,
) -> Result<i64, StructuralIrError> {
    let NativeValue::Int64(value) = native else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "integer", codec_native_tag(native)));
    };
    Ok(*value)
}

fn codec_scalar_int64_to_native(
    value: &i64, _path: &str,
) -> Result<NativeValue, StructuralIrError> {
    Ok(NativeValue::Int64(*value))
}

fn codec_scalar_decimal_from_native(
    native: &NativeValue, path: &str,
) -> Result<String, StructuralIrError> {
    let NativeValue::Decimal(decimal) = native else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "decimal", codec_native_tag(native)));
    };
    Ok(decimal.as_wire())
}

fn codec_scalar_decimal_to_native(
    value: &String, path: &str,
) -> Result<NativeValue, StructuralIrError> {
    let Some(decimal) = ExactDecimal::parse(value) else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "exact decimal text", "string"));
    };
    Ok(NativeValue::Decimal(decimal))
}

fn codec_scalar_money_from_native(
    native: &NativeValue, path: &str, scale: u8,
) -> Result<String, StructuralIrError> {
    let NativeValue::Money(money) = native else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "money", codec_native_tag(native)));
    };
    if money.minor_unit_scale != scale {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "declared minor unit scale", "string"));
    }
    let negative = money.minor_units < 0;
    let digits = money.minor_units.unsigned_abs().to_string();
    let width = usize::from(scale);
    let padded_width = width + 1;
    let padded = if digits.len() > padded_width {
        digits
    } else {
        format!("{:0>width$}", digits, width = padded_width)
    };
    let (integer, fraction) = padded.split_at(padded.len() - width);
    let text = if width == 0 {
        integer.to_owned()
    } else {
        format!("{integer}.{fraction}")
    };
    Ok(if negative { format!("-{text}") } else { text })
}

fn codec_scalar_money_to_native(
    value: &String, path: &str, currency: &str, scale: u8,
) -> Result<NativeValue, StructuralIrError> {
    let (negative, digits) = match value.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, value.as_str()),
    };
    let width = usize::from(scale);
    let (integer, fraction) = match digits.split_once('.') {
        Some((head, tail)) if width > 0 => (head, tail),
        Some(_) => return Err(codec_fail(
            "invalid_value", path.to_owned(), "exact money decimal text", "string")),
        None => (digits, ""),
    };
    if fraction.len() != width
        || integer.is_empty()
        || !integer.bytes().all(|byte| byte.is_ascii_digit())
        || !fraction.bytes().all(|byte| byte.is_ascii_digit())
    {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "exact money decimal text", "string"));
    }
    let units: i128 = format!("{integer}{fraction}").parse().map_err(|_| {
        codec_fail("invalid_value", path.to_owned(), "i64 minor units", "string")
    })?;
    let signed = if negative { -units } else { units };
    let Ok(minor_units) = i64::try_from(signed) else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "i64 minor units", "string"));
    };
    let money = Money {
        minor_units,
        currency: currency.to_owned(),
        minor_unit_scale: scale,
    };
    Ok(NativeValue::Money(money))
}

fn codec_scalar_date_from_native(
    native: &NativeValue, path: &str,
) -> Result<String, StructuralIrError> {
    let NativeValue::Date(value) = native else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "date", codec_native_tag(native)));
    };
    Ok(value.as_str().to_owned())
}

fn codec_scalar_date_to_native(
    value: &String, path: &str,
) -> Result<NativeValue, StructuralIrError> {
    let Some(date) = ExactDate::parse(value) else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "valid date text", "string"));
    };
    Ok(NativeValue::Date(date))
}

fn codec_scalar_instant_from_native(
    native: &NativeValue, path: &str,
) -> Result<String, StructuralIrError> {
    let NativeValue::Instant(value) = native else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "instant", codec_native_tag(native)));
    };
    Ok(value.as_str().to_owned())
}

fn codec_scalar_instant_to_native(
    value: &String, path: &str,
) -> Result<NativeValue, StructuralIrError> {
    let Some(instant) = ExactInstant::parse(value) else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "valid instant text", "string"));
    };
    Ok(NativeValue::Instant(instant))
}

fn codec_scalar_duration_from_native(
    native: &NativeValue, path: &str,
) -> Result<i64, StructuralIrError> {
    let NativeValue::Duration(duration) = native else {
        return Err(codec_fail("invalid_value", path.to_owned(),
            "duration", codec_native_tag(native)));
    };
    if duration.unit != "microsecond" {
        return Err(codec_fail("invalid_value", path.to_owned(), "microsecond", "string"));
    }
    Ok(duration.micros)
}

fn codec_scalar_duration_to_native(
    value: &i64, _path: &str,
) -> Result<NativeValue, StructuralIrError> {
    Ok(NativeValue::Duration(Duration { micros: *value, unit: "microsecond" }))
}
"""

__all__ = ["SUPPORT_RUST"]
