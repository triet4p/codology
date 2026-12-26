use std::collections::BTreeMap;
use std::fmt;

use codology_ir::{Field, IrDocument, Link, ObjectType};
use serde_json::{Map, Value};

pub const WIRE_FORMAT: &str = "codology.wire.seed/1";

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum WireError {
    UnsupportedWireFormat { path: String },
    UnknownDefinition { path: String },
    UnknownField { path: String },
    MissingRequired { path: String },
    NullNotAllowed { path: String },
    BadInt64 { path: String },
    WrongValueType { path: String },
    RefMismatch { path: String },
    BadRefKey { path: String },
    UnsupportedLogicalType { path: String },
}

impl WireError {
    pub fn path(&self) -> &str {
        match self {
            Self::UnsupportedWireFormat { path }
            | Self::UnknownDefinition { path }
            | Self::UnknownField { path }
            | Self::MissingRequired { path }
            | Self::NullNotAllowed { path }
            | Self::BadInt64 { path }
            | Self::WrongValueType { path }
            | Self::RefMismatch { path }
            | Self::BadRefKey { path }
            | Self::UnsupportedLogicalType { path } => path,
        }
    }

    fn description(&self) -> &'static str {
        match self {
            Self::UnsupportedWireFormat { .. } => "unsupported wire format",
            Self::UnknownDefinition { .. } => "unknown definition or invalid definition fact",
            Self::UnknownField { .. } => "unknown field or link",
            Self::MissingRequired { .. } => "required value is absent",
            Self::NullNotAllowed { .. } => "null is not allowed",
            Self::BadInt64 { .. } => "wire integer is not a canonical signed 64-bit value",
            Self::WrongValueType { .. } => "value has the wrong type",
            Self::RefMismatch { .. } => "reference does not match the exact link target",
            Self::BadRefKey { .. } => "reference key is invalid",
            Self::UnsupportedLogicalType { .. } => "logical type is unsupported",
        }
    }
}

impl fmt::Display for WireError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            formatter,
            "wire seed path {:?}: {}",
            self.path(),
            self.description()
        )
    }
}

