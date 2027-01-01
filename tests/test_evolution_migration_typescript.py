"""Pinned TypeScript migration skeleton: pins, compile, boundary and fail-closed mapping."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

from codology.evolution import (
    TsMigrationGeneration,
    TsMigrationGenerationError,
    generate_ts_migration,
)
from codology.model.ir import canonical_ir_bytes

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "conformance" / "evolution" / "fixtures" / "pinned"
FULL_A = PIN / "a-full"
PRODUCT = "replenishment.product"
MIGRATION_PACKAGE = "replenishment-product-migration"
DOMAIN_A = "@codology/replenishment-domain-a"
DOMAIN_B = "@codology/replenishment-domain-b"
DOMAIN_C = "@codology/replenishment-domain-c"
MINIMAL_IR = ROOT / "native" / "typescript" / "ir"
WIRE_SEED = ROOT / "native" / "typescript" / "wire"
TSC = ROOT / "native" / "typescript" / "node_modules" / "typescript" / "bin" / "tsc"
TYPES = ROOT / "native" / "typescript" / "node_modules" / "@types"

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


def _pinned_ts_domain_sources() -> dict[str, str]:
    """Regenerate A/B/C domain TypeScript sources with the pinned A-era generator."""
    bundle = _read_object(FULL_A / "frozen-a-declarations.json")
    files = _obj(bundle["files"])
    record = _obj(files["src/codology/author/ts_domain_gen.py"])
    text = cast(str, record["text"])
    data = text.encode("utf-8")
    assert len(data) == record["bytes"]
    assert _sha256_bytes(data) == record["sha256"]
    module = ModuleType("_pinned_ts_domain_gen")
    sys.modules[module.__name__] = module
    try:
        exec(compile(text, "<pinned-ts-domain-gen>", "exec"), module.__dict__)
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


def _tsconfig() -> _Object:
    return {
        "compilerOptions": {
            "target": "ES2022",
            "module": "NodeNext",
            "moduleResolution": "NodeNext",
            "strict": True,
            "exactOptionalPropertyTypes": True,
            "noUncheckedIndexedAccess": True,
            "forceConsistentCasingInFileNames": True,
            "skipLibCheck": True,
            "declaration": True,
            "sourceMap": True,
            "types": ["node"],
            "typeRoots": [str(TYPES)],
            "rootDir": "src",
            "outDir": "dist",
            "noEmitOnError": True,
        },
        "include": ["src/**/*.ts"],
    }


def _export_map() -> _Object:
    return {
        ".": {
            "types": "./dist/index.d.ts",
            "import": "./dist/index.js",
        }
    }


def _write_package(
    package_dir: Path,
    manifest: Mapping[str, object],
    config: Mapping[str, object],
) -> None:
    (package_dir / "package.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    (package_dir / "tsconfig.json").write_text(
        json.dumps(config, indent=2) + "\n", encoding="utf-8"
    )


def _write_support_package(work: Path, package: str, source_dir: Path) -> Path:
    package_dir = work / "node_modules" / package
    (package_dir / "src").mkdir(parents=True, exist_ok=True)
    for path in sorted((source_dir / "src").glob("*.ts")):
        if path.name.endswith(".test.ts"):
            continue
        shutil.copyfile(path, package_dir / "src" / path.name)
    manifest: _Object = {
        "name": package,
        "version": "0.1.0",
        "private": True,
        "type": "module",
        "main": "./dist/index.js",
        "types": "./dist/index.d.ts",
        "exports": _export_map(),
        "scripts": {"build": "tsc -p tsconfig.json"},
    }
    _write_package(package_dir, manifest, _tsconfig())
    return package_dir


def _write_domain_package(work: Path, package: str, index_ts: str) -> Path:
    package_dir = work / "node_modules" / package
    (package_dir / "src").mkdir(parents=True, exist_ok=True)
    (package_dir / "src" / "index.ts").write_text(index_ts, encoding="utf-8")
    manifest: _Object = {
        "name": package,
        "version": "0.1.0",
        "private": True,
        "type": "module",
        "main": "./dist/index.js",
        "types": "./dist/index.d.ts",
        "exports": _export_map(),
        "dependencies": {
            "@codology/minimal-ir": "0.1.0",
            "@codology/wire-seed": "0.1.0",
        },
        "scripts": {"build": "tsc -p tsconfig.json"},
    }
    _write_package(package_dir, manifest, _tsconfig())
    return package_dir


def _prepare_workspace(tmp_path: Path, *, include_a: bool = False) -> tuple[Path, dict[str, Path]]:
    work = tmp_path / "workspace"
    sources = _pinned_ts_domain_sources()
    _write_support_package(work, "@codology/minimal-ir", MINIMAL_IR)
    _write_support_package(work, "@codology/wire-seed", WIRE_SEED)
    packages = {
        "b": _write_domain_package(work, DOMAIN_B, sources["b"]),
        "c": _write_domain_package(work, DOMAIN_C, sources["c"]),
    }
    if include_a:
        packages["a"] = _write_domain_package(work, DOMAIN_A, sources["a"])
    return work, packages


def _generate(
    work: Path, packages: Mapping[str, Path], *, source_variant: str = "b"
) -> TsMigrationGeneration:
    return generate_ts_migration(
        source_ir=PIN / source_variant / "wire.ir.json",
        destination_ir=PIN / "c" / "wire.ir.json",
        source_domain_package=packages[source_variant],
        destination_domain_package=packages["c"],
        object_identity=PRODUCT,
        output_dir=work / "packages" / MIGRATION_PACKAGE,
    )


def _toolchain() -> tuple[str, str]:
    node = shutil.which("node")
    if node is None or not TSC.is_file():
        pytest.skip("TypeScript toolchain is not installed")
    return node, str(TSC)


def _tsc(work: Path, project: Path) -> subprocess.CompletedProcess[str]:
    node, tsc = _toolchain()
    return subprocess.run(
        [node, tsc, "-p", str(project / "tsconfig.json")],
        cwd=work,
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_build(work: Path, project: Path) -> None:
    result = _tsc(work, project)
    assert result.returncode == 0, (
        f"tsc failed ({result.returncode}) for {project}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def _build_workspace(work: Path, packages: Mapping[str, Path]) -> None:
    for name in ("@codology/minimal-ir", "@codology/wire-seed"):
        _assert_build(work, work / "node_modules" / name)
    for package_dir in packages.values():
        _assert_build(work, package_dir)


def _run_probe(work: Path, script_name: str) -> subprocess.CompletedProcess[str]:
    node, _ = _toolchain()
    return subprocess.run(
        [
            node,
            str(work / script_name),
            str(PIN / "b" / "wire.ir.json"),
            str(PIN / "c" / "wire.ir.json"),
            str(PIN / "b" / "payload-absent.json"),
        ],
        cwd=work,
        capture_output=True,
        text=True,
        check=False,
    )


def _lines(output: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in output.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            parsed[key] = value
    return parsed


_PRESENCE_AND_VALIDATION_PROBE = """import { readFileSync } from "node:fs";
import { parseIrDocument } from "@codology/minimal-ir";
import { decodeProduct as decodeSource } from "@codology/replenishment-domain-b";
import {
  migrate,
  missingMappingOf,
  safetyStockPresence,
  SOURCE_IDENTITY,
  SOURCE_VERSION,
  SOURCE_CONTRACT_PIN,
  DESTINATION_IDENTITY,
  DESTINATION_VERSION,
  DESTINATION_CONTRACT_PIN,
} from "./packages/replenishment-product-migration/dist/index.js";

