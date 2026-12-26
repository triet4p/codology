use super::{decode, decode_str, encode, encode_str, SeedRef, SeedValue, WireError};
use codology_ir::IrDocument;
use serde_json::{json, Value};
use std::collections::BTreeMap;

const IR: &str = include_str!("../../../../conformance/corpus-a/ir/replenishment.ir.json");
const VALID: &str = include_str!("../../../../conformance/corpus-a/payloads/valid-product.json");
const BOUNDS: &str =
    include_str!("../../../../conformance/corpus-a/payloads/valid-product-bounds.json");

fn document() -> IrDocument {
    IrDocument::load_str(IR).expect("corpus IR should load")
}

fn payload(text: &str) -> Value {
    serde_json::from_str(text).expect("corpus payload should parse")
}

fn key(name: &str) -> BTreeMap<String, SeedValue> {
    [("name".to_owned(), SeedValue::Text(name.to_owned()))]
        .into_iter()
        .collect()
}

fn set_field(payload: &mut Value, name: &str, value: Value) {
    payload["fields"][name] = value;
}

#[test]
fn corpus_valid_product_decodes_expected_values_and_round_trips() {
    let doc = document();
    let wire = payload(VALID);
    let record = decode(&doc, &wire).expect("valid corpus seed should decode");
    assert_eq!(record.identity, "replenishment.product");
    assert_eq!(record.version, "1.0.0");
    assert_eq!(record.values["name"], SeedValue::Text("Atlas".to_owned()));
    assert_eq!(
        record.values["on_hand"],
        SeedValue::Int(9_007_199_254_740_993)
    );
    assert_eq!(record.values["reserved_stock"], SeedValue::Int(3));
    assert_eq!(record.values["target_stock"], SeedValue::Int(10));
    assert_eq!(
        record.values["warehouse"],
        SeedValue::Ref(SeedRef {
            kind: "ObjectType".to_owned(),
            identity: "replenishment.warehouse".to_owned(),
            version: "1.0.0".to_owned(),
            key: key("WH-01"),
        })
    );
    assert_eq!(
        record.values["supplier"],
        SeedValue::Ref(SeedRef {
            kind: "ObjectType".to_owned(),
            identity: "replenishment.supplier".to_owned(),
            version: "1.0.0".to_owned(),
            key: key("SU-01"),
        })
    );
    assert_eq!(encode(&doc, &record).unwrap(), wire);
}

#[test]
fn corpus_bounds_preserve_i64_min_and_integer_precision() {
    let doc = document();
    let wire = payload(BOUNDS);
    let record = decode(&doc, &wire).expect("boundary corpus seed should decode");
    assert_eq!(record.values["on_hand"], SeedValue::Int(i64::MIN));
    assert_eq!(record.values["reserved_stock"], SeedValue::Int(0));
    assert_eq!(
        record.values["target_stock"],
        SeedValue::Int(9_007_199_254_740_993)
    );
    assert_eq!(encode(&doc, &record).unwrap(), wire);
}

#[test]
fn corpus_error_payloads_match_expected_variants() {
    let doc = document();
    let cases = [
        (
            include_str!("../../../../conformance/corpus-a/payloads/error-wrong-kind-ref.json"),
            "fields.warehouse",
            0,
        ),
        (
            include_str!("../../../../conformance/corpus-a/payloads/error-wrong-version-ref.json"),
            "fields.supplier",
            0,
        ),
        (
            include_str!("../../../../conformance/corpus-a/payloads/error-overflow.json"),
            "fields.on_hand",
            1,
        ),
        (
            include_str!("../../../../conformance/corpus-a/payloads/error-missing-link.json"),
            "fields.supplier",
            2,
        ),
    ];
    for (text, expected_path, kind) in cases {
        let error = decode(&doc, &payload(text)).expect_err("corpus error should be rejected");
        assert_eq!(error.path(), expected_path);
        assert!(matches!(
            (kind, error),
            (0, WireError::RefMismatch { .. })
                | (1, WireError::BadInt64 { .. })
                | (2, WireError::MissingRequired { .. })
        ));
    }
}

