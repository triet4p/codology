from __future__ import annotations

import copy
import hashlib
import json
import random
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import cast

import pytest

from codology.author.ts_type_model_gen import generate_ts_type_model
from codology.model.structural_ir import StructuralIrError, read_structural_ir

ROOT = Path(__file__).resolve().parents[1]
TSC = ROOT / "native" / "typescript" / "node_modules" / "typescript" / "bin" / "tsc"
FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-type-model.json"
SCALARS_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-ts-scalars.json"
EXPORT_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-export.json"

_FORBIDDEN = re.compile(r"\b(?:any|unknown)\b")

CONSUMER_SOURCE = r"""
import {
  DOMAIN_MISSING,
  DOMAIN_NULL,
  domainRelationshipMetadata,
  domainValue,
  makeSupplierRef,
  makeWarehouseRef,
  PRODUCT_CHANNEL_ENUM_OPEN,
  PRODUCT_CHANNEL_ENUM_MEMBERS,
  PRODUCT_DIMENSIONS_LABEL_VALUE_WIRE_PATH,
  PRODUCT_IDENTITY,
  PRODUCT_KEY_TYPE,
  PRODUCT_RELATIONSHIPS,
  PRODUCT_STATUS_ENUM_MEMBERS,
  PRODUCT_STATUS_ENUM_OPEN,
  PRODUCT_VERSION,
  SUPPLIER_REF_KEY_TYPE,
  SUPPLIER_REF_TARGET_IDENTITY,
  SUPPLIER_REF_TARGET_VERSION,
  WAREHOUSE_REF_KEY_TYPE,
  WAREHOUSE_REF_TARGET_IDENTITY,
  WAREHOUSE_REF_TARGET_VERSION,
  type DomainFieldState,
  type Product,
  type ProductChannelEnum,
  type ProductDimensionsLabelValue,
  type ProductDimensionsValue,
  type ProductStatusEnum,
  type Supplier,
  type SupplierRef,
  type TreeNode,
  type Warehouse,
  type WarehouseRef,
} from "./domain";

function warehouseKey(reference: WarehouseRef): string { return reference.key; }
function supplierKey(reference: SupplierRef): string { return reference.key; }

function fail(message: string): never { throw new Error(message); }
function equal<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) fail(label + ": " + String(actual) + " != " + String(expected));
}

const warehouse: WarehouseRef = makeWarehouseRef("WH-01");
const supplier: SupplierRef = makeSupplierRef("SU-01");
const status: ProductStatusEnum = "back_order";
const channel: ProductChannelEnum = "partner";

const product: Product = {
  sku: "SKU-1",
  on_hand: 9007199254740993n,
  status,
  channel,
  note: domainValue("rush"),
  backorder_reason: null,
  type: "physical",
  order_id: "ORD-7",
  price: { amount: 1999n, currency: "USD" },
  dimensions: {
    size: 3n,
    label: { type: "box" },
  },
  backups: [makeWarehouseRef("WH-02"), makeWarehouseRef("WH-01"), makeWarehouseRef("WH-02")],
  supplier,
  warehouse,
};

const onHand: bigint = product.on_hand;
equal(onHand, 9007199254740993n, "int64 beyond JS safe integer");
if (product.status !== "back_order") fail("closed enum status");
if (product.channel !== "partner") fail("open enum channel");
if (product.backorder_reason !== null) fail("nullable-only null");
if (product.note.kind !== "value" || product.note.value !== "rush") fail("three-state value");
const missingNote: DomainFieldState<string> = DOMAIN_MISSING;
const nullNote: DomainFieldState<string> = DOMAIN_NULL;
if (missingNote.kind !== "missing") fail("missing state");
if (nullNote.kind !== "null") fail("null state");
const absentChannel: Product = {
  ...product,
  channel: undefined,
  note: DOMAIN_NULL,
  backorder_reason: "awaiting stock",
};
if (absentChannel.channel !== undefined) fail("missing-only channel");
if (absentChannel.note.kind !== "null") fail("explicit null note");
if (absentChannel.backorder_reason !== "awaiting stock") fail("required nullable value");

const price: { readonly amount: bigint; readonly currency: string } = product.price;
const dimensions: ProductDimensionsValue = product.dimensions;
const label: ProductDimensionsLabelValue = dimensions.label;
equal(price.amount, 1999n, "named value int64");
equal(price.currency, "USD", "named value str");
equal(dimensions.size, 3n, "inline value int64");
equal(label.type, "box", "inline keyword-escaped field");
equal(product.type, "physical", "keyword-escaped field");
equal(product.order_id, "ORD-7", "separator-escaped field");

const backups: readonly WarehouseRef[] = product.backups;
equal(backups.length, 3, "ordered collection with duplicate");
equal(warehouseKey(backups[0]!), "WH-02", "collection first");
equal(warehouseKey(backups[1]!), "WH-01", "collection second");
equal(warehouseKey(backups[2]!), "WH-02", "collection duplicate");
equal(warehouseKey(product.warehouse), "WH-01", "warehouse ref");
equal(supplierKey(product.supplier), "SU-01", "supplier ref");

const tree: TreeNode = { label: "root", next: { label: "child", next: undefined } };
if (tree.next === undefined || tree.next.label !== "child") fail("cyclic value ref");
const cycleWarehouse: Warehouse = { name: "WH-01", supplier: makeSupplierRef("SU-01") };
const cycleSupplier: Supplier = { name: "SU-01", home_warehouse: makeWarehouseRef("WH-01") };
if (warehouseKey(cycleSupplier.home_warehouse!) !== cycleWarehouse.name) fail("cyclic link");
if (supplierKey(cycleWarehouse.supplier!) !== cycleSupplier.name) fail("cyclic link reverse");

equal(WAREHOUSE_REF_TARGET_IDENTITY, "domain.warehouse", "ref target identity");
equal(SUPPLIER_REF_TARGET_IDENTITY, "domain.supplier", "ref target identity");
equal(WAREHOUSE_REF_TARGET_VERSION, "1.0.0", "ref target version");
equal(SUPPLIER_REF_TARGET_VERSION, "1.0.0", "ref target version");
equal(WAREHOUSE_REF_KEY_TYPE, "WH", "ref key type");
equal(SUPPLIER_REF_KEY_TYPE, "SU", "ref key type");

equal(PRODUCT_IDENTITY, "domain.product", "entity identity");
equal(PRODUCT_VERSION, "1.0.0", "entity version");
equal(PRODUCT_KEY_TYPE, "SKU", "entity key type");
equal(PRODUCT_STATUS_ENUM_OPEN, false, "closed enum flag");
equal(PRODUCT_STATUS_ENUM_MEMBERS.length, 3, "closed enum members");
equal(PRODUCT_CHANNEL_ENUM_OPEN, true, "open enum flag");
equal(PRODUCT_CHANNEL_ENUM_MEMBERS.length, 2, "open enum members");
equal(PRODUCT_DIMENSIONS_LABEL_VALUE_WIRE_PATH, "dimensions/label", "inline wire path");
equal(PRODUCT_RELATIONSHIPS.length, 3, "relationship count");

const wh = domainRelationshipMetadata("domain.product", "1.0.0", "warehouse");
if (wh === undefined) fail("warehouse relationship metadata");
equal(wh.targetIdentity, "domain.warehouse", "target identity");
equal(wh.targetVersion, "1.0.0", "target version");
equal(wh.targetKind, "ObjectType", "target kind");
equal(wh.cardinality, "one", "cardinality");
if (!wh.required || !wh.navigable) fail("relationship flags");
equal(wh.visibility, "exported", "visibility");
const backupsMeta = domainRelationshipMetadata("domain.product", "1.0.0", "backups");
if (backupsMeta === undefined || backupsMeta.cardinality !== "many") fail("many cardinality");
const cycleMeta = domainRelationshipMetadata("domain.supplier", "1.0.0", "home_warehouse");
if (cycleMeta === undefined || cycleMeta.targetIdentity !== "domain.warehouse") {
  fail("cycle metadata");
}
if (domainRelationshipMetadata("domain.product", "1.0.0", "absent") !== undefined) {
  fail("absent metadata");
}

console.log("CONSUMER_OK");
"""

