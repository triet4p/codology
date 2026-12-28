use super::structural_codec_containers::{
    decode_collection, decode_link, encode_collection, encode_link,
};
use super::structural_codec_scalars::{decode_scalar, encode_scalar, native_type_name};
use super::structural_codec_types::{
    canonical_bytes, codec_error, json_type, CodecDefinition, CodecEnumType, CodecField,
    CodecFieldType, FieldState, NativeRecord, NativeValue, WIRE_FORMAT,
};
use super::structural_common::{pointer, StructuralIrError};
use super::structural_json;
use serde_json::{Map, Value};
use std::collections::BTreeMap;

const ENVELOPE_KEYS: [&str; 4] = ["wireFormat", "identity", "version", "fields"];

/// Decode raw JSON text into an exact native record, detecting duplicate members
/// before semantic decoding (same JSON scanner as the structural IR /2 reader).
pub fn decode_payload_str(
    source: &str,
    definition: &CodecDefinition,
) -> Result<NativeRecord, StructuralIrError> {
    let wire = structural_json::parse(source).map_err(|issue| {
        if issue.code == "invalid_json" && issue.message == "duplicate JSON property" {
            codec_error(
                "duplicate_json_member",
                issue.path,
                "duplicate JSON object member",
                "unique member",
                "string",
            )
        } else {
            codec_error(
                "invalid_json",
                issue.path,
                "malformed JSON payload",
                "valid JSON value",
                "string",
            )
        }
    })?;
    decode_payload(&wire, definition)
}

/// Decode an already-parsed JSON wire envelope into a three-state native record.
pub fn decode_payload(
    wire: &Value,
    definition: &CodecDefinition,
) -> Result<NativeRecord, StructuralIrError> {
    let fields = check_envelope(wire, definition)?;
    decode_record(fields, &definition.fields, "/fields")
}

/// Validate an exact native record and emit a JSON-safe wire envelope.
pub fn encode_payload(
    record: &NativeRecord,
    definition: &CodecDefinition,
) -> Result<Value, StructuralIrError> {
    let fields = encode_record(record, &definition.fields, "/fields")?;
    Ok(serde_json::json!({
        "wireFormat": WIRE_FORMAT,
        "identity": definition.identity,
        "version": definition.version,
        "fields": Value::Object(fields),
    }))
}

/// Canonical RFC 8785-style UTF-8 bytes for an accepted wire envelope.
pub fn canonical_wire_bytes(wire: &Value) -> Vec<u8> {
    canonical_bytes(wire)
}

pub(super) fn actual_member(member: Option<&Value>) -> &'static str {
    member.map_or("missing", json_type)
}

fn check_envelope<'a>(
    payload: &'a Value,
    definition: &CodecDefinition,
) -> Result<&'a Map<String, Value>, StructuralIrError> {
    let Some(envelope) = payload.as_object() else {
        return Err(codec_error(
            "invalid_value",
            "",
            "payload must be a JSON object",
            "object",
            json_type(payload),
        ));
    };
    check_unknown(envelope, &ENVELOPE_KEYS, "")?;
    if envelope.get("wireFormat").and_then(Value::as_str) != Some(WIRE_FORMAT) {
        return Err(codec_error(
            "unsupported_wire_format",
            "/wireFormat",
            "payload requires the exact structural wire format",
            WIRE_FORMAT,
            actual_member(envelope.get("wireFormat")),
        ));
    }
    if envelope.get("identity").and_then(Value::as_str) != Some(definition.identity.as_str()) {
        return Err(codec_error(
            "wrong_definition",
            "/identity",
            "payload identity does not match the exact definition",
            definition.identity.clone(),
            actual_member(envelope.get("identity")),
        ));
    }
    if envelope.get("version").and_then(Value::as_str) != Some(definition.version.as_str()) {
        return Err(codec_error(
            "wrong_definition",
            "/version",
            "payload version does not match the exact definition",
            definition.version.clone(),
            actual_member(envelope.get("version")),
        ));
    }
    match envelope.get("fields") {
        Some(Value::Object(fields)) => Ok(fields),
        other => Err(codec_error(
            "invalid_value",
            "/fields",
            "fields must be a JSON object",
            "object",
            actual_member(other),
        )),
    }
}

