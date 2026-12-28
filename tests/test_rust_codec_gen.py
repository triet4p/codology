from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, cast

import pytest

from codology.author.rust_codec_gen import RustCodecError, generate_rust_codec_package
from codology.model.structural_ir import read_structural_ir

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-codec.json"
EXPORT_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-export.json"
EXCHANGE_VECTORS = ROOT / "tests" / "fixtures" / "cross-codec-exchange-vectors.json"

CONSUMER_SOURCE = r"""
use domain_codec_package::*;
use std::env;
use std::fs;
use std::sync::atomic::{AtomicUsize, Ordering};

static COMPUTE_CALLS: AtomicUsize = AtomicUsize::new(0);

fn scaled_decimal(text: &str, scale: usize) -> i128 {
    let (negative, digits) = match text.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, text),
    };
    let (integer, fraction) = match digits.split_once('.') {
        Some((head, tail)) => (head, tail),
        None => (digits, ""),
    };
    assert_eq!(fraction.len(), scale, "exact decimal scale must be preserved");
    assert!(integer.bytes().all(|byte| byte.is_ascii_digit()));
    assert!(fraction.bytes().all(|byte| byte.is_ascii_digit()));
    let units: i128 = format!("{integer}{fraction}").parse().expect("exact integer units");
    if negative { -units } else { units }
}

fn display_decimal(units: i128, scale: usize) -> String {
    let negative = units < 0;
    let digits = units.unsigned_abs().to_string();
    let width = scale + 1;
    let padded = if digits.len() >= width {
        digits
    } else {
        format!("{:0>width$}", digits, width = width)
    };
    let split = padded.len() - scale;
    let (integer, fraction) = padded.split_at(split);
    format!("{}{}.{}", if negative { "-" } else { "" }, integer, fraction)
}

fn displayable_available(product: &Product) -> (String, String) {
    COMPUTE_CALLS.fetch_add(1, Ordering::SeqCst);
    let on_hand = scaled_decimal(&product.on_hand, 2);
    let reserved = scaled_decimal(&product.stock.reserved, 2);
    let backorder = scaled_decimal(&product.stock.backorder, 2);
    let available_units = on_hand - reserved - backorder;
    let price_units = scaled_decimal(&product.unit_price, 2);
    (
        display_decimal(available_units, 2),
        display_decimal(available_units * price_units, 4),
    )
}

fn main() {
    let args: Vec<String> = env::args().collect();
    match args[1].as_str() {
        "valid" => {
            let wire_text = fs::read_to_string(&args[2]).unwrap();
            let product = decode_product(&wire_text).expect("valid payload must decode");
            let (available, money_total) = displayable_available(&product);
            assert_eq!(product.sku, "SKU-1");
            assert_eq!(product.seq, 9007199254740993_i64);
            assert!(product.active_flag);
            assert_eq!(product.unit_price, "12.50");
            assert_eq!(product.on_hand, "9007199254740993.25");
            assert_eq!(product.status, ProductStatusEnum::Active);
            assert_eq!(product.channel.as_ref().unwrap().0, "archived");
            match &product.note {
                DomainFieldState::Value(text) => assert_eq!(text, "rush"),
                _ => panic!("note must be a present value"),
            }
            assert_eq!(product.backorder_reason, None);
            assert_eq!(product.r#type, "physical");
            assert_eq!(product.order_id, "ORD-7");
            assert_eq!(product.stock.reserved, "12.50");
            assert_eq!(product.stock.backorder, "0.25");
            assert_eq!(product.stock.updated_at, "2026-01-01T00:00:00.000000Z");
            assert_eq!(product.dimensions.size, 9007199254740993_i64);
            assert_eq!(product.dimensions.label.r#type, "box");
            assert_eq!(product.received_on, "2026-12-28");
            assert_eq!(product.lead_time, Some(3600000000_i64));
            assert_eq!(product.warehouse.key, "WH-01");
            assert_eq!(product.supplier.key, "SU-01");
            assert_eq!(product.backups.len(), 2);
            assert_eq!(product.backups[0].key, "WH-01");
            assert_eq!(product.backups[1].key, "WH-02");
            assert_eq!(WarehouseRef::TARGET_KIND, "ObjectType");
            let rel = domain_relationship_metadata(
                PRODUCT_IDENTITY, PRODUCT_VERSION, "warehouse"
            ).unwrap();
            assert_eq!(rel.target_kind, "ObjectType");
            assert_eq!(rel.target_identity, "domain.warehouse");

            let encoded = encode_product(&product).expect("encode validated product");
            assert_eq!(encoded["fields"]["seq"], "9007199254740993");
            assert_eq!(
                encoded["fields"]["unit_price"],
                serde_json::json!({
                    "minor_units": "1250",
                    "currency": "USD",
                    "minor_unit_scale": "2"
                })
            );
            assert_eq!(encoded["fields"]["on_hand"], "9007199254740993.25");
            assert_eq!(encoded["fields"]["stock"]["reserved"], "12.50");
            assert_eq!(encoded["fields"]["stock"]["updated_at"], "2026-01-01T00:00:00.000000Z");
            assert_eq!(encoded["fields"]["received_on"], "2026-12-28");
            assert_eq!(encoded["fields"]["lead_time"]["value"], "3600000000");
            assert_eq!(encoded["fields"]["lead_time"]["unit"], "microsecond");
            assert_eq!(encoded["fields"]["backorder_reason"], serde_json::Value::Null);
            assert_eq!(encoded["fields"]["note"], "rush");

            let expected_text = fs::read_to_string(&args[3]).unwrap();
            let expected_wire: serde_json::Value = serde_json::from_str(&expected_text).unwrap();
            assert_eq!(
                codec_canonical_wire_bytes(&encoded),
                codec_canonical_wire_bytes(&expected_wire)
            );
            let redecoded = decode_product(&encoded.to_string()).expect("round-trip decode");
            assert_eq!(redecoded, product);
            assert_eq!(displayable_available(&redecoded), (available.clone(), money_total.clone()));

            let missing = Product {
                note: DomainFieldState::Missing,
                channel: None,
                backorder_reason: Some("awaiting stock".into()),
                lead_time: None,
                ..product.clone()
            };
            let enc_missing = encode_product(&missing).expect("encode missing presence");
            assert!(enc_missing["fields"].get("note").is_none());
            assert!(enc_missing["fields"].get("channel").is_none());
            assert!(enc_missing["fields"].get("lead_time").is_none());
            assert_eq!(enc_missing["fields"]["backorder_reason"], "awaiting stock");
            assert_eq!(decode_product(&enc_missing.to_string()).unwrap(), missing);

            let null_note = Product { note: DomainFieldState::Null, ..product.clone() };
            let enc_null = encode_product(&null_note).expect("encode explicit null");
            assert_eq!(enc_null["fields"]["note"], serde_json::Value::Null);
            assert_eq!(decode_product(&enc_null.to_string()).unwrap(), null_note);

            let canonical_text = fs::read_to_string(&args[3]).unwrap();
            for (minor_units, expected_amount, expected_total) in [
                ("0", "0.00", "0.0000"),
                ("5", "0.05", "450359962737049.0250"),
                ("-5", "-0.05", "-450359962737049.0250"),
                ("99", "0.99", "8917127262193570.6950"),
                ("-99", "-0.99", "-8917127262193570.6950"),
                ("100", "1.00", "9007199254740980.5000"),
                ("1250", "12.50", "112589990684262256.2500"),
                ("-1250", "-12.50", "-112589990684262256.2500"),
            ] {
                let mut wire: serde_json::Value = serde_json::from_str(&canonical_text).unwrap();
                wire["fields"]["unit_price"]["minor_units"] =
                    serde_json::Value::String(minor_units.into());
                let sub = decode_product(&wire.to_string()).expect("money amount decodes");
                assert_eq!(sub.unit_price, expected_amount);
                assert_eq!(displayable_available(&sub).1, expected_total);
                let reencoded = encode_product(&sub).expect("money amount encodes");
                assert_eq!(
                    codec_canonical_wire_bytes(&reencoded),
                    codec_canonical_wire_bytes(&wire)
                );
                assert_eq!(decode_product(&reencoded.to_string()).unwrap(), sub);
            }

            println!(
                "AVAILABLE={available} MONEY_TOTAL={money_total} COMPUTE_CALLS={}",
                COMPUTE_CALLS.load(Ordering::SeqCst)
            );
        }
        "reject" => {
            let wire_text = fs::read_to_string(&args[2]).unwrap();
            match decode_product(&wire_text) {
                Ok(_) => println!("UNEXPECTED_ACCEPT"),
                Err(error) => println!(
                    "REJECTED code={} path={} compute_calls={}",
                    error.code,
                    error.path,
                    COMPUTE_CALLS.load(Ordering::SeqCst)
                ),
            }
            assert_eq!(COMPUTE_CALLS.load(Ordering::SeqCst), 0);
        }
        "encode-reject" => {
            let wire_text = fs::read_to_string(&args[2]).unwrap();
            let mut product = decode_product(&wire_text).expect("base wire is valid");
            product.on_hand = "12.3".into();
            match encode_product(&product) {
                Ok(_) => println!("UNEXPECTED_ACCEPT"),
                Err(error) => println!("ENCODE_REJECTED code={} path={}", error.code, error.path),
            }
            product = decode_product(&wire_text).expect("base wire is valid");
            product.backups.push(WarehouseRef { key: "WH-01".into() });
            match encode_product(&product) {
                Ok(_) => println!("UNEXPECTED_ACCEPT"),
                Err(error) => println!("ENCODE_REJECTED code={} path={}", error.code, error.path),
            }
            product = decode_product(&wire_text).expect("base wire is valid");
            product.unit_price = "12.5".into();
            match encode_product(&product) {
                Ok(_) => println!("UNEXPECTED_ACCEPT"),
                Err(error) => println!("ENCODE_REJECTED code={} path={}", error.code, error.path),
            }
            product = decode_product(&wire_text).expect("base wire is valid");
            product.unit_price = "92233720368547758.08".into();
            match encode_product(&product) {
                Ok(_) => println!("UNEXPECTED_ACCEPT"),
                Err(error) => println!("ENCODE_REJECTED code={} path={}", error.code, error.path),
            }
        }
        other => panic!("unknown mode {other}"),
    }
}
"""


