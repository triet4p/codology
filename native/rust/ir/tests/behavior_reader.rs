use codology_ir::{
    ActionDefinition, ApprovalDefinition, ApprovalField, ApprovalLiteralValue, ApprovalOperand,
    ApprovalPredicate, BehaviorIrDocument, BehaviorKind, BehaviorReference, BehaviorTypeDescriptor,
    EffectDefinition, FunctionDefinition, StructuralFieldType, StructuralIrDocument, StructuralKey,
    StructuralReference,
};
use serde_json::{json, Value};

const FIXTURE: &str = include_str!("../../../../tests/fixtures/behavior-ir-reader.json");
const NUMERIC_FIXTURE: &str =
    include_str!("../../../../tests/fixtures/behavior-ir-approval-jcs-numbers.json");
const EXTENSION: &str = "org.codology.behavior/1";

fn ref_wire(reference: &StructuralReference) -> Value {
    json!({
        "kind": reference.kind.as_str(),
        "identity": reference.identity,
        "version": reference.version,
    })
}

fn behavior_ref_wire(reference: &BehaviorReference) -> Value {
    json!({
        "kind": reference.kind.as_str(),
        "identity": reference.identity,
        "version": reference.version,
    })
}

fn owner_wire(owner: &StructuralKey) -> Value {
    json!({"identity": owner.identity, "version": owner.version})
}

fn descriptor_wire(descriptor: &BehaviorTypeDescriptor) -> Value {
    match descriptor {
        BehaviorTypeDescriptor::Scalar(name) => json!({"kind": "scalar", "name": name.as_str()}),
        BehaviorTypeDescriptor::Reference { kind, target } => json!({
            "kind": kind.as_str(),
            "target": ref_wire(target),
        }),
    }
}

fn function_wire(function: &FunctionDefinition) -> Value {
    json!({
        "identity": function.identity,
        "version": function.version,
        "kind": "Function",
        "owner": owner_wire(&function.owner),
        "params": function.params.iter().map(|param| json!({
            "name": param.name,
            "type": descriptor_wire(&param.type_descriptor),
        })).collect::<Vec<_>>(),
        "result": descriptor_wire(&function.result),
        "reads": function.reads.iter().map(ref_wire).collect::<Vec<_>>(),
        "calls": function.calls.iter().map(behavior_ref_wire).collect::<Vec<_>>(),
        "permission": function.permission,
        "dependency": function.dependency.as_ref().map(ref_wire),
    })
}

fn action_wire(action: &ActionDefinition) -> Value {
    json!({
        "identity": action.identity,
        "version": action.version,
        "kind": "Action",
        "owner": owner_wire(&action.owner),
        "params": action.params.iter().map(|param| json!({
            "name": param.name,
            "type": descriptor_wire(&param.type_descriptor),
        })).collect::<Vec<_>>(),
        "reads": action.reads.iter().map(ref_wire).collect::<Vec<_>>(),
        "writes": action.writes.iter().map(ref_wire).collect::<Vec<_>>(),
        "calls": action.calls.iter().map(behavior_ref_wire).collect::<Vec<_>>(),
        "permission": action.permission,
        "commitRequirement": action.commit_requirement.map(|value| value.as_str()),
        "approval": action.approval.as_ref().map(approval_wire),
        "effects": action.effects.iter().map(behavior_ref_wire).collect::<Vec<_>>(),
    })
}

fn effect_wire(effect: &EffectDefinition) -> Value {
    json!({
        "identity": effect.identity,
        "version": effect.version,
        "kind": "Effect",
        "owner": owner_wire(&effect.owner),
        "payload": ref_wire(&effect.payload),
        "dedupKey": effect.dedup_key,
    })
}

fn approval_wire(approval: &ApprovalDefinition) -> Value {
    json!({
        "role": approval.role,
        "selfApproval": approval.self_approval,
        "when": predicate_wire(&approval.when),
    })
}

