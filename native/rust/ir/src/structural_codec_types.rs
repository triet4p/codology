use super::structural_common::{pointer, StructuralIrError};
use super::structural_ir::StructuralIrDocument;
use super::structural_payload_validation::{decimal_parts, normalized_instant, valid_date};
use super::structural_types::{
    Cardinality, ScalarName, StructuralDefinitionRef, StructuralField, StructuralFieldType,
    StructuralKey, StructuralKind, StructuralLink, StructuralReference,
};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};

pub const WIRE_FORMAT: &str = "codology.wire.structural/1";
const MAX_VALUE_DEPTH: usize = 64;

/// Explicit three-state field presence; never collapsed into `Option`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum FieldState<T> {
    Missing,
    Null,
    Value(T),
}

impl<T> FieldState<T> {
    pub fn is_missing(&self) -> bool {
        matches!(self, Self::Missing)
    }

    pub fn is_null(&self) -> bool {
        matches!(self, Self::Null)
    }

    pub fn value(&self) -> Option<&T> {
        match self {
            Self::Value(value) => Some(value),
            Self::Missing | Self::Null => None,
        }
    }
}

/// Exact Decimal stored as sign, integer digits and fractional digits.
/// No floating point, no arithmetic rounding, scale preserved verbatim.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ExactDecimal {
    negative: bool,
    integer: String,
    fraction: String,
}

impl ExactDecimal {
    pub fn parse(text: &str) -> Option<Self> {
        let (negative, integer, fraction) = decimal_parts(text)?;
        if negative
            && integer
                .bytes()
                .chain(fraction.bytes())
                .all(|digit| digit == b'0')
        {
            return None;
        }
        let candidate = Self {
            negative,
            integer: integer.to_owned(),
            fraction: fraction.to_owned(),
        };
        (candidate.precision() <= 38 && candidate.scale() <= 38).then_some(candidate)
    }

    pub fn as_wire(&self) -> String {
        let mut text = String::new();
        if self.negative {
            text.push('-');
        }
        text.push_str(&self.integer);
        if !self.fraction.is_empty() {
            text.push('.');
            text.push_str(&self.fraction);
        }
        text
    }

    pub fn precision(&self) -> usize {
        let coefficient = format!("{}{}", self.integer, self.fraction);
        coefficient.trim_start_matches('0').len().max(1)
    }

    pub fn scale(&self) -> usize {
        self.fraction.len()
    }
}

/// Validated proleptic Gregorian calendar day with no timezone component.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ExactDate {
    text: String,
}

impl ExactDate {
    pub fn parse(text: &str) -> Option<Self> {
        valid_date(text).then(|| Self {
            text: text.to_owned(),
        })
    }

    pub fn as_str(&self) -> &str {
        &self.text
    }
}

/// Canonical UTC-normalized instant at exact microsecond resolution.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ExactInstant {
    utc_text: String,
}

impl ExactInstant {
    pub fn parse(text: &str) -> Option<Self> {
        normalized_instant(text).map(|utc_text| Self { utc_text })
    }

    pub fn as_str(&self) -> &str {
        &self.utc_text
    }
}

/// Exact minor-unit count, uppercase ASCII currency and decimal quantum scale.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Money {
    pub minor_units: i64,
    pub currency: String,
    pub minor_unit_scale: u8,
}

/// Signed microsecond count at the exact `microsecond` unit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Duration {
    pub micros: i64,
    pub unit: &'static str,
}

/// Native value of a declared field; every variant is exact and wire-safe.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum NativeValue {
    Str(String),
    Bool(bool),
    Int64(i64),
    Decimal(ExactDecimal),
    Money(Money),
    Date(ExactDate),
    Instant(ExactInstant),
    Duration(Duration),
    Enum(String),
    Value(NativeRecord),
    Collection {
        kind: CollectionKind,
        items: Vec<NativeValue>,
    },
    Ref(WireRef),
}

pub type NativeRecord = BTreeMap<String, FieldState<NativeValue>>;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CollectionKind {
    Sequence,
    Set,
}

impl CollectionKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Sequence => "sequence",
            Self::Set => "set",
        }
    }
}