def _fixture() -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(FIXTURE.read_text(encoding="utf-8")))


def _valid_wire() -> dict[str, Any]:
    warehouse = {
        "kind": "ObjectType",
        "identity": "domain.warehouse",
        "version": "1.0.0",
        "key": "WH-01",
    }
    return {
        "wireFormat": "codology.wire.structural/1",
        "identity": "domain.product",
        "version": "1.0.0",
        "fields": {
            "sku": "SKU-1",
            "seq": "9007199254740993",
            "active_flag": True,
            "unit_price": {"minor_units": "1250", "currency": "USD", "minor_unit_scale": "2"},
            "on_hand": "9007199254740993.25",
            "status": "active",
            "channel": "archived",
            "note": "rush",
            "backorder_reason": None,
            "type": "physical",
            "order-id": "ORD-7",
            "stock": {
                "reserved": "12.50",
                "backorder": "0.25",
                "updated_at": "2026-01-01T01:30:00+01:30",
            },
            "dimensions": {
                "size": "9007199254740993",
                "label": {"type": "box"},
            },
            "received_on": "2026-12-28",
            "lead_time": {"value": "3600000000", "unit": "microsecond"},
            "warehouse": warehouse,
            "supplier": {
                "kind": "ObjectType",
                "identity": "domain.supplier",
                "version": "1.0.0",
                "key": "SU-01",
            },
            "backups": [
                {**warehouse, "key": "WH-02"},
                copy.deepcopy(warehouse),
            ],
        },
    }