fn predicate_wire(predicate: &ApprovalPredicate) -> Value {
    match predicate {
        ApprovalPredicate::Compare(comparison) => json!({
            "op": "compare",
            "operator": comparison.operator.as_str(),
            "left": field_wire(&comparison.left),
            "right": match &comparison.right {
                ApprovalOperand::Field(field) => field_wire(field),
                ApprovalOperand::Literal(literal) => json!({
                    "kind": "literal",
                    "type": {"kind": "scalar", "name": literal.scalar_type.as_str()},
                    "value": match &literal.value {
                        ApprovalLiteralValue::Bool(value) => json!(value),
                        ApprovalLiteralValue::Float(value) | ApprovalLiteralValue::Int(value) => Value::Number(value.clone()),
                        ApprovalLiteralValue::Str(value) => json!(value),
                    },
                }),
            },
        }),
        ApprovalPredicate::All(parts) => {
            json!({"op": "all", "parts": parts.iter().map(predicate_wire).collect::<Vec<_>>() })
        }
        ApprovalPredicate::Any(parts) => {
            json!({"op": "any", "parts": parts.iter().map(predicate_wire).collect::<Vec<_>>() })
        }
        ApprovalPredicate::Not(operand) => json!({"op": "not", "operand": predicate_wire(operand)}),
    }
}

fn field_wire(field: &ApprovalField) -> Value {
    json!({"kind": "field", "parameter": field.parameter, "path": field.path})
}

fn fixture(path: &str) -> Value {
    serde_json::from_str(path).expect("oracle fixture is valid JSON")
}

fn assert_wire(actual: Value, expected: &str) {
    assert_eq!(actual, fixture(expected));
}

fn raw_document() -> Value {
    serde_json::from_str(FIXTURE).expect("shared behavior fixture is valid JSON")
}

fn behavior_extension(document: &mut Value) -> &mut Value {
    document
        .get_mut("extensions")
        .and_then(Value::as_object_mut)
        .and_then(|extensions| extensions.get_mut(EXTENSION))
        .expect("fixture has the behavior extension")
}

fn record_mut<'a>(document: &'a mut Value, collection: &str, identity: &str) -> &'a mut Value {
    behavior_extension(document)
        .get_mut(collection)
        .and_then(Value::as_array_mut)
        .and_then(|records| {
            records
                .iter_mut()
                .find(|record| record.get("identity").and_then(Value::as_str) == Some(identity))
        })
        .expect("fixture has the requested behavior record")
}
fn numeric_literal_value_mut(document: &mut Value, index: usize) -> &mut Value {
    record_mut(document, "actions", "behavior.review_request")
        .get_mut("approval")
        .and_then(Value::as_object_mut)
        .and_then(|approval| approval.get_mut("when"))
        .and_then(Value::as_object_mut)
        .and_then(|when| when.get_mut("parts"))
        .and_then(Value::as_array_mut)
        .and_then(|parts| parts.get_mut(index))
        .and_then(Value::as_object_mut)
        .and_then(|comparison| comparison.get_mut("right"))
        .and_then(Value::as_object_mut)
        .and_then(|literal| literal.get_mut("value"))
        .expect("numeric fixture has the requested literal")
}

fn numeric_literal_results(document: &BehaviorIrDocument) -> Vec<(String, Value)> {
    let action = document
        .action("behavior.review_request", "1.0.0")
        .expect("numeric fixture action exists");
    let approval = action.approval.as_ref().expect("approval metadata exists");
    let wire = approval_wire(approval);
    wire["when"]["parts"]
        .as_array()
        .expect("approval parts exist")
        .iter()
        .map(|part| {
            let right = &part["right"];
            (
                right["type"]["name"]
                    .as_str()
                    .expect("literal scalar type exists")
                    .to_owned(),
                right["value"].clone(),
            )
        })
        .collect()
}

fn first_approval_comparison(document: &mut Value) -> &mut Value {
    record_mut(document, "actions", "behavior.review_request")
        .get_mut("approval")
        .and_then(Value::as_object_mut)
        .and_then(|approval| approval.get_mut("when"))
        .and_then(Value::as_object_mut)
        .and_then(|when| when.get_mut("parts"))
        .and_then(Value::as_array_mut)
        .and_then(|parts| parts.first_mut())
        .expect("approval fixture has a first comparison")
}

fn assert_rejected(mutator: impl FnOnce(&mut Value), code: &str, suffix: &str) {
    let mut document = raw_document();
    mutator(&mut document);
    let error = BehaviorIrDocument::load_str(&document.to_string())
        .expect_err("invalid behavior metadata must fail closed");
    assert_eq!(error.code, code, "{error}");
    assert!(
        error.path.ends_with(suffix),
        "expected {suffix}, got {}",
        error.path
    );
}