MIXED_REF_SOURCE = r"""
import { makeSupplierRef, type WarehouseRef, type SupplierRef } from "./domain";

function acceptWarehouse(reference: WarehouseRef): string { return reference.key; }

const supplier: SupplierRef = makeSupplierRef("SU-01");
console.log(acceptWarehouse(supplier));
"""

FORGERY_SOURCE = r"""
import { type WarehouseRef } from "./domain";

const forged: WarehouseRef = {
  __refBrand: "WarehouseRef@domain.warehouse@1.0.0",
  key: "forged",
};
console.log(forged.key);
"""

FORGERY_BARE_SOURCE = r"""
import { type WarehouseRef } from "./domain";

const forged: WarehouseRef = { key: "forged" };
console.log(forged.key);
"""

METADATA_SOURCE = r"""
import {
  DOMAIN_MISSING,
  DOMAIN_RELATIONSHIPS,
  PRODUCT_KEY_TYPE,
  PRODUCT_RELATIONSHIPS,
  domainRelationshipMetadata,
  makeSupplierRef,
  makeWarehouseRef,
  type Product,
  type WarehouseRef,
} from "./domain";

if (PRODUCT_KEY_TYPE !== "SKU-REV") throw new Error("key type metadata did not change");
const rel = domainRelationshipMetadata("domain.product", "1.0.0", "warehouse");
if (rel === undefined || rel.cardinality !== "many") {
  throw new Error("cardinality metadata did not change");
}
if (rel.targetIdentity !== "domain.warehouse") throw new Error("target identity lost");
if (!PRODUCT_RELATIONSHIPS.some(
  (item) => item.name === "warehouse" && item.cardinality === "many",
)) {
  throw new Error("owner relationship list did not change");
}
if (!DOMAIN_RELATIONSHIPS.some(
  (item) => item.name === "warehouse" && item.cardinality === "many",
)) {
  throw new Error("global relationship list did not change");
}
const product: Product = {
  sku: "SKU-1",
  on_hand: 1n,
  status: "active",
  backorder_reason: null,
  type: "physical",
  order_id: "ORD-7",
  price: { amount: 1n, currency: "USD" },
  dimensions: { size: 1n, label: { type: "box" } },
  backups: [makeWarehouseRef("WH-02")],
  supplier: makeSupplierRef("SU-01"),
  warehouse: [makeWarehouseRef("WH-01"), makeWarehouseRef("WH-01")],
  note: DOMAIN_MISSING,
};
const warehouses: readonly WarehouseRef[] = product.warehouse;
if (warehouses.length !== 2) throw new Error("cardinality type did not change");
console.log("METADATA_OK");
"""