impl std::error::Error for WireError {}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SeedValue {
    Int(i64),
    Text(String),
    Bool(bool),
    Null,
    Ref(SeedRef),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SeedRef {
    pub kind: String,
    pub identity: String,
    pub version: String,
    pub key: BTreeMap<String, SeedValue>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SeedRecord {
    pub identity: String,
    pub version: String,
    pub values: BTreeMap<String, SeedValue>,
}

pub fn decode(doc: &IrDocument, payload: &Value) -> Result<SeedRecord, WireError> {
    let Value::Object(payload) = payload else {
        return Err(WireError::WrongValueType {
            path: "payload".to_owned(),
        });
    };

    const ALLOWED: [&str; 4] = ["wireFormat", "identity", "version", "fields"];
    for name in payload.keys() {
        if !ALLOWED.contains(&name.as_str()) {
            return Err(WireError::UnknownField {
                path: format!("payload.{name}"),
            });
        }
    }
    for name in ALLOWED {
        if !payload.contains_key(name) {
            return Err(WireError::MissingRequired {
                path: format!("payload.{name}"),
            });
        }
    }

    if payload.get("wireFormat").and_then(Value::as_str) != Some(WIRE_FORMAT) {
        return Err(WireError::UnsupportedWireFormat {
            path: "wireFormat".to_owned(),
        });
    }
    let identity = payload
        .get("identity")
        .and_then(Value::as_str)
        .ok_or_else(|| WireError::UnknownDefinition {
            path: "payload.identity/version".to_owned(),
        })?;
    let version = payload
        .get("version")
        .and_then(Value::as_str)
        .ok_or_else(|| WireError::UnknownDefinition {
            path: "payload.identity/version".to_owned(),
        })?;
    let definition = find_object_type(doc, identity, version, "payload.identity/version")?;

    let wire_fields = payload
        .get("fields")
        .and_then(Value::as_object)
        .ok_or_else(|| WireError::WrongValueType {
            path: "fields".to_owned(),
        })?;
    let fields = named_fields(definition, &format!("{identity}@{version}.fields"))?;
    let links = named_links(definition, &format!("{identity}@{version}.links"))?;
    validate_names(
        wire_fields.keys().map(String::as_str),
        &fields,
        &links,
        "fields",
    )?;
    validate_required(definition, "fields", |name| wire_fields.contains_key(name))?;

    let mut values = BTreeMap::new();
    for (name, value) in wire_fields {
        let path = format!("fields.{name}");
        let native_value = if let Some(field) = fields.get(name.as_str()) {
            decode_scalar(field, value, &path)?
        } else {
            let link = links
                .get(name.as_str())
                .ok_or_else(|| WireError::UnknownField { path: path.clone() })?;
            decode_ref(doc, link, value, &path)?
        };
        values.insert(name.clone(), native_value);
    }

    Ok(SeedRecord {
        identity: identity.to_owned(),
        version: version.to_owned(),
        values,
    })
}

pub fn decode_str(doc: &IrDocument, payload: &str) -> Result<SeedRecord, WireError> {
    let payload: Value = serde_json::from_str(payload).map_err(|_| WireError::WrongValueType {
        path: "payload".to_owned(),
    })?;
    decode(doc, &payload)
}

pub fn encode(doc: &IrDocument, record: &SeedRecord) -> Result<Value, WireError> {
    let definition = find_object_type(doc, &record.identity, &record.version, "definition")?;
    let fields = named_fields(
        definition,
        &format!("{}@{}.fields", record.identity, record.version),
    )?;
    let links = named_links(
        definition,
        &format!("{}@{}.links", record.identity, record.version),
    )?;
    validate_names(
        record.values.keys().map(String::as_str),
        &fields,
        &links,
        "values",
    )?;
    validate_required(definition, "values", |name| {
        record.values.contains_key(name)
    })?;

    let mut wire_fields = Map::new();
    for (name, value) in &record.values {
        let path = format!("fields.{name}");
        let wire_value = if let Some(field) = fields.get(name.as_str()) {
            encode_scalar(field, value, &path)?
        } else {
            let link = links
                .get(name.as_str())
                .ok_or_else(|| WireError::UnknownField { path: path.clone() })?;
            encode_ref(doc, link, value, &path)?
        };
        wire_fields.insert(name.clone(), wire_value);
    }

    let mut payload = Map::new();
    payload.insert(
        "wireFormat".to_owned(),
        Value::String(WIRE_FORMAT.to_owned()),
    );
    payload.insert(
        "identity".to_owned(),
        Value::String(record.identity.clone()),
    );
    payload.insert("version".to_owned(), Value::String(record.version.clone()));
    payload.insert("fields".to_owned(), Value::Object(wire_fields));
    Ok(Value::Object(payload))
}

pub fn encode_str(doc: &IrDocument, record: &SeedRecord) -> Result<String, WireError> {
    Ok(encode(doc, record)?.to_string())
}

fn find_object_type<'a>(
    doc: &'a IrDocument,
    identity: &str,
    version: &str,
    path: &str,
) -> Result<&'a ObjectType, WireError> {
    doc.object_types
        .iter()
        .find(|definition| {
            definition.kind == "ObjectType"
                && definition.identity == identity
                && definition.version == version
        })
        .ok_or_else(|| WireError::UnknownDefinition {
            path: path.to_owned(),
        })
}

fn named_fields<'a>(
    definition: &'a ObjectType,
    path: &str,
) -> Result<BTreeMap<&'a str, &'a Field>, WireError> {
    let mut fields = BTreeMap::new();
    for field in &definition.fields {
        if fields.insert(field.name.as_str(), field).is_some() {
            return Err(WireError::UnknownDefinition {
                path: format!("{path}.{}", field.name),
            });
        }
    }
    Ok(fields)
}

fn named_links<'a>(
    definition: &'a ObjectType,
    path: &str,
) -> Result<BTreeMap<&'a str, &'a Link>, WireError> {
    let mut links = BTreeMap::new();
    for link in &definition.links {
        if links.insert(link.name.as_str(), link).is_some() {
            return Err(WireError::UnknownDefinition {
                path: format!("{path}.{}", link.name),
            });
        }
    }
    Ok(links)
}

fn validate_names<'a>(
    names: impl Iterator<Item = &'a str>,
    fields: &BTreeMap<&str, &Field>,
    links: &BTreeMap<&str, &Link>,
    path: &str,
) -> Result<(), WireError> {
    for name in names {
        if !fields.contains_key(name) && !links.contains_key(name) {
            return Err(WireError::UnknownField {
                path: format!("{path}.{name}"),
            });
        }
    }
    Ok(())
}

