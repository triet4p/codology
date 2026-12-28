use codology_ir::{
    validate_scalar_payload, DescriptorFormat, StructuralFieldType, StructuralIrDocument,
};
use serde_json::{json, Value};

const FIXTURE: &str = include_str!("../../../../tests/fixtures/structural-ir-v2-descriptor.json");

fn document_value() -> Value {
    serde_json::from_str(FIXTURE).expect("shared descriptor fixture is valid JSON")
}

fn assert_descriptor_error(value: &Value, path: &str) {
    let error = StructuralIrDocument::load_str(&value.to_string())
        .expect_err("incomplete descriptor metadata must be rejected");
    assert_eq!(error.code, "invalid_descriptor", "{error}");
    assert_eq!(error.path, path, "{error}");
}

#[test]
fn reads_v2_scalar_and_enum_metadata_without_changing_legacy_scalar_types() {
    let document = StructuralIrDocument::load_str(FIXTURE).expect("descriptor v2 is valid");
    assert_eq!(document.descriptor_format(), DescriptorFormat::V2);
    let record = document
        .object_type("descriptor.record", "1.0.0")
        .expect("fixture record exists");
    let field = |name: &str| {
        record
            .fields
            .iter()
            .find(|field| field.name == name)
            .expect("fixture field exists")
    };
    assert_eq!(field("amount").required, Some(true));
    assert_eq!(field("amount").nullable, Some(false));
    assert_eq!(field("amount").unit.as_deref(), Some("USD"));
    assert_eq!(
        field("amount").field_type,
        StructuralFieldType::Decimal {
            precision: 10,
            scale: 2
        }
    );
    assert_eq!(
        field("money").field_type,
        StructuralFieldType::Money {
            currency: "USD".to_owned(),
            minor_unit_scale: 2
        }
    );
    assert_eq!(
        field("status").field_type,
        StructuralFieldType::Enum {
            open: false,
            members: vec!["ready".to_owned(), "done".to_owned()]
        }
    );
    assert_eq!(field("elapsed").unit.as_deref(), Some("microsecond"));
}

#[test]
fn missing_v2_metadata_is_ir_invalid_at_its_pointer() {
    let mut missing_format = document_value();
    missing_format
        .as_object_mut()
        .expect("root object")
        .remove("descriptorFormat");
    assert_descriptor_error(&missing_format, "/descriptorFormat");

    let mut missing_scale = document_value();
    missing_scale["objectTypes"][0]["fields"][0]["type"]["constraints"]
        .as_object_mut()
        .expect("constraints object")
        .remove("scale");
    assert_descriptor_error(
        &missing_scale,
        "/objectTypes/0/fields/0/type/constraints/scale",
    );

    let mut missing_presence = document_value();
    missing_presence["objectTypes"][0]["fields"][0]
        .as_object_mut()
        .expect("field object")
        .remove("required");
    assert_descriptor_error(&missing_presence, "/objectTypes/0/fields/0/required");

    let mut missing_unit = document_value();
    missing_unit["objectTypes"][0]["fields"][5]
        .as_object_mut()
        .expect("Duration field object")
        .remove("unit");
    assert_descriptor_error(&missing_unit, "/objectTypes/0/fields/5/unit");

    let mut missing_enum_policy = document_value();
    missing_enum_policy["objectTypes"][0]["fields"][6]["type"]
        .as_object_mut()
        .expect("enum descriptor")
        .remove("open");
    assert_descriptor_error(&missing_enum_policy, "/objectTypes/0/fields/6/type/open");
}

#[test]
fn valid_descriptor_payload_violations_are_payload_invalid() {
    let document = StructuralIrDocument::load_str(FIXTURE).expect("descriptor v2 is valid");
    let record = document
        .object_type("descriptor.record", "1.0.0")
        .expect("fixture record exists");
    let amount = record
        .fields
        .iter()
        .find(|field| field.name == "amount")
        .expect("amount field exists");
    validate_scalar_payload(&amount.field_type, &json!("12.30"), "/fields/amount")
        .expect("exact declared scale is accepted");
    let error = validate_scalar_payload(&amount.field_type, &json!("12.3"), "/fields/amount")
        .expect_err("wrong Decimal scale is rejected");
    assert_eq!(error.code, "payload_invalid");
    assert_eq!(error.path, "/fields/amount");

    let status = record
        .fields
        .iter()
        .find(|field| field.name == "status")
        .expect("status field exists");
    let error = validate_scalar_payload(&status.field_type, &json!("legacy"), "/fields/status")
        .expect_err("unknown closed enum member is rejected");
    assert_eq!(error.code, "payload_invalid");
    assert_eq!(error.path, "/fields/status");
}

