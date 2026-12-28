use codology_ir::{
    canonical_wire_bytes, codec_definition_from_structural, decode_payload, decode_payload_str,
    encode_payload, Cardinality, CodecCollectionType, CodecDefinition, CodecEnumType, CodecField,
    CodecFieldType, CodecKeyShape, CodecLinkType, CodecScalarType, CodecValueType, CollectionKind,
    Duration, ExactDate, ExactDecimal, ExactInstant, FieldState, Money, NativeKey, NativeRecord,
    NativeValue, StructuralDefinitionRef, StructuralIrDocument, StructuralKind,
    StructuralReference, WireRef, WIRE_FORMAT,
};
use serde_json::{json, Value};
use std::collections::BTreeMap;

const NUMERIC: &str = include_str!("../../../../tests/fixtures/numeric-unit-time-vectors.json");
const WIRE: &str = include_str!("../../../../tests/fixtures/structural-wire-vectors.json");
const DESCRIPTOR: &str =
    include_str!("../../../../tests/fixtures/structural-ir-v2-descriptor.json");

fn numeric_type(vector: &Value) -> CodecScalarType {
    match vector["type"].as_str().expect("vector type") {
        "Int64" => CodecScalarType::Int64,
        "Decimal" => {
            let scale = vector["expected"]
                .get("scale")
                .and_then(Value::as_u64)
                .unwrap_or(38);
            assert!(scale <= 38);
            CodecScalarType::Decimal {
                precision: 38,
                scale: u8::try_from(scale).expect("scale <= 38"),
            }
        }
        "Money" => {
            let wire = &vector["wire"];
            let currency = wire
                .get("currency")
                .and_then(Value::as_str)
                .filter(|text| text.len() == 3 && text.bytes().all(|b| b.is_ascii_uppercase()))
                .unwrap_or("USD")
                .to_owned();
            let minor_unit_scale = wire
                .get("minor_unit_scale")
                .and_then(Value::as_str)
                .and_then(|text| text.parse::<u8>().ok())
                .filter(|scale| *scale <= 38)
                .unwrap_or(2);
            CodecScalarType::Money {
                currency,
                minor_unit_scale,
            }
        }
        "Date" => CodecScalarType::Date,
        "Instant" => CodecScalarType::Instant,
        "Duration" => CodecScalarType::Duration,
        other => panic!("unexpected numeric type {other}"),
    }
}

fn assert_native(vector: &Value, native: &NativeValue) {
    let expected = &vector["expected"]["exact"];
    match vector["type"].as_str().expect("vector type") {
        "Int64" => {
            assert_eq!(
                native,
                &NativeValue::Int64(expected.as_str().unwrap().parse().unwrap())
            );
        }
        "Decimal" => {
            let NativeValue::Decimal(decimal) = native else {
                panic!("expected exact Decimal native value");
            };
            assert_eq!(decimal.as_wire(), expected.as_str().unwrap());
            assert_eq!(
                decimal.precision(),
                usize::try_from(vector["expected"]["precision"].as_u64().unwrap()).unwrap()
            );
            assert_eq!(
                decimal.scale(),
                usize::try_from(vector["expected"]["scale"].as_u64().unwrap()).unwrap()
            );
        }
        "Money" => {
            assert_eq!(
                native,
                &NativeValue::Money(Money {
                    minor_units: expected["minor_units"].as_str().unwrap().parse().unwrap(),
                    currency: expected["currency"].as_str().unwrap().to_owned(),
                    minor_unit_scale: expected["minor_unit_scale"]
                        .as_str()
                        .unwrap()
                        .parse()
                        .unwrap(),
                })
            );
        }
        "Date" => {
            assert_eq!(
                native,
                &NativeValue::Date(ExactDate::parse(expected.as_str().unwrap()).unwrap())
            );
        }
        "Instant" => {
            assert_eq!(
                native,
                &NativeValue::Instant(ExactInstant::parse(expected.as_str().unwrap()).unwrap())
            );
        }
        "Duration" => {
            assert_eq!(
                native,
                &NativeValue::Duration(Duration {
                    micros: expected["value"].as_str().unwrap().parse().unwrap(),
                    unit: "microsecond",
                })
            );
            assert_eq!(expected["unit"], "microsecond");
        }
        other => panic!("unexpected numeric type {other}"),
    }
}