SCALAR_CONSUMER_SOURCE = r"""
import {
  domainValue,
  ENTRY_STATE_ENUM_MEMBERS,
  ENTRY_STATE_ENUM_OPEN,
  ENTRY_TAG_ENUM_OPEN,
  type DomainDate,
  type DomainDecimal,
  type DomainDuration,
  type DomainInstant,
  type DomainMoney,
  type Entry,
  type EntryStateEnum,
  type EntryTagEnum,
} from "./domain";

function fail(message: string): never { throw new Error(message); }
const decimal: DomainDecimal = { asWire: () => "12345.6789" };
const money: DomainMoney = {
  minorUnits: 9007199254740993n,
  currency: "USD",
  minorUnitScale: 2,
  asWire: () => ({ minor_units: "9007199254740993", currency: "USD", minor_unit_scale: "2" }),
};
const day: DomainDate = { asWire: () => "2026-12-29" };
const instant: DomainInstant = {
  utcMicros: 9007199254740993n,
  asWire: () => "2026-12-29T00:00:00Z",
};
const duration: DomainDuration = {
  micros: 9007199254740993n,
  unit: "microsecond",
  asWire: () => ({ value: "9007199254740993", unit: "microsecond" }),
};
const state: EntryStateEnum = "closed";
const tag: EntryTagEnum = "partner";
const entry: Entry = {
  count: 9007199254740993n,
  amount: decimal,
  price: money,
  day,
  created_at: instant,
  elapsed: duration,
  ratio: 0.25,
  digest: "deadbeef",
  constructor_: "escaped",
  state,
  tag: domainValue(tag),
};
const count: bigint = entry.count;
if (count !== 9007199254740993n) fail("int64 precision");
if (entry.amount.asWire() !== "12345.6789") fail("decimal text");
if (entry.price.minorUnits !== 9007199254740993n) fail("money minor units");
if (entry.day.asWire() !== "2026-12-29") fail("date wire");
if (entry.created_at.utcMicros !== 9007199254740993n) fail("instant micros");
if (entry.elapsed.unit !== "microsecond" || entry.elapsed.micros !== 9007199254740993n) {
  fail("duration");
}
if (entry.constructor_ !== "escaped") fail("escaped property");
if (ENTRY_STATE_ENUM_OPEN !== false || ENTRY_STATE_ENUM_MEMBERS.length !== 2) {
  fail("closed enum metadata");
}
if (ENTRY_TAG_ENUM_OPEN !== true) fail("open enum metadata");
if (entry.tag.kind !== "value" || entry.tag.value !== "partner") fail("three-state open enum");
console.log("SCALARS_OK");
"""