const [sourceIrPath, destinationIrPath, sourcePayloadPath] = process.argv.slice(2);
const sourceIr = parseIrDocument(readFileSync(sourceIrPath, "utf8"));
parseIrDocument(readFileSync(destinationIrPath, "utf8"));
const source = decodeSource(sourceIr, readFileSync(sourcePayloadPath, "utf8"));

function formatPresence(presence) {
  if (presence.kind === "present_positive" || presence.kind === "present_negative") {
    return `${presence.kind}:${String(presence.value)}`;
  }
  return presence.kind;
}

console.log(`LIB_SOURCE=${SOURCE_IDENTITY}@${SOURCE_VERSION}`);
console.log(`LIB_SOURCE_PIN=${SOURCE_CONTRACT_PIN}`);
console.log(`LIB_DESTINATION=${DESTINATION_IDENTITY}@${DESTINATION_VERSION}`);
console.log(`LIB_DESTINATION_PIN=${DESTINATION_CONTRACT_PIN}`);
console.log(`PRESENCE_NONE=${formatPresence(safetyStockPresence(source))}`);
console.log(
  `PRESENCE_ZERO=${formatPresence(safetyStockPresence({ ...source, safety_stock: 0n }))}`,
);
console.log(
  `PRESENCE_POSITIVE=${formatPresence(safetyStockPresence({ ...source, safety_stock: 7n }))}`,
);
console.log(
  `PRESENCE_NEGATIVE=${formatPresence(safetyStockPresence({ ...source, safety_stock: -2n }))}`,
);

const missingRequired = { ...source };
delete missingRequired.target_stock;
for (const [label, candidate] of [
  ["NULL", { ...source, safety_stock: null }],
  ["UNKNOWN", { ...source, unexpected_extra: "x" }],
  ["FLOAT", { ...source, on_hand: 9007199254740993 }],
  ["UNDEFINED_PRESENT", { ...source, safety_stock: undefined }],
  ["MISSING_REQUIRED", missingRequired],
]) {
  const result = migrate(candidate);
  if (result.ok) {
    console.log(`${label}_KIND=ok`);
    process.exit(2);
  }
  console.log(`${label}_KIND=${result.error.kind}`);
}

const result = migrate(source);
if (!result.ok) {
  console.log(`KIND=${result.error.kind}`);
  console.log(`HAS_DESTINATION=${String("destination" in result)}`);
  const missing = missingMappingOf(result.error);
  if (missing !== undefined) {
    console.log(`FIELD=${missing.field}`);
    console.log(`REQUIREMENT=${missing.requirement}`);
    console.log(`ERR_SOURCE=${missing.sourceIdentity}@${missing.sourceVersion}`);
    console.log(`ERR_SOURCE_PIN=${missing.sourceContractPin}`);
    console.log(`ERR_DESTINATION=${missing.destinationIdentity}@${missing.destinationVersion}`);
    console.log(`ERR_DESTINATION_PIN=${missing.destinationContractPin}`);
  } else {
    console.log("FIELD=<none>");
  }
  console.log(`DISPLAY=${result.error.message}`);
  process.exit(1);
}
console.log(`OK name=${result.destination.name}`);
process.exit(0);
"""


def _handwritten_application(full_mapping: bool) -> str:
    safety_body = (
        '    return { ok: true, value: "discarded" };'
        if full_mapping
        else (
            "    return {\n"
            "      ok: false,\n"
            "      gap: {\n"
            '        requirement: "removed_field_disposition",\n'
            '        field: "replenishment.product.safety_stock",\n'
            "      },\n"
            "    };"
        )
    )
    return (
        """import type {
  MappingResult,
  ProductMapping,
  SafetyStockDisposition,
  SafetyStockPresence,
  SourceProduct,
} from "./index.js";

export function handwrittenFingerprint(source: SourceProduct): bigint {
  return source.on_hand * 1000n + source.target_stock * 10n + source.reserved_stock;
}

export class ApplicationMapping implements ProductMapping {
  mapReorderTarget(source: SourceProduct): MappingResult<bigint> {
    return { ok: true, value: source.target_stock + 41n };
  }

  disposeSafetyStock(
    _presence: SafetyStockPresence,
  ): MappingResult<SafetyStockDisposition> {
"""
        + safety_body
        + """
  }
}
"""
    )


_HANDWRITTEN_PROBE = """import { readFileSync } from "node:fs";
import { parseIrDocument } from "@codology/minimal-ir";
import { decodeProduct as decodeSource } from "@codology/replenishment-domain-b";
import { encodeProduct as encodeDestination } from "@codology/replenishment-domain-c";
import * as app from "./packages/replenishment-product-migration/dist/application.js";
import {
  migrate,
  missingMappingOf,
  SOURCE_IDENTITY,
  SOURCE_VERSION,
  SOURCE_CONTRACT_PIN,
  DESTINATION_IDENTITY,
  DESTINATION_VERSION,
  DESTINATION_CONTRACT_PIN,
} from "./packages/replenishment-product-migration/dist/index.js";

const [sourceIrPath, destinationIrPath, sourcePayloadPath] = process.argv.slice(2);
const sourceIr = parseIrDocument(readFileSync(sourceIrPath, "utf8"));
const destinationIr = parseIrDocument(readFileSync(destinationIrPath, "utf8"));
const source = decodeSource(sourceIr, readFileSync(sourcePayloadPath, "utf8"));

console.log(`FINGERPRINT=${String(app.handwrittenFingerprint(source))}`);
console.log(`LIB_SOURCE=${SOURCE_IDENTITY}@${SOURCE_VERSION}`);
console.log(`LIB_SOURCE_PIN=${SOURCE_CONTRACT_PIN}`);
console.log(`LIB_DESTINATION=${DESTINATION_IDENTITY}@${DESTINATION_VERSION}`);
console.log(`LIB_DESTINATION_PIN=${DESTINATION_CONTRACT_PIN}`);

const result = migrate(source);
if (!result.ok) {
  console.log(`KIND=${result.error.kind}`);
  console.log(`HAS_DESTINATION=${String("destination" in result)}`);
  const missing = missingMappingOf(result.error);
  if (missing !== undefined) {
    console.log(`FIELD=${missing.field}`);
    console.log(`REQUIREMENT=${missing.requirement}`);
    console.log(`ERR_SOURCE=${missing.sourceIdentity}@${missing.sourceVersion}`);
    console.log(`ERR_SOURCE_PIN=${missing.sourceContractPin}`);
    console.log(`ERR_DESTINATION=${missing.destinationIdentity}@${missing.destinationVersion}`);
    console.log(`ERR_DESTINATION_PIN=${missing.destinationContractPin}`);
  }
  console.log(`DISPLAY=${result.error.message}`);
  process.exit(1);
}
const destination = result.destination;
console.log(`HAS_DESTINATION=${String("destination" in result)}`);
console.log(
  `OK name=${destination.name} on_hand=${destination.on_hand.toString()} ` +
    `reserved_stock=${destination.reserved_stock.toString()} ` +
    `reorder_target=${destination.reorder_target.toString()} ` +
    `supplier=${destination.supplier.name} warehouse=${destination.warehouse.name}`,
);
console.log(`HAS_SAFETY_STOCK=${String("safety_stock" in destination)}`);
console.log(`ON_HAND_TYPE=${typeof destination.on_hand}`);
const encoded = encodeDestination(destinationIr, destination);
const encodedFields = JSON.parse(encoded).fields;
console.log(`ENCODED=${encoded}`);
console.log(`ENCODED_ON_HAND=${encodedFields.on_hand}`);
console.log(`ENCODED_REORDER=${encodedFields.reorder_target}`);
console.log(`ENCODED_HAS_SAFETY=${String("safety_stock" in encodedFields)}`);

for (const [label, safety] of [["absent", undefined], ["zero", 0n], ["positive", 7n]]) {
  const candidate = { ...source };
  if (safety !== undefined) {
    candidate.safety_stock = safety;
  }
  const mapped = migrate(candidate);
  if (!mapped.ok) {
    console.log(`ERR[${label}]=${mapped.error.kind}:${mapped.error.field}`);
    process.exit(1);
  }
  const value = mapped.destination;
  console.log(
    `OK[${label}] name=${value.name} on_hand=${value.on_hand.toString()} ` +
      `reserved_stock=${value.reserved_stock.toString()} ` +
      `reorder_target=${value.reorder_target.toString()} ` +
      `supplier=${value.supplier.name} warehouse=${value.warehouse.name}`,
  );
  console.log(`OK[${label}]_HAS_SAFETY=${String("safety_stock" in value)}`);
}
process.exit(0);
"""


def test_generator_pins_exact_contracts_and_lists_outstanding_mappings(tmp_path: Path) -> None:
    work, packages = _prepare_workspace(tmp_path, include_a=True)
    generation = _generate(work, packages)
    report = generation.to_dict()
    assert report["format"] == "codology.migration.ts-skeleton/1"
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
    assert generation.source.domain_package == DOMAIN_B
    assert generation.source.domain_package_version == "0.1.0"
    assert generation.destination.domain_package == DOMAIN_C
    assert generation.destination.domain_package_version == "0.1.0"

    assert [item.path for item in generation.generator_owned] == [
        "package.json",
        "tsconfig.json",
        "src/index.ts",
    ]
    assert [item.path for item in generation.app_owned] == ["src/application.ts"]
    assert generation.created_app_files == ("src/application.ts",)
    assert generation.preserved_app_files == ()
    obligations = {
        (item.requirement, item.field, item.field_identity, item.typescript_method)
        for item in generation.outstanding_mappings
    }
    assert obligations == {
        (
            "destination_field",
            "reorder_target",
            f"{PRODUCT}.reorder_target",
            "mapReorderTarget",
        ),
        (
            "removed_field_disposition",
            "safety_stock",
            f"{PRODUCT}.safety_stock",
            "disposeSafetyStock",
        ),
    }
    assert generation.removed_required_source_fields == ("target_stock",)

    migration_dir = work / "packages" / MIGRATION_PACKAGE
    manifest = _read_object(migration_dir / "package.json")
    assert manifest["name"] == MIGRATION_PACKAGE
    assert manifest["version"] == "0.1.0"
    assert manifest["type"] == "module"
    dependencies = cast(dict[str, object], manifest["dependencies"])
    assert dependencies == {DOMAIN_B: "0.1.0", DOMAIN_C: "0.1.0"}
    for spec in dependencies.values():
        assert isinstance(spec, str)
        assert spec == "0.1.0"
        assert not spec.startswith(("^", "~", "*", ">", "<", "="))
        assert "latest" not in spec
    generated_index = (migration_dir / "src" / "index.ts").read_text(encoding="utf-8")
    assert f"codology.ir.minimal/1 sha256:{b_canonical}" in generated_index
    assert f"codology.ir.minimal/1 sha256:{c_canonical}" in generated_index
    assert f"{DOMAIN_B} ==0.1.0" in generated_index
    assert f"{DOMAIN_C} ==0.1.0" in generated_index

    # A and B are both replenishment.product@1.0.0, but their pinned IR digests and
    # schemas differ: source selection follows the pinned file, not the version label.
    a_canonical = _canonical_ir_sha256(PIN / "a" / "wire.ir.json")
    assert a_canonical != b_canonical
    a_generation = _generate(work, packages, source_variant="a")
    assert a_generation.source.version == "1.0.0"
    assert a_generation.source.canonical_sha256 == a_canonical
    assert a_generation.source.domain_package == DOMAIN_A
    assert a_generation.destination.canonical_sha256 == c_canonical
    assert {
        (item.requirement, item.field, item.field_identity)
        for item in a_generation.outstanding_mappings
    } == {("destination_field", "reorder_target", f"{PRODUCT}.reorder_target")}
    a_dependencies = cast(
        dict[str, object],
        _read_object(migration_dir / "package.json")["dependencies"],
    )
    assert a_dependencies == {DOMAIN_A: "0.1.0", DOMAIN_C: "0.1.0"}

    # Pointing the B IR at the A package (same label, different schema digest)
    # must fail closed instead of accepting a label-only dependency pin.
    with pytest.raises(TsMigrationGenerationError, match="not generated from the pinned source"):
        generate_ts_migration(
            source_ir=PIN / "b" / "wire.ir.json",
            destination_ir=PIN / "c" / "wire.ir.json",
            source_domain_package=packages["a"],
            destination_domain_package=packages["c"],
            object_identity=PRODUCT,
            output_dir=tmp_path / "wrong-package",
        )
    with pytest.raises(
        TsMigrationGenerationError, match="not generated from the pinned destination"
    ):
        generate_ts_migration(
            source_ir=PIN / "b" / "wire.ir.json",
            destination_ir=PIN / "c" / "wire.ir.json",
            source_domain_package=packages["b"],
            destination_domain_package=packages["b"],
            object_identity=PRODUCT,
            output_dir=tmp_path / "wrong-destination",
        )


def test_skeleton_compiles_and_unimplemented_mapping_fails_closed(tmp_path: Path) -> None:
    work, packages = _prepare_workspace(tmp_path)
    generation = _generate(work, packages)
    _build_workspace(work, packages)
    migration_dir = work / "packages" / MIGRATION_PACKAGE
    _assert_build(work, migration_dir)
    (work / "probe.mjs").write_text(_PRESENCE_AND_VALIDATION_PROBE, encoding="utf-8")

    result = _run_probe(work, "probe.mjs")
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
    assert fields["HAS_DESTINATION"] == "false"
    assert fields["FIELD"] == f"{PRODUCT}.reorder_target"
    assert fields["REQUIREMENT"] == "destination_field"
    assert fields["ERR_SOURCE"] == f"{PRODUCT}@1.0.0"
    assert fields["ERR_SOURCE_PIN"] == f"codology.ir.minimal/1 sha256:{b_canonical}"
    assert fields["ERR_DESTINATION"] == f"{PRODUCT}@2.0.0"
    assert fields["ERR_DESTINATION_PIN"] == f"codology.ir.minimal/1 sha256:{c_canonical}"
    assert f"missing_mapping: destination field {PRODUCT}.reorder_target" in fields["DISPLAY"]
    assert fields["PRESENCE_NONE"] == "absent"
    assert fields["PRESENCE_ZERO"] == "present_zero"
    assert fields["PRESENCE_POSITIVE"] == "present_positive:7"
    assert fields["PRESENCE_NEGATIVE"] == "present_negative:-2"
    for label in ("NULL", "UNKNOWN", "FLOAT", "UNDEFINED_PRESENT", "MISSING_REQUIRED"):
        assert fields[f"{label}_KIND"] == "invalid_source"
    assert generation.migration_ready is False


def test_regeneration_preserves_handwritten_mapping_bytes_and_behavior(
    tmp_path: Path,
) -> None:
    work, packages = _prepare_workspace(tmp_path)
    generation = _generate(work, packages)
    _build_workspace(work, packages)
    migration_dir = work / "packages" / MIGRATION_PACKAGE
    app_path = migration_dir / "src" / "application.ts"
    app_path.write_text(_handwritten_application(full_mapping=False), encoding="utf-8")
    (work / "probe.mjs").write_text(_HANDWRITTEN_PROBE, encoding="utf-8")
    handwritten_bytes = app_path.read_bytes()
    index_bytes = (migration_dir / "src" / "index.ts").read_bytes()
    manifest_bytes = (migration_dir / "package.json").read_bytes()
    tsconfig_bytes = (migration_dir / "tsconfig.json").read_bytes()

    # Tamper with generator-owned files so regeneration visibly replaces them.
    (migration_dir / "src" / "index.ts").write_text(
        index_bytes.decode("utf-8") + "// stale generator-owned marker\n", encoding="utf-8"
    )
    (migration_dir / "package.json").write_bytes(b'{"name": "tampered"}\n')
    (migration_dir / "tsconfig.json").write_bytes(b'{"compilerOptions": {}}\n')

    regenerated = _generate(work, packages)
    assert regenerated.preserved_app_files == ("src/application.ts",)
    assert regenerated.created_app_files == ()
    assert app_path.read_bytes() == handwritten_bytes
    assert (migration_dir / "src" / "index.ts").read_bytes() == index_bytes
    assert (migration_dir / "package.json").read_bytes() == manifest_bytes
    assert (migration_dir / "tsconfig.json").read_bytes() == tsconfig_bytes
    assert regenerated.generator_owned[2].sha256 == _sha256_bytes(index_bytes)
    assert regenerated.source.canonical_sha256 == generation.source.canonical_sha256
    assert regenerated.destination.canonical_sha256 == generation.destination.canonical_sha256

    _assert_build(work, migration_dir)
    partial = _run_probe(work, "probe.mjs")
    assert partial.returncode == 1, partial.stdout + partial.stderr
    assert "OK " not in partial.stdout
    assert "OK[" not in partial.stdout
    partial_fields = _lines(partial.stdout)
    expected_fingerprint = str(9007199254740993 * 1000 + 10 * 10 + 3)
    assert partial_fields["FINGERPRINT"] == expected_fingerprint
    assert partial_fields["KIND"] == "missing_mapping"
    assert partial_fields["HAS_DESTINATION"] == "false"
    assert partial_fields["FIELD"] == f"{PRODUCT}.safety_stock"
    assert partial_fields["REQUIREMENT"] == "removed_field_disposition"
    assert (
        f"missing_mapping: removed source field disposition {PRODUCT}.safety_stock"
        in partial_fields["DISPLAY"]
    )

    app_path.write_text(_handwritten_application(full_mapping=True), encoding="utf-8")
    complete_bytes = app_path.read_bytes()
    completed = _generate(work, packages)
    assert completed.preserved_app_files == ("src/application.ts",)
    assert app_path.read_bytes() == complete_bytes
    _assert_build(work, migration_dir)
    result = _run_probe(work, "probe.mjs")
    assert result.returncode == 0, result.stdout + result.stderr
    output = result.stdout
    fields = _lines(output)
    assert fields["FINGERPRINT"] == expected_fingerprint
    assert fields["HAS_DESTINATION"] == "true"
    assert fields["HAS_SAFETY_STOCK"] == "false"
    assert fields["ON_HAND_TYPE"] == "bigint"
    assert fields["ENCODED_ON_HAND"] == "9007199254740993"
    assert fields["ENCODED_REORDER"] == "51"
    assert fields["ENCODED_HAS_SAFETY"] == "false"
    assert "safety_stock" not in fields["ENCODED"]
    destination_line = (
        "OK name=Atlas on_hand=9007199254740993 reserved_stock=3 "
        "reorder_target=51 supplier=SU-01 warehouse=WH-01"
    )
    assert destination_line in output
    for label in ("absent", "zero", "positive"):
        assert f"OK[{label}] " + destination_line.removeprefix("OK ") in output
        assert fields[f"OK[{label}]_HAS_SAFETY"] == "false"