#[test]
fn shared_hand_authored_catalog_matches_exporter_query_oracles() {
    let document = BehaviorIrDocument::load_str(FIXTURE).expect("behavior fixture should validate");
    let function = document
        .function("behavior.available_stock", "1.0.0")
        .expect("exact Function query should resolve");
    assert_wire(
        function_wire(function),
        include_str!("../../../../tests/fixtures/behavior-ir-function-query.json"),
    );
    assert_eq!(function.permission, "behavior.read_stock");
    assert_eq!(
        function
            .params
            .iter()
            .map(|param| param.name.as_str())
            .collect::<Vec<_>>(),
        ["source", "request"]
    );

    let target = BehaviorReference::new(BehaviorKind::Action, "behavior.place_order", "1.0.0");
    let action = document
        .action_by_ref(&target)
        .expect("exact Action target should resolve");
    assert_wire(
        action_wire(action),
        include_str!("../../../../tests/fixtures/behavior-ir-action-query.json"),
    );
    assert!(action.writes.is_empty());
    assert_eq!(action.calls[0].identity, "behavior.create_order");
    assert!(document.action("behavior.place_order", "1.0").is_none());
    assert!(document
        .action_by_ref(&BehaviorReference::new(
            BehaviorKind::Function,
            "behavior.place_order",
            "1.0.0"
        ))
        .is_none());

    let effect_action = document
        .action("behavior.send_order", "1.0.0")
        .expect("effect action is present");
    let effect = document
        .effect("behavior.submit_order", "1.0.0")
        .expect("Effect query should resolve");
    let effect_oracle = fixture(include_str!(
        "../../../../tests/fixtures/behavior-ir-effect-query.json"
    ));
    assert_eq!(action_wire(effect_action), effect_oracle["action"]);
    assert_eq!(effect_wire(effect), effect_oracle["effect"]);
    assert_eq!(effect.dedup_key, ["local_order_key"]);
    let payload = document
        .structural()
        .value("behavior.order_payload", "1.0.0")
        .expect("exact payload Value exists");
    let payload_fields = payload.fields.iter().map(|field| json!({
        "name": field.name,
        "type": match &field.field_type {
            StructuralFieldType::Scalar(scalar) => json!({"kind": "scalar", "name": scalar.as_str()}),
            _ => panic!("payload oracle fields are scalars"),
        },
    })).collect::<Vec<_>>();
    assert_eq!(Value::Array(payload_fields), effect_oracle["payloadFields"]);

    let review = document
        .action("behavior.review_request", "1.0.0")
        .expect("approval Action is present");
    assert_wire(
        approval_wire(
            review
                .approval
                .as_ref()
                .expect("approval metadata is present"),
        ),
        include_str!("../../../../tests/fixtures/behavior-ir-approval-query.json"),
    );
    assert!(document
        .structural()
        .module("behavior.inventory", "1.0.0")
        .is_some());
}

#[test]
fn exporter_jcs_numbers_roundtrip_as_typed_query_values() {
    let document =
        BehaviorIrDocument::load_str(NUMERIC_FIXTURE).expect("exporter bytes should validate");
    let expected = vec![
        ("float".to_owned(), json!(1.0)),
        ("float".to_owned(), json!(1e20)),
        ("float".to_owned(), json!(1e-7)),
        ("float".to_owned(), json!(0.0)),
        ("int".to_owned(), json!(1)),
        ("int".to_owned(), json!(-7)),
        ("int".to_owned(), json!(9007199254740991i64)),
    ];
    let actual = numeric_literal_results(&document);
    assert_eq!(actual, expected);
    assert!(actual[3].1.as_f64().unwrap().is_sign_positive());

    let mut noncanonical = NUMERIC_FIXTURE.to_owned();
    for (canonical, handwritten) in [
        (
            "\"name\":\"float\"},\"value\":1}",
            "\"name\":\"float\"},\"value\":1.0}",
        ),
        (
            "\"name\":\"float\"},\"value\":100000000000000000000}",
            "\"name\":\"float\"},\"value\":1e20}",
        ),
        (
            "\"name\":\"float\"},\"value\":1e-7}",
            "\"name\":\"float\"},\"value\":0.0000001}",
        ),
        (
            "\"name\":\"float\"},\"value\":0}",
            "\"name\":\"float\"},\"value\":-0.0}",
        ),
        (
            "\"name\":\"int\"},\"value\":1}",
            "\"name\":\"int\"},\"value\":1e0}",
        ),
        (
            "\"name\":\"int\"},\"value\":-7}",
            "\"name\":\"int\"},\"value\":-7.0}",
        ),
    ] {
        assert!(noncanonical.contains(canonical));
        noncanonical = noncanonical.replacen(canonical, handwritten, 1);
    }
    let parsed =
        BehaviorIrDocument::load_str(&noncanonical).expect("hand-written numeric forms validate");
    let parsed_values = numeric_literal_results(&parsed);
    assert_eq!(parsed_values, expected);
    assert!(parsed_values[3].1.as_f64().unwrap().is_sign_positive());

    for (index, value) in [(4, json!(1.5)), (6, json!(9007199254740992u64))] {
        let mut invalid = serde_json::from_str::<Value>(NUMERIC_FIXTURE).unwrap();
        *numeric_literal_value_mut(&mut invalid, index) = value;
        let error = BehaviorIrDocument::load_str(&invalid.to_string())
            .expect_err("invalid integer literals fail closed");
        assert_eq!(error.code, "invalid_behavior_value");
    }

    let nonfinite = NUMERIC_FIXTURE.replace(
        "\"name\":\"float\"},\"value\":1}",
        "\"name\":\"float\"},\"value\":1e400}",
    );
    assert!(BehaviorIrDocument::load_str(&nonfinite).is_err());
}