#[test]
fn inline_negative_values_follow_wire_error_classes() {
    let doc = document();
    for value in [json!(12), json!(true)] {
        let mut wire = payload(VALID);
        set_field(&mut wire, "on_hand", value);
        assert!(matches!(
            decode(&doc, &wire),
            Err(WireError::BadInt64 { .. })
        ));
    }
    for value in ["-0", "01", "9223372036854775808"] {
        let mut wire = payload(VALID);
        set_field(&mut wire, "on_hand", json!(value));
        assert!(matches!(
            decode(&doc, &wire),
            Err(WireError::BadInt64 { .. })
        ));
    }

    let mut wire = payload(VALID);
    set_field(&mut wire, "target_stock", Value::Null);
    assert!(matches!(
        decode(&doc, &wire),
        Err(WireError::NullNotAllowed { .. })
    ));

    let mut wire = payload(VALID);
    wire["fields"]["unknown"] = json!("value");
    assert!(matches!(
        decode(&doc, &wire),
        Err(WireError::UnknownField { .. })
    ));

    let mut wire = payload(VALID);
    wire["wireFormat"] = json!("codology.ir.minimal/1");
    assert!(matches!(
        decode(&doc, &wire),
        Err(WireError::UnsupportedWireFormat { .. })
    ));

    let mut wire = payload(VALID);
    set_field(&mut wire, "name", json!(123));
    assert!(matches!(
        decode(&doc, &wire),
        Err(WireError::WrongValueType { .. })
    ));
}

#[test]
fn nullable_scalars_and_string_api_round_trip() {
    let mut doc = document();
    let product = doc
        .object_types
        .iter_mut()
        .find(|item| item.identity == "replenishment.product")
        .unwrap();
    let name = product
        .fields
        .iter_mut()
        .find(|field| field.name == "name")
        .unwrap();
    name.required = Some(false);
    name.nullable = Some(true);

    let mut wire = payload(VALID);
    set_field(&mut wire, "name", Value::Null);
    let record = decode(&doc, &wire).unwrap();
    assert_eq!(record.values["name"], SeedValue::Null);
    assert_eq!(encode(&doc, &record).unwrap(), wire);
    assert_eq!(decode_str(&doc, &wire.to_string()).unwrap(), record);
    assert_eq!(
        serde_json::from_str::<Value>(&encode_str(&doc, &record).unwrap()).unwrap(),
        wire
    );
}

#[test]
fn missing_required_and_bad_reference_keys_are_rejected() {
    let doc = document();
    let mut wire = payload(VALID);
    wire["fields"].as_object_mut().unwrap().remove("supplier");
    assert!(matches!(
        decode(&doc, &wire),
        Err(WireError::MissingRequired { .. })
    ));

    let mut wire = payload(VALID);
    wire["fields"]["warehouse"]["key"] = json!({"unknown": "WH-01"});
    let error = decode(&doc, &wire).unwrap_err();
    assert!(matches!(error, WireError::BadRefKey { .. }));
    assert_eq!(error.path(), "fields.warehouse.key.unknown");

    wire = payload(VALID);
    wire["fields"]["warehouse"]["key"] = json!({});
    let error = decode(&doc, &wire).unwrap_err();
    assert!(matches!(error, WireError::BadRefKey { .. }));
    assert_eq!(error.path(), "fields.warehouse.key.name");
}

#[test]
fn reference_key_scalar_errors_follow_declared_type() {
    let doc = document();
    let mut wire = payload(VALID);
    let mut record = decode(&doc, &wire).unwrap();
    let SeedValue::Ref(reference) = record.values.get_mut("warehouse").unwrap() else {
        panic!("warehouse should decode as a reference");
    };
    reference.key.insert(
        "name".to_owned(),
        SeedValue::Ref(SeedRef {
            kind: "ObjectType".to_owned(),
            identity: "replenishment.supplier".to_owned(),
            version: "1.0.0".to_owned(),
            key: key("SU-01"),
        }),
    );
    assert!(matches!(
        encode(&doc, &record),
        Err(WireError::WrongValueType { .. })
    ));

    wire["fields"]["warehouse"]["key"] = json!({"name": {"identity": "x"}});
    let error = decode(&doc, &wire).unwrap_err();
    assert!(matches!(error, WireError::WrongValueType { .. }));
    assert_eq!(error.path(), "fields.warehouse.key.name");

    wire["fields"]["warehouse"]["key"] = json!({"name": null});
    assert!(matches!(
        decode(&doc, &wire),
        Err(WireError::NullNotAllowed { .. })
    ));

    let mut int_key_doc = document();
    let warehouse = int_key_doc
        .object_types
        .iter_mut()
        .find(|item| item.identity == "replenishment.warehouse")
        .unwrap();
    warehouse
        .fields
        .iter_mut()
        .find(|field| field.name == "name")
        .unwrap()
        .logical_type = "int".to_owned();
    wire = payload(VALID);
    wire["fields"]["warehouse"]["key"] = json!({"name": []});
    assert!(matches!(
        decode(&int_key_doc, &wire),
        Err(WireError::BadInt64 { .. })
    ));
}
