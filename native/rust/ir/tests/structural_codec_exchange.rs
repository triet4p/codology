use codology_ir::{
    canonical_wire_bytes, decode_payload_str, encode_payload, Cardinality, CodecCollectionType,
    CodecDefinition, CodecEnumType, CodecField, CodecFieldType, CodecKeyShape, CodecLinkType,
    CodecScalarType, CodecValueType, CollectionKind, Duration, ExactDate, ExactDecimal,
    ExactInstant, FieldState, Money, NativeKey, NativeRecord, NativeValue, StructuralIrDocument,
    StructuralIrError, StructuralKind, StructuralReference, WireRef, WIRE_FORMAT,
};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::env;
use std::fs;

const ROOT: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/../../..");
const ORACLE_PATH: &str = "tests/fixtures/cross-codec-exchange-vectors.json";
const EXCHANGE_DIR: &str = "tests/fixtures/exchange";

fn read_json(path: &str) -> Value {
    serde_json::from_str(&fs::read_to_string(path).expect("read fixture")).expect("parse fixture")
}

fn oracle() -> Value {
    read_json(&format!("{ROOT}/{ORACLE_PATH}"))
}

fn allowed_constraint_keys(name: &str) -> &'static [&'static str] {
    match name {
        "Decimal" | "decimal" => &["precision", "scale"],
        "Money" | "money" => &["currency", "minor_unit_scale"],
        _ => &[],
    }
}

fn scalar_type(name: &str, constraints: Option<&Value>) -> CodecScalarType {
    if let Some(raw) = constraints {
        let allowed = allowed_constraint_keys(name);
        for key in raw.as_object().expect("constraints object").keys() {
            assert!(
                allowed.contains(&key.as_str()),
                "harness erased foreign constraints for {name}: {key}"
            );
        }
    }
    match name {
        "String" | "str" => CodecScalarType::Str,
        "Boolean" | "bool" => CodecScalarType::Bool,
        "Int64" | "int64" => CodecScalarType::Int64,
        "Decimal" | "decimal" => CodecScalarType::Decimal {
            precision: constraints
                .and_then(|item| item["precision"].as_u64())
                .unwrap_or(38) as u8,
            scale: constraints
                .and_then(|item| item["scale"].as_u64())
                .unwrap_or(2) as u8,
        },
        "Money" | "money" => CodecScalarType::Money {
            currency: constraints
                .and_then(|item| item["currency"].as_str())
                .unwrap_or("USD")
                .to_owned(),
            minor_unit_scale: constraints
                .and_then(|item| item["minor_unit_scale"].as_u64())
                .unwrap_or(2) as u8,
        },
        "Date" | "date" => CodecScalarType::Date,
        "Instant" | "instant" => CodecScalarType::Instant,
        "Duration" | "duration" => CodecScalarType::Duration,
        other => panic!("unexpected scalar {other}"),
    }
}

fn key_shape(raw: &Value) -> CodecKeyShape {
    if let Some(name) = raw.as_str() {
        return CodecKeyShape::Scalar(scalar_type(name, None));
    }
    let members: Vec<(String, CodecScalarType)> = raw
        .as_object()
        .expect("composite key shape")
        .iter()
        .map(|(name, grammar)| {
            (
                name.clone(),
                scalar_type(grammar.as_str().expect("key grammar"), None),
            )
        })
        .collect();
    CodecKeyShape::Composite(members)
}