#[test]
fn behavior_reader_rejects_the_python_oracle_negative_matrix() {
    assert_rejected(
        |document| {
            behavior_extension(document)
                .as_object_mut()
                .unwrap()
                .insert("future".to_owned(), json!(true));
        },
        "unknown_behavior_field",
        "/future",
    );
    assert_rejected(
        |document| {
            record_mut(document, "functions", "behavior.available_stock")
                .as_object_mut()
                .unwrap()
                .insert("future".to_owned(), json!(true));
        },
        "unknown_behavior_field",
        "/future",
    );
    assert_rejected(
        |document| {
            record_mut(document, "functions", "behavior.available_stock")
                .get_mut("params")
                .unwrap()[0]["type"]["kind"] = json!("opaque");
        },
        "unsupported_behavior_descriptor",
        "/params/0/type/kind",
    );
    assert_rejected(
        |document| {
            let reads = record_mut(document, "functions", "behavior.available_stock")
                .get_mut("reads")
                .unwrap()
                .as_array_mut()
                .unwrap();
            reads.push(reads[0].clone());
        },
        "duplicate_behavior_reference",
        "/reads/1",
    );
    assert_rejected(
        |document| {
            record_mut(document, "functions", "behavior.available_stock")["kind"] =
                json!("Unknown");
        },
        "invalid_behavior_kind",
        "/kind",
    );
    assert_rejected(
        |document| {
            record_mut(document, "functions", "behavior.available_stock")["params"][0]["type"]
                ["target"]["kind"] = json!("Value");
        },
        "invalid_reference_kind",
        "/params/0/type/target/kind",
    );
    assert_rejected(
        |document| {
            record_mut(document, "functions", "behavior.available_stock")["params"][1]["type"]
                ["target"]["version"] = json!("2.0.0");
        },
        "missing_structural_reference",
        "/params/1/type/target",
    );
    assert_rejected(
        |document| {
            record_mut(document, "actions", "behavior.place_order")["calls"][0]["kind"] =
                json!("Effect");
        },
        "invalid_reference_kind",
        "/calls/0/kind",
    );
    assert_rejected(
        |document| {
            let calls = record_mut(document, "actions", "behavior.place_order")
                .get_mut("calls")
                .unwrap()
                .as_array_mut()
                .unwrap();
            calls.push(calls[0].clone());
        },
        "duplicate_behavior_reference",
        "/calls/1",
    );
    assert_rejected(
        |document| {
            let exports = behavior_extension(document)
                .get_mut("behaviorExports")
                .unwrap()
                .as_array_mut()
                .unwrap();
            exports.push(exports[0].clone());
        },
        "duplicate_behavior_reference",
        "/behaviorExports/6",
    );
    assert_rejected(
        |document| {
            first_approval_comparison(document)["operator"] = json!("contains");
        },
        "invalid_behavior_value",
        "/approval/when/parts/0/operator",
    );
    assert_rejected(
        |document| {
            first_approval_comparison(document)["right"]["value"] = json!(true);
        },
        "invalid_behavior_value",
        "/approval/when/parts/0/right/value",
    );
    assert_rejected(
        |document| {
            first_approval_comparison(document)["left"]["path"] = json!(["missing"]);
        },
        "invalid_behavior_value",
        "/approval/when/parts/0/left/path",
    );
    assert_rejected(
        |document| {
            record_mut(document, "functions", "behavior.available_stock")["dependency"]
                ["version"] = json!("9.0.0");
        },
        "missing_structural_reference",
        "/dependency",
    );
    assert_rejected(
        |document| {
            record_mut(document, "functions", "behavior.available_stock")["dependency"]["kind"] =
                json!("Value");
        },
        "invalid_reference_kind",
        "/dependency/kind",
    );
    assert_rejected(
        |document| {
            record_mut(document, "actions", "behavior.place_order")
                .as_object_mut()
                .unwrap()
                .remove("commitRequirement");
        },
        "missing_behavior_field",
        "/commitRequirement",
    );
    assert_rejected(
        |document| {
            record_mut(document, "effects", "behavior.submit_order")["dedupKey"] =
                json!(["request_id"]);
        },
        "invalid_dedup_key",
        "/dedupKey/0",
    );
    assert_rejected(
        |document| {
            record_mut(document, "actions", "behavior.place_order")["calls"][0]["version"] =
                json!("2.0.0");
        },
        "missing_behavior_reference",
        "/calls",
    );
}

