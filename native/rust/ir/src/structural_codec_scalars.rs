use super::structural_codec_types::{
    codec_error, json_type, CodecScalarType, Duration, ExactDate, ExactDecimal, ExactInstant,
    Money, NativeValue,
};
use super::structural_payload_validation::{parse_int64_text, validate_scalar_payload};
use super::structural_types::{ScalarName, StructuralFieldType};
use serde_json::{json, Value};

const MESSAGE: &str = "value violates its exact scalar domain";

pub(super) fn decode_scalar(
    scalar: &CodecScalarType,
    wire: &Value,
    path: &str,
) -> Result<NativeValue, super::structural_common::StructuralIrError> {
    let field_type = structural_field_type(scalar);
    validate_scalar_payload(&field_type, wire, path)
        .map_err(|error| recode(error, scalar.domain(), wire))?;
    let native = match scalar {
        CodecScalarType::Str => {
            NativeValue::Str(wire.as_str().expect("validated string").to_owned())
        }
        CodecScalarType::Bool => NativeValue::Bool(wire.as_bool().expect("validated boolean")),
        CodecScalarType::Int64 => NativeValue::Int64(
            parse_int64_text(wire.as_str().expect("validated Int64 text"))
                .expect("validated Int64 domain"),
        ),
        CodecScalarType::Decimal { .. } => NativeValue::Decimal(
            ExactDecimal::parse(wire.as_str().expect("validated Decimal text"))
                .expect("validated Decimal domain"),
        ),
        CodecScalarType::Money { .. } => {
            let record = wire.as_object().expect("validated Money object");
            NativeValue::Money(Money {
                minor_units: parse_int64_text(
                    record
                        .get("minor_units")
                        .and_then(Value::as_str)
                        .expect("validated minor_units"),
                )
                .expect("validated minor_units domain"),
                currency: record
                    .get("currency")
                    .and_then(Value::as_str)
                    .expect("validated currency")
                    .to_owned(),
                minor_unit_scale: record
                    .get("minor_unit_scale")
                    .and_then(Value::as_str)
                    .expect("validated minor_unit_scale")
                    .parse::<u8>()
                    .expect("validated minor_unit_scale domain"),
            })
        }
        CodecScalarType::Date => NativeValue::Date(
            ExactDate::parse(wire.as_str().expect("validated Date text"))
                .expect("validated Date domain"),
        ),
        CodecScalarType::Instant => NativeValue::Instant(
            ExactInstant::parse(wire.as_str().expect("validated Instant text"))
                .expect("validated Instant domain"),
        ),
        CodecScalarType::Duration => {
            let record = wire.as_object().expect("validated Duration object");
            NativeValue::Duration(Duration {
                micros: parse_int64_text(
                    record
                        .get("value")
                        .and_then(Value::as_str)
                        .expect("validated Duration value"),
                )
                .expect("validated Duration domain"),
                unit: "microsecond",
            })
        }
    };
    Ok(native)
}

pub(super) fn encode_scalar(
    scalar: &CodecScalarType,
    native: &NativeValue,
    path: &str,
) -> Result<Value, super::structural_common::StructuralIrError> {
    let domain = scalar.domain();
    let wire = match (scalar, native) {
        (CodecScalarType::Str, NativeValue::Str(text)) => Value::String(text.clone()),
        (CodecScalarType::Bool, NativeValue::Bool(flag)) => Value::Bool(*flag),
        (CodecScalarType::Int64, NativeValue::Int64(count)) => Value::String(count.to_string()),
        (CodecScalarType::Decimal { .. }, NativeValue::Decimal(decimal)) => {
            Value::String(decimal.as_wire())
        }
        (CodecScalarType::Money { .. }, NativeValue::Money(money)) => {
            let currency_path = super::structural_common::pointer(path, "currency");
            if money.currency.len() != 3
                || !money.currency.bytes().all(|byte| byte.is_ascii_uppercase())
            {
                return Err(codec_error(
                    "invalid_value",
                    currency_path,
                    MESSAGE,
                    "[A-Z]{3}",
                    "string",
                ));
            }
            let scale_path = super::structural_common::pointer(path, "minor_unit_scale");
            if money.minor_unit_scale > 38 {
                return Err(codec_error(
                    "invalid_value",
                    scale_path,
                    MESSAGE,
                    "0..38",
                    "integer",
                ));
            }
            json!({
                "minor_units": money.minor_units.to_string(),
                "currency": money.currency,
                "minor_unit_scale": money.minor_unit_scale.to_string(),
            })
        }
        (CodecScalarType::Date, NativeValue::Date(date)) => Value::String(date.as_str().to_owned()),
        (CodecScalarType::Instant, NativeValue::Instant(instant)) => {
            Value::String(instant.as_str().to_owned())
        }
        (CodecScalarType::Duration, NativeValue::Duration(duration)) => json!({
            "value": duration.micros.to_string(),
            "unit": duration.unit,
        }),
        _ => {
            return Err(codec_error(
                "invalid_value",
                path,
                MESSAGE,
                domain,
                native_type_name(native),
            ))
        }
    };
    let field_type = structural_field_type(scalar);
    validate_scalar_payload(&field_type, &wire, path)
        .map_err(|error| recode(error, domain, &wire))?;
    Ok(wire)
}

pub(super) fn native_type_name(native: &NativeValue) -> &'static str {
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

fn recode(
    error: super::structural_common::StructuralIrError,
    fallback_domain: String,
    wire: &Value,
) -> super::structural_common::StructuralIrError {
    let expected = error.expected.unwrap_or(fallback_domain);
    let actual = match error.actual.as_deref() {
        Some(name @ ("null" | "boolean" | "number" | "string" | "array" | "object")) => name,
        _ => json_type(wire),
    };
    codec_error("invalid_value", error.path, MESSAGE, expected, actual)
}

fn structural_field_type(scalar: &CodecScalarType) -> StructuralFieldType {
    match scalar {
        CodecScalarType::Str => StructuralFieldType::Scalar(ScalarName::Str),
        CodecScalarType::Bool => StructuralFieldType::Scalar(ScalarName::Bool),
        CodecScalarType::Int64 => StructuralFieldType::Int64,
        CodecScalarType::Decimal { precision, scale } => StructuralFieldType::Decimal {
            precision: *precision,
            scale: *scale,
        },
        CodecScalarType::Money {
            currency,
            minor_unit_scale,
        } => StructuralFieldType::Money {
            currency: currency.clone(),
            minor_unit_scale: *minor_unit_scale,
        },
        CodecScalarType::Date => StructuralFieldType::Date,
        CodecScalarType::Instant => StructuralFieldType::Instant,
        CodecScalarType::Duration => StructuralFieldType::Duration,
    }
}
