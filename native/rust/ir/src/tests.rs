use super::{IrDocument, IrError};

const REPLENISHMENT_IR: &str =
    include_str!("../../../../conformance/corpus-a/ir/replenishment.ir.json");
const WAREHOUSE_VARIANT_IR: &str =
    include_str!("../../../../conformance/ir-minimal/samples/variant/warehouse-v1.1.0.ir.json");
const HANDOVER_EXPECTATIONS: &str =
    include_str!("../../../../conformance/ir-minimal/expected.json");

fn oracle_sample(category: &str) -> serde_json::Value {
    serde_json::from_str::<serde_json::Value>(HANDOVER_EXPECTATIONS)
        .expect("independent handover oracle should be valid JSON")["samples"]
        .as_array()
        .expect("oracle samples should be an array")
        .iter()
        .find(|sample| sample["category"] == category)
        .cloned()
        .unwrap_or_else(|| panic!("oracle should contain a {category} sample"))
}

fn assert_product_matches_oracle(document: &IrDocument, observations: &serde_json::Value) {
    let root = &observations["root"];
    let identity = root["identity"]
        .as_str()
        .expect("oracle identity should be a string");
    let version = root["version"]
        .as_str()
        .expect("oracle version should be a string");
    let product = document
        .object_type(identity, version)
        .expect("oracle Product revision should exist");

    assert_eq!(product.identity, identity);
    assert_eq!(product.version, version);
    assert_eq!(
        product.kind,
        root["kind"]
            .as_str()
            .expect("oracle kind should be a string")
    );
    assert_eq!(
        product.owner.identity,
        observations["owner"]["identity"]
            .as_str()
            .expect("oracle owner identity should be a string")
    );
    assert_eq!(
        product.owner.version,
        observations["owner"]["version"]
            .as_str()
            .expect("oracle owner version should be a string")
    );
    assert_eq!(
        product.exported,
        observations["exported"]
            .as_bool()
            .expect("oracle export flag should be boolean")
    );

    let expected_fields = observations["fields"]
        .as_array()
        .expect("oracle fields should be an array");
    assert_eq!(product.fields.len(), expected_fields.len());
    for (field, expected) in product.fields.iter().zip(expected_fields) {
        assert_eq!(
            field.name,
            expected["name"]
                .as_str()
                .expect("field name should be a string")
        );
        assert_eq!(
            field.logical_type,
            expected["logicalType"]
                .as_str()
                .expect("logical type should be a string")
        );
    }

    let expected_links = observations["links"]
        .as_array()
        .expect("oracle links should be an array");
    assert_eq!(product.links.len(), expected_links.len());
    for expected in expected_links {
        let name = expected["name"]
            .as_str()
            .expect("link name should be a string");
        let link = product
            .links
            .iter()
            .find(|link| link.name == name)
            .unwrap_or_else(|| panic!("oracle link {name} should exist"));
        assert_eq!(
            link.cardinality,
            expected["cardinality"]
                .as_str()
                .expect("link cardinality should be a string")
        );
        assert_eq!(
            link.required,
            expected["required"]
                .as_bool()
                .expect("link required should be boolean")
        );
        assert_eq!(
            link.navigable,
            expected["navigable"]
                .as_bool()
                .expect("link navigable should be boolean")
        );
        assert_eq!(
            link.visibility,
            expected["visibility"]
                .as_str()
                .expect("link visibility should be a string")
        );
        assert_eq!(
            link.target.kind,
            expected["target"]["kind"]
                .as_str()
                .expect("target kind should be a string")
        );
        assert_eq!(
            link.target.identity,
            expected["target"]["identity"]
                .as_str()
                .expect("target identity should be a string")
        );
        assert_eq!(
            link.target.version,
            expected["target"]["version"]
                .as_str()
                .expect("target version should be a string")
        );
    }
}

#[test]
fn loads_canonical_product_facts_from_independent_oracle() {
    let document = IrDocument::load_str(REPLENISHMENT_IR).expect("canonical IR should load");
    let valid = oracle_sample("valid");
    assert_product_matches_oracle(&document, &valid["observations"]);
}

#[test]
fn valid_version_variant_changes_exact_reader_lookup() {
    let document = IrDocument::load_str(WAREHOUSE_VARIANT_IR).expect("version variant should load");
    let variant = oracle_sample("valid-variant");
    assert_product_matches_oracle(&document, &variant["observations"]);
    assert!(document
        .object_type("replenishment.warehouse", "1.0.0")
        .is_none());
    assert!(document
        .object_type("replenishment.warehouse", "1.1.0")
        .is_some());
}

#[test]
fn loads_corpus_product_facts_and_owner() {
    let document = IrDocument::load_str(REPLENISHMENT_IR).expect("corpus IR should load");
    let product = document
        .object_type("replenishment.product", "1.0.0")
        .expect("product v1.0.0 should exist");
    assert_eq!(
        document.owner("replenishment.product", "1.0.0"),
        Some("replenishment.catalog")
    );
    assert!(product.fields.iter().any(|field| {
        field.name == "target_stock" && field.logical_type == "int" && field.required.is_none()
    }));
    for (name, identity) in [
        ("warehouse", "replenishment.warehouse"),
        ("supplier", "replenishment.supplier"),
    ] {
        let link = product
            .links
            .iter()
            .find(|link| link.name == name)
            .expect("link should exist");
        assert!(link.required);
        assert_eq!(link.target.kind, "ObjectType");
        assert_eq!(link.target.identity, identity);
        assert_eq!(link.target.version, "1.0.0");
    }
    for identity in ["replenishment.supplier", "replenishment.warehouse"] {
        assert!(document
            .object_type(identity, "1.0.0")
            .expect("linkless object type should exist")
            .links
            .is_empty());
    }
}

#[test]
fn lookups_are_exact_and_metadata_variant_changes_targets() {
    let document = IrDocument::load_str(WAREHOUSE_VARIANT_IR).expect("variant IR should load");
    assert!(document
        .object_type("replenishment.warehouse", "1.1.0")
        .is_some());
    assert!(document
        .object_type("replenishment.warehouse", "1.0.0")
        .is_none());
    let product = document
        .object_type("replenishment.product", "1.0.0")
        .expect("variant product should exist");
    let warehouse = product
        .links
        .iter()
        .find(|link| link.name == "warehouse")
        .unwrap();
    assert_eq!(warehouse.target.version, "1.1.0");
    assert!(document
        .object_type("replenishment.product", "9.9.9")
        .is_none());
    assert!(document
        .object_type("replenishment.product", "1.0")
        .is_none());
}

