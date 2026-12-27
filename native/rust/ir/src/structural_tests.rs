use super::{
    Cardinality, ScalarName, StructuralFieldType, StructuralIrDocument, StructuralKey,
    StructuralKind, Visibility,
};
use serde_json::{json, Value};

const FIXTURE: &str = include_str!("../../../../tests/fixtures/structural-ir-v2-reader.json");

fn raw_document() -> Value {
    serde_json::from_str(FIXTURE).expect("hand-authored /2 fixture is valid JSON")
}

fn payload(document: &Value) -> String {
    serde_json::to_string(document).expect("mutated fixture should serialize")
}

fn assert_error(input: &str, code: &str, path: &str) -> super::StructuralIrError {
    let error = StructuralIrDocument::load_str(input).expect_err("malformed /2 document must fail");
    assert_eq!(error.code, code, "{error}");
    assert_eq!(error.path, path, "{error}");
    error
}

fn object_index(document: &Value, identity: &str) -> usize {
    document["objectTypes"]
        .as_array()
        .expect("objectTypes array")
        .iter()
        .position(|item| item["identity"] == identity)
        .expect("requested object type")
}

fn field_index(document: &Value, object_identity: &str, field_name: &str) -> usize {
    let object = &document["objectTypes"][object_index(document, object_identity)];
    object["fields"]
        .as_array()
        .expect("fields array")
        .iter()
        .position(|item| item["name"] == field_name)
        .expect("requested field")
}

