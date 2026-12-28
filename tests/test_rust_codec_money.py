from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, cast

from codology.author.rust_codec_gen import generate_rust_codec_package
from codology.model.structural_ir import read_structural_ir

ROOT = Path(__file__).resolve().parents[1]
DESCRIPTOR_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-descriptor.json"


def _scratch(prefix: str) -> Path:
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=scratch_root))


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


DESCRIPTOR_CONSUMER_SOURCE = r"""
use domain_codec_package::*;
use std::env;
use std::fs;

fn main() {
    let args: Vec<String> = env::args().collect();
    let wire = fs::read_to_string(&args[2]).unwrap();
    if args[1] == "valid" {
        let record = decode_record(&wire).expect("descriptor wire decodes");
        match &record.money {
            DomainFieldState::Value(amount) => assert_eq!(amount, "12.50"),
            _ => panic!("money must be a present value"),
        }
        let encoded = encode_record(&record).expect("encode descriptor record");
        assert_eq!(
            encoded["fields"]["money"],
            serde_json::json!({"minor_units": "1250", "currency": "USD", "minor_unit_scale": "2"})
        );
        assert_eq!(decode_record(&encoded.to_string()).unwrap(), record);
        let mut missing = record.clone();
        missing.money = DomainFieldState::Missing;
        let encoded_missing = encode_record(&missing).unwrap();
        assert!(encoded_missing["fields"].get("money").is_none());
        assert_eq!(decode_record(&encoded_missing.to_string()).unwrap(), missing);
        let mut explicit_null = record.clone();
        explicit_null.money = DomainFieldState::Null;
        let encoded_null = encode_record(&explicit_null).unwrap();
        assert_eq!(encoded_null["fields"]["money"], serde_json::Value::Null);
        assert_eq!(decode_record(&encoded_null.to_string()).unwrap(), explicit_null);
        for (minor_units, expected_amount) in [
            ("0", "0.00"),
            ("5", "0.05"),
            ("-5", "-0.05"),
            ("99", "0.99"),
            ("-99", "-0.99"),
            ("100", "1.00"),
            ("-100", "-1.00"),
            ("1250", "12.50"),
            ("-1250", "-12.50"),
        ] {
            let mut variant: serde_json::Value = serde_json::from_str(&wire).unwrap();
            variant["fields"]["money"]["minor_units"] =
                serde_json::Value::String(minor_units.into());
            let variant_record = decode_record(&variant.to_string())
                .expect("descriptor money amount decodes");
            assert_eq!(
                variant_record.money,
                DomainFieldState::Value(expected_amount.into())
            );
            let variant_encoded = encode_record(&variant_record).unwrap();
            assert_eq!(
                codec_canonical_wire_bytes(&variant_encoded),
                codec_canonical_wire_bytes(&variant)
            );
            assert_eq!(
                decode_record(&variant_encoded.to_string()).unwrap(),
                variant_record
            );
            let mut typed = record.clone();
            typed.money = DomainFieldState::Value(expected_amount.into());
            assert_eq!(encode_record(&typed).unwrap(), variant_encoded);
        }
        println!("DESCRIPTOR_MONEY_OK");
    } else if args[1] == "scale0" {
        for (minor_units, expected_amount) in [
            ("0", "0"),
            ("5", "5"),
            ("-5", "-5"),
            ("99", "99"),
            ("-99", "-99"),
        ] {
            let mut variant: serde_json::Value = serde_json::from_str(&wire).unwrap();
            variant["fields"]["money"]["minor_units"] =
                serde_json::Value::String(minor_units.into());
            let rec = decode_record(&variant.to_string())
                .expect("scale zero money decodes");
            assert_eq!(rec.money, DomainFieldState::Value(expected_amount.into()));
            let enc = encode_record(&rec).unwrap();
            assert_eq!(
                codec_canonical_wire_bytes(&enc),
                codec_canonical_wire_bytes(&variant)
            );
            assert_eq!(decode_record(&enc.to_string()).unwrap(), rec);
        }
        println!("DESCRIPTOR_MONEY_SCALE0_OK");
    } else {
        match decode_record(&wire) {
            Ok(_) => println!("UNEXPECTED_ACCEPT"),
            Err(error) => println!("REJECTED code={} path={}", error.code, error.path),
        }
    }
}
"""


def _descriptor_wire() -> dict[str, Any]:
    return {
        "wireFormat": "codology.wire.structural/1",
        "identity": "descriptor.record",
        "version": "1.0.0",
        "fields": {
            "amount": "12.50",
            "count": "9007199254740993",
            "money": {"minor_units": "1250", "currency": "USD", "minor_unit_scale": "2"},
            "day": "2026-12-28",
            "occurred": "2026-01-01T00:00:00.000000Z",
            "elapsed": {"value": "3600000000", "unit": "microsecond"},
            "status": "ready",
            "legacy_status": "partner",
        },
    }


def test_descriptor_fixture_money_round_trip_and_rejection() -> None:
    root = _scratch("rust-codec-descriptor-money-")
    try:
        ir_path = (ROOT / "native" / "rust" / "ir").resolve()
        relative = os.path.relpath(ir_path, root.resolve()).replace("\\", "/")
        files = generate_rust_codec_package(
            DESCRIPTOR_FIXTURE.read_text(encoding="utf-8"), ir_dependency_path=relative
        )
        for name, text in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        bin_dir = root / "src" / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        binary_source = bin_dir / "descriptor_consumer.rs"
        binary_source.write_text(DESCRIPTOR_CONSUMER_SOURCE, encoding="utf-8")
        compiled = _cargo(root, "build", "--quiet", "--bin", "descriptor_consumer")
        assert compiled.returncode == 0, compiled.stderr
        binary = (
            root
            / "target"
            / "debug"
            / ("descriptor_consumer.exe" if os.name == "nt" else "descriptor_consumer")
        )
        valid_path = root / "valid.json"
        valid_path.write_text(json.dumps(_descriptor_wire()), encoding="utf-8")
        run = subprocess.run(
            [str(binary), "valid", str(valid_path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert run.returncode == 0, run.stderr
        assert "DESCRIPTOR_MONEY_OK" in run.stdout

        scale0_root = _scratch("rust-codec-descriptor-scale0-")
        try:
            source = cast(
                dict[str, Any], json.loads(DESCRIPTOR_FIXTURE.read_text(encoding="utf-8"))
            )
            fields = cast(list[dict[str, Any]], source["objectTypes"][0]["fields"])
            money_field = next(item for item in fields if item["name"] == "money")
            cast(dict[str, Any], money_field["type"]["constraints"])["minor_unit_scale"] = 0
            read_structural_ir(json.dumps(source))
            scale0_relative = os.path.relpath(ir_path, scale0_root.resolve()).replace("\\", "/")
            scale0_files = generate_rust_codec_package(source, ir_dependency_path=scale0_relative)
            for name, text in scale0_files.items():
                path = scale0_root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            (scale0_root / "src" / "bin").mkdir(parents=True, exist_ok=True)
            (scale0_root / "src" / "bin" / "descriptor_consumer.rs").write_text(
                DESCRIPTOR_CONSUMER_SOURCE, encoding="utf-8"
            )
            scale0_build = _cargo(scale0_root, "build", "--quiet", "--bin", "descriptor_consumer")
            assert scale0_build.returncode == 0, scale0_build.stderr
            scale0_binary = (
                scale0_root
                / "target"
                / "debug"
                / ("descriptor_consumer.exe" if os.name == "nt" else "descriptor_consumer")
            )
            scale0_wire = _descriptor_wire()
            cast(dict[str, Any], cast(dict[str, Any], scale0_wire["fields"])["money"])[
                "minor_unit_scale"
            ] = "0"
            cast(dict[str, Any], cast(dict[str, Any], scale0_wire["fields"])["money"])[
                "minor_units"
            ] = "5"
            scale0_path = scale0_root / "scale0.json"
            scale0_path.write_text(json.dumps(scale0_wire), encoding="utf-8")
            scale0_run = subprocess.run(
                [str(scale0_binary), "scale0", str(scale0_path)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            assert scale0_run.returncode == 0, scale0_run.stderr
            assert "DESCRIPTOR_MONEY_SCALE0_OK" in scale0_run.stdout
        finally:
            shutil.rmtree(scale0_root, ignore_errors=True)

        invalid: tuple[tuple[str, str, str, str], ...] = (
            ("currency", "currency", "EUR", "invalid_value /fields/money"),
            ("scale", "minor_unit_scale", "3", "invalid_value /fields/money"),
            ("precision", "minor_units", "12.50", "invalid_value /fields/money/minor_units"),
        )
        for label, member, value, expected in invalid:
            payload = _descriptor_wire()
            cast(dict[str, Any], cast(dict[str, Any], payload["fields"])["money"])[member] = value
            case_path = root / f"invalid-{label}.json"
            case_path.write_text(json.dumps(payload), encoding="utf-8")
            rejected = subprocess.run(
                [str(binary), "reject", str(case_path)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            assert rejected.returncode == 0, rejected.stderr
            assert (
                rejected.stdout.strip()
                == f"REJECTED code={expected.split()[0]} path={expected.split()[1]}"
            )
    finally:
        shutil.rmtree(root, ignore_errors=True)
