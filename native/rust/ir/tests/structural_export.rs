use codology_ir::{
    Cardinality, ScalarName, StructuralField, StructuralFieldType, StructuralIrDocument,
    StructuralKey, StructuralKind, Visibility,
};
use serde_json::{json, Value};

const FIXTURE: &str = include_str!("../../../../tests/fixtures/structural-ir-v2-export.json");

fn raw_document() -> Value {
    serde_json::from_str(FIXTURE).expect("Python exporter fixture is valid JSON")
}

fn payload(document: &Value) -> String {
    serde_json::to_string(document).expect("mutated exporter fixture should serialize")
}

fn object_index(document: &Value, identity: &str) -> usize {
    document["objectTypes"]
        .as_array()
        .expect("objectTypes array")
        .iter()
        .position(|item| item["identity"] == identity)
        .expect("requested object type")
}

fn link_index(document: &Value, identity: &str, name: &str) -> usize {
    document["objectTypes"][object_index(document, identity)]["links"]
        .as_array()
        .expect("links array")
        .iter()
        .position(|item| item["name"] == name)
        .expect("requested Link")
}

fn assert_error(input: &str, code: &str, path: &str) {
    let error = StructuralIrDocument::load_str(input).expect_err("invalid export must fail");
    assert_eq!(error.code, code, "{error}");
    assert_eq!(error.path, path, "{error}");
}

fn field<'a>(fields: &'a [StructuralField], name: &str) -> &'a StructuralField {
    fields
        .iter()
        .find(|candidate| candidate.name == name)
        .unwrap_or_else(|| panic!("missing field {name}"))
}

#[test]
fn linked_declaration_export_fixture_matches_the_complete_structural_ledger() {
    let document = StructuralIrDocument::load_bytes(FIXTURE.as_bytes())
        .expect("exported structural /2 fixture should load");

    let catalog = document
        .module("inventory.catalog", "1.0.0")
        .expect("exact catalog owner revision");
    assert_eq!(catalog.exports.len(), 6);
    assert!(catalog.exports.iter().any(|entry| {
        entry.kind == StructuralKind::ObjectType && entry.identity == "inventory.product"
    }));
    let supply = document
        .module("inventory.supply", "1.0.0")
        .expect("exact supply owner revision");
    assert_eq!(supply.exports.len(), 5);
    assert!(document.module("inventory.supply", "1.1.0").is_none());

    let product = document
        .object_type("inventory.product", "1.0.0")
        .expect("Product exact revision");
    assert_eq!(product.key_type.as_deref(), Some("SKU"));
    assert_eq!(
        product.owner,
        StructuralKey::new("inventory.catalog", "1.0.0")
    );
    let credit = field(&product.fields, "credit_limit");
    assert_eq!(
        credit.field_type,
        StructuralFieldType::ValueRef(StructuralKey::new("inventory.money", "1.0.0"))
    );
    assert_eq!(credit.required, Some(true));
    assert_eq!(credit.nullable, Some(false));
    assert_eq!(
        field(&product.fields, "backup_limit").field_type,
        StructuralFieldType::ValueRef(StructuralKey::new("inventory.money_alt", "1.0.0"))
    );
    let receipt = field(&product.fields, "receipt_label");
    let shipping = field(&product.fields, "shipping_label");
    assert_eq!(receipt.required, Some(false));
    assert_eq!(receipt.nullable, Some(true));
    assert_eq!(shipping.required, Some(false));
    assert_eq!(shipping.nullable, Some(true));
    assert_eq!(
        receipt.field_type,
        StructuralFieldType::InlineValue(vec![StructuralField {
            name: "code".to_owned(),
            field_type: StructuralFieldType::Scalar(ScalarName::Str),
            required: Some(true),
            nullable: Some(false),
            unit: None,
        }])
    );
    assert_eq!(
        shipping.field_type,
        StructuralFieldType::InlineValue(vec![StructuralField {
            name: "code".to_owned(),
            field_type: StructuralFieldType::Scalar(ScalarName::Str),
            required: Some(false),
            nullable: Some(true),
            unit: None,
        }])
    );
    assert_eq!(
        field(&product.fields, "tree").field_type,
        StructuralFieldType::ValueRef(StructuralKey::new("inventory.tree_node", "1.0.0"))
    );

    let link = |name: &str| {
        product
            .links
            .iter()
            .find(|candidate| candidate.name == name)
            .unwrap_or_else(|| panic!("missing Link {name}"))
    };
    let warehouse = link("warehouse");
    assert_eq!(warehouse.target.kind, StructuralKind::ObjectType);
    assert_eq!(warehouse.target.identity, "inventory.warehouse");
    assert_eq!(warehouse.target.version, "1.0.0");
    assert_eq!(warehouse.cardinality, Cardinality::One);
    assert!(warehouse.required && warehouse.navigable);
    assert_eq!(warehouse.visibility, Visibility::Exported);
    assert_eq!(link("audit").cardinality, Cardinality::Many);
    assert!(!link("audit").required && !link("audit").navigable);
    assert_eq!(link("audit").visibility, Visibility::Internal);

    let catalog_warehouse = document
        .object_type("inventory.catalog_warehouse", "1.0.0")
        .expect("same source class name with a distinct owner identity");
    let supply_warehouse = document
        .object_type("inventory.warehouse", "1.0.0")
        .expect("cross-owner warehouse target");
    assert_eq!(catalog_warehouse.key_type.as_deref(), Some("LOCAL-WH"));
    assert_eq!(supply_warehouse.key_type.as_deref(), Some("WH"));
    assert_ne!(catalog_warehouse.owner, supply_warehouse.owner);

    let supplier = document
        .object_type("inventory.supplier", "1.0.0")
        .expect("Supplier implements the contract explicitly");
    assert_eq!(
        supplier.implements,
        vec![StructuralKey::new("inventory.supply_head", "1.0.0")]
    );
    let lookalike = document
        .object_type("inventory.lookalike", "1.0.0")
        .expect("same-shaped lookalike");
    assert_eq!(lookalike.fields, supplier.fields);
    assert!(lookalike.implements.is_empty());
    let alternate = document
        .object_type("inventory.alternate_supplier", "1.0.0")
        .expect("new explicit implementer outside the pinned composition");
    assert_eq!(alternate.implements, supplier.implements);

    let money = document
        .value("inventory.money", "1.0.0")
        .expect("named Value");
    assert_eq!(
        field(&money.fields, "amount").unit.as_deref(),
        Some("cents")
    );
    assert!(document.value("inventory.money_alt", "1.0.0").is_some());
    let tree = document
        .value("inventory.tree_node", "1.0.0")
        .expect("recursive named Value");
    assert_eq!(
        field(&tree.fields, "next").field_type,
        StructuralFieldType::ValueRef(tree.key())
    );
    assert_eq!(field(&tree.fields, "next").required, None);

    let contract = document
        .interface("inventory.supply_head", "1.0.0")
        .expect("exact Interface contract");
    assert_eq!(field(&contract.fields, "name").required, Some(true));
    let composition = document
        .composition("inventory.supply_heads", "1.0.0")
        .expect("exact Composition membership");
    assert_eq!(composition.contract, contract.key());
    assert_eq!(
        composition.members,
        vec![
            StructuralKey::new("inventory.supplier", "1.0.0"),
            StructuralKey::new("inventory.warehouse", "1.0.0"),
        ]
    );
    assert!(!composition
        .members
        .iter()
        .any(|member| member.identity == "inventory.alternate_supplier"));
    assert!(document.object_type("inventory.product", "1.1.0").is_none());
}