#[test]
fn rejects_wrong_format() {
    let error = IrDocument::load_str(r#"{"irFormat":"codology.ir.minimal/2"}"#)
        .expect_err("unsupported format should fail");
    assert!(matches!(&error, IrError::WrongFormat { found } if found == "codology.ir.minimal/2"));
    assert!(error.to_string().contains("$.irFormat"));
}

#[test]
fn rejects_duplicate_object_type_identity_and_version() {
    let object_type = r#"{"identity":"product","version":"1","kind":"ObjectType","owner":{"identity":"catalog","version":"1"},"exported":true,"fields":[]}"#;
    let input = document(&format!("[{object_type},{object_type}]"));
    assert_error_at(&input, "$.objectTypes[1]", ExpectedError::DuplicateIdentity);
}

#[test]
fn rejects_missing_link_target_and_treats_omission_as_empty() {
    let input = linked_document("Missing", "ObjectType", false);
    assert_error_at(
        &input,
        "$.objectTypes[0].links[0].target",
        ExpectedError::MissingTarget,
    );
    // IR absence means empty; corpus digest pins provide tamper evidence, and codecs reject
    // payload references to undeclared links.
    let input = tampered_corpus(|doc| {
        doc["objectTypes"][0]
            .as_object_mut()
            .unwrap()
            .remove("links");
    });
    let document = IrDocument::load_str(&input).expect("absent Product links means empty");
    assert!(document
        .object_type("replenishment.product", "1.0.0")
        .expect("product should exist")
        .links
        .is_empty());
}

#[test]
fn rejects_link_target_kind_mismatch() {
    let input = linked_document("target", "Interface", true);
    assert_error_at(
        &input,
        "$.objectTypes[0].links[0].target",
        ExpectedError::WrongKindTarget,
    );
}

#[test]
fn rejects_missing_owner_and_fields_facts() {
    let object_type =
        r#"{"identity":"product","version":"1","kind":"ObjectType","exported":true,"fields":[]}"#;
    let input = document(&format!("[{object_type}]"));
    assert_error_at(&input, "$.objectTypes[0].owner", ExpectedError::MissingFact);
    let input = tampered_corpus(|doc| {
        doc["objectTypes"][0]
            .as_object_mut()
            .unwrap()
            .remove("fields");
    });
    assert_error_at(
        &input,
        "$.objectTypes[0].fields",
        ExpectedError::MissingFact,
    );
}

#[test]
fn tolerates_unknown_document_keys_and_loads_bytes() {
    let input = r#"{"irFormat":"codology.ir.minimal/1","futureExtension":true,"objectTypes":[],"modules":[],"interfaces":[],"compositions":[]}"#;
    let document = IrDocument::load_bytes(input.as_bytes()).expect("unknown key is tolerated");
    assert!(document.object_types.is_empty());
}

#[test]
fn missing_composition_member_uses_exact_identity_and_version() {
    let input = tampered_corpus(|doc| {
        doc["compositions"][0]["members"][0]["version"] = serde_json::json!("9.9.9");
    });
    assert_error_at(
        &input,
        "$.compositions[0].members[0]",
        ExpectedError::MissingTarget,
    );
}

#[test]
fn rejects_duplicate_interface_identity_and_version() {
    let input = tampered_corpus(|doc| {
        let duplicate = doc["interfaces"][0].clone();
        doc["interfaces"].as_array_mut().unwrap().push(duplicate);
    });
    assert_error_at(&input, "$.interfaces[1]", ExpectedError::DuplicateIdentity);
}

#[test]
fn rejects_duplicate_composition_identity_and_version() {
    let input = tampered_corpus(|doc| {
        let duplicate = doc["compositions"][0].clone();
        doc["compositions"].as_array_mut().unwrap().push(duplicate);
    });
    assert_error_at(
        &input,
        "$.compositions[1]",
        ExpectedError::DuplicateIdentity,
    );
}

#[test]
fn rejects_missing_interface_implementation_target() {
    let input = tampered_corpus(|doc| {
        doc["objectTypes"][0]["implements"] = serde_json::json!([{
            "identity": "replenishment.supply_head", "version": "9.9.9"
        }]);
    });
    assert_error_at(
        &input,
        "$.objectTypes[0].implements[0]",
        ExpectedError::MissingTarget,
    );
}

#[test]
fn rejects_missing_composition_contract() {
    let input = tampered_corpus(|doc| {
        doc["compositions"][0]["contract"]["version"] = serde_json::json!("9.9.9");
    });
    assert_error_at(
        &input,
        "$.compositions[0].contract",
        ExpectedError::MissingTarget,
    );
}

#[test]
fn rejects_missing_owner_module() {
    let input = tampered_corpus(|doc| {
        doc["objectTypes"][0]["owner"]["identity"] = serde_json::json!("replenishment.missing");
    });
    assert_error_at(
        &input,
        "$.objectTypes[0].owner",
        ExpectedError::MissingTarget,
    );
}

#[test]
fn rejects_definition_missing_from_owner_exports() {
    let input = tampered_corpus(|doc| {
        doc["modules"][0]["exports"]
            .as_array_mut()
            .unwrap()
            .retain(|export| {
                export["identity"].as_str() != Some("replenishment.product")
                    || export["version"].as_str() != Some("1.0.0")
            });
    });
    assert_error_at(&input, "$.modules[0].exports", ExpectedError::MissingTarget);
}

#[test]
fn rejects_interface_field_logical_type_mismatch() {
    let input = tampered_corpus(|doc| {
        doc["interfaces"][0]["fieldSpecs"][0]["logicalType"] = serde_json::json!("int");
    });
    assert_error_at(
        &input,
        "$.objectTypes[1].fields[0].logicalType",
        ExpectedError::MissingFact,
    );
}

#[test]
fn rejects_composition_member_that_does_not_implement_contract() {
    let input = tampered_corpus(|doc| {
        doc["compositions"][0]["members"][0]["identity"] =
            serde_json::json!("replenishment.product");
    });
    assert_error_at(
        &input,
        "$.compositions[0].members[0]",
        ExpectedError::MissingFact,
    );
}

#[test]
fn rejects_interface_missing_from_owner_exports() {
    let input = tampered_corpus(|doc| {
        doc["modules"][0]["exports"]
            .as_array_mut()
            .unwrap()
            .retain(|export| export["identity"].as_str() != Some("replenishment.supply_head"));
    });
    assert_error_at(&input, "$.modules[0].exports", ExpectedError::MissingTarget);
}

#[test]
fn rejects_composition_missing_from_owner_exports() {
    let input = tampered_corpus(|doc| {
        doc["modules"][0]["exports"]
            .as_array_mut()
            .unwrap()
            .retain(|export| export["identity"].as_str() != Some("replenishment.supply_heads"));
    });
    assert_error_at(&input, "$.modules[0].exports", ExpectedError::MissingTarget);
}

#[test]
fn rejects_owner_module_version_mismatch() {
    let input = tampered_corpus(|doc| {
        doc["objectTypes"][0]["owner"]["version"] = serde_json::json!("9.9.9");
    });
    assert_error_at(
        &input,
        "$.objectTypes[0].owner",
        ExpectedError::MissingTarget,
    );
}

#[test]
fn rejects_owner_export_version_mismatch() {
    let input = tampered_corpus(|doc| {
        let export = doc["modules"][0]["exports"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .find(|export| export["identity"].as_str() == Some("replenishment.product"))
            .unwrap();
        export["version"] = serde_json::json!("9.9.9");
    });
    assert_error_at(&input, "$.modules[0].exports", ExpectedError::MissingTarget);
}

#[test]
fn rejects_missing_interface_field_on_implementer() {
    let input = tampered_corpus(|doc| doc["objectTypes"][1]["fields"] = serde_json::json!([]));
    assert_error_at(
        &input,
        "$.objectTypes[1].fields",
        ExpectedError::MissingFact,
    );
}

enum ExpectedError {
    DuplicateIdentity,
    MissingTarget,
    WrongKindTarget,
    MissingFact,
}

fn assert_error_at(input: &str, path: &str, expected: ExpectedError) {
    let error = IrDocument::load_str(input).expect_err("tampered IR should fail");
    assert!(error.to_string().contains(path), "{error}");
    let matches = match expected {
        ExpectedError::DuplicateIdentity => matches!(&error, IrError::DuplicateIdentity { .. }),
        ExpectedError::MissingTarget => matches!(&error, IrError::MissingTarget { .. }),
        ExpectedError::WrongKindTarget => matches!(&error, IrError::WrongKindTarget { .. }),
        ExpectedError::MissingFact => matches!(&error, IrError::MissingFact { .. }),
    };
    assert!(matches, "{error:?}");
}

fn tampered_corpus(change: impl FnOnce(&mut serde_json::Value)) -> String {
    let mut value: serde_json::Value =
        serde_json::from_str(REPLENISHMENT_IR).expect("corpus IR should be valid JSON");
    change(&mut value);
    serde_json::to_string(&value).expect("tampered corpus should remain valid JSON")
}

fn document(object_types: &str) -> String {
    format!(
        r#"{{"irFormat":"codology.ir.minimal/1","objectTypes":{object_types},"modules":[{{"identity":"catalog","version":"1","exports":[{{"identity":"source","version":"1","kind":"ObjectType"}},{{"identity":"target","version":"1","kind":"ObjectType"}},{{"identity":"product","version":"1","kind":"ObjectType"}}]}}],"interfaces":[],"compositions":[]}}"#
    )
}

fn linked_document(target_identity: &str, target_kind: &str, include_target: bool) -> String {
    let source = format!(
        r#"{{"identity":"source","version":"1","kind":"ObjectType","owner":{{"identity":"catalog","version":"1"}},"exported":true,"fields":[],"links":[{{"name":"thing","cardinality":"one","required":true,"navigable":true,"visibility":"exported","target":{{"identity":"{target_identity}","version":"1","kind":"{target_kind}"}}}}]}}"#
    );
    let objects = if include_target {
        let target = r#"{"identity":"target","version":"1","kind":"ObjectType","owner":{"identity":"catalog","version":"1"},"exported":true,"fields":[]}"#;
        format!("[{source},{target}]")
    } else {
        format!("[{source}]")
    };
    document(&objects)
}