fn assert_safe_diagnostic(error: &codology_ir::StructuralIrError, path: &str) {
    assert!(
        error.path == path || error.path.starts_with(&format!("{path}/")),
        "{error}"
    );
    assert!(
        error
            .expected
            .as_deref()
            .is_some_and(|text| !text.is_empty()),
        "{error}"
    );
    assert!(
        matches!(
            error.actual.as_deref(),
            Some(
                "null"
                    | "boolean"
                    | "number"
                    | "string"
                    | "array"
                    | "object"
                    | "integer"
                    | "decimal"
                    | "money"
                    | "date"
                    | "instant"
                    | "duration"
                    | "WireRef"
                    | "missing"
            )
        ),
        "actual must be a type name or missing: {error}"
    );
}

#[test]
fn all_numeric_unit_time_vectors_pass_in_rust() {
    let fixture: Value = serde_json::from_str(NUMERIC).unwrap();
    let vectors = fixture["vectors"].as_array().unwrap();
    assert_eq!(vectors.len(), 87);
    let mut accepted = 0;
    let mut rejected = 0;

    for vector in vectors {
        let scalar = numeric_type(vector);
        let definition = CodecDefinition {
            identity: "fixture.numeric".to_owned(),
            version: "1.0.0".to_owned(),
            fields: vec![CodecField {
                name: "value".to_owned(),
                field_type: CodecFieldType::Scalar(scalar),
                required: Some(true),
                nullable: Some(false),
            }],
        };
        let payload = json!({
            "wireFormat": WIRE_FORMAT,
            "identity": definition.identity,
            "version": definition.version,
            "fields": { "value": vector["wire"] },
        })
        .to_string();
        if vector["expected"]["decision"] == "reject" {
            rejected += 1;
            let error = decode_payload_str(&payload, &definition)
                .expect_err(&format!("numeric vector {} must be rejected", vector["id"]));
            let expected_code = if vector["wire"].is_null() {
                "null_not_allowed"
            } else {
                "invalid_value"
            };
            assert_eq!(error.code, expected_code, "{}", vector["id"]);
            assert_safe_diagnostic(&error, "/fields/value");
            continue;
        }
        accepted += 1;
        let native = decode_payload_str(&payload, &definition)
            .unwrap_or_else(|error| panic!("{}: {error}", vector["id"]));
        let Some(FieldState::Value(value)) = native.get("value") else {
            panic!("{}: expected present value", vector["id"]);
        };
        assert_native(vector, value);
        let encoded = encode_payload(&native, &definition)
            .unwrap_or_else(|error| panic!("{} encode: {error}", vector["id"]));
        assert_eq!(
            encoded["fields"]["value"], vector["expected"]["exact"],
            "{}",
            vector["id"]
        );
        if matches!(
            vector["type"].as_str().unwrap(),
            "Int64" | "Decimal" | "Date" | "Instant"
        ) {
            assert!(encoded["fields"]["value"].is_string(), "{}", vector["id"]);
        } else if vector["type"] == "Money" {
            assert!(encoded["fields"]["value"]["minor_units"].is_string());
            assert!(encoded["fields"]["value"]["minor_unit_scale"].is_string());
        } else if vector["type"] == "Duration" {
            assert!(encoded["fields"]["value"]["value"].is_string());
        }
        let redecoded = decode_payload(&encoded, &definition)
            .unwrap_or_else(|error| panic!("{} redecode: {error}", vector["id"]));
        assert_eq!(redecoded, native, "{}", vector["id"]);
        let reencoded = encode_payload(&redecoded, &definition).unwrap();
        assert_eq!(
            canonical_wire_bytes(&reencoded),
            canonical_wire_bytes(&encoded),
            "{}",
            vector["id"]
        );
    }
    assert_eq!((accepted, rejected), (37, 50));
}

