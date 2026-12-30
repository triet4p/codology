from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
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

    generated = generate(document)

    assert "name?: string;" in generated
    assert "on_hand: bigint | null;" in generated
    assert "supplier?: SupplierRef;" in generated
    assert "warehouse: WarehouseRef;" in generated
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

    # Privacy criterion: identity/derived type names are tokenized in generator errors.
    with pytest.raises(TsGenError, match="TypeScript type name <redacted> is shared by"):
        generate(document)


def test_generate_rejects_object_type_colliding_with_generated_ref() -> None:
    document = _corpus_ir()
    object_types = cast(list[dict[str, object]], document["objectTypes"])
    object_types.append(
        {"identity": "other.supplier_ref", "version": "1.0.0", "fields": [], "links": []}
    )

    # Privacy criterion: identity-derived names are tokenized in generator errors.
    with pytest.raises(TsGenError, match="emitted for both"):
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


@pytest.mark.parametrize("name", ["__proto__", "constructor", "prototype"])
@pytest.mark.parametrize("member", ["field", "link"])
def test_generate_rejects_dangerous_property_names(name: str, member: str) -> None:
    document = _corpus_ir()
    product = _object_type(document, "replenishment.product")
    if member == "field":
        _fields(product)[0]["name"] = name
    else:
        links = cast(list[dict[str, object]], product["links"])
        links[0]["name"] = name

    with pytest.raises(TsGenError, match="unsafe for generated object properties"):
        generate(document)


def test_generate_rejects_nullable_link() -> None:
    document = _corpus_ir()
    links = cast(list[dict[str, object]], _object_type(document, "replenishment.product")["links"])
    links[0]["nullable"] = True

    with pytest.raises(TsGenError, match="nullable links are unsupported"):
        generate(document)


def test_generate_maps_non_corpus_identity_segments_to_pascal_case() -> None:
    document: dict[str, object] = {
        "irFormat": "codology.ir.minimal/1",
        "objectTypes": [
            {
                "identity": "sales.catalog.stock-item",
                "version": "1.0.0",
                "fields": [{"name": "sku", "logicalType": "str"}],
                "links": [],
            },
            {
                "identity": "sales.catalog.purchase-order",
                "version": "1.0.0",
                "fields": [{"name": "order_id", "logicalType": "int"}],
                "links": [
                    {
                        "name": "stock_item",
                        "target": {
                            "kind": "ObjectType",
                            "identity": "sales.catalog.stock-item",
                            "version": "1.0.0",
                        },
                    }
                ],
            },
        ],
    }

    generated = generate(document)

    assert "export interface StockItemRef" in generated
    assert "export interface PurchaseOrder" in generated
    assert "stock_item: StockItemRef;" in generated