fn attach_interface(value: &mut Value, fields: Vec<Value>) {
    value["modules"][0]["exports"]
        .as_array_mut()
        .expect("exports array")
        .push(json!({
            "kind": "Interface",
            "identity": "descriptor.contract",
            "version": "1.0.0"
        }));
    value["objectTypes"][0]["implements"]
        .as_array_mut()
        .expect("implements array")
        .push(json!({
            "identity": "descriptor.contract",
            "version": "1.0.0"
        }));
    value["interfaces"]
        .as_array_mut()
        .expect("interfaces array")
        .push(json!({
            "identity": "descriptor.contract",
            "version": "1.0.0",
            "kind": "Interface",
            "owner": {
                "identity": "descriptor.example",
                "version": "1.0.0"
            },
            "fields": fields
        }));
}

fn assert_graph_error(value: &Value, path: &str) {
    let error = StructuralIrDocument::load_str(&value.to_string())
        .expect_err("incompatible interface field must be rejected");
    assert_eq!(error.code, "invalid_document", "{error}");
    assert_eq!(error.path, path, "{error}");
}

#[test]
fn interface_conformance_compares_scalar_constraints_and_enum_member_sets() {
    let mut decimal_mismatch = document_value();
    attach_interface(
        &mut decimal_mismatch,
        vec![json!({
            "name": "amount",
            "type": {
                "kind": "scalar",
                "name": "decimal",
                "constraints": { "precision": 10, "scale": 3 }
            },
            "required": true,
            "nullable": false,
            "unit": "USD"
        })],
    );
    assert_graph_error(&decimal_mismatch, "/objectTypes/0/fields/0");

    let mut money_mismatch = document_value();
    attach_interface(
        &mut money_mismatch,
        vec![json!({
            "name": "money",
            "type": {
                "kind": "scalar",
                "name": "money",
                "constraints": { "currency": "EUR", "minor_unit_scale": 2 }
            },
            "required": false,
            "nullable": true
        })],
    );
    assert_graph_error(&money_mismatch, "/objectTypes/0/fields/2");

    let mut reordered_enum = document_value();
    attach_interface(
        &mut reordered_enum,
        vec![json!({
            "name": "status",
            "type": { "kind": "enum", "open": false, "members": ["done", "ready"] },
            "required": true,
            "nullable": false
        })],
    );
    StructuralIrDocument::load_str(&reordered_enum.to_string())
        .expect("enum member order is not semantic");
}

#[test]
fn inline_duration_requires_exact_microsecond_unit() {
    for unit in [None, Some("millisecond")] {
        let mut value = document_value();
        let duration = if let Some(unit) = unit {
            json!({
                "name": "package",
                "type": {
                    "kind": "inlineValue",
                    "fields": [{
                        "name": "elapsed",
                        "type": { "kind": "scalar", "name": "duration" },
                        "required": true,
                        "nullable": false,
                        "unit": unit
                    }]
                },
                "required": true,
                "nullable": false
            })
        } else {
            json!({
                "name": "package",
                "type": {
                    "kind": "inlineValue",
                    "fields": [{
                        "name": "elapsed",
                        "type": { "kind": "scalar", "name": "duration" },
                        "required": true,
                        "nullable": false
                    }]
                },
                "required": true,
                "nullable": false
            })
        };
        value["objectTypes"][0]["fields"]
            .as_array_mut()
            .expect("record fields")
            .push(duration);
        assert_descriptor_error(&value, "/objectTypes/0/fields/8/type/fields/0/unit");
    }
}

const SECRET_PRECISION: &str = "SECRET-PRECISION-OBJ";
const SECRET_CURRENCY: &str = "SECRET-CUR";
const SECRET_FORMAT: &str = "SECRET-FORMAT-999";
const SECRET_NESTED_OBJECT: &str = "SECRET-NESTED-OBJ";
const SECRET_NESTED_ARRAY: &str = "SECRET-NESTED-ARR";