fn scalar_type(name: &str) -> CodecScalarType {
    match name {
        "String" => CodecScalarType::Str,
        "Boolean" => CodecScalarType::Bool,
        "Int64" => CodecScalarType::Int64,
        "Decimal" => CodecScalarType::Decimal {
            precision: 38,
            scale: 2,
        },
        "Money" => CodecScalarType::Money {
            currency: "USD".to_owned(),
            minor_unit_scale: 2,
        },
        "Date" => CodecScalarType::Date,
        "Instant" => CodecScalarType::Instant,
        "Duration" => CodecScalarType::Duration,
        other => panic!("unexpected scalar {other}"),
    }
}

fn default_target() -> StructuralReference {
    StructuralReference {
        kind: StructuralKind::ObjectType,
        identity: "replenishment.warehouse".to_owned(),
        version: "1.0.0".to_owned(),
    }
}

fn default_key_shape() -> CodecKeyShape {
    CodecKeyShape::Composite(vec![("name".to_owned(), CodecScalarType::Str)])
}

fn key_shape(raw: &Value) -> Option<CodecKeyShape> {
    match raw {
        Value::String(name) => Some(CodecKeyShape::Scalar(scalar_type(name.as_str()))),
        Value::Object(members) => Some(CodecKeyShape::Composite(
            members
                .iter()
                .map(|(name, grammar)| {
                    (
                        name.clone(),
                        scalar_type(grammar.as_str().expect("key grammar")),
                    )
                })
                .collect(),
        )),
        _ => None,
    }
}

fn field_type(spec: &Value) -> CodecFieldType {
    match spec["type"].as_str().expect("contract type") {
        "String" | "Boolean" | "Int64" | "Decimal" | "Money" | "Date" | "Instant" | "Duration" => {
            CodecFieldType::Scalar(scalar_type(spec["type"].as_str().unwrap()))
        }
        "Enum" => CodecFieldType::Enum(CodecEnumType {
            open: spec.get("open").and_then(Value::as_bool),
            members: spec.get("members").and_then(Value::as_array).map(|items| {
                items
                    .iter()
                    .map(|item| item.as_str().unwrap().to_owned())
                    .collect()
            }),
        }),
        "Value" => CodecFieldType::Value(CodecValueType {
            fields: spec["valueFields"]
                .as_array()
                .unwrap()
                .iter()
                .map(field_from_contract)
                .collect(),
        }),
        "Collection" => CodecFieldType::Collection(CodecCollectionType {
            kind: match spec["collectionKind"].as_str().unwrap() {
                "sequence" => Some(CollectionKind::Sequence),
                "set" => Some(CollectionKind::Set),
                other => panic!("unexpected collection kind {other}"),
            },
            element: Some(Box::new(if spec["elementType"].is_string() {
                CodecFieldType::Scalar(scalar_type(spec["elementType"].as_str().unwrap()))
            } else {
                field_type(&spec["elementType"])
            })),
        }),
        "Link" => {
            let (target, shape) = if let Some(raw) = spec.get("target") {
                (
                    StructuralReference {
                        kind: match raw["kind"].as_str().unwrap() {
                            "ObjectType" => StructuralKind::ObjectType,
                            "Value" => StructuralKind::Value,
                            "Interface" => StructuralKind::Interface,
                            "Composition" => StructuralKind::Composition,
                            other => panic!("unexpected ref kind {other}"),
                        },
                        identity: raw["identity"].as_str().unwrap().to_owned(),
                        version: raw["version"].as_str().unwrap().to_owned(),
                    },
                    raw.get("key").and_then(key_shape),
                )
            } else {
                (default_target(), Some(default_key_shape()))
            };
            CodecFieldType::Link(CodecLinkType {
                target,
                cardinality: Some(match spec["cardinality"].as_str().unwrap() {
                    "one" => Cardinality::One,
                    "many" => Cardinality::Many,
                    other => panic!("unexpected cardinality {other}"),
                }),
                key_shape: shape,
            })
        }
        other => panic!("unexpected contract type {other}"),
    }
}

fn field_from_contract(spec: &Value) -> CodecField {
    CodecField {
        name: spec
            .get("field")
            .or_else(|| spec.get("name"))
            .and_then(Value::as_str)
            .unwrap_or("value")
            .to_owned(),
        field_type: field_type(spec),
        required: Some(
            spec.get("required")
                .and_then(Value::as_bool)
                .unwrap_or(false),
        ),
        nullable: Some(
            spec.get("nullable")
                .and_then(Value::as_bool)
                .unwrap_or(false),
        ),
    }
}