fn field_type(spec: &Value) -> CodecFieldType {
    let kind = spec["type"].as_str().expect("contract type");
    if !matches!(kind, "Enum" | "Value" | "Collection" | "Link") {
        return CodecFieldType::Scalar(scalar_type(kind, spec.get("constraints")));
    }
    match kind {
        "Enum" => {
            const ENUM_KEYS: [&str; 7] = [
                "type", "field", "name", "required", "nullable", "open", "members",
            ];
            for key in spec.as_object().expect("enum contract").keys() {
                assert!(
                    ENUM_KEYS.contains(&key.as_str()),
                    "harness erased foreign enum constraints: {key}"
                );
            }
            CodecFieldType::Enum(CodecEnumType {
                open: spec.get("open").and_then(Value::as_bool),
                members: spec.get("members").and_then(Value::as_array).map(|items| {
                    items
                        .iter()
                        .map(|item| item.as_str().unwrap().to_owned())
                        .collect()
                }),
            })
        }
        "Value" => CodecFieldType::Value(CodecValueType {
            fields: spec["valueFields"]
                .as_array()
                .unwrap()
                .iter()
                .map(field_from_contract)
                .collect(),
        }),
        "Collection" => CodecFieldType::Collection(CodecCollectionType {
            kind: Some(match spec["collectionKind"].as_str().unwrap() {
                "set" => CollectionKind::Set,
                "sequence" => CollectionKind::Sequence,
                other => panic!("unexpected collection kind {other}"),
            }),
            element: Some(Box::new(if spec["elementType"].is_string() {
                CodecFieldType::Scalar(scalar_type(spec["elementType"].as_str().unwrap(), None))
            } else {
                field_type(&spec["elementType"])
            })),
        }),
        "Link" => {
            let default_target = json!({
                "kind": "ObjectType",
                "identity": "replenishment.warehouse",
                "version": "1.0.0"
            });
            let target = spec.get("target").unwrap_or(&default_target);
            CodecFieldType::Link(CodecLinkType {
                target: StructuralReference {
                    kind: match target["kind"].as_str().unwrap() {
                        "ObjectType" => StructuralKind::ObjectType,
                        "Value" => StructuralKind::Value,
                        "Interface" => StructuralKind::Interface,
                        "Composition" => StructuralKind::Composition,
                        other => panic!("unexpected kind {other}"),
                    },
                    identity: target["identity"].as_str().unwrap().to_owned(),
                    version: target["version"].as_str().unwrap().to_owned(),
                },
                cardinality: Some(match spec["cardinality"].as_str().unwrap() {
                    "one" => Cardinality::One,
                    "many" => Cardinality::Many,
                    other => panic!("unexpected cardinality {other}"),
                }),
                key_shape: Some(key_shape(
                    target.get("key").unwrap_or(&json!({"name": "str"})),
                )),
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

fn definition(case: &Value, root: &Value) -> CodecDefinition {
    let contract = &case["contract"];
    let fields = if let Some(items) = contract.get("fields") {
        items
            .as_array()
            .unwrap()
            .iter()
            .map(field_from_contract)
            .collect()
    } else {
        vec![field_from_contract(contract)]
    };
    CodecDefinition {
        identity: root["definition"]["identity"].as_str().unwrap().to_owned(),
        version: root["definition"]["version"].as_str().unwrap().to_owned(),
        fields,
    }
}

fn native_scalar(ftype: &CodecScalarType, wire: &Value) -> NativeValue {
    match ftype {
        CodecScalarType::Str => NativeValue::Str(wire.as_str().unwrap().to_owned()),
        CodecScalarType::Bool => NativeValue::Bool(wire.as_bool().unwrap()),
        CodecScalarType::Int64 => NativeValue::Int64(wire.as_str().unwrap().parse().unwrap()),
        CodecScalarType::Decimal { .. } => {
            NativeValue::Decimal(ExactDecimal::parse(wire.as_str().unwrap()).unwrap())
        }
        CodecScalarType::Money { .. } => {
            let scale = wire["minor_unit_scale"]
                .as_str()
                .map(str::to_owned)
                .unwrap_or_else(|| wire["minor_unit_scale"].to_string());
            NativeValue::Money(Money {
                minor_units: wire["minor_units"].as_str().unwrap().parse().unwrap(),
                currency: wire["currency"].as_str().unwrap().to_owned(),
                minor_unit_scale: scale.parse().unwrap(),
            })
        }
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

fn native_ref(shape: Option<&CodecKeyShape>, wire: &Value) -> WireRef {
    let key = match shape.expect("key shape") {
        CodecKeyShape::Scalar(scalar) => {
            NativeKey::Scalar(Box::new(native_scalar(scalar, &wire["key"])))
        }
        CodecKeyShape::Composite(members) => {
            let mut map = BTreeMap::new();
            for (name, scalar) in members {
                map.insert(name.clone(), native_scalar(scalar, &wire["key"][name]));
            }
            NativeKey::Composite(map)
        }
    };
    WireRef {
        kind: match wire["kind"].as_str().unwrap() {
            "ObjectType" => StructuralKind::ObjectType,
            "Value" => StructuralKind::Value,
            "Interface" => StructuralKind::Interface,
            "Composition" => StructuralKind::Composition,
            other => panic!("unexpected kind {other}"),
        },
        identity: wire["identity"].as_str().unwrap().to_owned(),
        version: wire["version"].as_str().unwrap().to_owned(),
        key,
    }
}

fn native_value(ftype: &CodecFieldType, wire: &Value) -> NativeValue {
    match ftype {
        CodecFieldType::Scalar(scalar) => native_scalar(scalar, wire),
        CodecFieldType::Enum(_) => NativeValue::Enum(wire.as_str().unwrap().to_owned()),
        CodecFieldType::Value(value_type) => {
            let mut record = NativeRecord::new();
            for field in &value_type.fields {
                if let Some(item) = wire.get(&field.name) {
                    record.insert(
                        field.name.clone(),
                        if item.is_null() {
                            FieldState::Null
                        } else {
                            FieldState::Value(native_value(&field.field_type, item))
                        },
                    );
                }
            }
            NativeValue::Value(record)
        }
        CodecFieldType::Collection(collection) => {
            let element = collection.element.as_deref().unwrap();
            NativeValue::Collection {
                kind: collection.kind.unwrap(),
                items: wire
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|item| native_value(element, item))
                    .collect(),
            }
        }
        CodecFieldType::Link(link) if link.cardinality == Some(Cardinality::One) => {
            NativeValue::Ref(native_ref(link.key_shape.as_ref(), wire))
        }
        CodecFieldType::Link(link) => NativeValue::Collection {
            kind: CollectionKind::Set,
            items: wire
                .as_array()
                .unwrap()
                .iter()
                .map(|item| NativeValue::Ref(native_ref(link.key_shape.as_ref(), item)))
                .collect(),
        },
    }
}

fn native_record(definition: &CodecDefinition, wire: &Value) -> NativeRecord {
    let mut record = NativeRecord::new();
    for (name, value) in wire.as_object().unwrap() {
        let field = definition.fields.iter().find(|item| &item.name == name);
        let state = match field {
            None => FieldState::Value(NativeValue::Str(value.to_string())),
            Some(_) if value.is_null() => FieldState::Null,
            Some(field) => FieldState::Value(native_value(&field.field_type, value)),
        };
        record.insert(name.clone(), state);
    }
    record
}

fn native_tag(ftype: &CodecFieldType) -> String {
    match ftype {
        CodecFieldType::Scalar(scalar) => match scalar {
            CodecScalarType::Str => "str",
            CodecScalarType::Bool => "bool",
            CodecScalarType::Int64 => "int64",
            CodecScalarType::Decimal { .. } => "decimal",
            CodecScalarType::Money { .. } => "money",
            CodecScalarType::Date => "date",
            CodecScalarType::Instant => "instant",
            CodecScalarType::Duration => "duration",
        }
        .to_owned(),
        CodecFieldType::Enum(_) => "enum".to_owned(),
        CodecFieldType::Value(_) => "value".to_owned(),
        CodecFieldType::Link(link) => match link.cardinality {
            Some(Cardinality::One) => "WireRef".to_owned(),
            _ => "set<WireRef>".to_owned(),
        },
        CodecFieldType::Collection(collection) => {
            format!(
                "{}<{}>",
                collection.kind.unwrap().as_str(),
                native_tag(collection.element.as_deref().unwrap())
            )
        }
    }
}

fn assert_error(error: &StructuralIrError, expected: &Value) {
    assert_eq!(error.code, expected["code"].as_str().unwrap());
    assert_eq!(error.path, expected["path"].as_str().unwrap());
    assert!(error
        .actual
        .as_deref()
        .is_some_and(|actual| actual.len() <= 32));
}

fn strip_pointer(value: &mut Value, path: &str) {
    let tokens: Vec<&str> = path.trim_start_matches('/').split('/').collect();
    let mut cursor = value;
    for token in &tokens[..tokens.len() - 1] {
        cursor = match token.parse::<usize>() {
            Ok(index) => &mut cursor[index],
            Err(_) => &mut cursor[*token],
        };
    }
    let last = tokens[tokens.len() - 1];
    match last.parse::<usize>() {
        Ok(index) => {
            cursor.as_array_mut().unwrap().remove(index);
        }
        Err(_) => {
            cursor.as_object_mut().unwrap().remove(last);
        }
    }
}

fn check_descriptor_cases(root: &Value) -> usize {
    let mut checked = 0;
    for case in root["cases"].as_array().unwrap() {
        if case.get("readerKind").and_then(Value::as_str) != Some("descriptor") {
            continue;
        }
        let expected = &case["expected"];
        let expected_code = expected["byLanguage"]
            .get("rust")
            .and_then(Value::as_str)
            .unwrap_or_else(|| expected["code"].as_str().unwrap());
        let error = StructuralIrDocument::load_str(case["descriptorDocument"].as_str().unwrap())
            .expect_err("unknown constraint must fail closed");
        assert_eq!(error.code, expected_code, "{}", case["id"]);
        assert_eq!(
            error.path,
            expected["path"].as_str().unwrap(),
            "{}",
            case["id"]
        );
        assert!(
            error
                .actual
                .as_deref()
                .is_some_and(|actual| actual.len() <= 32),
            "{}",
            case["id"]
        );
        let mut baseline: Value =
            serde_json::from_str(case["descriptorDocument"].as_str().unwrap()).unwrap();
        strip_pointer(&mut baseline, expected["path"].as_str().unwrap());
        assert!(
            StructuralIrDocument::load_str(&serde_json::to_string(&baseline).unwrap()).is_ok(),
            "descriptor without the foreign key must be valid"
        );
        checked += 1;
    }
    checked
}

fn rust_documents(root: &Value) -> Vec<Value> {
    let mut documents = Vec::new();
    for case in root["cases"].as_array().unwrap() {
        let Some(native_wire) = case.get("native") else {
            continue;
        };
        let expected = &case["expected"];
        let def = definition(case, root);
        let native = native_record(&def, native_wire);
        if expected["decision"] == "reject" {
            let error =
                encode_payload(&native, &def).expect_err("native reject case must fail on write");
            assert_error(&error, expected);
            continue;
        }
        let encoded = encode_payload(&native, &def)
            .unwrap_or_else(|error| panic!("{} encode: {error}", case["id"]));
        assert_eq!(
            encoded["fields"], expected["reencodedFields"],
            "{}",
            case["id"]
        );
        let payload = serde_json::to_string(&encoded).unwrap();
        let parsed: Value = serde_json::from_str(&payload).unwrap();
        assert_eq!(
            canonical_wire_bytes(&parsed),
            canonical_wire_bytes(&encoded),
            "{} canonical decode identity",
            case["id"]
        );
        documents.push(json!({"caseId": case["id"], "payload": payload}));
    }
    documents
}

#[test]
fn rust_writer_matches_checked_in_exchange_documents() {
    let root = oracle();
    let documents = rust_documents(&root);
    let output = serde_json::to_string_pretty(&json!({"writer": "rust", "documents": documents}))
        .unwrap()
        + "\n";
    let path = format!("{ROOT}/{EXCHANGE_DIR}/rust.json");
    if env::var("CROSS_CODEC_REGENERATE").as_deref() == Ok("1") {
        fs::write(&path, output).unwrap();
        return;
    }
    assert_eq!(fs::read_to_string(&path).unwrap(), output);
}

fn check_documents(documents: &[Value], root: &Value, canonical_identity: bool) {
    let cases: BTreeMap<String, &Value> = root["cases"]
        .as_array()
        .unwrap()
        .iter()
        .map(|case| (case["id"].as_str().unwrap().to_owned(), case))
        .collect();
    for doc in documents {
        let case = cases[doc["caseId"].as_str().unwrap()];
        let expected = &case["expected"];
        let def = definition(case, root);
        let payload = doc["payload"].as_str().unwrap();
        if expected["decision"] == "reject" {
            let error =
                decode_payload_str(payload, &def).expect_err("wire reject case must fail on read");
            assert_error(&error, expected);
            continue;
        }
        let native = decode_payload_str(payload, &def)
            .unwrap_or_else(|error| panic!("{} decode: {error}", case["id"]));
        let encoded = encode_payload(&native, &def)
            .unwrap_or_else(|error| panic!("{} encode: {error}", case["id"]));
        assert_eq!(
            encoded["fields"], expected["reencodedFields"],
            "{}",
            case["id"]
        );
        for (name, tag) in expected["nativeKinds"].as_object().unwrap() {
            let field = def.fields.iter().find(|item| item.name == *name).unwrap();
            let state = &native[name];
            let expected_tag = tag.as_str().unwrap();
            if expected_tag == "missing" {
                assert!(state.is_missing(), "{} {name}", case["id"]);
            } else if expected_tag == "null" {
                assert!(state.is_null(), "{} {name}", case["id"]);
            } else {
                assert_eq!(
                    native_tag(&field.field_type),
                    expected_tag,
                    "{} {name}",
                    case["id"]
                );
            }
        }
        if canonical_identity {
            let incoming: Value = serde_json::from_str(payload).unwrap();
            assert_eq!(
                canonical_wire_bytes(&incoming),
                canonical_wire_bytes(&encoded),
                "{}",
                case["id"]
            );
        }
    }
}

#[test]
fn readers_decode_all_exchange_documents() {
    let root = oracle();
    for writer in ["python", "rust", "typescript"] {
        let fixture = read_json(&format!("{ROOT}/{EXCHANGE_DIR}/{writer}.json"));
        assert_eq!(fixture["writer"], writer);
        let documents = fixture["documents"].as_array().unwrap();
        assert!(!documents.is_empty());
        check_documents(documents, &root, true);
    }
    assert_eq!(check_descriptor_cases(&root), 3);
    assert_eq!(oracle()["profile"], WIRE_FORMAT);
}

#[test]
fn readers_decode_all_hand_written_oracle_documents() {
    let root = oracle();
    let documents = root["oracleDocuments"].as_array().unwrap();
    assert_eq!(documents.len(), 16);
    assert_eq!(check_descriptor_cases(&root), 3);
    check_documents(documents, &root, false);
}

#[test]
fn instant_set_symmetry_in_rust_both_directions() {
    let root = oracle();
    let read_case = root["cases"]
        .as_array()
        .unwrap()
        .iter()
        .find(|case| case["id"] == "instant.equivalent-set-duplicate-raw")
        .unwrap();
    let read_def = definition(read_case, &root);
    let read_error = decode_payload_str(read_case["rawWire"].as_str().unwrap(), &read_def)
        .expect_err("duplicate on read");
    assert_error(&read_error, &read_case["expected"]);
    assert_eq!(read_error.actual.as_deref(), Some("string"));

    let write_case = root["cases"]
        .as_array()
        .unwrap()
        .iter()
        .find(|case| case["id"] == "instant.equivalent-set-duplicate-write")
        .unwrap();
    let write_def = definition(write_case, &root);
    let native = native_record(&write_def, &write_case["native"]);
    let write_error = encode_payload(&native, &write_def).expect_err("duplicate on write");
    assert_error(&write_error, &write_case["expected"]);
    assert_eq!(write_error.actual.as_deref(), Some("instant"));
}

#[test]
fn per_scalar_foreign_constraints_are_guarded_and_readers_fail_closed() {
    let root = oracle();
    // Harness guards: known keys on the wrong scalar must never be silently erased.
    assert!(std::panic::catch_unwind(|| {
        scalar_type(
            "Decimal",
            Some(&json!({"precision": 10, "scale": 2, "currency": "SECRET_PROBE"})),
        )
    })
    .is_err());
    assert!(std::panic::catch_unwind(|| {
        scalar_type(
            "Money",
            Some(&json!({"currency": "USD", "minor_unit_scale": 2, "precision": 4})),
        )
    })
    .is_err());
    assert!(std::panic::catch_unwind(|| scalar_type("Int64", Some(&json!({"min": 0})))).is_err());
    assert!(std::panic::catch_unwind(|| {
        field_type(
            &json!({"type": "Enum", "open": false, "members": ["ready"], "format": "SECRET_PROBE"}),
        )
    })
    .is_err());

    let doc_text = root["cases"]
        .as_array()
        .unwrap()
        .iter()
        .find(|case| case["id"] == "descriptor.unknown-decimal-currency-constraint")
        .unwrap()["descriptorDocument"]
        .as_str()
        .unwrap();
    let mut baseline: Value = serde_json::from_str(doc_text).unwrap();
    baseline["objectTypes"][0]["fields"][0]["type"]["constraints"]
        .as_object_mut()
        .unwrap()
        .remove("currency");
    baseline["objectTypes"][0]["fields"][1] = json!({
        "name": "price",
        "type": {"kind": "scalar", "name": "money", "constraints": {"currency": "USD", "minor_unit_scale": 2}},
        "required": true,
        "nullable": false
    });
    let fields = baseline["objectTypes"][0]["fields"].as_array_mut().unwrap();
    fields.push(json!({"name": "count", "type": {"kind": "scalar", "name": "int64"}, "required": true, "nullable": false}));
    fields.push(json!({"name": "status", "type": {"kind": "enum", "open": false, "members": ["ready", "done"]}, "required": true, "nullable": false}));
    assert!(StructuralIrDocument::load_str(&serde_json::to_string(&baseline).unwrap()).is_ok());

    let probes: [(&str, usize, Value, &str, &str); 4] = [
        (
            "Decimal",
            0,
            json!({"precision": 10, "scale": 2, "currency": "SECRET_PROBE"}),
            "invalid_descriptor",
            "/objectTypes/0/fields/0/type/constraints/currency",
        ),
        (
            "Money",
            1,
            json!({"currency": "USD", "minor_unit_scale": 2, "precision": 4}),
            "invalid_descriptor",
            "/objectTypes/0/fields/1/type/constraints/precision",
        ),
        (
            "Int64",
            2,
            json!({"min": 0}),
            "invalid_descriptor",
            "/objectTypes/0/fields/2/type/constraints",
        ),
        (
            "Enum",
            3,
            json!({"format": "SECRET_PROBE"}),
            "invalid_document",
            "/objectTypes/0/fields/3/type/format",
        ),
    ];
    for (name, index, foreign, expected_code, expected_path) in probes {
        let mut doc = baseline.clone();
        let field = &mut doc["objectTypes"][0]["fields"][index];
        if name == "Enum" {
            field["type"]
                .as_object_mut()
                .unwrap()
                .insert("format".to_owned(), foreign["format"].clone());
        } else if name == "Int64" {
            field["type"]
                .as_object_mut()
                .unwrap()
                .insert("constraints".to_owned(), foreign);
        } else {
            for (key, value) in foreign.as_object().unwrap() {
                field["type"]["constraints"]
                    .as_object_mut()
                    .unwrap()
                    .insert(key.clone(), value.clone());
            }
        }
        let source = serde_json::to_string(&doc).unwrap();
        let error = StructuralIrDocument::load_str(&source)
            .expect_err("foreign constraint must fail closed");
        assert_eq!(error.code, expected_code, "{name}");
        assert_eq!(error.path, expected_path, "{name}");
        assert!(
            !source.contains("SECRET_PROBE") || !format!("{error}").contains("SECRET_PROBE"),
            "{name}"
        );
    }
}

#[test]
fn nested_foreign_constraints_are_guarded_and_rust_descriptor_probe_is_value_free() {
    let root = oracle();
    let secret = "PROBE_SECRET_714";
    let foreign = json!({"precision": 10, "scale": 2, "currency": secret});
    let contracts = [
        json!({"fields": [{"field": "amounts", "type": "Collection", "collectionKind": "set", "elementType": {"type": "Decimal", "constraints": foreign}}]}),
        json!({"fields": [{"field": "detail", "type": "Value", "valueFields": [{"field": "amount", "type": "Decimal", "constraints": foreign}]}]}),
        json!({"fields": [{"field": "amount", "type": "Decimal", "constraints": foreign}]}),
    ];
    for contract in contracts {
        let case = json!({"contract": contract});
        let caught = std::panic::catch_unwind(|| definition(&case, &root));
        assert!(
            caught.is_err(),
            "nested foreign constraint must be rejected"
        );
    }

    let baseline_doc = root["cases"]
        .as_array()
        .unwrap()
        .iter()
        .find(|case| case["id"] == "descriptor.unknown-decimal-currency-constraint")
        .unwrap()["descriptorDocument"]
        .as_str()
        .unwrap();
    let mut doc: Value = serde_json::from_str(baseline_doc).unwrap();
    doc["objectTypes"][0]["fields"][0]["type"]["constraints"]
        .as_object_mut()
        .unwrap()
        .remove("currency");
    assert!(StructuralIrDocument::load_str(&serde_json::to_string(&doc).unwrap()).is_ok());
    doc["objectTypes"][0]["fields"][0]["type"] =
        json!({"kind": "scalar", "name": "int64", "constraints": {"foreign": secret}});
    let source = serde_json::to_string(&doc).unwrap();
    let error =
        StructuralIrDocument::load_str(&source).expect_err("foreign constraint must fail closed");
    assert_eq!(error.code, "invalid_descriptor");
    assert_eq!(error.path, "/objectTypes/0/fields/0/type/constraints");
    assert!(!format!("{error}").contains(secret));
    assert!(!error.actual.unwrap_or_default().contains(secret));
}

#[test]
fn canonical_wire_preserves_escape_variants_and_uses_lowercase_control_hex() {
    let lower = serde_json::Value::String("\\u00af".to_owned());
    let upper = serde_json::Value::String("\\u00AF".to_owned());
    assert_eq!(canonical_wire_bytes(&lower), b"\"\\\\u00af\"");
    assert_eq!(canonical_wire_bytes(&upper), b"\"\\\\u00AF\"");
    assert_ne!(canonical_wire_bytes(&lower), canonical_wire_bytes(&upper));
    assert_eq!(
        canonical_wire_bytes(&serde_json::Value::String("\u{0001}\u{000b}".to_owned())),
        b"\"\\u0001\\u000b\""
    );
}
