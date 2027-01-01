"""Pinned Rust migration skeleton: pins, compile, boundary and fail-closed mapping."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

from codology.evolution import (
    MigrationGenerationError,
    RustMigrationGeneration,
    generate_rust_migration,
)
from codology.model.ir import canonical_ir_bytes

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "conformance" / "evolution" / "fixtures" / "pinned"
FULL_A = PIN / "a-full"
PRODUCT = "replenishment.product"
MIGRATION_CRATE = "replenishment-product-migration"
DOMAIN_B = "replenishment-domain-b"
DOMAIN_C = "replenishment-domain-c"

type _Object = dict[str, object]


def _read_object(path: Path) -> _Object:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return cast(_Object, value)


def _obj(value: object) -> _Object:
    assert isinstance(value, dict)
    return cast(_Object, value)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_ir_sha256(path: Path) -> str:
    return _sha256_bytes(canonical_ir_bytes(_read_object(path)))


def _pinned_domain_sources() -> dict[str, str]:
    """Regenerate A/B/C domain Rust sources with the pinned A-era generator."""
    bundle = _read_object(FULL_A / "frozen-a-declarations.json")
    files = _obj(bundle["files"])
    record = _obj(files["src/codology/author/rust_domain_gen.py"])
    text = cast(str, record["text"])
    data = text.encode("utf-8")
    assert len(data) == record["bytes"]
    assert _sha256_bytes(data) == record["sha256"]
    module = ModuleType("_pinned_rust_domain_gen")
    sys.modules[module.__name__] = module
    try:
        exec(compile(text, "<pinned-rust-domain-gen>", "exec"), module.__dict__)
        generate = cast(
            Callable[[Mapping[str, object]], str],
            vars(module)["generate"],
        )
        return {
            variant: generate(_read_object(PIN / variant / "wire.ir.json"))
            for variant in ("a", "b", "c")
        }
    finally:
        sys.modules.pop(module.__name__, None)


def _write_domain_crate(work: Path, package: str, lib_rs: str) -> Path:
    crate = work / "crates" / package
    (crate / "src").mkdir(parents=True, exist_ok=True)
    (crate / "Cargo.toml").write_text(
        f'[package]\nname = "{package}"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    (crate / "src" / "lib.rs").write_text(lib_rs, encoding="utf-8")
    return crate


def _prepare_workspace(
    tmp_path: Path, *, include_a: bool = False
) -> tuple[Path, dict[str, Path], dict[str, str]]:
    work = tmp_path / "workspace"
    sources = _pinned_domain_sources()
    crates = {
        "b": _write_domain_crate(work, DOMAIN_B, sources["b"]),
        "c": _write_domain_crate(work, DOMAIN_C, sources["c"]),
    }
    if include_a:
        crates["a"] = _write_domain_crate(work, "replenishment-domain-a", sources["a"])
    (work / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["crates/*"]\nresolver = "2"\n',
        encoding="utf-8",
    )
    return work, crates, sources


def _generate(
    work: Path, crates: Mapping[str, Path], *, source_variant: str = "b"
) -> RustMigrationGeneration:
    return generate_rust_migration(
        source_ir=PIN / source_variant / "wire.ir.json",
        destination_ir=PIN / "c" / "wire.ir.json",
        source_domain_crate=crates[source_variant],
        destination_domain_crate=crates["c"],
        object_identity=PRODUCT,
        output_dir=work / "crates" / MIGRATION_CRATE,
    )


def _write_probe(work: Path, main_rs: str) -> None:
    probe = work / "crates" / "migration-probe"
    (probe / "src").mkdir(parents=True, exist_ok=True)
    (probe / "Cargo.toml").write_text(
        "[package]\n"
        'name = "migration-probe"\n'
        'version = "0.1.0"\n'
        'edition = "2021"\n'
        "\n"
        "[dependencies]\n"
        f'{MIGRATION_CRATE} = {{ path = "../{MIGRATION_CRATE}" }}\n'
        f'{DOMAIN_B} = {{ path = "../{DOMAIN_B}" }}\n'
        f'{DOMAIN_C} = {{ path = "../{DOMAIN_C}" }}\n',
        encoding="utf-8",
    )
    (probe / "src" / "main.rs").write_text(main_rs, encoding="utf-8")


def _cargo(work: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(work / "cargo-target")
    command = [
        "cargo",
        *arguments,
        "--offline",
        "--manifest-path",
        str(work / "Cargo.toml"),
    ]
    return subprocess.run(
        command,
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_cargo_ok(work: Path, *arguments: str) -> None:
    result = _cargo(work, *arguments)
    assert result.returncode == 0, (
        f"cargo {' '.join(arguments)} failed ({result.returncode})\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def _lines(output: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in output.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            parsed[key] = value
    return parsed


def test_generator_pins_exact_contracts_and_lists_outstanding_mappings(tmp_path: Path) -> None:
    work, crates, _ = _prepare_workspace(tmp_path, include_a=True)
    generation = _generate(work, crates)
    report = generation.to_dict()
    assert report["format"] == "codology.migration.rust-skeleton/1"
    assert report["status"] == "scaffolding_only"
    assert report["migrationReady"] is False
    assert generation.migration_ready is False
    assert generation.source.identity == PRODUCT
    assert generation.source.version == "1.0.0"
    assert generation.destination.identity == PRODUCT
    assert generation.destination.version == "2.0.0"
    b_canonical = _canonical_ir_sha256(PIN / "b" / "wire.ir.json")
    c_canonical = _canonical_ir_sha256(PIN / "c" / "wire.ir.json")
    assert generation.source.canonical_sha256 == b_canonical
    assert generation.destination.canonical_sha256 == c_canonical
    assert generation.source.pin == f"codology.ir.minimal/1 sha256:{b_canonical}"
    assert generation.destination.pin == f"codology.ir.minimal/1 sha256:{c_canonical}"
    assert generation.source.file_sha256 == _sha256_bytes((PIN / "b" / "wire.ir.json").read_bytes())
    assert generation.source.canonical_sha256 != generation.destination.canonical_sha256
    assert generation.source.domain_crate == DOMAIN_B
    assert generation.source.domain_crate_version == "0.1.0"
    assert generation.destination.domain_crate == DOMAIN_C
    assert generation.destination.domain_crate_version == "0.1.0"

    assert [item.path for item in generation.generator_owned] == ["Cargo.toml", "src/lib.rs"]
    assert [item.path for item in generation.app_owned] == ["src/application.rs"]
    assert generation.created_app_files == ("src/application.rs",)
    assert generation.preserved_app_files == ()
    obligations = {
        (item.requirement, item.field, item.field_identity)
        for item in generation.outstanding_mappings
    }
    assert obligations == {
        ("destination_field", "reorder_target", f"{PRODUCT}.reorder_target"),
        ("removed_field_disposition", "safety_stock", f"{PRODUCT}.safety_stock"),
    }
    assert generation.removed_required_source_fields == ("target_stock",)

    manifest = tomllib.loads(
        (work / "crates" / MIGRATION_CRATE / "Cargo.toml").read_text(encoding="utf-8")
    )
    package = cast(dict[str, object], manifest["package"])
    dependencies = cast(dict[str, dict[str, object]], manifest["dependencies"])
    assert package["name"] == MIGRATION_CRATE
    assert dependencies[DOMAIN_B] == {"path": f"../{DOMAIN_B}", "version": "=0.1.0"}
    assert dependencies[DOMAIN_C] == {"path": f"../{DOMAIN_C}", "version": "=0.1.0"}

    # A and B are both replenishment.product@1.0.0, but their pinned IR digests and
    # schemas differ: source selection follows the pinned file, not the version label.
    a_canonical = _canonical_ir_sha256(PIN / "a" / "wire.ir.json")
    assert a_canonical != b_canonical
    a_generation = _generate(work, crates, source_variant="a")
    assert a_generation.source.version == "1.0.0"
    assert a_generation.source.canonical_sha256 == a_canonical
    assert a_generation.destination.canonical_sha256 == c_canonical
    assert {(item.requirement, item.field) for item in a_generation.outstanding_mappings} == {
        ("destination_field", "reorder_target")
    }

    # Pointing the B IR at the A domain crate (same label, different schema digest)
    # must fail closed instead of accepting a label-only dependency pin.
    with pytest.raises(MigrationGenerationError, match="not generated from the pinned source"):
        generate_rust_migration(
            source_ir=PIN / "b" / "wire.ir.json",
            destination_ir=PIN / "c" / "wire.ir.json",
            source_domain_crate=crates["a"],
            destination_domain_crate=crates["c"],
            object_identity=PRODUCT,
            output_dir=tmp_path / "wrong-crate",
        )


_PROBE_STUB = """use replenishment_domain_b::{Product, SupplierRef, WarehouseRef};
use replenishment_product_migration::{
    migrate, safety_stock_presence, DESTINATION_CONTRACT_PIN,
    DESTINATION_IDENTITY, DESTINATION_VERSION, SOURCE_CONTRACT_PIN, SOURCE_IDENTITY,
    SOURCE_VERSION,
};