fn definition_from_contract(contract: &Value, version: &str) -> CodecDefinition {
    let fields = if let Some(list) = contract.get("fields").and_then(Value::as_array) {
        list.iter().map(field_from_contract).collect()
    } else if contract.get("field").is_some() {
        vec![field_from_contract(contract)]
    } else {
        Vec::new()
    };
    CodecDefinition {
        identity: "fixture.structural_wire".to_owned(),
        version: version.to_owned(),
        fields,
    }
}

fn wire_payload(vector: &Value, definition: &CodecDefinition) -> String {
    if let Some(raw) = vector.get("rawPayload") {
        return raw.as_str().unwrap().to_owned();
    }
    let mut payload = json!({
        "wireFormat": vector.get("wireFormat").and_then(Value::as_str).unwrap_or(WIRE_FORMAT),
        "identity": definition.identity,
        "version": vector.get("definitionVersion").and_then(Value::as_str).unwrap_or(&definition.version),
        "fields": vector.get("fields").cloned().unwrap_or_else(|| json!({})),
    })
    .as_object()
    .unwrap()
    .clone();
    if let Some(omitted) = vector
        .get("envelopeFieldsOmitted")
        .and_then(Value::as_array)
    {
        for key in omitted {
            payload.remove(key.as_str().unwrap());
        }
    }
    if let Some(extra) = vector.get("extraTopLevel").and_then(Value::as_object) {
        for (key, value) in extra {
            payload.insert(key.clone(), value.clone());
        }
    }
    Value::Object(payload).to_string()
}

fn native_scalar(scalar: &CodecScalarType, wire: &Value) -> NativeValue {
    match scalar {
        CodecScalarType::Str => NativeValue::Str(wire.as_str().unwrap().to_owned()),
        CodecScalarType::Bool => NativeValue::Bool(wire.as_bool().unwrap()),
        CodecScalarType::Int64 => NativeValue::Int64(wire.as_str().unwrap().parse().unwrap()),
        CodecScalarType::Decimal { .. } => {
            NativeValue::Decimal(ExactDecimal::parse(wire.as_str().unwrap()).unwrap())
        }
        CodecScalarType::Money { .. } => NativeValue::Money(Money {
            minor_units: wire["minor_units"].as_str().unwrap().parse().unwrap(),
            currency: wire["currency"].as_str().unwrap().to_owned(),
            minor_unit_scale: wire["minor_unit_scale"].as_str().unwrap().parse().unwrap(),
        }),
        CodecScalarType::Date => {
            NativeValue::Date(ExactDate::parse(wire.as_str().unwrap()).unwrap())
        }
        CodecScalarType::Instant => {
            NativeValue::Instant(ExactInstant::parse(wire.as_str().unwrap()).unwrap())
        }
        CodecScalarType::Duration => NativeValue::Duration(Duration {
            micros: wire["value"].as_str().unwrap().parse().unwrap(),
            unit: "microsecond",
        }),
    }
}

fn native_key(shape: &CodecKeyShape, wire: &Value) -> NativeKey {
    match shape {
        CodecKeyShape::Scalar(scalar) => NativeKey::Scalar(Box::new(native_scalar(scalar, wire))),
        CodecKeyShape::Composite(members) => {
            let mut record = BTreeMap::new();
            for (name, scalar) in members {
                record.insert(name.clone(), native_scalar(scalar, &wire[name]));
            }
            NativeKey::Composite(record)
        }
    }
}

fn native_field(field: &CodecField, wire: &Value) -> NativeValue {
    native_field_type(&field.field_type, wire)
}