fn validate_required(
    definition: &ObjectType,
    path: &str,
    contains: impl Fn(&str) -> bool,
) -> Result<(), WireError> {
    for field in &definition.fields {
        if field.required.unwrap_or(true) && !contains(&field.name) {
            return Err(WireError::MissingRequired {
                path: format!("{path}.{}", field.name),
            });
        }
    }
    for link in &definition.links {
        if link.required && !contains(&link.name) {
            return Err(WireError::MissingRequired {
                path: format!("{path}.{}", link.name),
            });
        }
    }
    Ok(())
}

fn logical_type<'a>(field: &'a Field, path: &str) -> Result<&'a str, WireError> {
    match field.logical_type.as_str() {
        "int" | "str" | "bool" => Ok(field.logical_type.as_str()),
        _ => Err(WireError::UnsupportedLogicalType {
            path: path.to_owned(),
        }),
    }
}

fn decode_scalar(field: &Field, value: &Value, path: &str) -> Result<SeedValue, WireError> {
    let logical_type = logical_type(field, path)?;
    if value.is_null() {
        return if field.nullable.unwrap_or(false) {
            Ok(SeedValue::Null)
        } else {
            Err(WireError::NullNotAllowed {
                path: path.to_owned(),
            })
        };
    }

    match logical_type {
        "int" => {
            let Some(text) = value.as_str() else {
                return Err(WireError::BadInt64 {
                    path: path.to_owned(),
                });
            };
            if !is_canonical_int64(text) {
                return Err(WireError::BadInt64 {
                    path: path.to_owned(),
                });
            }
            text.parse::<i64>()
                .map(SeedValue::Int)
                .map_err(|_| WireError::BadInt64 {
                    path: path.to_owned(),
                })
        }
        "str" => value
            .as_str()
            .map(|text| SeedValue::Text(text.to_owned()))
            .ok_or_else(|| WireError::WrongValueType {
                path: path.to_owned(),
            }),
        "bool" => value
            .as_bool()
            .map(SeedValue::Bool)
            .ok_or_else(|| WireError::WrongValueType {
                path: path.to_owned(),
            }),
        _ => unreachable!("logical_type only returns supported types"),
    }
}

fn encode_scalar(field: &Field, value: &SeedValue, path: &str) -> Result<Value, WireError> {
    let logical_type = logical_type(field, path)?;
    if matches!(value, SeedValue::Null) {
        return if field.nullable.unwrap_or(false) {
            Ok(Value::Null)
        } else {
            Err(WireError::NullNotAllowed {
                path: path.to_owned(),
            })
        };
    }

    match (logical_type, value) {
        ("int", SeedValue::Int(value)) => Ok(Value::String(value.to_string())),
        ("str", SeedValue::Text(value)) => Ok(Value::String(value.clone())),
        ("bool", SeedValue::Bool(value)) => Ok(Value::Bool(*value)),
        _ => Err(WireError::WrongValueType {
            path: path.to_owned(),
        }),
    }
}

fn is_canonical_int64(value: &str) -> bool {
    let digits = value.strip_prefix('-').unwrap_or(value);
    if digits.is_empty() || !digits.bytes().all(|byte| byte.is_ascii_digit()) {
        return false;
    }
    if digits.len() > 1 && digits.starts_with('0') {
        return false;
    }
    value != "-0"
}

fn link_target(link: &Link) -> (&str, &str, &str) {
    (
        link.target.kind.as_str(),
        link.target.identity.as_str(),
        link.target.version.as_str(),
    )
}

fn encode_ref(
    doc: &IrDocument,
    link: &Link,
    value: &SeedValue,
    path: &str,
) -> Result<Value, WireError> {
    let SeedValue::Ref(reference) = value else {
        return Err(WireError::WrongValueType {
            path: path.to_owned(),
        });
    };
    let expected = link_target(link);
    if (
        reference.kind.as_str(),
        reference.identity.as_str(),
        reference.version.as_str(),
    ) != expected
    {
        return Err(WireError::RefMismatch {
            path: path.to_owned(),
        });
    }
    let target = find_object_type(doc, expected.1, expected.2, &format!("{path}.target"))?;
    let key = encode_key(target, &reference.key, &format!("{path}.key"))?;

    let mut wire_ref = Map::new();
    wire_ref.insert("kind".to_owned(), Value::String(reference.kind.clone()));
    wire_ref.insert(
        "identity".to_owned(),
        Value::String(reference.identity.clone()),
    );
    wire_ref.insert(
        "version".to_owned(),
        Value::String(reference.version.clone()),
    );
    wire_ref.insert("key".to_owned(), Value::Object(key));
    Ok(Value::Object(wire_ref))
}