def _fixture(path: Path = FIXTURE) -> dict[str, object]:
    return cast(dict[str, object], json.loads(path.read_text(encoding="utf-8")))


def _scratch(prefix: str) -> Path:
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=scratch_root))


def _toolchain() -> tuple[str, str]:
    node = shutil.which("node")
    if node is None or not TSC.is_file():
        pytest.skip("TypeScript toolchain is not installed")
    return node, str(TSC)


def _write_project(root: Path, generated: str, sources: dict[str, str]) -> None:
    (root / "domain.ts").write_text(generated, encoding="utf-8")
    for name, source in sources.items():
        (root / name).write_text(source, encoding="utf-8")


def _compile(
    root: Path,
    files: tuple[str, ...],
    *,
    strict: bool = True,
    extra: tuple[str, ...] = (),
) -> subprocess.CompletedProcess[str]:
    node, tsc = _toolchain()
    args = [node, tsc, "--strict", "--target", "es2022", "--module", "commonjs", "--noEmitOnError"]
    if strict:
        args.extend(["--exactOptionalPropertyTypes", "--noUncheckedIndexedAccess"])
    args.extend(extra)
    result = subprocess.run([*args, *files], cwd=root, capture_output=True, text=True, check=False)
    return subprocess.CompletedProcess(
        result.args,
        result.returncode,
        stdout=result.stdout,
        stderr=result.stdout + result.stderr,
    )


def _run(root: Path, script: str) -> subprocess.CompletedProcess[str]:
    node, _ = _toolchain()
    return subprocess.run([node, script], cwd=root, capture_output=True, text=True, check=False)


def test_consumer_compiles_unmodified_generated_types_and_uses_distinct_refs() -> None:
    generated = generate_ts_type_model(_fixture())
    scratch = _scratch("ts-type-model-")
    try:
        _write_project(scratch, generated, {"consumer.ts": CONSUMER_SOURCE})
        compile = _compile(scratch, ("domain.ts", "consumer.ts"))
        assert compile.returncode == 0, compile.stderr
        run = _run(scratch, "consumer.js")
        assert run.returncode == 0, run.stderr
        assert "CONSUMER_OK" in run.stdout
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_plain_object_literal_cannot_forge_branded_ref() -> None:
    generated = generate_ts_type_model(_fixture())
    assert "__refBrand" not in generated
    assert "const warehouse_ref_brand: unique symbol" in generated
    scratch = _scratch("ts-type-model-forgery-")
    try:
        _write_project(
            scratch,
            generated,
            {"forgery.ts": FORGERY_SOURCE, "forgery_bare.ts": FORGERY_BARE_SOURCE},
        )
        pkg = scratch / "pkg"
        decl = _compile(scratch, ("domain.ts",), extra=("--declaration", "--outDir", str(pkg)))
        assert decl.returncode == 0, decl.stderr
        declaration = (pkg / "domain.d.ts").read_text(encoding="utf-8")
        assert "declare const warehouse_ref_brand: unique symbol;" in declaration
        assert "export declare const warehouse_ref_brand" not in declaration
        for name, code in (("forgery.ts", "TS2353"), ("forgery_bare.ts", "TS2741")):
            (pkg / name).write_text((scratch / name).read_text(encoding="utf-8"), encoding="utf-8")
            compile = _compile(pkg, (name,), strict=False, extra=("--noEmit",))
            assert compile.returncode != 0, (
                f"{name} must not type-check against emitted declarations"
            )
            assert code in compile.stderr
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_mixing_ref_types_is_rejected_at_compile_time() -> None:
    generated = generate_ts_type_model(_fixture())
    scratch = _scratch("ts-type-model-reject-")
    try:
        _write_project(scratch, generated, {"mixed_refs.ts": MIXED_REF_SOURCE})
        compile = _compile(scratch, ("domain.ts", "mixed_refs.ts"), strict=False)
        assert compile.returncode != 0, "assigning SupplierRef to WarehouseRef must fail type-check"
        assert "TS2345" in compile.stderr
        assert "SupplierRef" in compile.stderr and "WarehouseRef" in compile.stderr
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
    generated = generate_ts_type_model(document)

    scratch = _scratch("ts-type-model-metadata-")
    try:
        _write_project(scratch, generated, {"reader.ts": METADATA_SOURCE})
        compile = _compile(scratch, ("domain.ts", "reader.ts"))
        assert compile.returncode == 0, compile.stderr
        run = _run(scratch, "reader.js")
        assert run.returncode == 0, run.stderr
        assert "METADATA_OK" in run.stdout
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_exact_scalar_types_and_keyword_escaping_compile_and_run() -> None:
    generated = generate_ts_type_model(SCALARS_FIXTURE.read_text(encoding="utf-8"))
    scratch = _scratch("ts-type-model-scalars-")
    try:
        _write_project(scratch, generated, {"consumer.ts": SCALAR_CONSUMER_SOURCE})
        compile = _compile(scratch, ("domain.ts", "consumer.ts"))
        assert compile.returncode == 0, compile.stderr
        run = _run(scratch, "consumer.js")
        assert run.returncode == 0, run.stderr
        assert "SCALARS_OK" in run.stdout
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_generated_output_contains_no_any_or_unknown_escapes() -> None:
    outputs = [
        generate_ts_type_model(FIXTURE.read_text(encoding="utf-8")),
        generate_ts_type_model(SCALARS_FIXTURE.read_text(encoding="utf-8")),
        generate_ts_type_model(EXPORT_FIXTURE.read_text(encoding="utf-8")),
    ]
    for output in outputs:
        assert _FORBIDDEN.search(output) is None
        assert "as any" not in output and "as unknown" not in output