fn native_field_type(field_type: &CodecFieldType, wire: &Value) -> NativeValue {
    match field_type {
        CodecFieldType::Scalar(scalar) => native_scalar(scalar, wire),
        CodecFieldType::Enum(_) => NativeValue::Enum(wire.as_str().unwrap().to_owned()),
        CodecFieldType::Value(nested) => NativeValue::Value(native_record(&nested.fields, wire)),
        CodecFieldType::Collection(collection) => {
            let element = collection.element.as_ref().unwrap();
            NativeValue::Collection {
                kind: collection.kind.unwrap(),
                items: wire
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|item| native_field_type(element, item))
                    .collect(),
            }
        }
        CodecFieldType::Link(link) => {
            let target = &link.target;
            let shape = link.key_shape.as_ref().expect("key shape");
            let make_ref = |item: &Value| WireRef {
                kind: target.kind,
                identity: target.identity.clone(),
                version: target.version.clone(),
                key: native_key(shape, &item["key"]),
            };
            if link.cardinality == Some(Cardinality::Many) {
                NativeValue::Collection {
                    kind: CollectionKind::Set,
                    items: wire
                        .as_array()
                        .unwrap()
                        .iter()
                        .map(|item| NativeValue::Ref(make_ref(item)))
                        .collect(),
                }
            } else {
                NativeValue::Ref(make_ref(wire))
            }
        }
    }
}

fn native_record(fields: &[CodecField], wire: &Value) -> NativeRecord {
    let mut record = NativeRecord::new();
    for (name, value) in wire.as_object().unwrap() {
        let field = fields.iter().find(|field| field.name == *name);
        let native = match field {
            Some(field) if !value.is_null() => native_field(field, value),
            _ => match value {
                Value::Null => NativeValue::Str(String::new()),
                Value::Bool(flag) => NativeValue::Bool(*flag),
                Value::String(text) => NativeValue::Str(text.clone()),
                other => NativeValue::Str(other.to_string()),
            },
        };
        record.insert(name.clone(), FieldState::Value(native));
    }
    for field in fields {
        record
            .entry(field.name.clone())
            .or_insert(FieldState::Missing);
    }
    record
}

#[test]
fn all_structural_wire_vectors_pass_in_rust() {
    let fixture: Value = serde_json::from_str(WIRE).unwrap();
    let vectors = fixture["vectors"].as_array().unwrap();
    assert_eq!(vectors.len(), 57);
    let mut accepted = 0;
    let mut rejected = 0;
    let mut skipped = 0;

    for vector in vectors {
        // Rust has no JS `undefined` / Python `UNDEFINED` host sentinel; the codec's
        // three-state FieldState deliberately has no fourth wire/host state.
        if vector["id"] == "presence.host-undefined-rejected" {
            skipped += 1;
            continue;
        }
        let contract = &vector["contract"];
        let definition = definition_from_contract(contract, "1.0.0");
        let expected = &vector["expected"];
        if vector.get("operation") == Some(&Value::String("encode".to_owned())) {
            let record = native_record(&definition.fields, &vector["fields"]);
            let error = encode_payload(&record, &definition)
                .expect_err(&format!("encode vector {} must fail", vector["id"]));
            assert_eq!(error.code, expected["code"], "{}", vector["id"]);
            assert_eq!(error.path, expected["path"], "{}", vector["id"]);
            assert_safe_diagnostic(&error, "");
            rejected += 1;
            continue;
        }
        let payload = wire_payload(vector, &definition);
        if expected["decision"] == "reject" {
            rejected += 1;
            let error = decode_payload_str(&payload, &definition)
                .expect_err(&format!("vector {} must be rejected", vector["id"]));
            assert_eq!(error.code, expected["code"], "{}", vector["id"]);
            assert_eq!(error.path, expected["path"], "{}", vector["id"]);
            assert_safe_diagnostic(&error, "");
            continue;
        }
        accepted += 1;
        let native = decode_payload_str(&payload, &definition)
            .unwrap_or_else(|error| panic!("{}: {error}", vector["id"]));
        let encoded = encode_payload(&native, &definition)
            .unwrap_or_else(|error| panic!("{} encode: {error}", vector["id"]));
        assert_eq!(
            encoded["fields"], expected["reencodedFields"],
            "{}",
            vector["id"]
        );
        let redecoded = decode_payload(&encoded, &definition)
            .unwrap_or_else(|error| panic!("{} redecode: {error}", vector["id"]));
        assert_eq!(redecoded, native, "{}", vector["id"]);
        let reencoded = encode_payload(&redecoded, &definition).unwrap();
        assert_eq!(
            canonical_wire_bytes(&reencoded),
            canonical_wire_bytes(&encoded),
            "{}",
            vector["id"]
        );
    }
    assert_eq!((accepted, rejected, skipped), (20, 36, 1));
}