/// Exact typed target key for a Link; separated from in-process versioned refs.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum NativeKey {
    Scalar(Box<NativeValue>),
    Composite(BTreeMap<String, NativeValue>),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct WireRef {
    pub kind: StructuralKind,
    pub identity: String,
    pub version: String,
    pub key: NativeKey,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum CodecScalarType {
    Str,
    Bool,
    Int64,
    Decimal {
        precision: u8,
        scale: u8,
    },
    Money {
        currency: String,
        minor_unit_scale: u8,
    },
    Date,
    Instant,
    Duration,
}

impl CodecScalarType {
    pub fn domain(&self) -> String {
        match self {
            Self::Str => "string".to_owned(),
            Self::Bool => "boolean".to_owned(),
            Self::Int64 => "canonical signed 64-bit integer string".to_owned(),
            Self::Decimal { precision, scale } => {
                format!("precision <= {precision}, exact scale {scale}")
            }
            Self::Money {
                currency,
                minor_unit_scale,
            } => format!("{currency} / {minor_unit_scale}"),
            Self::Date => "valid proleptic Gregorian date".to_owned(),
            Self::Instant => "supported UTC-normalizable microsecond timestamp".to_owned(),
            Self::Duration => "exact {value, unit} microsecond object".to_owned(),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CodecEnumType {
    pub open: Option<bool>,
    pub members: Option<Vec<String>>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CodecValueType {
    pub fields: Vec<CodecField>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CodecCollectionType {
    pub kind: Option<CollectionKind>,
    pub element: Option<Box<CodecFieldType>>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum CodecKeyShape {
    Scalar(CodecScalarType),
    Composite(Vec<(String, CodecScalarType)>),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CodecLinkType {
    pub target: StructuralReference,
    pub cardinality: Option<Cardinality>,
    pub key_shape: Option<CodecKeyShape>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum CodecFieldType {
    Scalar(CodecScalarType),
    Enum(CodecEnumType),
    Value(CodecValueType),
    Collection(CodecCollectionType),
    Link(CodecLinkType),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CodecField {
    pub name: String,
    pub field_type: CodecFieldType,
    pub required: Option<bool>,
    pub nullable: Option<bool>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CodecDefinition {
    pub identity: String,
    pub version: String,
    pub fields: Vec<CodecField>,
}

/// Single sanitizing boundary for every codec diagnostic.
/// `message` is a static domain statement; `expected` is descriptor-derived or constant;
/// `actual` is the rejected value's type name or a fixed sentinel, never input text.
pub(super) fn codec_error(
    code: &str,
    path: impl AsRef<str>,
    message: &'static str,
    expected: impl Into<String>,
    actual: &str,
) -> StructuralIrError {
    StructuralIrError::new(
        code,
        path.as_ref(),
        message,
        None,
        None,
        None,
        None,
        Some(expected.into()),
        Some(actual.to_owned()),
    )
}

pub(super) fn json_type(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "boolean",
        Value::Number(_) => "number",
        Value::String(_) => "string",
        Value::Array(_) => "array",
        Value::Object(_) => "object",
    }
}

/// RFC 8785-style canonical bytes: UTF-16 code-unit key order, compact separators,
/// lowercase `\\u00xx` control escapes. Used for exact set/Link duplicate detection and ordering.
pub(super) fn canonical_bytes(value: &Value) -> Vec<u8> {
    let mut text = String::new();
    write_canonical(value, &mut text);
    text.into_bytes()
}

fn write_canonical(value: &Value, out: &mut String) {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(true) => out.push_str("true"),
        Value::Bool(false) => out.push_str("false"),
        Value::String(text) => write_canonical_string(text, out),
        Value::Number(number) => out.push_str(&number.to_string()),
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort_by(|left, right| left.encode_utf16().cmp(right.encode_utf16()));
            out.push('{');
            for (index, key) in keys.iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                write_canonical_string(key, out);
                out.push(':');
                write_canonical(&map[*key], out);
            }
            out.push('}');
        }
        Value::Array(items) => {
            out.push('[');
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                write_canonical(item, out);
            }
            out.push(']');
        }
    }
}

/// Escape from the decoded string value (never by scanning already-escaped text),
/// so literal backslashes and `\uXXXX` sequences stay injective and value-preserving.
/// Uses RFC 8785 lowercase hex for the mandatory control-character escapes.
fn write_canonical_string(text: &str, out: &mut String) {
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{0008}' => out.push_str("\\b"),
            '\u{000C}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if u32::from(c) < 0x20 => out.push_str(&format!("\\u{:04x}", u32::from(c))),
            c => out.push(c),
        }
    }
    out.push('"');
}

/// Project a validated structural IR definition into an exact codec descriptor.
/// Missing presence facts, unsupported scalar grammars, unresolved Value targets
/// and absent key shapes fail closed instead of defaulting.
pub fn codec_definition_from_structural(
    definition: StructuralDefinitionRef<'_>,
    document: Option<&StructuralIrDocument>,
    key_shapes: &BTreeMap<StructuralKey, CodecKeyShape>,
) -> Result<CodecDefinition, StructuralIrError> {
    let (identity, version, fields, links) = match definition {
        StructuralDefinitionRef::ObjectType(item) => (
            &item.identity,
            &item.version,
            item.fields.as_slice(),
            item.links.as_slice(),
        ),
        StructuralDefinitionRef::Value(item) => (
            &item.identity,
            &item.version,
            item.fields.as_slice(),
            &[][..],
        ),
        StructuralDefinitionRef::Interface(item) => (
            &item.identity,
            &item.version,
            item.fields.as_slice(),
            &[][..],
        ),
        StructuralDefinitionRef::Composition(_) => {
            return Err(codec_error(
                "unsupported_descriptor",
                "",
                "definition has no instance fields",
                "object, value, or interface definition",
                "Composition",
            ));
        }
    };
    if let Some(document) = document {
        let exact = document.lookup(identity, version).ok_or_else(|| {
            codec_error(
                "unsupported_descriptor",
                "",
                "definition is not part of the exact resolved document",
                "resolved definition",
                "missing",
            )
        })?;
        if std::mem::discriminant(&exact) != std::mem::discriminant(&definition) {
            return Err(codec_error(
                "unsupported_descriptor",
                "",
                "definition is not part of the exact resolved document",
                "resolved definition",
                "string",
            ));
        }
    }
    let active = BTreeSet::new();
    let projected = project_fields(fields, links, "/fields", document, key_shapes, &active, 0)?;
    Ok(CodecDefinition {
        identity: identity.clone(),
        version: version.clone(),
        fields: projected,
    })
}

type ActiveValues<'a> = BTreeSet<&'a StructuralKey>;

fn project_fields(
    fields: &[StructuralField],
    links: &[StructuralLink],
    base_path: &str,
    document: Option<&StructuralIrDocument>,
    key_shapes: &BTreeMap<StructuralKey, CodecKeyShape>,
    active: &ActiveValues<'_>,
    depth: usize,
) -> Result<Vec<CodecField>, StructuralIrError> {
    if depth > MAX_VALUE_DEPTH {
        return Err(codec_error(
            "unsupported_descriptor",
            base_path,
            "nested Value depth exceeds the supported bound",
            format!("at most {MAX_VALUE_DEPTH} levels"),
            "missing",
        ));
    }
    let mut result = Vec::with_capacity(fields.len() + links.len());
    for field in fields {
        let path = pointer(base_path, &field.name);
        result.push(CodecField {
            name: field.name.clone(),
            field_type: project_field_type(
                &field.field_type,
                &path,
                document,
                key_shapes,
                active,
                depth,
            )?,
            required: field.required,
            nullable: field.nullable,
        });
    }
    for link in links {
        result.push(CodecField {
            name: link.name.clone(),
            field_type: CodecFieldType::Link(CodecLinkType {
                target: link.target.clone(),
                cardinality: Some(link.cardinality),
                key_shape: key_shapes.get(&link.target.key()).cloned(),
            }),
            required: Some(link.required),
            nullable: Some(false),
        });
    }
    Ok(result)
}

fn project_field_type(
    field_type: &StructuralFieldType,
    path: &str,
    document: Option<&StructuralIrDocument>,
    key_shapes: &BTreeMap<StructuralKey, CodecKeyShape>,
    active: &ActiveValues<'_>,
    depth: usize,
) -> Result<CodecFieldType, StructuralIrError> {
    let scalar = match field_type {
        StructuralFieldType::Scalar(ScalarName::Str) => Some(CodecScalarType::Str),
        StructuralFieldType::Scalar(ScalarName::Bool) => Some(CodecScalarType::Bool),
        StructuralFieldType::Int64 => Some(CodecScalarType::Int64),
        StructuralFieldType::Decimal { precision, scale } => Some(CodecScalarType::Decimal {
            precision: *precision,
            scale: *scale,
        }),
        StructuralFieldType::Money {
            currency,
            minor_unit_scale,
        } => Some(CodecScalarType::Money {
            currency: currency.clone(),
            minor_unit_scale: *minor_unit_scale,
        }),
        StructuralFieldType::Date => Some(CodecScalarType::Date),
        StructuralFieldType::Instant => Some(CodecScalarType::Instant),
        StructuralFieldType::Duration => Some(CodecScalarType::Duration),
        _ => None,
    };
    if let Some(scalar) = scalar {
        return Ok(CodecFieldType::Scalar(scalar));
    }
    match field_type {
        StructuralFieldType::Enum { open, members } => Ok(CodecFieldType::Enum(CodecEnumType {
            open: Some(*open),
            members: Some(members.clone()),
        })),
        StructuralFieldType::InlineValue(fields) => Ok(CodecFieldType::Value(CodecValueType {
            fields: project_fields(fields, &[], path, document, key_shapes, active, depth + 1)?,
        })),
        StructuralFieldType::ValueRef(target_key) => {
            let document = document.ok_or_else(|| {
                unsupported(
                    "named Value target cannot be resolved without a cycle",
                    path,
                )
            })?;
            if active.contains(target_key) {
                return Err(unsupported(
                    "named Value target cannot be resolved without a cycle",
                    path,
                ));
            }
            let resolved = document
                .value(&target_key.identity, &target_key.version)
                .ok_or_else(|| {
                    unsupported("exact named Value target is absent from the document", path)
                })?;
            let mut next_active = active.clone();
            next_active.insert(target_key);
            Ok(CodecFieldType::Value(CodecValueType {
                fields: project_fields(
                    &resolved.fields,
                    &[],
                    path,
                    Some(document),
                    key_shapes,
                    &next_active,
                    depth + 1,
                )?,
            }))
        }
        _ => Err(unsupported(
            "scalar has no exact portable wire grammar",
            path,
        )),
    }
}

fn unsupported(message: &'static str, path: &str) -> StructuralIrError {
    codec_error(
        "unsupported_descriptor",
        path,
        message,
        "exact portable structural descriptor",
        "string",
    )
}
