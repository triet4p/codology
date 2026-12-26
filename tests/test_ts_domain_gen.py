from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import cast

import pytest

from codology.author.ts_domain_gen import TsGenError, generate

ROOT = Path(__file__).resolve().parents[1]
CORPUS_IR = ROOT / "conformance" / "corpus-a" / "ir" / "replenishment.ir.json"
GENERATED_SOURCE = (
    ROOT / "native" / "typescript" / "generated" / "replenishment-domain" / "src" / "index.ts"
)
TYPESCRIPT_ROOT = ROOT / "native" / "typescript"
DOMAIN_PACKAGE = TYPESCRIPT_ROOT / "generated" / "replenishment-domain"


def _corpus_ir() -> dict[str, object]:
    document = json.loads(CORPUS_IR.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return cast(dict[str, object], document)


def _object_type(document: dict[str, object], identity: str) -> dict[str, object]:
    object_types = cast(list[dict[str, object]], document["objectTypes"])
    return next(item for item in object_types if item["identity"] == identity)


def _fields(definition: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], definition["fields"])


def test_generate_is_deterministic_and_matches_committed_source() -> None:
    document = _corpus_ir()
    generated = generate(document)

    assert generated == generate(document)
    assert GENERATED_SOURCE.read_bytes() == generated.encode("utf-8")


def test_generate_maps_scalars_optional_fields_and_links() -> None:
    document = _corpus_ir()
    product = _object_type(document, "replenishment.product")
    _fields(product)[0]["required"] = False
    _fields(product)[1]["nullable"] = True
    links = cast(list[dict[str, object]], product["links"])
    links[0]["required"] = False
    links[1]["nullable"] = True

    generated = generate(document)

    assert "name?: string;" in generated
    assert "on_hand: bigint | null;" in generated
    assert "supplier?: SupplierRef;" in generated
    assert "warehouse: WarehouseRef | null;" in generated
    assert "export interface Product" in generated
    assert "export function decodeProduct" in generated
    assert "export function encodeProduct" in generated


def test_reference_contains_every_supported_target_field_with_requiredness() -> None:
    document = _corpus_ir()
    warehouse = _object_type(document, "replenishment.warehouse")
    _fields(warehouse).extend(
        [
            {"name": "id", "logicalType": "int", "required": True, "nullable": False},
            {"name": "active", "logicalType": "bool", "required": True, "nullable": False},
            {"name": "code", "logicalType": "str", "required": False, "nullable": False},
        ]
    )

    generated = generate(document)

    assert (
        "export interface WarehouseRef {\n"
        "  name: string;\n"
        "  id: bigint;\n"
        "  active: boolean;\n"
        "  code?: string;\n"
        "}"
    ) in generated


def test_reference_keeps_nullable_required_and_optional_key_states() -> None:
    document = _corpus_ir()
    warehouse = _object_type(document, "replenishment.warehouse")
    _fields(warehouse).extend(
        [
            {"name": "state", "logicalType": "bool", "required": True, "nullable": True},
            {"name": "alias", "logicalType": "str", "required": False, "nullable": True},
        ]
    )

    generated = generate(document)

    assert "state: boolean | null;" in generated
    assert "alias?: string | null;" in generated


def test_generate_rejects_type_name_collision() -> None:
    document = _corpus_ir()
    object_types = cast(list[dict[str, object]], document["objectTypes"])
    object_types.append(
        {"identity": "other.product", "version": "1.0.0", "fields": [], "links": []}
    )

    with pytest.raises(TsGenError, match="TypeScript type name 'Product'"):
        generate(document)


def test_generate_rejects_object_type_colliding_with_generated_ref() -> None:
    document = _corpus_ir()
    object_types = cast(list[dict[str, object]], document["objectTypes"])
    object_types.append(
        {"identity": "other.supplier_ref", "version": "1.0.0", "fields": [], "links": []}
    )

    with pytest.raises(TsGenError, match="SupplierRef.*emitted for both"):
        generate(document)


def test_generate_rejects_unsupported_logical_type() -> None:
    document = _corpus_ir()
    _fields(_object_type(document, "replenishment.product"))[1]["logicalType"] = "decimal"

    with pytest.raises(TsGenError, match="logicalType.*unsupported"):
        generate(document)


def test_generate_rejects_invalid_field_identifier() -> None:
    document = _corpus_ir()
    _fields(_object_type(document, "replenishment.product"))[0]["name"] = "not-valid"

    with pytest.raises(TsGenError, match="valid TypeScript identifier"):
        generate(document)


def test_generated_package_compiles_when_root_toolchain_is_installed() -> None:
    package_file = TYPESCRIPT_ROOT / "package.json"
    compiler = TYPESCRIPT_ROOT / "node_modules" / "typescript" / "bin" / "tsc"
    if not package_file.is_file() or not compiler.is_file() or shutil.which("npm") is None:
        pytest.skip("root TypeScript toolchain is not installed")

    result = subprocess.run(
        "npm run build",
        shell=True,
        cwd=DOMAIN_PACKAGE,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