fn source(value: Option<i64>) -> Product {
    Product {
        name: "SKU".to_owned(),
        on_hand: 3,
        reserved_stock: 1,
        target_stock: 10,
        safety_stock: value,
        supplier: SupplierRef { name: "sup".to_owned() },
        warehouse: WarehouseRef { name: "wh".to_owned() },
    }
}

fn main() {
    println!("LIB_SOURCE={}@{}", SOURCE_IDENTITY, SOURCE_VERSION);
    println!("LIB_SOURCE_PIN={}", SOURCE_CONTRACT_PIN);
    println!("LIB_DESTINATION={}@{}", DESTINATION_IDENTITY, DESTINATION_VERSION);
    println!("LIB_DESTINATION_PIN={}", DESTINATION_CONTRACT_PIN);
    println!("PRESENCE_NONE={:?}", safety_stock_presence(&source(None)));
    println!("PRESENCE_ZERO={:?}", safety_stock_presence(&source(Some(0))));
    println!("PRESENCE_POSITIVE={:?}", safety_stock_presence(&source(Some(7))));
    println!("PRESENCE_NEGATIVE={:?}", safety_stock_presence(&source(Some(-2))));
    match migrate(&source(None)) {
        Ok(destination) => {
            println!(
                concat!(
                    "OK name={} on_hand={} reserved_stock={} reorder_target={} ",
                    "supplier={} warehouse={}"
                ),
                destination.name,
                destination.on_hand,
                destination.reserved_stock,
                destination.reorder_target,
                destination.supplier.name,
                destination.warehouse.name,
            );
            for (label, value) in [("absent", None), ("zero", Some(0)), ("positive", Some(7))] {
                match migrate(&source(value)) {
                    Ok(destination) => println!(
                        concat!(
                            "OK[{}] name={} on_hand={} reserved_stock={} ",
                            "reorder_target={} supplier={} warehouse={}"
                        ),
                        label,
                        destination.name,
                        destination.on_hand,
                        destination.reserved_stock,
                        destination.reorder_target,
                        destination.supplier.name,
                        destination.warehouse.name,
                    ),
                    Err(error) => {
                        println!("ERR[{}] kind={}", label, error.kind());
                        std::process::exit(1);
                    }
                }
            }
        }
        Err(error) => {
            println!("KIND={}", error.kind());
            match error.missing_mapping() {
                Some(missing) => {
                    println!("FIELD={}", missing.field);
                    println!("REQUIREMENT={:?}", missing.requirement);
                    println!(
                        "ERR_SOURCE={}@{}",
                        missing.source_identity, missing.source_version
                    );
                    println!("ERR_SOURCE_PIN={}", missing.source_contract_pin);
                    println!(
                        "ERR_DESTINATION={}@{}",
                        missing.destination_identity, missing.destination_version
                    );
                    println!("ERR_DESTINATION_PIN={}", missing.destination_contract_pin);
                }
                None => println!("FIELD=<none>"),
            }
            println!("DISPLAY={}", error);
            std::process::exit(1);
        }
    }
}
"""


def test_skeleton_compiles_and_unimplemented_mapping_fails_closed(tmp_path: Path) -> None:
    work, crates, _ = _prepare_workspace(tmp_path)
    generation = _generate(work, crates)
    _write_probe(work, _PROBE_STUB)
    _assert_cargo_ok(work, "check", "--workspace")
    result = _cargo(work, "run", "--quiet", "-p", "migration-probe")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "OK " not in result.stdout
    assert "OK[" not in result.stdout
    fields = _lines(result.stdout)
    b_canonical = _canonical_ir_sha256(PIN / "b" / "wire.ir.json")
    c_canonical = _canonical_ir_sha256(PIN / "c" / "wire.ir.json")
    assert fields["LIB_SOURCE"] == f"{PRODUCT}@1.0.0"
    assert fields["LIB_SOURCE_PIN"] == f"codology.ir.minimal/1 sha256:{b_canonical}"
    assert fields["LIB_DESTINATION"] == f"{PRODUCT}@2.0.0"
    assert fields["LIB_DESTINATION_PIN"] == f"codology.ir.minimal/1 sha256:{c_canonical}"
    assert fields["KIND"] == "missing_mapping"
    assert fields["FIELD"] == f"{PRODUCT}.reorder_target"
    assert fields["REQUIREMENT"] == "DestinationField"
    assert fields["ERR_SOURCE"] == f"{PRODUCT}@1.0.0"
    assert fields["ERR_SOURCE_PIN"] == f"codology.ir.minimal/1 sha256:{b_canonical}"
    assert fields["ERR_DESTINATION"] == f"{PRODUCT}@2.0.0"
    assert fields["ERR_DESTINATION_PIN"] == f"codology.ir.minimal/1 sha256:{c_canonical}"
    assert f"missing_mapping: destination field {PRODUCT}.reorder_target" in fields["DISPLAY"]
    assert fields["PRESENCE_NONE"] == "Absent"
    assert fields["PRESENCE_ZERO"] == "PresentZero"
    assert fields["PRESENCE_POSITIVE"] == "PresentPositive(7)"
    assert fields["PRESENCE_NEGATIVE"] == "PresentNegative(-2)"
    assert generation.migration_ready is False


def _handwritten_application(full_mapping: bool) -> str:
    safety_body = (
        "        Ok(SafetyStockDisposition::Discarded)"
        if full_mapping
        else "        Err(MappingGap::removed_field_disposition(\n"
        f'            "{PRODUCT}.safety_stock",\n'
        "        ))"
    )
    return (
        """use crate::{
    MappingGap, ProductMapping, SafetyStockDisposition, SafetyStockPresence, SourceProduct,
};