pub(super) fn check_unknown(
    members: &Map<String, Value>,
    declared: &[&str],
    path: &str,
) -> Result<(), StructuralIrError> {
    for key in members.keys() {
        if !declared.contains(&key.as_str()) {
            return Err(codec_error(
                "unknown_field",
                pointer(path, key),
                "undeclared property is rejected under the strict unknown-field policy",
                "declared property",
                "string",
            ));
        }
    }
    Ok(())
}

fn check_unknown_names<T>(
    members: &BTreeMap<String, T>,
    declared: &[&str],
    path: &str,
) -> Result<(), StructuralIrError> {
    for key in members.keys() {
        if !declared.contains(&key.as_str()) {
            return Err(codec_error(
                "unknown_field",
                pointer(path, key),
                "undeclared property is rejected under the strict unknown-field policy",
                "declared property",
                "string",
            ));
        }
    }
    Ok(())
}

fn check_presence(field: &CodecField, path: &str) -> Result<(bool, bool), StructuralIrError> {
    match (field.required, field.nullable) {
        (Some(required), Some(nullable)) => Ok((required, nullable)),
        _ => Err(codec_error(
            "unsupported_descriptor",
            path,
            "required and nullable facts must be declared explicitly",
            "explicit required and nullable booleans",
            "missing",
        )),
    }
}

fn decode_record(
    wire: &Map<String, Value>,
    fields: &[CodecField],
    path: &str,
) -> Result<NativeRecord, StructuralIrError> {
    let declared: Vec<&str> = fields.iter().map(|field| field.name.as_str()).collect();
    check_unknown(wire, &declared, path)?;
    let mut result = NativeRecord::new();
    for field in fields {
        let field_path = pointer(path, &field.name);
        let (required, nullable) = check_presence(field, &field_path)?;
        let state = match wire.get(&field.name) {
            None => {
                if required {
                    return Err(codec_error(
                        "missing_required",
                        &field_path,
                        "required field is absent",
                        "present value",
                        "missing",
                    ));
                }
                FieldState::Missing
            }
            Some(Value::Null) => {
                if !nullable {
                    return Err(codec_error(
                        "null_not_allowed",
                        &field_path,
                        "field is not nullable",
                        "non-null value",
                        "null",
                    ));
                }
                FieldState::Null
            }
            Some(value) => {
                FieldState::Value(decode_field_type(&field.field_type, value, &field_path)?)
            }
        };
        result.insert(field.name.clone(), state);
    }
    Ok(result)
}

fn encode_record(
    record: &NativeRecord,
    fields: &[CodecField],
    path: &str,
) -> Result<Map<String, Value>, StructuralIrError> {
    let declared: Vec<&str> = fields.iter().map(|field| field.name.as_str()).collect();
    check_unknown_names(record, &declared, path)?;
    let mut result = Map::new();
    for field in fields {
        let field_path = pointer(path, &field.name);
        let (required, nullable) = check_presence(field, &field_path)?;
        let state = record.get(&field.name);
        match state {
            None | Some(FieldState::Missing) => {
                if required {
                    return Err(codec_error(
                        "missing_required",
                        &field_path,
                        "required field is absent",
                        "present value",
                        "missing",
                    ));
                }
            }
            Some(FieldState::Null) => {
                if !nullable {
                    return Err(codec_error(
                        "null_not_allowed",
                        &field_path,
                        "field is not nullable",
                        "non-null value",
                        "null",
                    ));
                }
                result.insert(field.name.clone(), Value::Null);
            }
            Some(FieldState::Value(native)) => {
                result.insert(
                    field.name.clone(),
                    encode_field_type(&field.field_type, native, &field_path)?,
                );
            }
        }
    }
    Ok(result)
}

