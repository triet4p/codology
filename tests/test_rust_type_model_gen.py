from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import cast

import pytest

from codology.author.rust_type_model_gen import generate_rust_type_model
from codology.model.structural_ir import StructuralIrError, read_structural_ir

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-type-model.json"
EXPORT_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-export.json"

CONSUMER_SOURCE = r"""
use domain_model::*;

fn warehouse_key(reference: &WarehouseRef) -> &str { &reference.key }
fn supplier_key(reference: &SupplierRef) -> &str { &reference.key }

fn main() {
    let product = Product {
        sku: "SKU-1".into(),
        on_hand: 9007199254740993,
        status: ProductStatusEnum::BackOrder,
        channel: Some(ProductChannelEnum("partner".into())),
        note: DomainFieldState::Value("rush".into()),
        backorder_reason: None,
        r#type: "physical".into(),
        order_id: "ORD-7".into(),
        price: Money { amount: 1999, currency: "USD".into() },
        dimensions: ProductDimensionsValue {
            size: 3,
            label: ProductDimensionsLabelValue { r#type: "box".into() },
        },
        backups: vec![
            WarehouseRef { key: "WH-02".into() },
            WarehouseRef { key: "WH-01".into() },
            WarehouseRef { key: "WH-02".into() },
        ],
        supplier: SupplierRef { key: "SU-01".into() },
        warehouse: WarehouseRef { key: "WH-01".into() },
    };
    assert_eq!(product.on_hand, 9007199254740993_i64);
    assert_eq!(product.status, ProductStatusEnum::BackOrder);
    assert_eq!(product.channel.as_ref().unwrap().0, "partner");
    assert_eq!(product.backorder_reason, None);
    match &product.note {
        DomainFieldState::Missing => panic!("note must be present"),
        DomainFieldState::Null => panic!("note must not be null"),
        DomainFieldState::Value(text) => assert_eq!(text, "rush"),
    }
    let missing_note: DomainFieldState<String> = DomainFieldState::Missing;
    let null_note: DomainFieldState<String> = DomainFieldState::Null;
    assert!(missing_note.is_missing() && missing_note.value().is_none());
    assert!(null_note.is_null() && null_note.value().is_none());
    let absent_channel = Product {
        channel: None,
        note: DomainFieldState::Null,
        backorder_reason: Some("awaiting stock".into()),
        ..product.clone()
    };
    assert!(absent_channel.channel.is_none());
    assert!(absent_channel.note.is_null());
    assert_eq!(absent_channel.backorder_reason.as_deref(), Some("awaiting stock"));
    assert_eq!(product.price.amount, 1999);
    assert_eq!(product.price.currency, "USD");
    assert_eq!(product.dimensions.size, 3);
    assert_eq!(product.dimensions.label.r#type, "box");
    assert_eq!(product.r#type, "physical");
    assert_eq!(product.order_id, "ORD-7");
    assert_eq!(product.backups.len(), 3);
    assert_eq!(product.backups[0].key, "WH-02");
    assert_eq!(product.backups[1].key, "WH-01");
    assert_eq!(product.backups[2].key, "WH-02");
    assert_eq!(warehouse_key(&product.warehouse), "WH-01");
    assert_eq!(supplier_key(&product.supplier), "SU-01");
    assert_eq!(WarehouseRef::TARGET_IDENTITY, "domain.warehouse");
    assert_eq!(SupplierRef::TARGET_IDENTITY, "domain.supplier");
    assert_eq!(WarehouseRef::TARGET_VERSION, "1.0.0");
    assert_eq!(SupplierRef::TARGET_VERSION, "1.0.0");
    assert_eq!(WarehouseRef::KEY_TYPE, Some("WH"));
    assert_eq!(SupplierRef::KEY_TYPE, Some("SU"));

    let mut tree = TreeNode { label: "root".into(), next: None };
    tree.next = Some(Box::new(TreeNode { label: "child".into(), next: None }));
    assert_eq!(tree.next.as_ref().unwrap().label, "child");

    let warehouse = Warehouse {
        name: "WH-01".into(),
        supplier: Some(SupplierRef { key: "SU-01".into() }),
    };
    let supplier = Supplier {
        name: "SU-01".into(),
        home_warehouse: Some(WarehouseRef { key: "WH-01".into() }),
    };
    assert_eq!(warehouse_key(supplier.home_warehouse.as_ref().unwrap()), warehouse.name);
    assert_eq!(supplier_key(warehouse.supplier.as_ref().unwrap()), supplier.name);

    assert_eq!(PRODUCT_IDENTITY, "domain.product");
    assert_eq!(PRODUCT_VERSION, "1.0.0");
    assert_eq!(PRODUCT_KEY_TYPE, Some("SKU"));
    assert_eq!(PRODUCT_STATUS_ENUM_OPEN, false);
    assert_eq!(PRODUCT_STATUS_ENUM_MEMBERS, &["active", "back_order", "discontinued"]);
    assert_eq!(PRODUCT_CHANNEL_ENUM_OPEN, true);
    assert_eq!(PRODUCT_DIMENSIONS_LABEL_VALUE_WIRE_PATH, "dimensions/label");
    assert_eq!(PRODUCT_RELATIONSHIPS.len(), 3);

    let wh = domain_relationship_metadata("domain.product", "1.0.0", "warehouse").unwrap();
    assert_eq!(wh.target_identity, "domain.warehouse");
    assert_eq!(wh.target_version, "1.0.0");
    assert_eq!(wh.target_kind, "ObjectType");
    assert_eq!(wh.cardinality, "one");
    assert!(wh.required && wh.navigable);
    assert_eq!(wh.visibility, "exported");
    let backups = domain_relationship_metadata("domain.product", "1.0.0", "backups").unwrap();
    assert_eq!(backups.cardinality, "many");
    let cycle = domain_relationship_metadata("domain.supplier", "1.0.0", "home_warehouse").unwrap();
    assert_eq!(cycle.target_identity, "domain.warehouse");
    assert!(domain_relationship_metadata("domain.product", "1.0.0", "absent").is_none());
    println!("CONSUMER_OK");
}
"""