#[test]
fn hand_authored_fixture_exposes_every_structural_metadata_family() {
    let document = StructuralIrDocument::load_bytes(FIXTURE.as_bytes())
        .expect("hand-authored structural /2 document should load");

    let catalog = document
        .module("inventory.catalog", "1.0.0")
        .expect("exact catalog revision");
    assert_eq!(catalog.exports.len(), 5);
    assert!(catalog.exports.iter().any(|export| {
        export.identity == "inventory.product" && export.kind == StructuralKind::ObjectType
    }));
    assert!(document.module("inventory.catalog", "1.1.0").is_none());

    let product = document
        .object_type("inventory.product", "1.0.0")
        .expect("exact Product revision");
    assert_eq!(product.key_type.as_deref(), Some("SKU"));
    assert_eq!(
        product.owner,
        StructuralKey::new("inventory.catalog", "1.0.0")
    );
    let field = |name: &str| {
        product
            .fields
            .iter()
            .find(|field| field.name == name)
            .unwrap_or_else(|| panic!("missing Product field {name}"))
    };
    assert_eq!(
        field("credit_limit").field_type,
        StructuralFieldType::ValueRef(StructuralKey::new("inventory.money", "1.0.0"))
    );
    assert_eq!(
        field("receipt_label").field_type,
        StructuralFieldType::InlineValue(vec![super::StructuralField {
            name: "code".to_owned(),
            field_type: StructuralFieldType::Scalar(ScalarName::Str),
            required: Some(true),
            nullable: Some(false),
            unit: None,
        }])
    );
    assert_eq!(field("receipt_label").required, Some(false));
    assert_eq!(field("receipt_label").nullable, Some(true));
    assert_ne!(
        field("receipt_label").field_type,
        field("shipping_label").field_type
    );
    assert_eq!(
        field("tree").field_type,
        StructuralFieldType::ValueRef(StructuralKey::new("inventory.tree_node", "1.0.0"))
    );

    let link = |name: &str| {
        product
            .links
            .iter()
            .find(|link| link.name == name)
            .unwrap_or_else(|| panic!("missing Product link {name}"))
    };
    assert_eq!(link("warehouse").target.identity, "inventory.warehouse");
    assert_eq!(link("warehouse").target.version, "1.0.0");
    assert_eq!(link("warehouse").target.kind, StructuralKind::ObjectType);
    assert_eq!(link("warehouse").cardinality, Cardinality::One);
    assert!(link("warehouse").required);
    assert!(link("warehouse").navigable);
    assert_eq!(link("warehouse").visibility, Visibility::Exported);
    assert_eq!(link("supplier").target.identity, "inventory.supplier");
    assert_eq!(link("audit").visibility, Visibility::Internal);
    assert_eq!(link("audit").cardinality, Cardinality::Many);
    assert!(!link("audit").navigable);

    let supplier = document
        .object_type("inventory.supplier", "1.0.0")
        .expect("Supplier is in the document");
    assert_eq!(supplier.fields[0].name, "name");
    assert_eq!(supplier.fields[0].required, Some(true));
    assert_eq!(supplier.fields[0].nullable, Some(false));
    assert_eq!(
        supplier.implements,
        vec![StructuralKey::new("inventory.supply_head", "1.0.0")]
    );
    let warehouse = document
        .object_type("inventory.warehouse", "1.0.0")
        .expect("Warehouse is in the document");
    assert_eq!(warehouse.key_type.as_deref(), Some("WH"));
    assert_eq!(
        warehouse.owner,
        StructuralKey::new("inventory.supply", "1.0.0")
    );
    assert_eq!(warehouse.implements, supplier.implements);
    assert_eq!(warehouse.fields[0], supplier.fields[0]);
    assert_ne!(warehouse.key(), supplier.key());
    assert_ne!(warehouse.owner, supplier.owner);

    let lookalike = document
        .object_type("inventory.lookalike", "1.0.0")
        .expect("lookalike is in the document");
    assert_eq!(lookalike.fields[0].name, supplier.fields[0].name);
    assert_eq!(
        lookalike.fields[0].field_type,
        supplier.fields[0].field_type
    );
    assert!(lookalike.implements.is_empty());
    let private_note = document
        .object_type("inventory.private_note", "1.0.0")
        .expect("private note is in the document");
    assert_eq!(private_note.fields[0].required, None);
    assert_eq!(private_note.fields[0].nullable, None);

    let money = document
        .value("inventory.money", "1.0.0")
        .expect("named Value definition");
    let amount = money
        .fields
        .iter()
        .find(|field| field.name == "amount")
        .unwrap();
    assert_eq!(
        amount.field_type,
        StructuralFieldType::Scalar(ScalarName::Int)
    );
    assert_eq!(amount.unit.as_deref(), Some("cents"));
    assert!(document.value("inventory.money_alt", "1.0.0").is_some());
    let tree = document
        .value("inventory.tree_node", "1.0.0")
        .expect("recursive Value is addressable");
    let next = tree
        .fields
        .iter()
        .find(|field| field.name == "next")
        .unwrap();
    assert_eq!(next.field_type, StructuralFieldType::ValueRef(tree.key()));

    let interface = document
        .interface("inventory.supply_head", "1.0.0")
        .expect("Interface definition");
    assert_eq!(interface.fields[0].name, "name");
    let composition = document
        .composition("inventory.supply_heads", "1.0.0")
        .expect("Composition definition");
    assert_eq!(composition.contract, interface.key());
    assert_eq!(
        composition.members,
        vec![
            StructuralKey::new("inventory.supplier", "1.0.0"),
            StructuralKey::new("inventory.warehouse", "1.0.0"),
        ]
    );

    assert!(document.lookup("inventory.product", "1.1.0").is_none());
    assert!(document.object_type("inventory.money", "1.0.0").is_none());
    assert!(document.module("inventory.catalog", "1.1.0").is_none());
}

#[test]
fn valid_mutations_are_visible_and_structural_arrays_are_sets() {
    let mut changed = raw_document();
    let product_index = object_index(&changed, "inventory.product");
    let warehouse_link = changed["objectTypes"][product_index]["links"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|link| link["name"] == "warehouse")
        .unwrap();
    warehouse_link["required"] = json!(false);
    let reserve_index = field_index(&changed, "inventory.product", "reserve_limit");
    changed["objectTypes"][product_index]["fields"][reserve_index]["type"]["target"]["identity"] =
        json!("inventory.money_alt");
    let changed = StructuralIrDocument::load_str(&payload(&changed)).unwrap();
    let product = changed.object_type("inventory.product", "1.0.0").unwrap();
    assert!(
        !product
            .links
            .iter()
            .find(|link| link.name == "warehouse")
            .unwrap()
            .required
    );
    assert_eq!(
        product
            .fields
            .iter()
            .find(|field| field.name == "reserve_limit")
            .unwrap()
            .field_type,
        StructuralFieldType::ValueRef(StructuralKey::new("inventory.money_alt", "1.0.0"))
    );

    let mut changed_members = raw_document();
    changed_members["compositions"][0]["members"] = json!([
        {"identity":"inventory.supplier", "version":"1.0.0"}
    ]);
    let changed_members = StructuralIrDocument::load_str(&payload(&changed_members)).unwrap();
    assert_eq!(
        changed_members
            .composition("inventory.supply_heads", "1.0.0")
            .unwrap()
            .members,
        vec![StructuralKey::new("inventory.supplier", "1.0.0")]
    );

    let original = StructuralIrDocument::load_str(FIXTURE).unwrap();
    let mut reordered = raw_document();
    for collection in [
        "modules",
        "objectTypes",
        "values",
        "interfaces",
        "compositions",
    ] {
        reordered[collection].as_array_mut().unwrap().reverse();
    }
    for module in reordered["modules"].as_array_mut().unwrap() {
        module["exports"].as_array_mut().unwrap().reverse();
    }
    for object in reordered["objectTypes"].as_array_mut().unwrap() {
        object["fields"].as_array_mut().unwrap().reverse();
        object["links"].as_array_mut().unwrap().reverse();
        object["implements"].as_array_mut().unwrap().reverse();
    }
    for value in reordered["values"].as_array_mut().unwrap() {
        value["fields"].as_array_mut().unwrap().reverse();
    }
    for interface in reordered["interfaces"].as_array_mut().unwrap() {
        interface["fields"].as_array_mut().unwrap().reverse();
    }
    for composition in reordered["compositions"].as_array_mut().unwrap() {
        composition["members"].as_array_mut().unwrap().reverse();
    }
    assert_eq!(
        StructuralIrDocument::load_str(&payload(&reordered)).unwrap(),
        original
    );
}

