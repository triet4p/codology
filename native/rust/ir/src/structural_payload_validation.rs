use super::structural_common::{diagnostic, Context, StructuralIrError};
use super::structural_types::{ScalarName, StructuralFieldType};
use serde_json::Value;

pub fn validate_scalar_payload(
    field_type: &StructuralFieldType,
    value: &Value,
    path: &str,
) -> Result<(), StructuralIrError> {
    match field_type {
        StructuralFieldType::Enum { open, members } => {
            let Some(token) = value.as_str() else {
                return Err(payload_error(path, "enum string", value_type(value)));
            };
            if !open && !members.iter().any(|member| member == token) {
                return Err(payload_error(
                    path,
                    "declared closed-enum member",
                    "unknown string",
                ));
            }
            Ok(())
        }
        StructuralFieldType::Int64 => validate_int64(value, path),
        StructuralFieldType::Decimal { precision, scale } => {
            validate_decimal(value, *precision, *scale, path)
        }
        StructuralFieldType::Money {
            currency,
            minor_unit_scale,
        } => validate_money(value, currency, *minor_unit_scale, path),
        StructuralFieldType::Date => validate_date_value(value, path),
        StructuralFieldType::Instant => validate_instant_value(value, path),
        StructuralFieldType::Duration => validate_duration_value(value, path),
        StructuralFieldType::Scalar(name) => validate_legacy_scalar(*name, value, path),
        StructuralFieldType::ValueRef(_) | StructuralFieldType::InlineValue(_) => {
            Err(payload_error(
                path,
                "scalar or enum descriptor",
                "reference or nested value descriptor",
            ))
        }
    }
}

fn validate_legacy_scalar(
    name: ScalarName,
    value: &Value,
    path: &str,
) -> Result<(), StructuralIrError> {
    let valid = match name {
        ScalarName::Bool => value.is_boolean(),
        ScalarName::Bytes | ScalarName::Str => value.is_string(),
        ScalarName::Float => value.as_f64().is_some_and(f64::is_finite),
        ScalarName::Int => value.as_i64().is_some(),
    };
    if valid {
        Ok(())
    } else {
        Err(payload_error(path, name.as_str(), value_type(value)))
    }
}

fn validate_int64(value: &Value, path: &str) -> Result<(), StructuralIrError> {
    let Some(text) = value.as_str() else {
        return Err(payload_error(
            path,
            "canonical Int64 string",
            value_type(value),
        ));
    };
    if !canonical_signed_integer(text) || text.parse::<i64>().is_err() {
        return Err(payload_error(
            path,
            "canonical signed 64-bit integer string",
            "invalid integer text",
        ));
    }
    Ok(())
}

fn validate_decimal(
    value: &Value,
    precision: u8,
    scale: u8,
    path: &str,
) -> Result<(), StructuralIrError> {
    let Some(text) = value.as_str() else {
        return Err(payload_error(
            path,
            "exact Decimal string",
            value_type(value),
        ));
    };
    let Some((negative, integer, fraction)) = decimal_parts(text) else {
        return Err(payload_error(
            path,
            "plain Decimal text",
            "invalid Decimal text",
        ));
    };
    if negative
        && integer
            .bytes()
            .chain(fraction.bytes())
            .all(|digit| digit == b'0')
    {
        return Err(payload_error(
            path,
            "non-negative zero spelling",
            "negative zero",
        ));
    }
    let actual_scale = fraction.len();
    let coefficient = format!("{integer}{fraction}");
    let actual_precision = coefficient.trim_start_matches('0').len().max(1);
    if actual_precision > precision as usize || actual_scale != scale as usize {
        return Err(payload_error(
            path,
            &format!("precision <= {precision}, exact scale {scale}"),
            &format!("precision {actual_precision}, scale {actual_scale}"),
        ));
    }
    Ok(())
}

fn validate_money(
    value: &Value,
    currency: &str,
    scale: u8,
    path: &str,
) -> Result<(), StructuralIrError> {
    let Some(record) = value.as_object() else {
        return Err(payload_error(path, "Money object", value_type(value)));
    };
    let required = ["minor_units", "currency", "minor_unit_scale"];
    if record.len() != required.len() || record.keys().any(|key| !required.contains(&key.as_str()))
    {
        return Err(payload_error(
            path,
            "exact Money members",
            "unexpected object shape",
        ));
    }
    validate_int64(
        record.get("minor_units").expect("required Money member"),
        &format!("{path}/minor_units"),
    )?;
    let actual_currency = record
        .get("currency")
        .and_then(Value::as_str)
        .ok_or_else(|| payload_error(&format!("{path}/currency"), currency, "non-string"))?;
    let actual_scale = record
        .get("minor_unit_scale")
        .and_then(Value::as_str)
        .ok_or_else(|| {
            payload_error(
                &format!("{path}/minor_unit_scale"),
                &scale.to_string(),
                "non-string",
            )
        })?;
    if actual_currency != currency || actual_scale != scale.to_string() {
        return Err(payload_error(
            path,
            &format!("{currency} / {scale}"),
            &format!("{actual_currency} / {actual_scale}"),
        ));
    }
    Ok(())
}

fn validate_date_value(value: &Value, path: &str) -> Result<(), StructuralIrError> {
    let Some(text) = value.as_str() else {
        return Err(payload_error(path, "YYYY-MM-DD string", value_type(value)));
    };
    if !valid_date(text) {
        return Err(payload_error(
            path,
            "valid proleptic Gregorian date",
            "invalid date text",
        ));
    }
    Ok(())
}