pub(super) fn recode_item(
    error: StructuralIrError,
    item_path: String,
    fallback_expected: &'static str,
    fallback_actual: &'static str,
) -> StructuralIrError {
    let expected = error
        .expected
        .unwrap_or_else(|| fallback_expected.to_owned());
    let actual = match error.actual.as_deref() {
        Some(
            name @ ("null" | "boolean" | "number" | "string" | "array" | "object" | "integer"
            | "decimal" | "money" | "date" | "instant" | "duration" | "WireRef"),
        ) => name,
        _ => fallback_actual,
    };
    let path = if error.path.is_empty() {
        item_path
    } else {
        error.path
    };
    codec_error(
        "invalid_collection_item",
        path,
        "collection element violates its exact domain",
        expected,
        actual,
    )
}

pub(super) fn decode_field_type(
    field_type: &CodecFieldType,
    wire: &Value,
    path: &str,
) -> Result<NativeValue, StructuralIrError> {
    match field_type {
        CodecFieldType::Scalar(scalar) => decode_scalar(scalar, wire, path),
        CodecFieldType::Enum(enum_type) => decode_enum(enum_type, wire, path),
        CodecFieldType::Value(nested) => {
            let Some(members) = wire.as_object() else {
                return Err(codec_error(
                    "invalid_value",
                    path,
                    "nested Value must be a JSON object",
                    "object",
                    json_type(wire),
                ));
            };
            Ok(NativeValue::Value(decode_record(
                members,
                &nested.fields,
                path,
            )?))
        }
        CodecFieldType::Collection(collection) => decode_collection(collection, wire, path),
        CodecFieldType::Link(link) => decode_link(link, wire, path),
    }
}

pub(super) fn encode_field_type(
    field_type: &CodecFieldType,
    native: &NativeValue,
    path: &str,
) -> Result<Value, StructuralIrError> {
    match field_type {
        CodecFieldType::Scalar(scalar) => encode_scalar(scalar, native, path),
        CodecFieldType::Enum(enum_type) => encode_enum(enum_type, native, path),
        CodecFieldType::Value(nested) => {
            let NativeValue::Value(record) = native else {
                return Err(codec_error(
                    "invalid_value",
                    path,
                    "nested Value must be a native record",
                    "object",
                    native_type_name(native),
                ));
            };
            Ok(Value::Object(encode_record(record, &nested.fields, path)?))
        }
        CodecFieldType::Collection(collection) => encode_collection(collection, native, path),
        CodecFieldType::Link(link) => encode_link(link, native, path),
    }
}

fn check_enum_policy<'a>(
    enum_type: &'a CodecEnumType,
    path: &str,
) -> Result<(bool, &'a [String]), StructuralIrError> {
    match (enum_type.open, enum_type.members.as_deref()) {
        (Some(open), Some(members)) => Ok((open, members)),
        _ => Err(codec_error(
            "unsupported_descriptor",
            path,
            "enum open/closed policy and member list are required",
            "explicit open boolean and member list",
            "missing",
        )),
    }
}

fn decode_enum(
    enum_type: &CodecEnumType,
    wire: &Value,
    path: &str,
) -> Result<NativeValue, StructuralIrError> {
    let (open, members) = check_enum_policy(enum_type, path)?;
    let Some(token) = wire.as_str() else {
        return Err(codec_error(
            "invalid_value",
            path,
            "enum wire value must be a string",
            "string member",
            json_type(wire),
        ));
    };
    if !open && !members.iter().any(|member| member == token) {
        return Err(codec_error(
            "closed_enum_unknown_member",
            path,
            "closed enum does not declare this member",
            "declared enum member",
            "string",
        ));
    }
    Ok(NativeValue::Enum(token.to_owned()))
}

fn encode_enum(
    enum_type: &CodecEnumType,
    native: &NativeValue,
    path: &str,
) -> Result<Value, StructuralIrError> {
    let (open, members) = check_enum_policy(enum_type, path)?;
    let NativeValue::Enum(token) = native else {
        return Err(codec_error(
            "invalid_value",
            path,
            "enum native value must be a string member",
            "string member",
            native_type_name(native),
        ));
    };
    if !open && !members.iter().any(|member| member == token) {
        return Err(codec_error(
            "closed_enum_unknown_member",
            path,
            "closed enum does not declare this member",
            "declared enum member",
            "string",
        ));
    }
    Ok(Value::String(token.clone()))
}
