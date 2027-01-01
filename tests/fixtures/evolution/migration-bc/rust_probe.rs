use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::process;

use codology_ir::IrDocument;
use codology_wire::{SeedRecord, SeedRef, SeedValue, WireError, decode_str, encode_str};
use replenishment_domain_b::{Product, SupplierRef, WarehouseRef};
use replenishment_domain_c::{
    PRODUCT_IDENTITY as C_PRODUCT_IDENTITY, PRODUCT_VERSION as C_PRODUCT_VERSION,
    SUPPLIER_IDENTITY as C_SUPPLIER_IDENTITY, SUPPLIER_VERSION as C_SUPPLIER_VERSION,
    WAREHOUSE_IDENTITY as C_WAREHOUSE_IDENTITY, WAREHOUSE_VERSION as C_WAREHOUSE_VERSION,
};
use replenishment_product_migration::application::{SafetyStockLoss, safety_stock_loss};
use replenishment_product_migration::{migrate, safety_stock_presence};

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    if args.len() < 3 {
        eprintln!("usage: migration-probe <source-ir> <destination-ir> <label=payload>...");
        process::exit(2);
    }
    let source_ir = load_ir(&args[0]);
    let destination_ir = load_ir(&args[1]);
    for case in &args[2..] {
        let Some((label, path)) = case.split_once('=') else {
            eprintln!("case argument must be label=path: {case}");
            process::exit(2);
        };
        let payload = fs::read_to_string(path).unwrap_or_else(|error| {
            eprintln!("cannot read {path}: {error}");
            process::exit(2);
        });
        run_case(label, &payload, &source_ir, &destination_ir);
    }
}

fn load_ir(path: &str) -> IrDocument {
    let bytes = fs::read(path).unwrap_or_else(|error| {
        eprintln!("cannot read IR {path}: {error}");
        process::exit(2);
    });
    IrDocument::load_bytes(&bytes).unwrap_or_else(|error| {
        eprintln!("invalid IR {path}: {error}");
        process::exit(2);
    })
}

fn raw_error_kind(error: &WireError) -> &'static str {
    match error {
        WireError::UnsupportedWireFormat { .. } => "UnsupportedWireFormat",
        WireError::UnknownDefinition { .. } => "UnknownDefinition",
        WireError::UnknownField { .. } => "UnknownField",
        WireError::MissingRequired { .. } => "MissingRequired",
        WireError::NullNotAllowed { .. } => "NullNotAllowed",
        WireError::BadInt64 { .. } => "BadInt64",
        WireError::WrongValueType { .. } => "WrongValueType",
        WireError::RefMismatch { .. } => "RefMismatch",
        WireError::BadRefKey { .. } => "BadRefKey",
        WireError::UnsupportedLogicalType { .. } => "UnsupportedLogicalType",
    }
}

fn canonical_error_kind(error: &WireError) -> &'static str {
    match error {
        WireError::MissingRequired { .. } => "missing_required",
        WireError::WrongValueType { .. } => "wrong_type",
        WireError::BadInt64 { .. } => "integer_out_of_range",
        WireError::RefMismatch { .. } => "reference_mismatch",
        WireError::UnknownField { .. } => "unknown_field",
        WireError::NullNotAllowed { .. } => "null_not_allowed",
        WireError::UnsupportedWireFormat { .. } => "unsupported_wire_format",
        WireError::UnknownDefinition { .. } => "unknown_definition",
        WireError::BadRefKey { .. } => "bad_reference_key",
        WireError::UnsupportedLogicalType { .. } => "unsupported_logical_type",
    }
}

fn int_field(record: &SeedRecord, name: &str) -> i64 {
    match record.values.get(name) {
        Some(SeedValue::Int(value)) => *value,
        other => {
            eprintln!("field {name} is not an integer: {other:?}");
            process::exit(2);
        }
    }
}

fn text_field<'a>(record: &'a SeedRecord, name: &str) -> &'a str {
    match record.values.get(name) {
        Some(SeedValue::Text(value)) => value.as_str(),
        other => {
            eprintln!("field {name} is not text: {other:?}");
            process::exit(2);
        }
    }
}

fn ref_name<'a>(record: &'a SeedRecord, name: &str) -> &'a str {
    match record.values.get(name) {
        Some(SeedValue::Ref(reference)) => match reference.key.get("name") {
            Some(SeedValue::Text(value)) => value.as_str(),
            other => {
                eprintln!("reference {name} key is not text: {other:?}");
                process::exit(2);
            }
        },
        other => {
            eprintln!("field {name} is not a reference: {other:?}");
            process::exit(2);
        }
    }
}

fn decode_product(record: &SeedRecord) -> Product {
    Product {
        name: text_field(record, "name").to_owned(),
        on_hand: int_field(record, "on_hand"),
        reserved_stock: int_field(record, "reserved_stock"),
        target_stock: int_field(record, "target_stock"),
        safety_stock: record.values.get("safety_stock").map(|value| match value {
            SeedValue::Int(inner) => *inner,
            other => {
                eprintln!("safety_stock is not an integer: {other:?}");
                process::exit(2);
            }
        }),
        supplier: SupplierRef {
            name: ref_name(record, "supplier").to_owned(),
        },
        warehouse: WarehouseRef {
            name: ref_name(record, "warehouse").to_owned(),
        },
    }
}

fn seed_ref(identity: &str, version: &str, name: &str) -> SeedValue {
    SeedValue::Ref(SeedRef {
        kind: "ObjectType".to_owned(),
        identity: identity.to_owned(),
        version: version.to_owned(),
        key: BTreeMap::from([("name".to_owned(), SeedValue::Text(name.to_owned()))]),
    })
}

fn encode_destination(
    destination_ir: &IrDocument,
    destination: &replenishment_domain_c::Product,
) -> String {
    let mut values = BTreeMap::new();
    values.insert("name".to_owned(), SeedValue::Text(destination.name.clone()));
    values.insert("on_hand".to_owned(), SeedValue::Int(destination.on_hand));
    values.insert(
        "reserved_stock".to_owned(),
        SeedValue::Int(destination.reserved_stock),
    );
    values.insert(
        "reorder_target".to_owned(),
        SeedValue::Int(destination.reorder_target),
    );
    values.insert(
        "supplier".to_owned(),
        seed_ref(
            C_SUPPLIER_IDENTITY,
            C_SUPPLIER_VERSION,
            &destination.supplier.name,
        ),
    );
    values.insert(
        "warehouse".to_owned(),
        seed_ref(
            C_WAREHOUSE_IDENTITY,
            C_WAREHOUSE_VERSION,
            &destination.warehouse.name,
        ),
    );
    let record = SeedRecord {
        identity: C_PRODUCT_IDENTITY.to_owned(),
        version: C_PRODUCT_VERSION.to_owned(),
        values,
    };
    encode_str(destination_ir, &record).unwrap_or_else(|error| {
        eprintln!("cannot encode C destination: {error}");
        process::exit(2);
    })
}

fn ref_summary(value: Option<&serde_json::Value>) -> String {
    let Some(serde_json::Value::Object(object)) = value else {
        eprintln!("encoded reference is missing");
        process::exit(2);
    };
    let kind = object
        .get("kind")
        .and_then(serde_json::Value::as_str)
        .unwrap_or("?");
    let identity = object
        .get("identity")
        .and_then(serde_json::Value::as_str)
        .unwrap_or("?");
    let version = object
        .get("version")
        .and_then(serde_json::Value::as_str)
        .unwrap_or("?");
    let name = object
        .get("key")
        .and_then(serde_json::Value::as_object)
        .and_then(|key| key.get("name"))
        .and_then(serde_json::Value::as_str)
        .unwrap_or("?");
    format!("{kind}:{identity}@{version}#{name}")
}

fn run_case(
    label: &str,
    payload: &str,
    source_ir: &IrDocument,
    destination_ir: &IrDocument,
) {
    let record = match decode_str(source_ir, payload) {
        Ok(record) => record,
        Err(error) => {
            println!(
                concat!(
                    "CASE\tcase={}\tstatus=rejected\tstage=source\traw_kind={}\t",
                    "kind={}\tmissing_mapping=false\thas_destination=false"
                ),
                label,
                raw_error_kind(&error),
                canonical_error_kind(&error)
            );
            return;
        }
    };
    let source = decode_product(&record);
    let destination = match migrate(&source) {
        Ok(destination) => destination,
        Err(error) => {
            println!(
                concat!(
                    "CASE\tcase={}\tstatus=rejected\tstage=migration\traw_kind={}\t",
                    "kind={}\tmissing_mapping={}\thas_destination=false"
                ),
                label,
                error.kind(),
                error.kind(),
                error.kind() == "missing_mapping"
            );
            return;
        }
    };
    let available = destination
        .on_hand
        .checked_sub(destination.reserved_stock)
        .unwrap_or_else(|| {
            eprintln!("available stock overflow");
            process::exit(2);
        });
    let shortage = destination
        .reorder_target
        .checked_sub(available)
        .unwrap_or_else(|| {
            eprintln!("shortage overflow");
            process::exit(2);
        })
        .max(0);
    let (loss_kind, loss_value) = match safety_stock_loss(&safety_stock_presence(&source)) {
        SafetyStockLoss::Absent => ("absent", "none".to_owned()),
        SafetyStockLoss::DiscardedValue(value) => ("discarded_value", value.to_string()),
    };
    let encoded = encode_destination(destination_ir, &destination);
    let parsed: serde_json::Value = serde_json::from_str(&encoded).unwrap_or_else(|error| {
        eprintln!("encoded destination is not JSON: {error}");
        process::exit(2);
    });
    let fields = parsed
        .get("fields")
        .and_then(serde_json::Value::as_object)
        .unwrap_or_else(|| {
            eprintln!("encoded destination lacks fields");
            process::exit(2);
        });
    let encoded_reorder = fields
        .get("reorder_target")
        .and_then(serde_json::Value::as_str)
        .unwrap_or_else(|| {
            eprintln!("encoded destination lacks reorder_target");
            process::exit(2);
        });
    println!(
        concat!(
            "CASE\tcase={}\tstatus=ok\tname={}\ton_hand={}\treserved_stock={}\t",
            "reorder_target={}\twarehouse={}\tsupplier={}\tavailable={}\tshortage={}\t",
            "has_target_stock=false\thas_safety_stock=false\tencoded_reorder={}\t",
            "encoded_has_target_stock={}\tencoded_has_safety_stock={}\t",
            "encoded_supplier={}\tencoded_warehouse={}\tsafety_loss_kind={}\t",
            "safety_loss_value={}"
        ),
        label,
        destination.name,
        destination.on_hand,
        destination.reserved_stock,
        destination.reorder_target,
        destination.warehouse.name,
        destination.supplier.name,
        available,
        shortage,
        encoded_reorder,
        fields.contains_key("target_stock"),
        fields.contains_key("safety_stock"),
        ref_summary(fields.get("supplier")),
        ref_summary(fields.get("warehouse")),
        loss_kind,
        loss_value
    );
}