def _expected_canonical_wire() -> dict[str, Any]:
    wire = copy.deepcopy(_valid_wire())
    fields = cast(dict[str, Any], wire["fields"])
    cast(dict[str, Any], fields["stock"])["updated_at"] = "2026-01-01T00:00:00.000000Z"
    fields["backups"] = list(reversed(fields["backups"]))
    return wire


def _scratch(prefix: str) -> Path:
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=scratch_root))


def _write_package(root: Path, source: str | dict[str, Any] | None = None) -> None:
    if source is None:
        source = FIXTURE.read_text(encoding="utf-8")
    ir_path = (ROOT / "native" / "rust" / "ir").resolve()
    relative = os.path.relpath(ir_path, root.resolve()).replace("\\", "/")
    files = generate_rust_codec_package(source, ir_dependency_path=relative)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    bin_dir = root / "src" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "consumer.rs").write_text(CONSUMER_SOURCE, encoding="utf-8")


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


def _run_consumer(root: Path, *args: str, build: bool = True) -> subprocess.CompletedProcess[str]:
    if build:
        compiled = _cargo(root, "build", "--quiet", "--bin", "consumer")
        assert compiled.returncode == 0, compiled.stderr
    binary = root / "target" / "debug" / ("consumer.exe" if os.name == "nt" else "consumer")
    return subprocess.run(
        [str(binary), *args], cwd=ROOT, capture_output=True, text=True, check=False
    )