MIXED_REF_SOURCE = r"""
use domain_model::*;

fn accept_warehouse(reference: WarehouseRef) -> String { reference.key }

fn main() {
    let supplier: SupplierRef = SupplierRef { key: "SU-01".into() };
    println!("{}", accept_warehouse(supplier));
}
"""


def _fixture() -> dict[str, object]:
    return cast(dict[str, object], json.loads(FIXTURE.read_text(encoding="utf-8")))


def _write_crate(root: Path, generated: str, main_source: str) -> None:
    (root / "Cargo.toml").write_text(
        '[package]\nname = "domain_model"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src" / "lib.rs").write_text(generated, encoding="utf-8")
    (root / "src" / "bin").mkdir(parents=True, exist_ok=True)
    (root / "src" / "bin" / "consumer.rs").write_text(main_source, encoding="utf-8")
    (root / "src" / "bin" / "mixed_refs.rs").write_text(MIXED_REF_SOURCE, encoding="utf-8")


def _cargo(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(root / "target")
    return subprocess.run(
        ["cargo", *args, "--offline", "--manifest-path", str(root / "Cargo.toml")],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _scratch(prefix: str) -> Path:
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=scratch_root))


def test_consumer_compiles_unmodified_generated_types_and_uses_distinct_refs() -> None:
    generated = generate_rust_type_model(_fixture())
    scratch = _scratch("rust-type-model-")
    try:
        _write_crate(scratch, generated, CONSUMER_SOURCE)
        run = _cargo(scratch, "run", "--quiet", "--bin", "consumer")
        assert run.returncode == 0, run.stderr
        assert "CONSUMER_OK" in run.stdout
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_mixing_ref_types_is_rejected_at_compile_time() -> None:
    generated = generate_rust_type_model(_fixture())
    scratch = _scratch("rust-type-model-reject-")
    try:
        _write_crate(scratch, generated, CONSUMER_SOURCE)
        run = _cargo(scratch, "build", "--bin", "mixed_refs")
        assert run.returncode != 0, "assigning SupplierRef to WarehouseRef must fail to compile"
        assert "mismatched types" in run.stderr
        assert "WarehouseRef" in run.stderr and "SupplierRef" in run.stderr
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_metadata_change_in_valid_ir_is_reflected_in_generated_reader_surface() -> None:
    document = _fixture()
    product = next(
        item
        for item in cast(list[dict[str, object]], document["objectTypes"])
        if item["identity"] == "domain.product"
    )
    product["keyType"] = "SKU-REV"
    link = next(
        item
        for item in cast(list[dict[str, object]], product["links"])
        if item["name"] == "warehouse"
    )
    link["cardinality"] = "many"
    read_structural_ir(json.dumps(document))
    generated = generate_rust_type_model(document)

    reader = r"""
use domain_model::*;
fn main() {
    assert_eq!(PRODUCT_KEY_TYPE, Some("SKU-REV"));
    let rel = domain_relationship_metadata("domain.product", "1.0.0", "warehouse").unwrap();
    assert_eq!(rel.cardinality, "many");
    assert_eq!(rel.target_identity, "domain.warehouse");
    println!("METADATA_OK");
}
"""
    scratch = _scratch("rust-type-model-metadata-")
    try:
        _write_crate(scratch, generated, reader)
        run = _cargo(scratch, "run", "--quiet", "--bin", "consumer")
        assert run.returncode == 0, run.stderr
        assert "METADATA_OK" in run.stdout
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_generation_is_canonical_and_declaration_order_independent() -> None:
    document = _fixture()
    expected = generate_rust_type_model(document)
    assert expected == generate_rust_type_model(json.dumps(document))
    assert expected == generate_rust_type_model(json.dumps(document).encode("utf-8"))

    for seed in range(6):
        shuffled = copy.deepcopy(document)
        rng = random.Random(seed)
        for collection in ("modules", "objectTypes", "values", "interfaces", "compositions"):
            cast(list[object], shuffled[collection]).reverse()
        for section in ("objectTypes", "values"):
            for definition in cast(list[dict[str, object]], shuffled[section]):
                for key in ("fields", "links"):
                    if key in definition:
                        items = cast(list[object], definition[key])
                        rng.shuffle(items)
                for field in cast(list[dict[str, object]], definition["fields"]):
                    nested = cast(dict[str, object], field["type"])
                    if nested.get("kind") == "inlineValue":
                        rng.shuffle(cast(list[object], nested["fields"]))
        generated = generate_rust_type_model(shuffled)

        def _body(text: str) -> str:
            return "\n".join(
                line
                for line in text.splitlines()
                if not line.startswith("//! Source IR:") and "SOURCE_IR_SHA256" not in line
            )

        body = _body(generated)
        expected_body = _body(expected)
        assert body == expected_body


def test_export_fixture_with_recursive_value_and_inline_values_compiles() -> None:
    generated = generate_rust_type_model(EXPORT_FIXTURE.read_text(encoding="utf-8"))
    assert "pub next: DomainFieldState<Box<TreeNode>>," in generated
    assert "pub struct ProductReceiptLabelValue {" in generated
    assert "pub struct ProductShippingLabelValue {" in generated
    assert "pub warehouse: WarehouseRef," in generated
    assert "pub supplier: SupplierRef," in generated
    assert "pub audit: Option<Vec<PrivateNoteRef>>," in generated
    scratch = _scratch("rust-type-model-export-")
    try:
        lib_path = scratch / "lib.rs"
        meta_path = scratch / "lib.rmeta"
        lib_path.write_text(generated, encoding="utf-8")
        rustc = subprocess.run(
            [
                "rustc",
                "--crate-type",
                "lib",
                "--edition",
                "2021",
                "--emit=metadata",
                str(lib_path),
                "-o",
                str(meta_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert rustc.returncode == 0, rustc.stderr
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_historical_rust_generator_and_package_pins_are_unchanged() -> None:
    expected = {
        "src/codology/author/rust_domain_gen.py": (
            "1683821d558445bb6b66572729c8d3ceb0b730affbf3f65a884b674ff1fbff44"
        ),
        "native/rust/generated/replenishment-domain/src/lib.rs": (
            "216655021788e62904ddf3120ab1a7ad91c88ce0217a0ecc18b01e97fa3dd687"
        ),
        "conformance/corpus-a/ir/replenishment.ir.json": (
            "171c67af7b3b1aa885d37201836c7b55b4e02c9a5c163fe629a7ba281980525d"
        ),
        "conformance/corpus-a/manifest.json": (
            "a75be1a6dcaa31cc5bd469664ff5faaf1727b02ac1bf3016d43e0cce9e54595c"
        ),
    }
    for relative, digest in expected.items():
        assert hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() == digest


def test_malformed_json_raises_structured_diagnostic_and_writes_nothing() -> None:
    scratch = _scratch("rust-type-model-invalid-")
    try:
        bad_inputs: tuple[str | bytes, ...] = (
            "not json",
            b"not json",
            b"\xff\xfe",
            '{"irFormat":',
            b'{"irFormat":',
        )
        for bad in bad_inputs:
            output = scratch / "lib.rs"
            with pytest.raises(StructuralIrError) as raised:
                output.write_text(generate_rust_type_model(bad), encoding="utf-8")
            assert raised.value.code == "invalid_json"
            assert isinstance(raised.value.path, str)
            assert "invalid_json at JSON Pointer" in str(raised.value)
            assert not output.exists()
        output = scratch / "empty.rs"
        with pytest.raises(StructuralIrError) as raised:
            output.write_text(generate_rust_type_model("{}"), encoding="utf-8")
        assert raised.value.code == "invalid_document"
        assert not output.exists()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_optional_nullable_field_uses_three_state_presence() -> None:
    document = _fixture()
    product = next(
        item
        for item in cast(list[dict[str, object]], document["objectTypes"])
        if item["identity"] == "domain.product"
    )
    channel = next(
        item
        for item in cast(list[dict[str, object]], product["fields"])
        if item["name"] == "channel"
    )
    channel["required"] = False
    channel["nullable"] = True
    read_structural_ir(json.dumps(document))
    generated = generate_rust_type_model(document)
    assert "pub channel: DomainFieldState<ProductChannelEnum>," in generated
    assert "pub note: DomainFieldState<String>," in generated
    assert "pub backorder_reason: Option<String>," in generated
    assert "pub sku: String," in generated

    reader = r"""
use domain_model::*;
fn main() {
    let states = [
        DomainFieldState::<String>::Missing,
        DomainFieldState::Null,
        DomainFieldState::Value("present".into()),
    ];
    assert!(states[0].is_missing() && states[0].value().is_none());
    assert!(states[1].is_null() && states[1].value().is_none());
    assert_eq!(states[2].value().map(String::as_str), Some("present"));
    let channel = DomainFieldState::<ProductChannelEnum>::Null;
    assert!(channel.is_null());
    println!("THREE_STATE_OK");
}
"""
    scratch = _scratch("rust-type-model-three-state-")
    try:
        _write_crate(scratch, generated, reader)
        run = _cargo(scratch, "run", "--quiet", "--bin", "consumer")
        assert run.returncode == 0, run.stderr
        assert "THREE_STATE_OK" in run.stdout
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