def test_generation_is_canonical_and_declaration_order_independent() -> None:
    document = _fixture()
    expected = generate_ts_type_model(document)
    assert expected == generate_ts_type_model(json.dumps(document))
    assert expected == generate_ts_type_model(json.dumps(document).encode("utf-8"))

    for seed in range(6):
        rng = random.Random(seed)
        shuffled = copy.deepcopy(document)
        for key in ("objectTypes", "values", "interfaces", "compositions", "modules"):
            items = cast(list[object], shuffled.get(key, []))
            rng.shuffle(items)
            shuffled[key] = items
        for definition in cast(list[dict[str, object]], shuffled["objectTypes"]):
            for key in ("fields", "links"):
                items = cast(list[object], definition.get(key, []))
                rng.shuffle(items)
                definition[key] = items

        def _body(text: str) -> str:
            return "\n".join(
                line
                for line in text.splitlines()
                if not line.startswith("// Source IR:") and "SOURCE_IR_SHA256" not in line
            )

        assert _body(generate_ts_type_model(shuffled)) == _body(expected)


def test_export_fixture_with_recursive_value_and_inline_values_compiles() -> None:
    generated = generate_ts_type_model(EXPORT_FIXTURE.read_text(encoding="utf-8"))
    scratch = _scratch("ts-type-model-export-")
    try:
        _write_project(scratch, generated, {})
        compile = _compile(scratch, ("domain.ts",))
        assert compile.returncode == 0, compile.stderr
        assert "export interface TreeNode" in generated
        assert "readonly next: DomainFieldState<TreeNode>;" in generated
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_malformed_json_raises_structured_diagnostic() -> None:
    for bad in ("", "{", b"\xff\xfe"):
        with pytest.raises(StructuralIrError) as exc:
            generate_ts_type_model(bad)
        assert exc.value.code == "invalid_json"


def test_historical_ts_generator_and_package_pins_are_unchanged() -> None:
    expected = {
        "src/codology/author/ts_domain_gen.py": (
            "dd72100887a03a3fcc229fb1394f73bdab1698dc249cd51db1f67a4a76b13155"
        ),
        "native/typescript/generated/replenishment-domain/src/index.ts": (
            "814594c4cf04470de51eca75c0ed725f25b7ed30c9b1612d72c2717b9455e177"
        ),
        "conformance/typescript-consumer-a/manifest.json": (
            "9b5cf1bab80fb7f77f46f6a809010e01707c13a283c9561455e26cc49de346a2"
        ),
        "conformance/corpus-a/ir/replenishment.ir.json": (
            "171c67af7b3b1aa885d37201836c7b55b4e02c9a5c163fe629a7ba281980525d"
        ),
    }
    for path, digest in expected.items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest
