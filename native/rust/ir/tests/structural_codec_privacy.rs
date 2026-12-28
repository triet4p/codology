use codology_ir::{
    canonical_wire_bytes, codec_definition_from_structural, decode_payload, decode_payload_str,
    encode_payload, Cardinality, CodecCollectionType, CodecDefinition, CodecEnumType, CodecField,
    CodecFieldType, CodecKeyShape, CodecLinkType, CodecScalarType, CodecValueType, CollectionKind,
    Duration, ExactDecimal, FieldState, Money, NativeKey, NativeRecord, NativeValue,
    StructuralDefinitionRef, StructuralIrDocument, StructuralKind, StructuralReference, WireRef,
    WIRE_FORMAT,
};
use serde_json::{json, Value};
use std::collections::BTreeMap;

const SECRET: &str = "SECRET-NESTED-VALUE";
const NESTED: &str = "sensitive";

fn scalar_definition(scalar: CodecScalarType) -> CodecDefinition {
    CodecDefinition {
        identity: "fixture.privacy".to_owned(),
        version: "1.0.0".to_owned(),
        fields: vec![CodecField {
            name: "x".to_owned(),
            field_type: CodecFieldType::Scalar(scalar),
            required: Some(true),
            nullable: Some(false),
        }],
    }
}

fn payload(wire_value: Value) -> Value {
    json!({
        "wireFormat": WIRE_FORMAT,
        "identity": "fixture.privacy",
        "version": "1.0.0",
        "fields": { "x": wire_value }
    })
}

fn assert_private(error: &codology_ir::StructuralIrError, path: &str, forbidden: &[&str]) {
    let rendered = format!("{error}");
    for secret in forbidden {
        assert!(!rendered.contains(secret), "leaked {secret}: {error}");
        assert!(!error.message.contains(secret), "message leaked: {error}");
        assert_ne!(error.actual.as_deref(), Some(*secret));
    }
    assert!(
        error.path == path || error.path.starts_with(&format!("{path}/")),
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
fn optional_nullable_fixture_reencodes_all_three_states_and_falsy_values() {
    let definition = CodecDefinition {
        identity: "fixture.presence".to_owned(),
        version: "1.0.0".to_owned(),
        fields: vec![
            CodecField {
                name: "cost".to_owned(),
                field_type: CodecFieldType::Scalar(CodecScalarType::Decimal {
                    precision: 38,
                    scale: 2,
                }),
                required: Some(false),
                nullable: Some(true),
            },
            CodecField {
                name: "count".to_owned(),
                field_type: CodecFieldType::Scalar(CodecScalarType::Int64),
                required: Some(false),
                nullable: Some(false),
            },
            CodecField {
                name: "enabled".to_owned(),
                field_type: CodecFieldType::Scalar(CodecScalarType::Bool),
                required: Some(false),
                nullable: Some(false),
            },
            CodecField {
                name: "label".to_owned(),
                field_type: CodecFieldType::Scalar(CodecScalarType::Str),
                required: Some(false),
                nullable: Some(false),
            },
        ],
    };
    let cases = [
        (
            json!({"enabled": false, "label": ""}),
            true,
            false,
            false,
            true,
        ),
        (
            json!({"cost": null, "enabled": false, "label": ""}),
            false,
            true,
            false,
            true,
        ),
        (
            json!({"cost": "12.50", "enabled": false, "label": ""}),
            false,
            false,
            true,
            true,
        ),
    ];
    for (fields, missing_cost, null_cost, value_cost, count_falsy) in cases {
        let wire = json!({
            "wireFormat": WIRE_FORMAT,
            "identity": "fixture.presence",
            "version": "1.0.0",
            "fields": fields,
        })
        .to_string();
        let native = decode_payload_str(&wire, &definition).unwrap();
        assert_eq!(native.len(), 4, "all declared fields carry explicit state");
        assert_eq!(native["cost"].is_missing(), missing_cost);
        assert_eq!(native["cost"].is_null(), null_cost);
        assert_eq!(native["cost"].value().is_some(), value_cost);
        if value_cost {
            assert_eq!(
                native["cost"].value(),
                Some(&NativeValue::Decimal(ExactDecimal::parse("12.50").unwrap()))
            );
        }
        assert!(native["count"].is_missing());
        assert_eq!(
            native["enabled"].value(),
            Some(&NativeValue::Bool(false)),
            "false must stay a value"
        );
        assert_eq!(
            native["label"].value(),
            Some(&NativeValue::Str(String::new())),
            "empty string must stay a value"
        );
        let encoded = encode_payload(&native, &definition).unwrap();
        assert_eq!(encoded["fields"], fields);
        assert_eq!(decode_payload(&encoded, &definition).unwrap(), native);
        if count_falsy {
            let mut with_zero = native.clone();
            with_zero.insert("count".to_owned(), FieldState::Value(NativeValue::Int64(0)));
            let zero_wire = encode_payload(&with_zero, &definition).unwrap();
            assert_eq!(zero_wire["fields"]["count"], "0");
            assert_eq!(decode_payload(&zero_wire, &definition).unwrap(), with_zero);
        }
    }

    for (required, nullable, missing_ok, null_ok) in [
        (true, false, false, false),
        (true, true, false, true),
        (false, false, true, false),
        (false, true, true, true),
    ] {
        let matrix = CodecDefinition {
            identity: "fixture.presence".to_owned(),
            version: "1.0.0".to_owned(),
            fields: vec![CodecField {
                name: "cost".to_owned(),
                field_type: CodecFieldType::Scalar(CodecScalarType::Decimal {
                    precision: 38,
                    scale: 2,
                }),
                required: Some(required),
                nullable: Some(nullable),
            }],
        };
        for (fields, code) in [
            (json!({}), "missing_required"),
            (json!({"cost": null}), "null_not_allowed"),
        ] {
            let wire = json!({
                "wireFormat": WIRE_FORMAT,
                "identity": "fixture.presence",
                "version": "1.0.0",
                "fields": fields
            });
            let outcome = decode_payload(&wire, &matrix);
            let expect_reject = (code == "missing_required" && !missing_ok)
                || (code == "null_not_allowed" && !null_ok);
            if expect_reject {
                let error = outcome.expect_err("presence violation must reject");
                assert_eq!(error.code, code);
                assert_eq!(error.path, "/fields/cost");
                assert_private(&error, "/fields/cost", &[]);
            } else {
                let native = outcome.expect("allowed presence state");
                assert_eq!(encode_payload(&native, &matrix).unwrap()["fields"], fields);
            }
        }
    }
}

#[test]
fn int64_bounds_and_strict_wire_and_native_types() {
    let definition = scalar_definition(CodecScalarType::Int64);
    for accepted in [
        "0",
        "9007199254740993",
        "-9223372036854775808",
        "9223372036854775807",
    ] {
        let wire = payload(Value::String(accepted.to_owned())).to_string();
        let native = decode_payload_str(&wire, &definition).unwrap();
        assert_eq!(
            native["x"].value(),
            Some(&NativeValue::Int64(accepted.parse().unwrap()))
        );
        let encoded = encode_payload(&native, &definition).unwrap();
        assert_eq!(encoded["fields"]["x"], accepted);
        assert!(encoded["fields"]["x"].is_string());
    }
    for (rejected, forbidden) in [
        ("-9223372036854775809", "-9223372036854775809"),
        ("9223372036854775808", "9223372036854775808"),
        ("-0", "-0"),
        ("01", "01"),
        ("+1", "+1"),
        ("1e0", "1e0"),
    ] {
        let wire = payload(Value::String(rejected.to_owned())).to_string();
        let error = decode_payload_str(&wire, &definition).expect_err("invalid Int64 text");
        assert_eq!(error.code, "invalid_value");
        assert_eq!(error.path, "/fields/x");
        assert_eq!(error.actual.as_deref(), Some("string"));
        assert_private(&error, "/fields/x", &[forbidden]);
    }
    for bad_wire in [json!(1), json!(true), json!({ "sensitive": SECRET })] {
        let error = decode_payload(&payload(bad_wire), &definition).expect_err("wrong wire type");
        assert_eq!(error.code, "invalid_value");
        assert_eq!(error.path, "/fields/x");
        assert!(matches!(
            error.actual.as_deref(),
            Some("number" | "boolean" | "object")
        ));
        assert_private(&error, "/fields/x", &[SECRET]);
    }
    let mut native = NativeRecord::new();
    native.insert(
        "x".to_owned(),
        FieldState::Value(NativeValue::Str("1".to_owned())),
    );
    let error = encode_payload(&native, &definition).expect_err("native string is not Int64");
    assert_eq!(error.code, "invalid_value");
    assert_eq!(error.actual.as_deref(), Some("string"));
}

#[test]
fn scalar_decode_and_encode_diagnostics_never_embed_nested_input() {
    let secret_object = json!({ NESTED: SECRET });
    let cases: Vec<(CodecScalarType, Value, &str)> = vec![
        (
            CodecScalarType::Duration,
            json!({"value": "1", "unit": secret_object}),
            "/fields/x/unit",
        ),
        (
            CodecScalarType::Duration,
            json!({"value": secret_object, "unit": "microsecond"}),
            "/fields/x/value",
        ),
        (
            CodecScalarType::Money {
                currency: "USD".to_owned(),
                minor_unit_scale: 2,
            },
            json!({"minor_units": "1250", "currency": secret_object, "minor_unit_scale": "2"}),
            "/fields/x/currency",
        ),
        (
            CodecScalarType::Money {
                currency: "USD".to_owned(),
                minor_unit_scale: 2,
            },
            json!({"minor_units": secret_object, "currency": "USD", "minor_unit_scale": "2"}),
            "/fields/x/minor_units",
        ),
        (CodecScalarType::Int64, secret_object.clone(), "/fields/x"),
        (
            CodecScalarType::Decimal {
                precision: 38,
                scale: 2,
            },
            secret_object.clone(),
            "/fields/x",
        ),
        (CodecScalarType::Date, secret_object.clone(), "/fields/x"),
        (CodecScalarType::Instant, secret_object.clone(), "/fields/x"),
        (CodecScalarType::Bool, secret_object.clone(), "/fields/x"),
        (CodecScalarType::Str, secret_object.clone(), "/fields/x"),
    ];
    for (scalar, wire, path) in cases {
        let error = decode_payload(&payload(wire), &scalar_definition(scalar))
            .expect_err("nested object must be rejected");
        assert_eq!(error.code, "invalid_value");
        assert_eq!(error.actual.as_deref(), Some("object"), "{error}");
        assert_private(&error, path, &[SECRET, NESTED]);
    }

    let native_cases: Vec<(CodecScalarType, NativeValue, &str)> = vec![
        (
            CodecScalarType::Money {
                currency: "USD".to_owned(),
                minor_unit_scale: 2,
            },
            NativeValue::Money(Money {
                minor_units: 1250,
                currency: format!("{{{NESTED}:{SECRET}}}"),
                minor_unit_scale: 2,
            }),
            "/fields/x/currency",
        ),
        (
            CodecScalarType::Money {
                currency: "USD".to_owned(),
                minor_unit_scale: 2,
            },
            NativeValue::Money(Money {
                minor_units: 0,
                currency: "USD".to_owned(),
                minor_unit_scale: 39,
            }),
            "/fields/x/minor_unit_scale",
        ),
        (
            CodecScalarType::Int64,
            NativeValue::Value(NativeRecord::new()),
            "/fields/x",
        ),
        (
            CodecScalarType::Decimal {
                precision: 38,
                scale: 2,
            },
            NativeValue::Bool(true),
            "/fields/x",
        ),
        (
            CodecScalarType::Bool,
            NativeValue::Str(format!("{{{NESTED}:{SECRET}}}")),
            "/fields/x",
        ),
    ];
    for (scalar, native, path) in native_cases {
        let mut record = NativeRecord::new();
        record.insert("x".to_owned(), FieldState::Value(native));
        let error = encode_payload(&record, &scalar_definition(scalar))
            .expect_err("invalid native value must be rejected");
        assert_eq!(error.code, "invalid_value");
        assert_eq!(error.path, path);
        assert_private(&error, path, &[SECRET, NESTED]);
    }
}

#[test]
fn short_input_scalars_and_enum_tokens_never_appear_in_diagnostics() {
    let enum_definition = CodecDefinition {
        identity: "fixture.privacy".to_owned(),
        version: "1.0.0".to_owned(),
        fields: vec![CodecField {
            name: "x".to_owned(),
            field_type: CodecFieldType::Enum(CodecEnumType {
                open: Some(false),
                members: Some(vec!["ready".to_owned(), "done".to_owned()]),
            }),
            required: Some(true),
            nullable: Some(false),
        }],
    };
    let error = decode_payload(&payload(Value::String(SECRET.to_owned())), &enum_definition)
        .expect_err("closed enum must reject unknown token");
    assert_eq!(error.code, "closed_enum_unknown_member");
    assert_eq!(error.path, "/fields/x");
    assert_eq!(error.actual.as_deref(), Some("string"));
    assert_private(&error, "/fields/x", &[SECRET]);

    let probes: Vec<(CodecScalarType, &str)> = vec![
        (CodecScalarType::Duration, SECRET),
        (CodecScalarType::Int64, "9223372036854775808"),
        (
            CodecScalarType::Decimal {
                precision: 38,
                scale: 2,
            },
            "1e5",
        ),
        (
            CodecScalarType::Money {
                currency: "USD".to_owned(),
                minor_unit_scale: 2,
            },
            "usd",
        ),
        (CodecScalarType::Date, "2024-02-30"),
        (CodecScalarType::Instant, "2026-01-01T00:00:00"),
    ];
    for (scalar, forbidden) in probes {
        let wire = if matches!(scalar, CodecScalarType::Duration) {
            json!({"value": "1", "unit": forbidden})
        } else if matches!(scalar, CodecScalarType::Money { .. }) {
            json!({"minor_units": "1", "currency": forbidden, "minor_unit_scale": "2"})
        } else {
            Value::String(forbidden.to_owned())
        };
        let error = decode_payload(&payload(wire), &scalar_definition(scalar))
            .expect_err("short invalid scalar must reject");
        assert_eq!(error.code, "invalid_value");
        assert_eq!(error.actual.as_deref(), Some("string"), "{error}");
        assert_private(&error, "/fields/x", &[forbidden]);
    }
}

fn set_definition() -> CodecDefinition {
    CodecDefinition {
        identity: "fixture.privacy".to_owned(),
        version: "1.0.0".to_owned(),
        fields: vec![CodecField {
            name: "x".to_owned(),
            field_type: CodecFieldType::Collection(CodecCollectionType {
                kind: Some(CollectionKind::Set),
                element: Some(Box::new(CodecFieldType::Scalar(CodecScalarType::Str))),
            }),
            required: Some(true),
            nullable: Some(false),
        }],
    }
}

fn link_definition() -> CodecDefinition {
    CodecDefinition {
        identity: "fixture.privacy".to_owned(),
        version: "1.0.0".to_owned(),
        fields: vec![CodecField {
            name: "x".to_owned(),
            field_type: CodecFieldType::Link(CodecLinkType {
                target: StructuralReference {
                    kind: StructuralKind::ObjectType,
                    identity: "replenishment.warehouse".to_owned(),
                    version: "1.0.0".to_owned(),
                },
                cardinality: Some(Cardinality::Many),
                key_shape: Some(CodecKeyShape::Composite(vec![(
                    "name".to_owned(),
                    CodecScalarType::Str,
                )])),
            }),
            required: Some(true),
            nullable: Some(false),
        }],
    }
}

fn duplicate_refs() -> Vec<Value> {
    let item = json!({
        "kind": "ObjectType",
        "identity": "replenishment.warehouse",
        "version": "1.0.0",
        "key": { "name": "WH-01" },
    });
    vec![item.clone(), item]
}

#[test]
fn duplicate_item_diagnostics_report_type_not_index() {
    let set = set_definition();
    let error = decode_payload(&payload(json!(["a", "a"])), &set).expect_err("duplicate set item");
    assert_eq!(error.code, "duplicate_collection_item");
    assert_eq!(error.path, "/fields/x/1");
    assert_eq!(error.actual.as_deref(), Some("string"));
    assert_private(&error, "/fields/x/1", &[]);

    let mut record = NativeRecord::new();
    record.insert(
        "x".to_owned(),
        FieldState::Value(NativeValue::Collection {
            kind: CollectionKind::Set,
            items: vec![
                NativeValue::Str("a".to_owned()),
                NativeValue::Str("a".to_owned()),
            ],
        }),
    );
    let error = encode_payload(&record, &set).expect_err("duplicate native set item");
    assert_eq!(error.code, "duplicate_collection_item");
    assert_eq!(error.path, "/fields/x/1");
    assert_eq!(error.actual.as_deref(), Some("string"));

    let link = link_definition();
    let error =
        decode_payload(&payload(json!(duplicate_refs())), &link).expect_err("duplicate ref");
    assert_eq!(error.code, "duplicate_collection_item");
    assert_eq!(error.path, "/fields/x/1");
    assert_eq!(error.actual.as_deref(), Some("object"));

    let reference = WireRef {
        kind: StructuralKind::ObjectType,
        identity: "replenishment.warehouse".to_owned(),
        version: "1.0.0".to_owned(),
        key: NativeKey::Composite(BTreeMap::from([(
            "name".to_owned(),
            NativeValue::Str("WH-01".to_owned()),
        )])),
    };
    let mut record = NativeRecord::new();
    record.insert(
        "x".to_owned(),
        FieldState::Value(NativeValue::Collection {
            kind: CollectionKind::Set,
            items: vec![
                NativeValue::Ref(reference.clone()),
                NativeValue::Ref(reference),
            ],
        }),
    );
    let error = encode_payload(&record, &link).expect_err("duplicate native ref");
    assert_eq!(error.code, "duplicate_collection_item");
    assert_eq!(error.path, "/fields/x/1");
    assert_eq!(error.actual.as_deref(), Some("WireRef"));
}

#[test]
fn descriptor_projection_and_nested_identity_diagnostics_sanitize_names() {
    let source = format!(
        r#"{{"irFormat":"codology.ir.minimal/2","descriptorFormat":"codology.ir.descriptor/1",
        "modules":[{{"identity":"m","version":"1.0.0","exports":[
          {{"kind":"ObjectType","identity":"i","version":"1.0.0"}}]}}],
        "objectTypes":[{{"identity":"i","version":"1.0.0","kind":"ObjectType",
          "owner":{{"identity":"m","version":"1.0.0"}},"keyType":"opaque","implements":[],"links":[],
          "fields":[{{"name":"f","required":true,"nullable":false,
            "type":{{"kind":"scalar","name":"{SECRET}"}}}}]}}],
        "values":[],"interfaces":[],"compositions":[]}}"#
    );
    let document = StructuralIrDocument::load_str(&source)
        .expect_err("unsupported scalar descriptor name must fail at the IR reader");
    assert_eq!(document.code, "invalid_descriptor");

    let definition = CodecDefinition {
        identity: "fixture.privacy".to_owned(),
        version: "1.0.0".to_owned(),
        fields: vec![CodecField {
            name: "x".to_owned(),
            field_type: CodecFieldType::Link(CodecLinkType {
                target: StructuralReference {
                    kind: StructuralKind::ObjectType,
                    identity: "replenishment.warehouse".to_owned(),
                    version: "1.0.0".to_owned(),
                },
                cardinality: Some(Cardinality::One),
                key_shape: None,
            }),
            required: Some(true),
            nullable: Some(false),
        }],
    };
    let reference = json!({
        "kind": "ObjectType",
        "identity": "replenishment.warehouse",
        "version": "1.0.0",
        "key": { NESTED: SECRET },
    });
    let error = decode_payload(&payload(reference), &definition)
        .expect_err("missing key shape must fail closed");
    assert_eq!(error.code, "unsupported_descriptor");
    assert_eq!(error.path, "/fields/x/key");
    assert_private(&error, "/fields/x/key", &[SECRET, NESTED]);

    let mut record = NativeRecord::new();
    record.insert(
        "x".to_owned(),
        FieldState::Value(NativeValue::Duration(Duration {
            micros: 1,
            unit: "microsecond",
        })),
    );
    let error = encode_payload(&record, &definition).expect_err("non-ref native must reject");
    assert_eq!(error.code, "invalid_value");
    assert_eq!(error.actual.as_deref(), Some("duration"));
    assert_private(&error, "/fields/x", &[]);

    let supported_doc = StructuralIrDocument::load_str(
        r#"{"irFormat":"codology.ir.minimal/2","descriptorFormat":"codology.ir.descriptor/1",
        "modules":[{"identity":"m","version":"1.0.0","exports":[
          {"kind":"ObjectType","identity":"i","version":"1.0.0"}]}],
        "objectTypes":[{"identity":"i","version":"1.0.0","kind":"ObjectType",
          "owner":{"identity":"m","version":"1.0.0"},"keyType":"opaque","implements":[],"links":[],
          "fields":[{"name":"f","required":true,"nullable":false,
            "type":{"kind":"scalar","name":"float"}}]}],
        "values":[],"interfaces":[],"compositions":[]}"#,
    )
    .expect("v1 legacy scalar document loads");
    let legacy = supported_doc.object_type("i", "1.0.0").unwrap();
    let error = codec_definition_from_structural(
        StructuralDefinitionRef::ObjectType(legacy),
        Some(&supported_doc),
        &BTreeMap::new(),
    )
    .expect_err("unsupported legacy scalar must fail in the codec projection");
    assert_eq!(error.code, "unsupported_descriptor");
    assert_eq!(error.path, "/fields/f");
    assert_eq!(error.actual.as_deref(), Some("string"));
    assert_private(&error, "/fields/f", &["float"]);
}
#[test]
fn canonical_bytes_preserve_literal_unicode_escape_spellings() {
    let lower = "\\u00af";
    let upper = "\\u00AF";
    let definition = CodecDefinition {
        identity: "fixture.privacy".to_owned(),
        version: "1.0.0".to_owned(),
        fields: vec![CodecField {
            name: "x".to_owned(),
            field_type: CodecFieldType::Collection(CodecCollectionType {
                kind: Some(CollectionKind::Set),
                element: Some(Box::new(CodecFieldType::Scalar(CodecScalarType::Str))),
            }),
            required: Some(true),
            nullable: Some(false),
        }],
    };
    let payload = json!({
        "wireFormat": WIRE_FORMAT,
        "identity": "fixture.privacy",
        "version": "1.0.0",
        "fields": { "x": [lower, upper] }
    })
    .to_string();
    let native = decode_payload_str(&payload, &definition)
        .expect("distinct literal escape spellings must not collide");
    let expected_items = vec![
        NativeValue::Str(upper.to_owned()),
        NativeValue::Str(lower.to_owned()),
    ];
    let Some(FieldState::Value(NativeValue::Collection { items, .. })) = native.get("x") else {
        panic!("expected decoded set");
    };
    assert_eq!(items, &expected_items);

    let encoded = encode_payload(&native, &definition).expect("set must re-encode");
    assert_eq!(encoded["fields"]["x"], json!([upper, lower]));
    let bytes = canonical_wire_bytes(&encoded);
    let reloaded: Value = serde_json::from_slice(&bytes).expect("canonical bytes are valid JSON");
    assert_eq!(reloaded, encoded);
    assert_eq!(decode_payload(&reloaded, &definition).unwrap(), native);

    for text in [lower, upper] {
        let single = canonical_wire_bytes(&json!(text));
        let decoded: Value = serde_json::from_slice(&single).expect("single value decodes");
        assert_eq!(decoded, Value::String(text.to_owned()));
    }
    assert_ne!(
        canonical_wire_bytes(&json!(lower)),
        canonical_wire_bytes(&json!(upper))
    );
    assert_eq!(
        String::from_utf8(canonical_wire_bytes(&json!({ "k": "\u{000b}" }))).unwrap(),
        "{\"k\":\"\\u000b\"}",
        "RFC 8785 control escapes use lowercase hex"
    );
}