#[test]
fn wrong_format_is_not_reinterpreted_as_another_profile() {
    let mut document = raw_document();
    document["irFormat"] = json!("codology.ir.minimal/1");
    let error = assert_error(&payload(&document), "unsupported_ir_format", "/irFormat");
    assert_eq!(error.expected.as_deref(), Some("codology.ir.minimal/2"));
    assert_eq!(error.actual.as_deref(), Some("codology.ir.minimal/1"));
}

#[test]
fn duplicate_definition_identity_is_rejected_before_queries() {
    let mut document = raw_document();
    let duplicate = document["objectTypes"][0].clone();
    document["objectTypes"]
        .as_array_mut()
        .unwrap()
        .push(duplicate);
    let error = assert_error(
        &payload(&document),
        "duplicate_identity",
        "/objectTypes/5/identity",
    );
    assert_eq!(error.identity.as_deref(), Some("inventory.product"));
    assert_eq!(error.version.as_deref(), Some("1.0.0"));
}

#[test]
fn missing_required_property_is_not_defaulted() {
    let mut document = raw_document();
    let product_index = object_index(&document, "inventory.product");
    document["objectTypes"][product_index]
        .as_object_mut()
        .unwrap()
        .remove("implements");
    assert_error(
        &payload(&document),
        "invalid_document",
        "/objectTypes/0/implements",
    );
}

#[test]
fn missing_dependency_is_exact_and_includes_target_context() {
    let mut document = raw_document();
    document["objectTypes"][0]["links"][2]["target"]["version"] = json!("9.9.9");
    let error = assert_error(
        &payload(&document),
        "missing_target",
        "/objectTypes/0/links/2/target/version",
    );
    assert_eq!(error.identity.as_deref(), Some("inventory.warehouse"));
    assert_eq!(error.version.as_deref(), Some("9.9.9"));
    assert_eq!(error.expected.as_deref(), Some("ObjectType"));
    assert_eq!(error.actual.as_deref(), Some("missing definition"));

    let mut missing_value = raw_document();
    missing_value["objectTypes"][0]["fields"][1]["type"]["target"]["version"] = json!("9.9.9");
    let error = assert_error(
        &payload(&missing_value),
        "missing_target",
        "/objectTypes/0/fields/1/type/target/version",
    );
    assert_eq!(error.identity.as_deref(), Some("inventory.money"));
    assert_eq!(error.version.as_deref(), Some("9.9.9"));
    assert_eq!(error.expected.as_deref(), Some("Value"));

    let mut wrong_value_kind = raw_document();
    wrong_value_kind["objectTypes"][0]["fields"][1]["type"]["target"]["identity"] =
        json!("inventory.supplier");
    let error = assert_error(
        &payload(&wrong_value_kind),
        "wrong_kind",
        "/objectTypes/0/fields/1/type/target/version",
    );
    assert_eq!(error.expected.as_deref(), Some("Value"));
    assert_eq!(error.actual.as_deref(), Some("ObjectType"));
}