fn assert_value_free(error: &codology_ir::StructuralIrError, code: &str, path: &str, actual: &str) {
    assert_eq!(error.code, code, "{error}");
    assert_eq!(error.path, path, "{error}");
    assert_eq!(error.actual.as_deref(), Some(actual), "{error}");
    let rendered = format!("{error}");
    for secret in [
        SECRET_PRECISION,
        SECRET_CURRENCY,
        SECRET_FORMAT,
        SECRET_NESTED_OBJECT,
        SECRET_NESTED_ARRAY,
        "7391",
    ] {
        assert!(!rendered.contains(secret), "leaked {secret}: {error}");
        assert!(!error.message.contains(secret), "message leaked {secret}");
    }
}

#[test]
fn descriptor_constraint_errors_never_embed_rejected_values() {
    let precision_path = "/objectTypes/0/fields/0/type/constraints/precision";
    for (rejected, actual) in [
        (
            json!({"note": SECRET_PRECISION, "nested": {"pin": "7391"}}),
            "object",
        ),
        (json!("ZQ7"), "string"),
    ] {
        let mut value = document_value();
        value["objectTypes"][0]["fields"][0]["type"]["constraints"]["precision"] = rejected;
        let error = StructuralIrDocument::load_str(&value.to_string())
            .expect_err("malformed Decimal precision must be rejected");
        assert_value_free(&error, "invalid_descriptor", precision_path, actual);
    }

    let currency_path = "/objectTypes/0/fields/2/type/constraints/currency";
    let mut invalid_string = document_value();
    invalid_string["objectTypes"][0]["fields"][2]["type"]["constraints"]["currency"] =
        json!(SECRET_CURRENCY);
    let error = StructuralIrDocument::load_str(&invalid_string.to_string())
        .expect_err("invalid Money currency string must be rejected");
    assert_value_free(&error, "invalid_descriptor", currency_path, "string");

    let mut invalid_dict = document_value();
    invalid_dict["objectTypes"][0]["fields"][2]["type"]["constraints"]["currency"] =
        json!({"note": SECRET_CURRENCY});
    let error = StructuralIrDocument::load_str(&invalid_dict.to_string())
        .expect_err("non-string Money currency must be rejected");
    assert_value_free(&error, "invalid_descriptor", currency_path, "non-string");
}

#[test]
fn descriptor_format_errors_never_embed_untrusted_values() {
    for (rejected, code, actual) in [
        (
            json!(SECRET_FORMAT),
            "unsupported_descriptor_format",
            "string",
        ),
        (
            json!({"note": SECRET_NESTED_OBJECT}),
            "invalid_descriptor",
            "object",
        ),
        (json!([SECRET_NESTED_ARRAY]), "invalid_descriptor", "array"),
    ] {
        let mut value = document_value();
        value["descriptorFormat"] = rejected;
        let error = StructuralIrDocument::load_str(&value.to_string())
            .expect_err("malformed descriptorFormat must be rejected");
        assert_value_free(&error, code, "/descriptorFormat", actual);
    }
}

#[test]
fn root_json_scanner_diagnostics_never_embed_input_values() {
    const SECRET_DUP: &str = "SECRET_DUP_438";
    const SECRET_STRING: &str = "SECRET_STRING_438";
    let prefix = FIXTURE.strip_suffix('}').expect("fixture root close");

    let duplicated = format!("{prefix},\"{SECRET_DUP}\":1,\"{SECRET_DUP}\":2}}");
    let error = StructuralIrDocument::load_str(&duplicated)
        .expect_err("duplicate JSON property must be rejected");
    assert_eq!(error.code, "invalid_json", "{error}");
    assert_eq!(error.path, format!("/{SECRET_DUP}"), "{error}");
    assert_eq!(error.actual.as_deref(), Some("string"), "{error}");
    assert!(!error.message.contains(SECRET_DUP), "{error}");
    let display_prefix = format!("invalid_json at JSON Pointer {:?}: ", error.path);
    let without_path = format!("{error}")
        .strip_prefix(&display_prefix)
        .expect("Display prefix")
        .to_owned();
    assert!(!without_path.contains(SECRET_DUP), "leaked: {error}");

    let bad_escape = format!("{prefix},\"token\":\"{SECRET_STRING}\\q\"}}");
    let error = StructuralIrDocument::load_str(&bad_escape)
        .expect_err("invalid JSON string token must be rejected");
    assert_eq!(error.code, "invalid_json", "{error}");
    assert_eq!(error.path, "/token", "{error}");
    assert!(!format!("{error}").contains(SECRET_STRING), "{error}");
    assert!(!error.message.contains(SECRET_STRING), "{error}");
}