fn validate_instant_value(value: &Value, path: &str) -> Result<(), StructuralIrError> {
    let Some(text) = value.as_str() else {
        return Err(payload_error(
            path,
            "offset-qualified timestamp string",
            value_type(value),
        ));
    };
    if !valid_instant(text) {
        return Err(payload_error(
            path,
            "supported UTC-normalizable microsecond timestamp",
            "invalid timestamp text",
        ));
    }
    Ok(())
}

fn validate_duration_value(value: &Value, path: &str) -> Result<(), StructuralIrError> {
    let Some(record) = value.as_object() else {
        return Err(payload_error(path, "Duration object", value_type(value)));
    };
    if record.len() != 2 || !record.contains_key("value") || !record.contains_key("unit") {
        return Err(payload_error(
            path,
            "exact {value, unit} members",
            "unexpected object shape",
        ));
    }
    if record.get("unit").and_then(Value::as_str) != Some("microsecond") {
        return Err(payload_error(
            &format!("{path}/unit"),
            "microsecond",
            "wrong unit",
        ));
    }
    validate_int64(
        record.get("value").expect("required Duration value"),
        &format!("{path}/value"),
    )
}

fn canonical_signed_integer(text: &str) -> bool {
    if text == "0" {
        return true;
    }
    let digits = text.strip_prefix('-').unwrap_or(text);
    !digits.is_empty()
        && !digits.starts_with('0')
        && digits.bytes().all(|digit| digit.is_ascii_digit())
        && !text.starts_with('+')
}

fn decimal_parts(text: &str) -> Option<(bool, &str, &str)> {
    let (negative, unsigned) = text
        .strip_prefix('-')
        .map_or((false, text), |rest| (true, rest));
    if unsigned.contains(['+', 'e', 'E']) || unsigned.is_empty() {
        return None;
    }
    let mut parts = unsigned.split('.');
    let integer = parts.next()?;
    let fraction = parts.next().unwrap_or("");
    if parts.next().is_some()
        || integer.is_empty()
        || !integer.bytes().all(|digit| digit.is_ascii_digit())
        || (integer.len() > 1 && integer.starts_with('0'))
        || (unsigned.contains('.')
            && (fraction.is_empty() || !fraction.bytes().all(|digit| digit.is_ascii_digit())))
    {
        return None;
    }
    Some((negative, integer, fraction))
}

fn valid_date(text: &str) -> bool {
    let bytes = text.as_bytes();
    if bytes.len() != 10 || bytes[4] != b'-' || bytes[7] != b'-' {
        return false;
    }
    let (Some(year), Some(month), Some(day)) = (
        parse_digits(&bytes[0..4]),
        parse_digits(&bytes[5..7]),
        parse_digits(&bytes[8..10]),
    ) else {
        return false;
    };
    if !(1..=9999).contains(&year) || !(1..=12).contains(&month) {
        return false;
    }
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let days = match month {
        2 if leap => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    };
    (1..=days).contains(&day)
}

fn valid_instant(text: &str) -> bool {
    let Some(t_pos) = text.find('T') else {
        return false;
    };
    if !valid_date(&text[..t_pos]) {
        return false;
    }
    let rest = &text[t_pos + 1..];
    let zone_pos = rest.find(['Z', '+', '-']).unwrap_or(rest.len());
    if zone_pos < 8 {
        return false;
    }
    let time = &rest[..zone_pos];
    let zone = &rest[zone_pos..];
    let (whole, fraction) = time.split_once('.').unwrap_or((time, ""));
    if whole.len() != 8 || whole.as_bytes()[2] != b':' || whole.as_bytes()[5] != b':' {
        return false;
    }
    let (Some(hour), Some(minute), Some(second)) = (
        parse_digits(&whole.as_bytes()[0..2]),
        parse_digits(&whole.as_bytes()[3..5]),
        parse_digits(&whole.as_bytes()[6..8]),
    ) else {
        return false;
    };
    if hour > 23
        || minute > 59
        || second > 59
        || fraction.len() > 6
        || (time.contains('.')
            && (fraction.is_empty() || !fraction.bytes().all(|digit| digit.is_ascii_digit())))
    {
        return false;
    }
    if zone == "Z" {
        return true;
    }
    if zone.len() != 6 || !matches!(zone.as_bytes()[0], b'+' | b'-') || zone.as_bytes()[3] != b':' {
        return false;
    }
    let (Some(zone_hour), Some(zone_minute)) = (
        parse_digits(&zone.as_bytes()[1..3]),
        parse_digits(&zone.as_bytes()[4..6]),
    ) else {
        return false;
    };
    !(zone == "-00:00"
        || zone_minute > 59
        || zone_hour > 14
        || (zone_hour == 14 && zone_minute != 0))
}

fn parse_digits(bytes: &[u8]) -> Option<u32> {
    bytes.iter().try_fold(0_u32, |number, digit| {
        digit
            .is_ascii_digit()
            .then_some(number * 10 + (digit - b'0') as u32)
    })
}

fn value_type(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "boolean",
        Value::Number(_) => "number",
        Value::String(_) => "string",
        Value::Array(_) => "array",
        Value::Object(_) => "object",
    }
}

fn payload_error(path: &str, expected: &str, actual: &str) -> StructuralIrError {
    diagnostic(
        "payload_invalid",
        path,
        "payload value violates its valid structural descriptor.",
        Context::default(),
        Some(expected.to_owned()),
        Some(actual.to_owned()),
    )
}