#[test]
fn exporter_fixture_rejects_omitted_metadata_and_wrong_owner_target_or_revision() {
    let original = raw_document();
    let product_index = object_index(&original, "inventory.product");
    let product_path = format!("/objectTypes/{product_index}");

    let mut missing_owner = raw_document();
    missing_owner["objectTypes"][product_index]
        .as_object_mut()
        .expect("Product object")
        .remove("owner");
    assert_error(
        &payload(&missing_owner),
        "invalid_document",
        &format!("{product_path}/owner"),
    );

    let mut wrong_owner = raw_document();
    wrong_owner["objectTypes"][product_index]["owner"]["identity"] = json!("inventory.supply");
    let catalog_index = original["modules"]
        .as_array()
        .expect("modules array")
        .iter()
        .position(|module| module["identity"] == "inventory.catalog")
        .expect("catalog module");
    let product_export = original["modules"][catalog_index]["exports"]
        .as_array()
        .expect("exports array")
        .iter()
        .position(|entry| entry["identity"] == "inventory.product")
        .expect("Product export");
    assert_error(
        &payload(&wrong_owner),
        "invalid_document",
        &format!("/modules/{catalog_index}/exports/{product_export}"),
    );

    let mut missing_owner_revision = raw_document();
    missing_owner_revision["objectTypes"][product_index]["owner"]["version"] = json!("9.9.9");
    missing_owner_revision["modules"][catalog_index]["exports"]
        .as_array_mut()
        .expect("exports array")
        .retain(|entry| entry["identity"] != "inventory.product");
    assert_error(
        &payload(&missing_owner_revision),
        "missing_target",
        &format!("{product_path}/owner/version"),
    );

    let warehouse_index = link_index(&original, "inventory.product", "warehouse");
    let link_path = format!("{product_path}/links/{warehouse_index}/target");
    let mut wrong_target = raw_document();
    wrong_target["objectTypes"][product_index]["links"][warehouse_index]["target"]["identity"] =
        json!("inventory.missing_warehouse");
    assert_error(
        &payload(&wrong_target),
        "missing_target",
        &format!("{link_path}/version"),
    );

    let mut wrong_target_revision = raw_document();
    wrong_target_revision["objectTypes"][product_index]["links"][warehouse_index]["target"]
        ["version"] = json!("9.9.9");
    assert_error(
        &payload(&wrong_target_revision),
        "missing_target",
        &format!("{link_path}/version"),
    );

    let mut wrong_kind = raw_document();
    wrong_kind["objectTypes"][product_index]["links"][warehouse_index]["target"]["kind"] =
        json!("Value");
    assert_error(
        &payload(&wrong_kind),
        "wrong_kind",
        &format!("{link_path}/kind"),
    );

    let mut changed = raw_document();
    changed["objectTypes"][product_index]["links"][warehouse_index]["required"] = json!(false);
    let updated = StructuralIrDocument::load_str(&payload(&changed))
        .expect("a well-formed metadata change remains valid");
    assert!(
        !updated
            .object_type("inventory.product", "1.0.0")
            .expect("Product exact revision")
            .links
            .iter()
            .find(|candidate| candidate.name == "warehouse")
            .expect("warehouse Link")
            .required
    );
}
