use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::process::ExitCode;

use codology_ir::IrDocument;
use codology_wire::{decode_str, encode, SeedRecord, SeedRef, SeedValue, WireError};
use serde_json::{json, Map, Value};

fn main() -> ExitCode {
    match execute() {
        Ok(output) => {
            println!("{output}");
            ExitCode::SUCCESS
        }
        Err((code, path)) => {
            eprintln!("ERR|{code}|{path}");
            ExitCode::FAILURE
        }
    }
}

fn execute() -> Result<String, (&'static str, String)> {
    let mut arguments = env::args().skip(1);
    let mode = arguments.next().ok_or(("Usage", "mode".to_owned()))?;
    let ir_path = arguments.next().ok_or(("Usage", "ir path".to_owned()))?;
    let data_path = arguments.next().ok_or(("Usage", "data path".to_owned()))?;
    if arguments.next().is_some() {
        return Err(("Usage", "unexpected argument".to_owned()));
    }

    let ir_text = fs::read_to_string(ir_path).map_err(|_| ("Io", "ir".to_owned()))?;
    let document = IrDocument::load_str(&ir_text).map_err(|_| ("InvalidIr", "ir".to_owned()))?;
    let data_text = fs::read_to_string(data_path).map_err(|_| ("Io", "data".to_owned()))?;

    match mode.as_str() {
        "encode" => {
            let input: Value = serde_json::from_str(&data_text)
                .map_err(|_| ("InvalidJson", "record".to_owned()))?;
            let record = native_record(&input)?;
            let payload = encode(&document, &record).map_err(normalize_error)?;
            Ok(payload.to_string())
        }
        "decode" => {
            let record = decode_str(&document, &data_text).map_err(normalize_error)?;
            Ok(observation(&record).to_string())
        }
        _ => Err(("Usage", "mode".to_owned())),
    }
}

fn native_record(input: &Value) -> Result<SeedRecord, (&'static str, String)> {
    let object = input
        .as_object()
        .ok_or(("InvalidRecord", "record".to_owned()))?;
    let identity = text_member(object, "identity", "identity")?;
    let version = text_member(object, "version", "version")?;
    let values = object
        .get("values")
        .and_then(Value::as_object)
        .ok_or(("InvalidRecord", "values".to_owned()))?;
    let mut native_values = BTreeMap::new();
    for (name, value) in values {
        native_values.insert(name.clone(), native_value(name, value)?);
    }
    Ok(SeedRecord {
        identity,
        version,
        values: native_values,
    })
}

fn native_value(name: &str, value: &Value) -> Result<SeedValue, (&'static str, String)> {
    if value.is_null() {
        return Ok(SeedValue::Null);
    }
    if matches!(
        name,
        "on_hand" | "reserved_stock" | "target_stock" | "safety_stock"
    ) {
        let text = value
            .as_str()
            .ok_or(("InvalidRecord", format!("values.{name}")))?;
        let integer = text
            .parse::<i64>()
            .map_err(|_| ("InvalidInt64", format!("values.{name}")))?;
        return Ok(SeedValue::Int(integer));
    }
    if let Some(text) = value.as_str() {
        return Ok(SeedValue::Text(text.to_owned()));
    }
    if let Some(boolean) = value.as_bool() {
        return Ok(SeedValue::Bool(boolean));
    }
    let reference = value
        .as_object()
        .ok_or(("InvalidRecord", format!("values.{name}")))?;
    let kind = text_member(reference, "kind", &format!("values.{name}.kind"))?;
    let identity = text_member(reference, "identity", &format!("values.{name}.identity"))?;
    let version = text_member(reference, "version", &format!("values.{name}.version"))?;
    let raw_key = reference
        .get("key")
        .and_then(Value::as_object)
        .ok_or(("InvalidRecord", format!("values.{name}.key")))?;
    let mut key = BTreeMap::new();
    for (key_name, key_value) in raw_key {
        key.insert(key_name.clone(), native_value(key_name, key_value)?);
    }
    Ok(SeedValue::Ref(SeedRef {
        kind,
        identity,
        version,
        key,
    }))
}

fn text_member(
    object: &Map<String, Value>,
    name: &str,
    path: &str,
) -> Result<String, (&'static str, String)> {
    object
        .get(name)
        .and_then(Value::as_str)
        .map(str::to_owned)
        .ok_or(("InvalidRecord", path.to_owned()))
}

fn observation(record: &SeedRecord) -> Value {
    let values = record
        .values
        .iter()
        .map(|(name, value)| (name.clone(), logical_value(value)))
        .collect::<Map<String, Value>>();
    json!({
        "identity": record.identity,
        "version": record.version,
        "values": values,
    })
}

fn logical_value(value: &SeedValue) -> Value {
    match value {
        SeedValue::Int(integer) => Value::String(integer.to_string()),
        SeedValue::Text(text) => Value::String(text.clone()),
        SeedValue::Bool(boolean) => Value::Bool(*boolean),
        SeedValue::Null => Value::Null,
        SeedValue::Ref(reference) => {
            let key = reference
                .key
                .iter()
                .map(|(name, value)| (name.clone(), logical_value(value)))
                .collect::<Map<String, Value>>();
            json!({
                "kind": reference.kind,
                "identity": reference.identity,
                "version": reference.version,
                "key": key,
            })
        }
    }
}

fn normalize_error(error: WireError) -> (&'static str, String) {
    let code = match &error {
        WireError::UnsupportedWireFormat { .. } => "UnsupportedWireFormat",
        WireError::UnknownDefinition { .. } => "UnknownDefinition",
        WireError::UnknownField { .. } => "UnknownField",
        WireError::MissingRequired { .. } => "MissingRequired",
        WireError::NullNotAllowed { .. } => "NullNotAllowed",
        WireError::BadInt64 { .. } => "BadInt64Value",
        WireError::WrongValueType { .. } => "WrongValueType",
        WireError::RefMismatch { .. } => "RefMismatch",
        WireError::BadRefKey { .. } => "BadRefKey",
        WireError::UnsupportedLogicalType { .. } => "UnsupportedLogicalType",
    };
    (code, error.path().to_owned())
}