#[test]
fn wrong_link_kind_is_rejected_before_graph_queries() {
    let mut document = raw_document();
    document["objectTypes"][0]["links"][2]["target"]["kind"] = json!("Value");
    let error = assert_error(
        &payload(&document),
        "wrong_kind",
        "/objectTypes/0/links/2/target/kind",
    );
    assert_eq!(error.expected.as_deref(), Some("ObjectType"));
    assert_eq!(error.actual.as_deref(), Some("Value"));
}

#[test]
fn link_visibility_matches_exports_and_hidden_cross_module_edges_fail() {
    let mut invalid_visibility = raw_document();
    invalid_visibility["objectTypes"][0]["links"][0]["visibility"] = json!("public");
    assert_error(
        &payload(&invalid_visibility),
        "invalid_document",
        "/objectTypes/0/links/0/visibility",
    );

    let mut hidden = raw_document();
    let supply = hidden["modules"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|module| module["identity"] == "inventory.supply")
        .unwrap();
    supply["exports"]
        .as_array_mut()
        .unwrap()
        .retain(|export| export["identity"] != "inventory.warehouse");
    let error = assert_error(
        &payload(&hidden),
        "not_exported",
        "/objectTypes/0/links/2/target/version",
    );
    assert_eq!(error.identity.as_deref(), Some("inventory.warehouse"));
    assert_eq!(
        error.owner,
        Some(StructuralKey::new("inventory.supply", "1.0.0"))
    );
}

#[test]
fn unknown_core_fields_and_invalid_extension_properties_fail_closed() {
    let mut document = raw_document();
    document["modules"][0]["extra"] = json!(true);
    assert_error(&payload(&document), "invalid_document", "/modules/0/extra");

    let mut document = raw_document();
    document["extensions"] = json!({"note": {"purpose": "not namespaced"}});
    assert_error(&payload(&document), "invalid_document", "/extensions/note");

    let mut document = raw_document();
    document["extensions"] = Value::Null;
    assert_error(&payload(&document), "invalid_document", "/extensions");
}

#[test]
fn duplicate_json_properties_use_escaped_json_pointer() {
    let error = assert_error(
        r#"{"document":{"a/b":{"~identity":1,"~identity":2}}}"#,
        "invalid_json",
        "/document/a~1b/~0identity",
    );
    assert_eq!(error.actual.as_deref(), Some("~identity"));
}

fn inline_value_depth(field_type: &StructuralFieldType) -> usize {
    match field_type {
        StructuralFieldType::InlineValue(fields) => {
            1 + fields
                .first()
                .map_or(0, |field| inline_value_depth(&field.field_type))
        }
        StructuralFieldType::Scalar(_) | StructuralFieldType::ValueRef(_) => 0,
    }
}