_shared_package_root: Path | None = None


def _shared_package() -> Path:
    global _shared_package_root
    if _shared_package_root is None:
        root = _scratch("rust-codec-package-")
        _write_package(root)
        compiled = _cargo(root, "build", "--quiet", "--bin", "consumer")
        assert compiled.returncode == 0, compiled.stderr
        _shared_package_root = root
    return _shared_package_root


def _node_member(container: object, segment: str) -> object:
    if isinstance(container, list):
        return cast(list[object], container)[int(segment)]
    if isinstance(container, dict):
        return cast(dict[str, object], container)[segment]
    raise KeyError(segment)


def _invalid_cases() -> dict[str, tuple[str, str]]:
    base = _valid_wire()
    cases: dict[str, tuple[str, object]] = {
        "nested_wrong_type": ("/fields/stock/reserved", 12.5),
        "unknown_closed_enum": ("/fields/status", "retired"),
        "wrong_ref_kind": ("/fields/warehouse/kind", "Value"),
        "wrong_ref_target": ("/fields/warehouse/identity", "domain.supplier"),
        "missing_required": ("/fields/sku", "__DELETE__"),
        "null_non_nullable": ("/fields/status", None),
        "int64_overflow": ("/fields/seq", "9223372036854775808"),
        "decimal_scale_violation": ("/fields/on_hand", "9007199254740993.2"),
        "decimal_precision_violation": ("/fields/on_hand", "1234567890123456789.00"),
        "collection_duplicate": ("/fields/backups/1/key", "WH-02"),
        "wrong_key_shape": ("/fields/warehouse/key", {"name": "WH-01"}),
        "bad_instant": ("/fields/stock/updated_at", "2026-13-01T00:00:00Z"),
        "bad_date": ("/fields/received_on", "2026-02-30"),
        "bad_duration_unit": ("/fields/lead_time/unit", "second"),
        "money_wrong_currency": ("/fields/unit_price/currency", "EUR"),
        "money_wrong_scale": ("/fields/unit_price/minor_unit_scale", "3"),
        "money_bad_amount_precision": ("/fields/unit_price/minor_units", "12.50"),
        "money_amount_overflow": ("/fields/unit_price/minor_units", "9223372036854775808"),
    }
    result: dict[str, tuple[str, str]] = {}
    for name, (pointer, replacement) in cases.items():
        payload: dict[str, object] = cast(dict[str, object], copy.deepcopy(base))
        parts = [
            segment.replace("~1", "/").replace("~0", "~")
            for segment in pointer.split("/")
            if segment
        ]
        current: object = payload
        for segment in parts[:-1]:
            current = _node_member(current, segment)
        last = parts[-1]
        if isinstance(current, list):
            target_list = cast(list[object], current)
            index = int(last)
            if replacement == "__DELETE__":
                del target_list[index]
            else:
                target_list[index] = replacement
        else:
            target_map = cast(dict[str, object], current)
            if replacement == "__DELETE__":
                del target_map[last]
            else:
                target_map[last] = replacement
        result[name] = (json.dumps(payload), pointer)
    return result


def test_checked_round_trip_and_exact_consumer_compute() -> None:
    product = next(
        item
        for item in cast(list[dict[str, Any]], _fixture()["objectTypes"])
        if item["identity"] == "domain.product"
    )
    price_field = next(
        item
        for item in cast(list[dict[str, Any]], product["fields"])
        if item["name"] == "unit_price"
    )
    assert price_field["unit"] == "USD"
    assert price_field["type"]["constraints"] == {"currency": "USD", "minor_unit_scale": 2}
    root = _scratch("rust-codec-valid-")
    try:
        _write_package(root)
        base = root / "cases"
        base.mkdir()
        (base / "wire.json").write_text(json.dumps(_valid_wire()), encoding="utf-8")
        (base / "expected.json").write_text(
            json.dumps(_expected_canonical_wire()), encoding="utf-8"
        )
        run = _run_consumer(root, "valid", str(base / "wire.json"), str(base / "expected.json"))
        assert run.returncode == 0, run.stderr
        assert (
            "AVAILABLE=9007199254740980.50 MONEY_TOTAL=112589990684262256.2500 "
            "COMPUTE_CALLS=10" in run.stdout
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.parametrize(
    ("name", "expected_code", "expected_path"),
    [
        ("nested_wrong_type", "invalid_value", "/fields/stock/reserved"),
        ("unknown_closed_enum", "closed_enum_unknown_member", "/fields/status"),
        ("wrong_ref_kind", "wrong_ref_kind", "/fields/warehouse/kind"),
        ("wrong_ref_target", "wrong_ref_identity", "/fields/warehouse/identity"),
        ("missing_required", "missing_required", "/fields/sku"),
        ("null_non_nullable", "null_not_allowed", "/fields/status"),
        ("int64_overflow", "invalid_value", "/fields/seq"),
        ("decimal_scale_violation", "invalid_value", "/fields/on_hand"),
        ("decimal_precision_violation", "invalid_value", "/fields/on_hand"),
        ("collection_duplicate", "duplicate_collection_item", "/fields/backups/1"),
        ("wrong_key_shape", "invalid_value", "/fields/warehouse/key"),
        ("bad_instant", "invalid_value", "/fields/stock/updated_at"),
        ("bad_date", "invalid_value", "/fields/received_on"),
        ("bad_duration_unit", "invalid_value", "/fields/lead_time/unit"),
        ("money_wrong_currency", "invalid_value", "/fields/unit_price"),
        ("money_wrong_scale", "invalid_value", "/fields/unit_price"),
        ("money_bad_amount_precision", "invalid_value", "/fields/unit_price/minor_units"),
        ("money_amount_overflow", "invalid_value", "/fields/unit_price/minor_units"),
    ],
)
def test_invalid_fixtures_rejected_before_compute(
    name: str, expected_code: str, expected_path: str
) -> None:
    root = _shared_package()
    cases = _invalid_cases()
    wire, _ = cases[name]
    case_path = root / f"{name}.json"
    case_path.write_text(wire, encoding="utf-8")
    run = _run_consumer(root, "reject", str(case_path), build=False)
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == (
        f"REJECTED code={expected_code} path={expected_path} compute_calls=0"
    )


@pytest.mark.parametrize(
    ("name", "raw", "expected_code", "expected_path"),
    [
        ("malformed_json", "{broken", "invalid_json", ""),
        (
            "duplicate_json_member",
            '{"wireFormat":"codology.wire.structural/1","wireFormat":"codology.wire.structural/1"}',
            "duplicate_json_member",
            "/wireFormat",
        ),
        ("non_object", "[]", "invalid_value", ""),
    ],
)
def test_raw_json_diagnostics_before_compute(
    name: str, raw: str, expected_code: str, expected_path: str
) -> None:
    root = _shared_package()
    case_path = root / f"raw-{name}.json"
    case_path.write_text(raw, encoding="utf-8")
    run = _run_consumer(root, "reject", str(case_path), build=False)
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == (
        f"REJECTED code={expected_code} path={expected_path} compute_calls=0"
    )


def test_encoder_rejects_invalid_typed_values() -> None:
    root = _shared_package()
    case_path = root / "encode-base.json"
    case_path.write_text(json.dumps(_valid_wire()), encoding="utf-8")
    run = _run_consumer(root, "encode-reject", str(case_path), build=False)
    assert run.returncode == 0, run.stderr
    assert "ENCODE_REJECTED code=invalid_value path=/fields/on_hand" in run.stdout
    assert "ENCODE_REJECTED code=duplicate_collection_item path=/fields/backups/2" in run.stdout
    assert run.stdout.count("ENCODE_REJECTED code=invalid_value path=/fields/unit_price") == 2
    assert "UNEXPECTED_ACCEPT" not in run.stdout


def test_generated_wire_forms_match_portable_exchange_vectors() -> None:
    vectors = {
        cast(dict[str, Any], item)["id"]: cast(dict[str, Any], item)
        for item in cast(
            list[object], json.loads(EXCHANGE_VECTORS.read_text(encoding="utf-8"))["cases"]
        )
    }
    wire_fields = cast(dict[str, Any], _expected_canonical_wire()["fields"])
    assert (
        wire_fields["seq"]
        == vectors["int64.unsafe-positive"]["expected"]["reencodedFields"]["count"]
    )
    assert (
        wire_fields["dimensions"]["size"]
        == vectors["int64.unsafe-positive"]["expected"]["reencodedFields"]["count"]
    )
    assert (
        wire_fields["stock"]["reserved"]
        == vectors["decimal.scale-two"]["expected"]["reencodedFields"]["amount"]
    )
    assert (
        wire_fields["stock"]["reserved"]
        == vectors["presence.value"]["expected"]["reencodedFields"]["cost"]
    )
    assert (
        wire_fields["backorder_reason"]
        == vectors["presence.null"]["expected"]["reencodedFields"]["cost"]
    )
    assert (
        wire_fields["channel"]
        == vectors["enum.open-unknown"]["expected"]["reencodedFields"]["state"]
    )
    assert (
        wire_fields["stock"]["updated_at"]
        == vectors["instant.set-distinct-crossing-day"]["expected"]["reencodedFields"]["instants"][
            1
        ]
    )
    assert (
        wire_fields["unit_price"] == vectors["money.exact"]["expected"]["reencodedFields"]["price"]
    )
    ref = cast(dict[str, Any], wire_fields["warehouse"])
    exact_ref = cast(
        dict[str, Any], vectors["ref.exact"]["expected"]["reencodedFields"]["warehouse"]
    )
    assert (ref["kind"], ref["version"]) == (exact_ref["kind"], exact_ref["version"])


def test_codec_fails_closed_on_cyclic_value_and_unsupported_scalar() -> None:
    cyclic = _fixture()
    product = next(
        item
        for item in cast(list[dict[str, Any]], cyclic["objectTypes"])
        if item["identity"] == "domain.product"
    )
    cast(list[dict[str, Any]], product["fields"]).append(
        {
            "name": "tree",
            "required": False,
            "nullable": False,
            "type": {
                "kind": "valueRef",
                "target": {"identity": "domain.tree_node", "version": "1.0.0"},
            },
        }
    )
    read_structural_ir(json.dumps(cyclic))
    cyclic_root = _scratch("rust-codec-cyclic-")
    try:
        _write_package(cyclic_root, cyclic)
        case_path = cyclic_root / "wire.json"
        case_path.write_text(json.dumps(_valid_wire()), encoding="utf-8")
        run = _run_consumer(cyclic_root, "reject", str(case_path))
        assert run.returncode == 0, run.stderr
        assert run.stdout.strip() == (
            "REJECTED code=unsupported_descriptor path=/fields/tree/next compute_calls=0"
        )
    finally:
        shutil.rmtree(cyclic_root, ignore_errors=True)

    unsupported = _fixture()
    product = next(
        item
        for item in cast(list[dict[str, Any]], unsupported["objectTypes"])
        if item["identity"] == "domain.product"
    )
    cast(list[dict[str, Any]], product["fields"]).append(
        {
            "name": "blob",
            "required": False,
            "nullable": False,
            "type": {"kind": "scalar", "name": "bytes"},
        }
    )
    read_structural_ir(json.dumps(unsupported))
    with pytest.raises(RustCodecError, match="no exact Rust codec projection"):
        generate_rust_codec_package(unsupported)