def test_generated_consumer_compiles_and_round_trips_when_toolchain_is_installed() -> None:
    package_file = TYPESCRIPT_ROOT / "package.json"
    compiler = TYPESCRIPT_ROOT / "node_modules" / "typescript" / "bin" / "tsc"
    node = shutil.which("node")
    if (
        not package_file.is_file()
        or not compiler.is_file()
        or shutil.which("npm") is None
        or node is None
    ):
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

    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ts-domain-gen-", dir=scratch_root) as scratch:
        scratch_dir = Path(scratch)
        module_path = Path(os.path.relpath(DOMAIN_PACKAGE / "dist" / "index.js", scratch_dir))
        module_specifier = module_path.as_posix()
        if not module_specifier.startswith("."):
            module_specifier = f"./{module_specifier}"
        consumer = scratch_dir / "consumer.mts"
        consumer.write_text(
            f'''import {{
  decodeProduct,
  encodeProduct,
  type Product,
  type WarehouseRef,
}} from "{module_specifier}";

const warehouse: WarehouseRef = {{ name: "WH-01" }};
const product: Product = {{
  name: "Widget",
  on_hand: 12n,
  reserved_stock: 3n,
  target_stock: 10n,
  supplier: {{ name: "Supplier" }},
  warehouse,
}};
declare const irDoc: Parameters<typeof decodeProduct>[0];
const encoded: string = encodeProduct(irDoc, product);
const decoded: Product = decodeProduct(irDoc, encoded);
void decoded;
''',
            encoding="utf-8",
        )
        consumer_check = subprocess.run(
            [
                node,
                str(compiler),
                "--strict",
                "--noEmit",
                "--target",
                "ES2022",
                "--module",
                "NodeNext",
                "--moduleResolution",
                "NodeNext",
                "--exactOptionalPropertyTypes",
                "--noUncheckedIndexedAccess",
                "--skipLibCheck",
                str(consumer),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert consumer_check.returncode == 0, consumer_check.stdout + consumer_check.stderr

        runtime = subprocess.run(
            [
                node,
                "--input-type=module",
                "-e",
                """import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { IrDocument } from "@codology/minimal-ir";
import { decodeProduct, encodeProduct } from "./dist/index.js";

const source = JSON.parse(readFileSync(process.env.CORPUS_IR, "utf8"));
const ir = IrDocument.parse(JSON.stringify(source));
const product = {
  name: "Widget",
  on_hand: 12n,
  reserved_stock: 3n,
  target_stock: 10n,
  supplier: { name: "Supplier" },
  warehouse: { name: "WH-01" },
};
const payload = encodeProduct(ir, product);
assert.deepStrictEqual(decodeProduct(ir, payload), product);

const retargetedSource = structuredClone(source);
const retargetedProduct = retargetedSource.objectTypes.find(
  (item) => item.identity === "replenishment.product",
);
retargetedProduct.links.find((link) => link.name === "warehouse").target.identity =
  "replenishment.supplier";
const retargetedIr = IrDocument.parse(JSON.stringify(retargetedSource));
assert.throws(
  () => decodeProduct(retargetedIr, payload),
  (error) =>
    error instanceof Error &&
    error.name === "GeneratedSchemaMismatch" &&
    error.message.includes(".links.warehouse.target.identity"),
);

const changedScalarSource = structuredClone(source);
for (const objectType of changedScalarSource.objectTypes) {
  const name = objectType.fields.find((field) => field.name === "name");
  if (name !== undefined) name.logicalType = "int";
}
for (const interfaceType of changedScalarSource.interfaces) {
  const name = interfaceType.fieldSpecs.find((field) => field.name === "name");
  if (name !== undefined) name.logicalType = "int";
}
const changedScalarIr = IrDocument.parse(JSON.stringify(changedScalarSource));
assert.throws(
  () => decodeProduct(changedScalarIr, payload),
  (error) =>
    error instanceof Error &&
    error.name === "GeneratedSchemaMismatch" &&
    error.message.includes(".fields.name.logicalType"),
);

function assertWarehouseSchemaMismatch(change, expectedPath) {
  const changedSource = structuredClone(source);
  const warehouse = changedSource.objectTypes.find(
    (item) => item.identity === "replenishment.warehouse",
  );
  const warehouseField = warehouse.fields.find((field) => field.name === "name");
  warehouse.implements = [];
  const composition = changedSource.compositions.find(
    (item) => item.identity === "replenishment.supply_heads",
  );
  composition.members = composition.members.filter(
    (member) => member.identity !== "replenishment.warehouse",
  );
  change(warehouse, warehouseField);

  const changedIr = IrDocument.parse(JSON.stringify(changedSource));
  for (const [operation, invoke] of [
    ["decode", () => decodeProduct(changedIr, payload)],
    ["encode", () => encodeProduct(changedIr, product)],
  ]) {
    assert.throws(
      invoke,
      (error) =>
        error instanceof Error &&
        error.name === "GeneratedSchemaMismatch" &&
        error.message.includes(expectedPath),
      `${operation} must reject the changed warehouse schema`,
    );
  }
}

assertWarehouseSchemaMismatch(
  (_warehouse, warehouseField) => {
    warehouseField.logicalType = "int";
  },
  ".fields.name.logicalType",
);
assertWarehouseSchemaMismatch(
  (_warehouse, warehouseField) => {
    warehouseField.required = false;
  },
  ".fields.name.required",
);
assertWarehouseSchemaMismatch(
  (_warehouse, warehouseField) => {
    warehouseField.nullable = true;
  },
  ".fields.name.nullable",
);
assertWarehouseSchemaMismatch(
  (warehouse) => {
    warehouse.fields.push({
      name: "code",
      logicalType: "str",
      required: false,
      nullable: false,
    });
  },
  ".fields",
);
""",
            ],
            cwd=DOMAIN_PACKAGE,
            env={**os.environ, "CORPUS_IR": str(CORPUS_IR)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert runtime.returncode == 0, runtime.stdout + runtime.stderr
