"""Concrete B->C application mapping oracle across Rust and TypeScript skeletons."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from tests import test_evolution_migration_rust as rust_skeleton
from tests import test_evolution_migration_typescript as ts_skeleton

ROOT = Path(__file__).resolve().parents[1]
PIN = rust_skeleton.PIN
BC_FIXTURES = ROOT / "conformance" / "evolution" / "fixtures" / "migration-bc"
PROBES = ROOT / "tests" / "fixtures" / "evolution" / "migration-bc"

type _Object = dict[str, object]
type _Fields = dict[str, object]


def _read_object(path: Path) -> _Object:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return cast(_Object, value)


def _fields(payload: _Object) -> _Fields:
    fields = payload["fields"]
    assert isinstance(fields, dict)
    return cast(_Fields, fields)


def _write_json(path: Path, payload: _Object) -> Path:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _oracle_payload(base: str, on_hand: str, reserved_stock: str, target_stock: str) -> _Object:
    payload = _read_object(PIN / "b" / base)
    fields = _fields(payload)
    fields["on_hand"] = on_hand
    fields["reserved_stock"] = reserved_stock
    fields["target_stock"] = target_stock
    return payload


def _write_cases(root: Path) -> dict[str, Path]:
    cases_dir = root / "cases"
    cases_dir.mkdir(parents=True)
    derived = {
        "oracle-3-1-10-absent": _oracle_payload("payload-absent.json", "3", "1", "10"),
        "oracle-3-1-10-zero": _oracle_payload("payload-zero.json", "3", "1", "10"),
        "oracle-3-1-10-positive": _oracle_payload("payload-positive.json", "3", "1", "10"),
        "oracle-11-1-10-absent": _oracle_payload("payload-absent.json", "11", "1", "10"),
        "oracle-12-1-10-absent": _oracle_payload("payload-absent.json", "12", "1", "10"),
    }
    unknown_extra = _read_object(PIN / "b" / "payload-absent.json")
    _fields(unknown_extra)["unexpected_extra"] = "x"
    missing_target = _read_object(PIN / "b" / "payload-absent.json")
    del _fields(missing_target)["target_stock"]
    derived["negative-unknown-extra"] = unknown_extra
    derived["negative-missing-target-stock"] = missing_target

    cases: dict[str, Path] = {
        label: _write_json(cases_dir / f"{label}.json", payload)
        for label, payload in derived.items()
    }
    pinned = {
        "pinned-exact-absent": PIN / "b" / "payload-absent.json",
        "pinned-exact-zero": PIN / "b" / "payload-zero.json",
        "pinned-exact-positive": PIN / "b" / "payload-positive.json",
        "negative-missing-required": PIN / "a-full" / "payloads" / "error-missing-required.json",
        "negative-wrong-type": PIN / "a-full" / "payloads" / "error-wrong-type.json",
        "negative-overflow": PIN / "a-full" / "payloads" / "error-overflow.json",
        "negative-wrong-ref-kind": PIN / "a-full" / "payloads" / "error-wrong-ref-kind.json",
        "negative-wrong-ref-version": PIN / "a-full" / "payloads" / "error-wrong-ref-version.json",
        "negative-safety-null": PIN / "b" / "payload-null.json",
    }
    for label, path in pinned.items():
        assert path.is_file()
        cases[label] = path
    return cases


def _case_args(cases: Mapping[str, Path]) -> list[str]:
    return [f"{label}={path}" for label, path in sorted(cases.items())]


def _write_rust_probe(work: Path) -> None:
    probe = work / "crates" / "migration-probe"
    (probe / "src").mkdir(parents=True, exist_ok=True)
    repo = ROOT.as_posix()
    (probe / "Cargo.toml").write_text(
        "[package]\n"
        'name = "migration-probe"\n'
        'version = "0.1.0"\n'
        'edition = "2021"\n'
        "\n"
        "[dependencies]\n"
        'replenishment-product-migration = { path = "../replenishment-product-migration" }\n'
        'replenishment-domain-b = { path = "../replenishment-domain-b" }\n'
        'replenishment-domain-c = { path = "../replenishment-domain-c" }\n'
        f'codology-ir = {{ path = "{repo}/native/rust/ir" }}\n'
        f'codology-wire = {{ path = "{repo}/native/rust/wire" }}\n'
        'serde_json = "1"\n',
        encoding="utf-8",
    )
    (probe / "src" / "main.rs").write_bytes((PROBES / "rust_probe.rs").read_bytes())


def _run_rust_probe(work: Path, cases: Mapping[str, Path]) -> str:
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(work / "cargo-target")
    command = [
        "cargo",
        "run",
        "--offline",
        "--quiet",
        "--manifest-path",
        str(work / "Cargo.toml"),
        "-p",
        "migration-probe",
        "--",
        str(PIN / "b" / "wire.ir.json"),
        str(PIN / "c" / "wire.ir.json"),
        *_case_args(cases),
    ]
    result = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, (
        f"Rust probe failed ({result.returncode})\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    return result.stdout


def _rust_side(root: Path, cases: Mapping[str, Path]) -> str:
    work, crates, _ = rust_skeleton._prepare_workspace(root)
    rust_skeleton._generate(work, crates)
    migration_dir = work / "crates" / rust_skeleton.MIGRATION_CRATE
    app_path = migration_dir / "src" / "application.rs"
    durable_bytes = (BC_FIXTURES / "application.rs").read_bytes()
    app_path.write_bytes(durable_bytes)
    regenerated = rust_skeleton._generate(work, crates)
    assert regenerated.preserved_app_files == ("src/application.rs",)
    assert regenerated.created_app_files == ()
    assert app_path.read_bytes() == durable_bytes
    _write_rust_probe(work)
    rust_skeleton._assert_cargo_ok(work, "check", "--workspace")
    return _run_rust_probe(work, cases)


def _ts_side(root: Path, cases: Mapping[str, Path]) -> str:
    work, packages = ts_skeleton._prepare_workspace(root)
    ts_skeleton._generate(work, packages)
    ts_skeleton._build_workspace(work, packages)
    migration_dir = work / "packages" / ts_skeleton.MIGRATION_PACKAGE
    app_path = migration_dir / "src" / "application.ts"
    durable_bytes = (BC_FIXTURES / "application.ts").read_bytes()
    app_path.write_bytes(durable_bytes)
    regenerated = ts_skeleton._generate(work, packages)
    assert regenerated.preserved_app_files == ("src/application.ts",)
    assert regenerated.created_app_files == ()
    assert app_path.read_bytes() == durable_bytes
    ts_skeleton._assert_build(work, migration_dir)
    probe_path = work / "probe.mjs"
    probe_path.write_bytes((PROBES / "ts_probe.mjs").read_bytes())
    node, _ = ts_skeleton._toolchain()
    result = subprocess.run(
        [
            node,
            str(probe_path),
            str(PIN / "b" / "wire.ir.json"),
            str(PIN / "c" / "wire.ir.json"),
            *_case_args(cases),
        ],
        cwd=work,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"TypeScript probe failed ({result.returncode})\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    return result.stdout


def _parse_probe(
    output: str,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    cases: dict[str, dict[str, str]] = {}
    boundaries: dict[str, dict[str, str]] = {}
    for line in output.splitlines():
        if not line.startswith(("CASE\t", "BOUNDARY\t")):
            continue
        prefix, _, rest = line.partition("\t")
        fields: dict[str, str] = {}
        for item in rest.split("\t"):
            key, separator, value = item.partition("=")
            assert separator and key not in fields, item
            fields[key] = value
        label = fields.pop("case")
        target = cases if prefix == "CASE" else boundaries
        assert label not in target
        target[label] = fields
    return cases, boundaries


_ORACLE_ROWS: dict[str, dict[str, str]] = {
    "oracle-3-1-10-absent": {
        "on_hand": "3",
        "reserved_stock": "1",
        "reorder_target": "10",
        "available": "2",
        "shortage": "8",
        "safety_loss_kind": "absent",
        "safety_loss_value": "none",
    },
    "oracle-3-1-10-zero": {
        "on_hand": "3",
        "reserved_stock": "1",
        "reorder_target": "10",
        "available": "2",
        "shortage": "8",
        "safety_loss_kind": "discarded_value",
        "safety_loss_value": "0",
    },
    "oracle-3-1-10-positive": {
        "on_hand": "3",
        "reserved_stock": "1",
        "reorder_target": "10",
        "available": "2",
        "shortage": "8",
        "safety_loss_kind": "discarded_value",
        "safety_loss_value": "7",
    },
    "oracle-11-1-10-absent": {
        "on_hand": "11",
        "reserved_stock": "1",
        "reorder_target": "10",
        "available": "10",
        "shortage": "0",
        "safety_loss_kind": "absent",
        "safety_loss_value": "none",
    },
    "oracle-12-1-10-absent": {
        "on_hand": "12",
        "reserved_stock": "1",
        "reorder_target": "10",
        "available": "11",
        "shortage": "0",
        "safety_loss_kind": "absent",
        "safety_loss_value": "none",
    },
    "pinned-exact-absent": {
        "on_hand": "9007199254740993",
        "reserved_stock": "3",
        "reorder_target": "10",
        "available": "9007199254740990",
        "shortage": "0",
        "safety_loss_kind": "absent",
        "safety_loss_value": "none",
    },
    "pinned-exact-zero": {
        "on_hand": "9007199254740993",
        "reserved_stock": "3",
        "reorder_target": "10",
        "available": "9007199254740990",
        "shortage": "0",
        "safety_loss_kind": "discarded_value",
        "safety_loss_value": "0",
    },
    "pinned-exact-positive": {
        "on_hand": "9007199254740993",
        "reserved_stock": "3",
        "reorder_target": "10",
        "available": "9007199254740990",
        "shortage": "0",
        "safety_loss_kind": "discarded_value",
        "safety_loss_value": "7",
    },
}

_NEGATIVES: dict[str, str] = {
    "negative-missing-required": "missing_required",
    "negative-missing-target-stock": "missing_required",
    "negative-wrong-type": "wrong_type",
    "negative-overflow": "integer_out_of_range",
    "negative-wrong-ref-kind": "reference_mismatch",
    "negative-wrong-ref-version": "reference_mismatch",
    "negative-unknown-extra": "unknown_field",
    "negative-safety-null": "null_not_allowed",
}


def test_concrete_bc_mapping_matches_oracle_and_negatives_across_implementations(
    tmp_path: Path,
) -> None:
    cases = _write_cases(tmp_path)
    rust_cases, rust_boundaries = _parse_probe(_rust_side(tmp_path / "rust", cases))
    ts_cases, ts_boundaries = _parse_probe(_ts_side(tmp_path / "ts", cases))

    assert rust_boundaries == {}
    assert set(rust_cases) == set(cases)
    assert set(ts_cases) == set(cases)

    for label, expected in _ORACLE_ROWS.items():
        rust = rust_cases[label]
        typescript = ts_cases[label]
        assert rust == typescript, label
        assert rust["status"] == "ok"
        assert rust["name"] == "Atlas"
        assert rust["warehouse"] == "WH-01"
        assert rust["supplier"] == "SU-01"
        assert rust["has_target_stock"] == "false"
        assert rust["has_safety_stock"] == "false"
        assert rust["encoded_has_target_stock"] == "false"
        assert rust["encoded_has_safety_stock"] == "false"
        assert rust["encoded_reorder"] == expected["reorder_target"]
        assert rust["encoded_supplier"] == ("ObjectType:replenishment.supplier@1.0.0#SU-01")
        assert rust["encoded_warehouse"] == ("ObjectType:replenishment.warehouse@1.0.0#WH-01")
        for field, value in expected.items():
            assert rust[field] == value, (label, field)

    for label, expected_kind in _NEGATIVES.items():
        rust = rust_cases[label]
        typescript = ts_cases[label]
        assert rust["status"] == typescript["status"] == "rejected", label
        assert rust["stage"] == typescript["stage"] == "source", label
        assert rust["kind"] == typescript["kind"] == expected_kind, label
        assert rust["missing_mapping"] == typescript["missing_mapping"] == "false"
        assert rust["has_destination"] == typescript["has_destination"] == "false"
        assert rust["raw_kind"] != "missing_mapping"
        assert typescript["raw_kind"] != "missing_mapping"
        assert {key: value for key, value in rust.items() if key != "raw_kind"} == {
            key: value for key, value in typescript.items() if key != "raw_kind"
        }, label

    assert rust_cases["negative-overflow"]["raw_kind"] == "BadInt64"
    assert ts_cases["negative-overflow"]["raw_kind"] == "BadInt64Value"

    assert set(ts_boundaries) == {
        "boundary-safety-null",
        "boundary-unknown-field",
        "boundary-wrong-type-float",
        "boundary-missing-required",
        "boundary-destination-invalid",
    }
    for label in (
        "boundary-safety-null",
        "boundary-unknown-field",
        "boundary-wrong-type-float",
        "boundary-missing-required",
    ):
        boundary = ts_boundaries[label]
        assert boundary == {
            "status": "rejected",
            "stage": "source-validation",
            "raw_kind": "invalid_source",
            "kind": "source_validation",
            "missing_mapping": "false",
            "has_destination": "false",
        }, label

    assert ts_boundaries["boundary-destination-invalid"] == {
        "status": "rejected",
        "stage": "destination-validation",
        "raw_kind": "invalid_destination",
        "kind": "destination_validation",
        "missing_mapping": "false",
        "has_destination": "false",
    }