#[test]
fn inline_value_depth_boundary_is_supported() {
    let mut nested = r#"{"kind":"scalar","name":"str"}"#.to_owned();
    for _ in 0..128 {
        nested =
            format!(r#"{{"kind":"inlineValue","fields":[{{"name":"child","type":{nested}}}]}}"#);
    }
    let previous = r#""type": {"kind": "inlineValue", "fields": [{"name": "code", "type": {"kind": "scalar", "name": "str"}, "required": true, "nullable": false}]}"#;
    let source = FIXTURE.replace(previous, &format!("\"type\": {nested}"));
    let document = StructuralIrDocument::load_str(&source)
        .expect("the documented maximum inlineValue depth should be accepted");
    let product = document.object_type("inventory.product", "1.0.0").unwrap();
    let receipt = product
        .fields
        .iter()
        .find(|field| field.name == "receipt_label")
        .unwrap();
    assert_eq!(inline_value_depth(&receipt.field_type), 128);
}

#[test]
fn deep_inline_value_is_rejected_with_definition_context() {
    let mut nested = r#"{"kind":"scalar","name":"str"}"#.to_owned();
    for _ in 0..200 {
        nested =
            format!(r#"{{"kind":"inlineValue","fields":[{{"name":"child","type":{nested}}}]}}"#);
    }
    let previous = r#""type": {"kind": "inlineValue", "fields": [{"name": "code", "type": {"kind": "scalar", "name": "str"}, "required": true, "nullable": false}]}"#;
    let source = FIXTURE.replace(previous, &format!("\"type\": {nested}"));
    assert_ne!(
        source, FIXTURE,
        "deep field type should replace the fixture's receipt label"
    );
    let error =
        StructuralIrDocument::load_str(&source).expect_err("deep anonymous Value must be rejected");
    assert_eq!(error.code, "invalid_document");
    assert!(error.path.starts_with("/objectTypes/0/fields/"));
    assert_eq!(error.identity.as_deref(), Some("inventory.product"));
    assert_eq!(error.version.as_deref(), Some("1.0.0"));
    assert_eq!(
        error.expected.as_deref(),
        Some("at most 128 inlineValue levels")
    );
}

#[test]
fn invalid_utf8_numbers_and_surrogates_are_rejected_as_invalid_json() {
    let error = StructuralIrDocument::load_bytes(b"\xff").expect_err("invalid UTF-8 must fail");
    assert_eq!(error.code, "invalid_json");

    let error = StructuralIrDocument::load_bytes(
        br#"{"irFormat":"codology.ir.minimal/2"}"#
            .iter()
            .copied()
            .chain([0xff])
            .collect::<Vec<_>>()
            .as_slice(),
    )
    .expect_err("invalid UTF-8 suffix must fail");
    assert_eq!(error.code, "invalid_json");

    let overflow = FIXTURE.replace("\"documentation-only\"", "1e999");
    let error = assert_error(
        &overflow,
        "invalid_json",
        "/extensions/org.example.note~11/purpose",
    );
    assert_eq!(error.path, "/extensions/org.example.note~11/purpose");

    assert_error(r#"{"identity":"\ud800"}"#, "invalid_json", "/identity");
}

#[test]
fn jcs_integer_safe_range_matches_python_reader() {
    const PATH: &str = "/extensions/org.example.note~11/purpose";
    for token in [
        "9007199254740991",
        "-9007199254740991",
        "9007199254740993.0",
        "9007199254740993e0",
        "1.5",
    ] {
        let source = FIXTURE.replace("\"documentation-only\"", token);
        StructuralIrDocument::load_str(&source)
            .unwrap_or_else(|error| panic!("expected valid numeric token {token}: {error}"));
    }

    for token in [
        "9007199254740992",
        "9007199254740993",
        "-9007199254740992",
        "-9007199254740993",
        "18446744073709551615",
        "18446744073709551616",
        "9999999999999999999999999999999999999999",
    ] {
        let source = FIXTURE.replace("\"documentation-only\"", token);
        let error = assert_error(&source, "invalid_json", PATH);
        assert_eq!(error.path, PATH);
    }

    let positive = FIXTURE.replace("\"documentation-only\"", "9007199254740993");
    let error = assert_error(&positive, "invalid_json", PATH);
    assert_eq!(
        error.expected.as_deref(),
        Some("integer magnitude at most 9007199254740991")
    );
    assert_eq!(error.actual.as_deref(), Some("9007199254740993"));
}

#[test]
fn empty_composition_and_non_implementing_members_are_rejected() {
    let mut empty = raw_document();
    empty["compositions"][0]["members"] = json!([]);
    assert_error(
        &payload(&empty),
        "invalid_document",
        "/compositions/0/members",
    );

    let mut non_implementer = raw_document();
    non_implementer["compositions"][0]["members"]
        .as_array_mut()
        .unwrap()
        .push(json!({"identity":"inventory.lookalike", "version":"1.0.0"}));
    let error = assert_error(
        &payload(&non_implementer),
        "invalid_document",
        "/compositions/0/members/2/version",
    );
    assert_eq!(error.identity.as_deref(), Some("inventory.lookalike"));
}

#[test]
fn interface_implementation_requires_exact_field_facts_and_explicit_edges() {
    let mut document = raw_document();
    let supplier_index = object_index(&document, "inventory.supplier");
    document["objectTypes"][supplier_index]["fields"][0]["nullable"] = json!(true);
    let error = assert_error(
        &payload(&document),
        "invalid_document",
        &format!("/objectTypes/{supplier_index}/fields/0"),
    );
    assert_eq!(error.identity.as_deref(), Some("inventory.supplier"));

    let mut document = raw_document();
    document["objectTypes"][0]["implements"] = json!([{
        "identity":"inventory.supply_head", "version":"9.9.9"
    }]);
    assert_error(
        &payload(&document),
        "missing_target",
        "/objectTypes/0/implements/0/version",
    );
}

#[test]
fn owner_exports_and_duplicate_sets_are_validated_exactly() {
    let mut missing_export = raw_document();
    missing_export["modules"][0]["exports"][0]["identity"] = json!("inventory.missing");
    assert_error(
        &payload(&missing_export),
        "missing_target",
        "/modules/0/exports/0",
    );

    let mut wrong_export_kind = raw_document();
    wrong_export_kind["modules"][0]["exports"][0]["kind"] = json!("Value");
    assert_error(
        &payload(&wrong_export_kind),
        "wrong_kind",
        "/modules/0/exports/0/kind",
    );

    let mut duplicate_export = raw_document();
    let duplicate = duplicate_export["modules"][0]["exports"][0].clone();
    duplicate_export["modules"][0]["exports"]
        .as_array_mut()
        .unwrap()
        .push(duplicate);
    assert_error(
        &payload(&duplicate_export),
        "invalid_document",
        "/modules/0/exports/5",
    );

    let mut duplicate_module = raw_document();
    let mut next_revision = duplicate_module["modules"][0].clone();
    next_revision["version"] = json!("1.1.0");
    duplicate_module["modules"]
        .as_array_mut()
        .unwrap()
        .push(next_revision);
    assert_error(
        &payload(&duplicate_module),
        "duplicate_identity",
        "/modules/2/identity",
    );
}

#[test]
fn duplicate_structural_sets_are_rejected() {
    let mut duplicate_field = raw_document();
    let product_index = object_index(&duplicate_field, "inventory.product");
    let field = duplicate_field["objectTypes"][product_index]["fields"][0].clone();
    duplicate_field["objectTypes"][product_index]["fields"]
        .as_array_mut()
        .unwrap()
        .push(field);
    assert_error(
        &payload(&duplicate_field),
        "invalid_document",
        "/objectTypes/0/fields/6/name",
    );

    let mut duplicate_link = raw_document();
    let link = duplicate_link["objectTypes"][0]["links"][0].clone();
    duplicate_link["objectTypes"][0]["links"]
        .as_array_mut()
        .unwrap()
        .push(link);
    assert_error(
        &payload(&duplicate_link),
        "invalid_document",
        "/objectTypes/0/links/3/name",
    );

    let mut duplicate_implementation = raw_document();
    let supplier_index = object_index(&duplicate_implementation, "inventory.supplier");
    let implementation =
        duplicate_implementation["objectTypes"][supplier_index]["implements"][0].clone();
    duplicate_implementation["objectTypes"][supplier_index]["implements"]
        .as_array_mut()
        .unwrap()
        .push(implementation);
    assert_error(
        &payload(&duplicate_implementation),
        "invalid_document",
        &format!("/objectTypes/{supplier_index}/implements/1"),
    );

    let mut duplicate_member = raw_document();
    let member = duplicate_member["compositions"][0]["members"][0].clone();
    duplicate_member["compositions"][0]["members"]
        .as_array_mut()
        .unwrap()
        .push(member);
    assert_error(
        &payload(&duplicate_member),
        "invalid_document",
        "/compositions/0/members/2",
    );
}

#[test]
fn owner_versions_and_composition_references_never_use_nearest_revision() {
    let mut missing_owner = raw_document();
    missing_owner["objectTypes"][0]["owner"]["identity"] = json!("inventory.missing");
    missing_owner["modules"][0]["exports"]
        .as_array_mut()
        .unwrap()
        .retain(|export| export["identity"] != "inventory.product");
    assert_error(
        &payload(&missing_owner),
        "missing_target",
        "/objectTypes/0/owner/version",
    );

    let mut missing_owner_revision = raw_document();
    missing_owner_revision["objectTypes"][0]["owner"]["version"] = json!("9.9.9");
    missing_owner_revision["modules"][0]["exports"]
        .as_array_mut()
        .unwrap()
        .retain(|export| export["identity"] != "inventory.product");
    assert_error(
        &payload(&missing_owner_revision),
        "missing_target",
        "/objectTypes/0/owner/version",
    );

    let mut missing_contract = raw_document();
    missing_contract["compositions"][0]["contract"]["version"] = json!("9.9.9");
    assert_error(
        &payload(&missing_contract),
        "missing_target",
        "/compositions/0/contract/version",
    );

    let mut missing_member = raw_document();
    missing_member["compositions"][0]["members"][0]["version"] = json!("9.9.9");
    assert_error(
        &payload(&missing_member),
        "missing_target",
        "/compositions/0/members/0/version",
    );
}