pub struct ApplicationMapping;

pub fn handwritten_fingerprint(source: &SourceProduct) -> i64 {
    source.on_hand * 1000 + source.target_stock * 10 + source.reserved_stock
}

impl ProductMapping for ApplicationMapping {
    fn map_reorder_target(&self, source: &SourceProduct) -> Result<i64, MappingGap> {
        Ok(source.target_stock.wrapping_add(41))
    }

    fn dispose_safety_stock(
        &self,
        _presence: SafetyStockPresence,
    ) -> Result<SafetyStockDisposition, MappingGap> {
"""
        + safety_body
        + """
    }
}
"""
    )


def _probe_with_handwritten() -> str:
    return _PROBE_STUB.replace(
        "use replenishment_product_migration::{",
        "use replenishment_product_migration::application::handwritten_fingerprint;\n"
        "use replenishment_product_migration::{",
    ).replace(
        '    println!("LIB_SOURCE={}@{}", SOURCE_IDENTITY, SOURCE_VERSION);',
        '    println!("FINGERPRINT={}", handwritten_fingerprint(&source(None)));\n'
        '    println!("LIB_SOURCE={}@{}", SOURCE_IDENTITY, SOURCE_VERSION);',
    )


def test_regeneration_preserves_handwritten_mapping_bytes_and_behavior(tmp_path: Path) -> None:
    work, crates, _ = _prepare_workspace(tmp_path)
    generation = _generate(work, crates)
    migration_dir = work / "crates" / MIGRATION_CRATE
    app_path = migration_dir / "src" / "application.rs"
    app_path.write_text(_handwritten_application(full_mapping=False), encoding="utf-8")
    _write_probe(work, _probe_with_handwritten())
    handwritten_bytes = app_path.read_bytes()
    lib_bytes = (migration_dir / "src" / "lib.rs").read_bytes()

    # Tamper with a generator-owned file so regeneration visibly replaces it.
    (migration_dir / "src" / "lib.rs").write_text(
        lib_bytes.decode("utf-8") + "// stale generator-owned marker\n", encoding="utf-8"
    )

    regenerated = _generate(work, crates)
    assert regenerated.preserved_app_files == ("src/application.rs",)
    assert regenerated.created_app_files == ()
    assert app_path.read_bytes() == handwritten_bytes
    assert (migration_dir / "src" / "lib.rs").read_bytes() == lib_bytes
    assert regenerated.generator_owned[1].sha256 == _sha256_bytes(lib_bytes)
    assert generation.source.canonical_sha256 == regenerated.source.canonical_sha256
    assert generation.destination.canonical_sha256 == regenerated.destination.canonical_sha256

    _assert_cargo_ok(work, "check", "--workspace")
    partial = _cargo(work, "run", "--quiet", "-p", "migration-probe")
    assert partial.returncode == 1, partial.stdout + partial.stderr
    assert "OK " not in partial.stdout
    partial_fields = _lines(partial.stdout)
    assert partial_fields["FINGERPRINT"] == "3101"
    assert partial_fields["KIND"] == "missing_mapping"
    assert partial_fields["FIELD"] == f"{PRODUCT}.safety_stock"
    assert partial_fields["REQUIREMENT"] == "RemovedFieldDisposition"

    app_path.write_text(_handwritten_application(full_mapping=True), encoding="utf-8")
    complete_bytes = app_path.read_bytes()
    completed = _generate(work, crates)
    assert completed.preserved_app_files == ("src/application.rs",)
    assert app_path.read_bytes() == complete_bytes
    _assert_cargo_ok(work, "check", "--workspace")
    result = _cargo(work, "run", "--quiet", "-p", "migration-probe")
    assert result.returncode == 0, result.stdout + result.stderr
    output = result.stdout
    assert "FINGERPRINT=3101" in output
    assert (
        "OK name=SKU on_hand=3 reserved_stock=1 reorder_target=51 supplier=sup warehouse=wh"
        in output
    )
    for label in ("absent", "zero", "positive"):
        assert (
            f"OK[{label}] name=SKU on_hand=3 reserved_stock=1 "
            "reorder_target=51 supplier=sup warehouse=wh"
        ) in output
    assert "safety_stock" not in output
    fields = _lines(output)
    assert fields["PRESENCE_NONE"] == "Absent"
    assert fields["PRESENCE_ZERO"] == "PresentZero"
    assert fields["PRESENCE_POSITIVE"] == "PresentPositive(7)"
    assert fields["PRESENCE_NEGATIVE"] == "PresentNegative(-2)"
