use super::structural_common::{diagnostic, json_type, Context, StructuralIrError};
use super::structural_types::{ScalarName, StructuralFieldType};
use serde_json::Value;

const MICROS_PER_SECOND: i64 = 1_000_000;
const MICROS_PER_MINUTE: i64 = 60 * MICROS_PER_SECOND;
const MICROS_PER_HOUR: i64 = 60 * MICROS_PER_MINUTE;
const MICROS_PER_DAY: i64 = 24 * MICROS_PER_HOUR;

pub fn validate_scalar_payload(
    field_type: &StructuralFieldType,
    value: &Value,
    path: &str,
) -> Result<(), StructuralIrError> {
    match field_type {
        StructuralFieldType::Enum { open, members } => {
            let Some(token) = value.as_str() else {
                return Err(payload_error(path, "enum string", value));
            };
            if !open && !members.iter().any(|member| member == token) {
                return Err(payload_error(path, "declared closed-enum member", value));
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
            Err(payload_error(path, "scalar or enum descriptor", value))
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
        Err(payload_error(path, name.as_str(), value))
    }
}

pub(super) fn parse_int64_text(text: &str) -> Option<i64> {
    canonical_signed_integer(text)
        .then(|| text.parse::<i64>().ok())
        .flatten()
}

fn validate_int64(value: &Value, path: &str) -> Result<(), StructuralIrError> {
    let Some(text) = value.as_str() else {
        return Err(payload_error(path, "canonical Int64 string", value));
    };
    if parse_int64_text(text).is_none() {
        return Err(payload_error(
            path,
            "canonical signed 64-bit integer string",
            value,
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
        return Err(payload_error(path, "exact Decimal string", value));
    };
    let Some((negative, integer, fraction)) = decimal_parts(text) else {
        return Err(payload_error(path, "plain Decimal text", value));
    };
    if negative
        && integer
            .bytes()
            .chain(fraction.bytes())
            .all(|digit| digit == b'0')
    {
        return Err(payload_error(path, "non-negative zero spelling", value));
    }
    let actual_scale = fraction.len();
    let coefficient = format!("{integer}{fraction}");
    let actual_precision = coefficient.trim_start_matches('0').len().max(1);
    if actual_precision > usize::from(precision) || actual_scale != usize::from(scale) {
        return Err(payload_error(
            path,
            &format!("precision <= {precision}, exact scale {scale}"),
            value,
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
        return Err(payload_error(path, "Money object", value));
    };
    let required = ["minor_units", "currency", "minor_unit_scale"];
    if record.len() != required.len() || record.keys().any(|key| !required.contains(&key.as_str()))
    {
        return Err(payload_error(path, "exact Money members", value));
    }
    validate_int64(
        record.get("minor_units").expect("required Money member"),
        &format!("{path}/minor_units"),
    )?;
    let currency_value = record.get("currency").expect("required Money member");
    let actual_currency = currency_value
        .as_str()
        .ok_or_else(|| payload_error(&format!("{path}/currency"), "[A-Z]{3}", currency_value))?;
    let scale_value = record
        .get("minor_unit_scale")
        .expect("required Money member");
    let actual_scale = scale_value
        .as_str()
        .ok_or_else(|| payload_error(&format!("{path}/minor_unit_scale"), "0..38", scale_value))?;
    if actual_currency != currency || actual_scale != scale.to_string() {
        return Err(payload_error(
            path,
            &format!("{currency} / {scale}"),
            currency_value,
        ));
    }
    Ok(())
}

fn validate_date_value(value: &Value, path: &str) -> Result<(), StructuralIrError> {
    let Some(text) = value.as_str() else {
        return Err(payload_error(path, "YYYY-MM-DD string", value));
    };
    if !valid_date(text) {
        return Err(payload_error(path, "valid proleptic Gregorian date", value));
    }
    Ok(())
}

fn validate_instant_value(value: &Value, path: &str) -> Result<(), StructuralIrError> {
    let Some(text) = value.as_str() else {
        return Err(payload_error(
            path,
            "offset-qualified timestamp string",
            value,
        ));
    };
    if normalized_instant(text).is_none() {
        return Err(payload_error(
            path,
            "supported UTC-normalizable microsecond timestamp",
            value,
        ));
    }
    Ok(())
}

fn validate_duration_value(value: &Value, path: &str) -> Result<(), StructuralIrError> {
    let Some(record) = value.as_object() else {
        return Err(payload_error(path, "Duration object", value));
    };
    if record.len() != 2 || !record.contains_key("value") || !record.contains_key("unit") {
        return Err(payload_error(path, "exact {value, unit} members", value));
    }
    let unit_value = record.get("unit").expect("required Duration member");
    if unit_value.as_str() != Some("microsecond") {
        return Err(payload_error(
            &format!("{path}/unit"),
            "microsecond",
            unit_value,
        ));
    }
    validate_int64(
        record.get("value").expect("required Duration value"),
        &format!("{path}/value"),
    )
}

pub(super) fn canonical_signed_integer(text: &str) -> bool {
    if text == "0" {
        return true;
    }
    let digits = text.strip_prefix('-').unwrap_or(text);
    !digits.is_empty()
        && !digits.starts_with('0')
        && digits.bytes().all(|digit| digit.is_ascii_digit())
        && !text.starts_with('+')
}

pub(super) fn decimal_parts(text: &str) -> Option<(bool, &str, &str)> {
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

pub(super) fn valid_date(text: &str) -> bool {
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

pub(super) fn valid_instant(text: &str) -> bool {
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
            .then(|| number.checked_mul(10)?.checked_add(u32::from(digit - b'0')))
            .flatten()
    })
}

pub(super) fn normalized_instant(text: &str) -> Option<String> {
    if !valid_instant(text) {
        return None;
    }
    let t_pos = text.find('T')?;
    let day = &text[..t_pos];
    let rest = &text[t_pos + 1..];
    let zone_pos = rest.find(['Z', '+', '-']).unwrap_or(rest.len());
    let time = &rest[..zone_pos];
    let zone = &rest[zone_pos..];
    let (whole, fraction) = time.split_once('.').unwrap_or((time, ""));
    let year = i64::from(parse_digits(&day.as_bytes()[0..4])?);
    let month = i64::from(parse_digits(&day.as_bytes()[5..7])?);
    let day_of_month = i64::from(parse_digits(&day.as_bytes()[8..10])?);
    let hour = i64::from(parse_digits(&whole.as_bytes()[0..2])?);
    let minute = i64::from(parse_digits(&whole.as_bytes()[3..5])?);
    let second = i64::from(parse_digits(&whole.as_bytes()[6..8])?);
    let micros = if fraction.is_empty() {
        0
    } else {
        let mut padded = String::from(fraction);
        while padded.len() < 6 {
            padded.push('0');
        }
        i64::from(parse_digits(padded.as_bytes())?)
    };
    let offset_micros = if zone == "Z" {
        0
    } else {
        let sign = if zone.as_bytes()[0] == b'+' { 1 } else { -1 };
        let offset_hours = i64::from(parse_digits(&zone.as_bytes()[1..3])?);
        let offset_minutes = i64::from(parse_digits(&zone.as_bytes()[4..6])?);
        sign * (offset_hours * MICROS_PER_HOUR + offset_minutes * MICROS_PER_MINUTE)
    };
    let local_micros = days_from_civil(year, month, day_of_month) * MICROS_PER_DAY
        + hour * MICROS_PER_HOUR
        + minute * MICROS_PER_MINUTE
        + second * MICROS_PER_SECOND
        + micros;
    let utc_micros = local_micros.checked_sub(offset_micros)?;
    let utc_days = utc_micros.div_euclid(MICROS_PER_DAY);
    let day_micros = utc_micros.rem_euclid(MICROS_PER_DAY);
    let (utc_year, utc_month, utc_day) = civil_from_days(utc_days);
    if !(1..=9999).contains(&utc_year) {
        return None;
    }
    let utc_hour = day_micros / MICROS_PER_HOUR;
    let utc_minute = (day_micros % MICROS_PER_HOUR) / MICROS_PER_MINUTE;
    let utc_second = (day_micros % MICROS_PER_MINUTE) / MICROS_PER_SECOND;
    let utc_microsecond = day_micros % MICROS_PER_SECOND;
    Some(format!(
        "{utc_year:04}-{utc_month:02}-{utc_day:02}T{utc_hour:02}:{utc_minute:02}:{utc_second:02}.{utc_microsecond:06}Z"
    ))
}

fn days_from_civil(year: i64, month: i64, day: i64) -> i64 {
    let shifted_year = year - if month <= 2 { 1 } else { 0 };
    let era = shifted_year.div_euclid(400);
    let year_of_era = shifted_year - era * 400;
    let month_prime = month + if month > 2 { -3 } else { 9 };
    let day_of_year = (153 * month_prime + 2) / 5 + day - 1;
    let day_of_era = year_of_era * 365 + year_of_era / 4 - year_of_era / 100 + day_of_year;
    era * 146097 + day_of_era - 719468
}

fn civil_from_days(days: i64) -> (i64, i64, i64) {
    let shifted = days + 719468;
    let era = shifted.div_euclid(146097);
    let day_of_era = shifted - era * 146097;
    let year_of_era =
        (day_of_era - day_of_era / 1460 + day_of_era / 36524 - day_of_era / 146096) / 365;
    let year = year_of_era + era * 400;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let month_prime = (5 * day_of_year + 2) / 153;
    let day = day_of_year - (153 * month_prime + 2) / 5 + 1;
    let month = month_prime + if month_prime < 10 { 3 } else { -9 };
    (year + if month <= 2 { 1 } else { 0 }, month, day)
}

fn payload_error(path: &str, expected: &str, rejected: &Value) -> StructuralIrError {
    diagnostic(
        "payload_invalid",
        path,
        "payload value violates its valid structural descriptor.",
        Context::default(),
        Some(expected.to_owned()),
        Some(json_type(rejected).to_owned()),
    )
}