fn decode_ref(
    doc: &IrDocument,
    link: &Link,
    value: &Value,
    path: &str,
) -> Result<SeedValue, WireError> {
    let Some(reference) = value.as_object() else {
        return Err(WireError::BadRefKey {
            path: path.to_owned(),
        });
    };
    if reference.len() != 4
        || ["kind", "identity", "version", "key"]
            .iter()
            .any(|name| !reference.contains_key(*name))
    {
        return Err(WireError::BadRefKey {
            path: path.to_owned(),
        });
    }
    let expected = link_target(link);
    let actual = (
        reference.get("kind").and_then(Value::as_str),
        reference.get("identity").and_then(Value::as_str),
        reference.get("version").and_then(Value::as_str),
    );
    if actual != (Some(expected.0), Some(expected.1), Some(expected.2)) {
        return Err(WireError::RefMismatch {
            path: path.to_owned(),
        });
    }
    let target = find_object_type(doc, expected.1, expected.2, &format!("{path}.target"))?;
    let key = reference
        .get("key")
        .and_then(Value::as_object)
        .ok_or_else(|| WireError::BadRefKey {
            path: format!("{path}.key"),
        })?;
    let native_key = decode_key(target, key, &format!("{path}.key"))?;
    Ok(SeedValue::Ref(SeedRef {
        kind: expected.0.to_owned(),
        identity: expected.1.to_owned(),
        version: expected.2.to_owned(),
        key: native_key,
    }))
}

fn validate_key_names(
    definition: &ObjectType,
    key: &BTreeMap<String, SeedValue>,
    path: &str,
) -> Result<(), WireError> {
    let fields = named_fields(definition, &format!("{path}.target.fields"))?;
    for name in key.keys() {
        if !fields.contains_key(name.as_str()) {
            return Err(WireError::BadRefKey {
                path: format!("{path}.{name}"),
            });
        }
    }
    for field in &definition.fields {
        if field.required.unwrap_or(true) && !key.contains_key(&field.name) {
            return Err(WireError::BadRefKey {
                path: format!("{path}.{}", field.name),
            });
        }
    }
    Ok(())
}

fn encode_key(
    definition: &ObjectType,
    key: &BTreeMap<String, SeedValue>,
    path: &str,
) -> Result<Map<String, Value>, WireError> {
    validate_key_names(definition, key, path)?;
    let fields = named_fields(definition, &format!("{path}.target.fields"))?;
    let mut encoded = Map::new();
    for (name, value) in key {
        let field = fields
            .get(name.as_str())
            .ok_or_else(|| WireError::BadRefKey {
                path: format!("{path}.{name}"),
            })?;
        if matches!(value, SeedValue::Ref(_)) {
            return Err(WireError::BadRefKey {
                path: format!("{path}.{name}"),
            });
        }
        encoded.insert(
            name.clone(),
            encode_scalar(field, value, &format!("{path}.{name}"))?,
        );
    }
    Ok(encoded)
}

fn decode_key(
    definition: &ObjectType,
    key: &Map<String, Value>,
    path: &str,
) -> Result<BTreeMap<String, SeedValue>, WireError> {
    let fields = named_fields(definition, &format!("{path}.target.fields"))?;
    for name in key.keys() {
        if !fields.contains_key(name.as_str()) {
            return Err(WireError::BadRefKey {
                path: format!("{path}.{name}"),
            });
        }
    }
    for field in &definition.fields {
        if field.required.unwrap_or(true) && !key.contains_key(&field.name) {
            return Err(WireError::BadRefKey {
                path: format!("{path}.{}", field.name),
            });
        }
    }

    let mut decoded = BTreeMap::new();
    for (name, value) in key {
        if value.is_object() || value.is_array() {
            return Err(WireError::BadRefKey {
                path: format!("{path}.{name}"),
            });
        }
        let field = fields
            .get(name.as_str())
            .ok_or_else(|| WireError::BadRefKey {
                path: format!("{path}.{name}"),
            })?;
        decoded.insert(
            name.clone(),
            decode_scalar(field, value, &format!("{path}.{name}"))?,
        );
    }
    Ok(decoded)
}

#[cfg(test)]
mod tests;