#[test]
fn descriptor_projection_from_v2_document_rejects_incomplete_metadata_and_round_trips() {
    let document = StructuralIrDocument::load_str(DESCRIPTOR).expect("descriptor v2 is valid");
    let record = document
        .object_type("descriptor.record", "1.0.0")
        .expect("descriptor record exists");
    let definition = codec_definition_from_structural(
        StructuralDefinitionRef::ObjectType(record),
        Some(&document),
        &BTreeMap::new(),
    )
    .expect("v2 descriptor projects to an exact codec definition");
    assert_eq!(definition.identity, "descriptor.record");
    assert_eq!(definition.version, "1.0.0");
    let sample = |field: &CodecField| -> NativeValue {
        match &field.field_type {
            CodecFieldType::Scalar(CodecScalarType::Decimal { .. }) => {
                NativeValue::Decimal(ExactDecimal::parse("12.50").unwrap())
            }
            CodecFieldType::Scalar(CodecScalarType::Int64) => NativeValue::Int64(7),
            CodecFieldType::Scalar(CodecScalarType::Date) => {
                NativeValue::Date(ExactDate::parse("2026-01-01").unwrap())
            }
            CodecFieldType::Scalar(CodecScalarType::Instant) => {
                NativeValue::Instant(ExactInstant::parse("2026-01-01T00:00:00Z").unwrap())
            }
            CodecFieldType::Scalar(CodecScalarType::Money { .. }) => NativeValue::Money(Money {
                minor_units: 1250,
                currency: "USD".to_owned(),
                minor_unit_scale: 2,
            }),
            CodecFieldType::Scalar(CodecScalarType::Duration) => NativeValue::Duration(Duration {
                micros: 1_000_000,
                unit: "microsecond",
            }),
            CodecFieldType::Scalar(CodecScalarType::Str) => NativeValue::Str("x".to_owned()),
            CodecFieldType::Scalar(CodecScalarType::Bool) => NativeValue::Bool(false),
            CodecFieldType::Enum(enum_type) => {
                NativeValue::Enum(enum_type.members.as_ref().unwrap()[0].clone())
            }
            _ => panic!("unexpected descriptor field"),
        }
    };
    let record: NativeRecord = definition
        .fields
        .iter()
        .map(|field| {
            let state = if field.required == Some(true) {
                FieldState::Value(sample(field))
            } else if field.name == "money" {
                FieldState::Null
            } else {
                FieldState::Missing
            };
            (field.name.clone(), state)
        })
        .collect();
    let encoded = encode_payload(&record, &definition).expect("exact descriptor values encode");
    assert_eq!(decode_payload(&encoded, &definition).unwrap(), record);

    let v1 = r#"{
      "irFormat":"codology.ir.minimal/2","descriptorFormat":"codology.ir.descriptor/1",
      "modules":[{"identity":"m","version":"1.0.0","exports":[
        {"kind":"ObjectType","identity":"incomplete.record","version":"1.0.0"}]}],
      "objectTypes":[
        {"identity":"incomplete.record","version":"1.0.0","kind":"ObjectType",
         "owner":{"identity":"m","version":"1.0.0"},"keyType":"opaque","implements":[],"links":[],
         "fields":[{"name":"amount","type":{"kind":"scalar","name":"int"}}]}
      ],"values":[],"interfaces":[],"compositions":[]
    }"#;
    let doc = StructuralIrDocument::load_str(v1).expect("v1 descriptor shape loads");
    let incomplete = doc.object_type("incomplete.record", "1.0.0").unwrap();
    let error = codec_definition_from_structural(
        StructuralDefinitionRef::ObjectType(incomplete),
        Some(&doc),
        &BTreeMap::new(),
    )
    .expect_err("missing required/nullable facts must fail closed");
    assert_eq!(error.code, "unsupported_descriptor");
    assert_eq!(error.path, "/fields/amount");
}