#[test]
fn nested_collection_scalar_errors_keep_descended_json_pointer() {
    let definition = CodecDefinition {
        identity: "fixture.privacy".to_owned(),
        version: "1.0.0".to_owned(),
        fields: vec![CodecField {
            name: "lines".to_owned(),
            field_type: CodecFieldType::Collection(CodecCollectionType {
                kind: Some(CollectionKind::Sequence),
                element: Some(Box::new(CodecFieldType::Value(CodecValueType {
                    fields: vec![CodecField {
                        name: "amount".to_owned(),
                        field_type: CodecFieldType::Scalar(CodecScalarType::Decimal {
                            precision: 38,
                            scale: 2,
                        }),
                        required: Some(true),
                        nullable: Some(false),
                    }],
                }))),
            }),
            required: Some(true),
            nullable: Some(false),
        }],
    };
    let bad_wire = json!({
        "wireFormat": WIRE_FORMAT,
        "identity": "fixture.privacy",
        "version": "1.0.0",
        "fields": { "lines": [{ "amount": 12.5 }, { "amount": "3.00" }] }
    });
    let error = decode_payload(&bad_wire, &definition).expect_err("invalid nested scalar");
    assert_eq!(error.code, "invalid_collection_item");
    assert_eq!(error.path, "/fields/lines/0/amount");
    assert_eq!(error.actual.as_deref(), Some("number"));
    assert_private(&error, "/fields/lines/0/amount", &[]);

    let mut inner = NativeRecord::new();
    inner.insert(
        "amount".to_owned(),
        FieldState::Value(NativeValue::Bool(true)),
    );
    let mut record = NativeRecord::new();
    record.insert(
        "lines".to_owned(),
        FieldState::Value(NativeValue::Collection {
            kind: CollectionKind::Sequence,
            items: vec![NativeValue::Value(inner)],
        }),
    );
    let error = encode_payload(&record, &definition).expect_err("invalid nested native scalar");
    assert_eq!(error.code, "invalid_collection_item");
    assert_eq!(error.path, "/fields/lines/0/amount");
    assert_eq!(error.actual.as_deref(), Some("boolean"));
    assert_private(&error, "/fields/lines/0/amount", &[]);
}