#[test]
fn behavior_reader_rejects_executable_and_live_authority_fields() {
    for field in [
        "handler",
        "code",
        "credentials",
        "password",
        "secret",
        "token",
        "apiKey",
        "privateKey",
        "session",
        "grants",
        "liveGrant",
        "principal",
        "database",
        "connection",
        "connectionString",
        "configSecret",
        "authorization",
        "roleBinding",
        "intent",
        "ledger",
        "receipt",
        "execution",
    ] {
        assert_rejected(
            |document| {
                behavior_extension(document)
                    .as_object_mut()
                    .unwrap()
                    .insert(field.to_owned(), json!("inert test data"));
            },
            "unknown_behavior_field",
            &format!("/{field}"),
        );
    }

    for (collection, identity, field) in [
        ("functions", "behavior.available_stock", "handler"),
        ("functions", "behavior.available_stock", "code"),
        ("actions", "behavior.place_order", "credentials"),
        ("actions", "behavior.place_order", "session"),
        ("actions", "behavior.place_order", "grants"),
        ("effects", "behavior.submit_order", "connection"),
        ("effects", "behavior.submit_order", "configSecret"),
    ] {
        assert_rejected(
            |document| {
                record_mut(document, collection, identity)[field] = json!("inert test data");
            },
            "unknown_behavior_field",
            &format!("/{field}"),
        );
    }
}

#[test]
fn behavior_reader_requires_the_supported_extension_while_structural_reading_stays_open() {
    let mut structural_only = raw_document();
    structural_only
        .as_object_mut()
        .unwrap()
        .remove("extensions");
    let input = structural_only.to_string();
    assert!(StructuralIrDocument::load_str(&input).is_ok());
    let error = BehaviorIrDocument::load_str(&input).expect_err("behavior extension is required");
    assert_eq!(error.code, "behavior_extension_missing");

    let mut future = raw_document();
    let extensions = future
        .get_mut("extensions")
        .unwrap()
        .as_object_mut()
        .unwrap();
    let behavior = extensions.remove(EXTENSION).unwrap();
    extensions.insert("org.codology.behavior/2".to_owned(), behavior);
    let error = BehaviorIrDocument::load_str(&future.to_string())
        .expect_err("future profile must fail closed");
    assert_eq!(error.code, "unsupported_behavior_extension");
    assert_eq!(error.path, "/extensions/org.codology.behavior~12");

    let mut unknown_field = raw_document();
    behavior_extension(&mut unknown_field)
        .as_object_mut()
        .unwrap()
        .insert("future".to_owned(), json!(true));
    assert!(StructuralIrDocument::load_str(&unknown_field.to_string()).is_ok());
}
#[test]
fn explicit_empty_behavior_catalog_is_valid() {
    let mut document = raw_document();
    let extension = behavior_extension(&mut document);
    extension["behaviorExports"] = json!([]);
    extension["functions"] = json!([]);
    extension["actions"] = json!([]);
    extension["effects"] = json!([]);

    let catalog = BehaviorIrDocument::load_str(&document.to_string())
        .expect("present behavior extension with empty collections is a valid empty catalog");
    assert!(catalog.behavior_exports().is_empty());
    assert!(catalog.functions().is_empty());
    assert!(catalog.actions().is_empty());
    assert!(catalog.effects().is_empty());
}
