from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from codology.author.ts_codec_gen import (
    TsCodecError,
    generate_ts_codec_module,
    generate_ts_codec_package,
)
from codology.author.ts_type_model_gen import generate_ts_type_model
from codology.model.structural_ir import StructuralIrError, read_structural_ir

ROOT = Path(__file__).resolve().parents[1]
TSC = ROOT / "native" / "typescript" / "node_modules" / "typescript" / "bin" / "tsc"
TYPES = ROOT / "native" / "typescript" / "node_modules" / "@types"
IR_PACKAGE = ROOT / "native" / "typescript" / "ir"
CODEC_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-codec.json"
MAIN_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-type-model.json"
SCALARS_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-ts-scalars.json"
EXPORT_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-export.json"

_FORBIDDEN = re.compile(r"\b(?:any|unknown)\b")

CONSUMER_SOURCE = r"""
import { readFileSync } from "node:fs";
import {
  decodeProduct,
  decodeProductText,
  encodeProduct,
  StructuralIrError,
} from "./codec.js";
import {
  DOMAIN_MISSING,
  DOMAIN_NULL,
  PRODUCT_IDENTITY,
  PRODUCT_VERSION,
  PRODUCT_RELATIONSHIPS,
  type DomainFieldState,
  type Product,
  type WarehouseRef,
} from "./domain.js";

let computeCalls = 0;

function assert(condition: boolean, message: string): void {
  if (!condition) throw new Error(message);
}

function canonical(value: unknown): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  const entries = Object.entries(value as Record<string, unknown>).sort(
    (left, right) => (left[0] < right[0] ? -1 : left[0] > right[0] ? 1 : 0),
  );
  return "{" + entries
    .map(([key, item]) => JSON.stringify(key) + ":" + canonical(item))
    .join(",") + "}";
}

function scaledDecimal(text: string, scale: number): bigint {
  const negative = text.startsWith("-");
  const digits = negative ? text.slice(1) : text;
  const [integer, fraction] = digits.split(".");
  if (integer === undefined || fraction === undefined || fraction.length !== scale) {
    throw new Error("decimal scale");
  }
  if (!/^[0-9]+$/.test(integer) || !/^[0-9]+$/.test(fraction)) {
    throw new Error("decimal digits");
  }
  const units = BigInt(integer + fraction);
  return negative ? -units : units;
}

function displayDecimal(units: bigint, scale: number): string {
  const negative = units < 0n;
  const digits = (negative ? -units : units).toString().padStart(scale + 1, "0");
  const split = digits.length - scale;
  return `${negative ? "-" : ""}${digits.slice(0, split)}.${digits.slice(split)}`;
}

function displayableAvailable(product: Product): [string, string] {
  computeCalls += 1;
  const onHand = scaledDecimal(product.on_hand.asWire(), 2);
  const reserved = scaledDecimal(product.stock.reserved.asWire(), 2);
  const backorder = scaledDecimal(product.stock.backorder.asWire(), 2);
  const available = onHand - reserved - backorder;
  const priceUnits = product.unit_price.minorUnits;
  return [displayDecimal(available, 2), displayDecimal(available * priceUnits, 4)];
}

function valid(wirePath: string, expectedPath: string): void {
  const rawText = readFileSync(wirePath, "utf8");
  const fromUnknown: unknown = JSON.parse(rawText);
  const product = decodeProduct(fromUnknown);
  const fromText = decodeProductText(rawText);
  const encoded = encodeProduct(product);
  assert(canonical(encoded) === canonical(encodeProduct(fromText)), "wire/text decode parity");

  assert(product.sku === "SKU-1", "sku");
  assert(product.seq === 9007199254740993n, "int64 beyond JS safe integer");
  assert(product.active_flag, "bool");
  assert(product.on_hand.asWire() === "9007199254740993.25", "exact decimal");
  assert(product.unit_price.minorUnits === 1250n, "money minor units");
  assert(product.unit_price.currency === "USD", "money currency");
  assert(product.unit_price.minorUnitScale === 2, "money scale");
  assert(product.status === "active", "closed enum");
  assert(product.channel === "archived", "open enum");
  assert(product.note.kind === "value" && product.note.value === "rush", "three-state value");
  assert(product.backorder_reason === null, "nullable-only null");
  assert(product.order_id === "ORD-7", "escaped field");
  assert(product.stock.reserved.asWire() === "12.50", "nested decimal");
  assert(
    product.stock.updated_at.asWire() === "2026-01-01T00:00:00.000000Z",
    "instant normalization",
  );
  assert(product.dimensions.size === 9007199254740993n, "inline int64");
  assert(product.dimensions.label.type === "box", "inline nested escaped field");
  assert(product.received_on.asWire() === "2026-12-28", "date");
  assert(
    product.lead_time !== undefined && product.lead_time.micros === 3600000000n,
    "duration",
  );
  assert(product.warehouse.key === "WH-01", "warehouse ref key");
  assert(product.supplier.key === "SU-01", "supplier ref key");
  assert(product.backups.length === 2, "link set cardinality");
  assert(product.backups[0]!.key === "WH-01", "canonical link order first");
  assert(product.backups[1]!.key === "WH-02", "canonical link order second");
  assert(
    PRODUCT_IDENTITY === "domain.product" && PRODUCT_VERSION === "1.0.0",
    "identity constants",
  );
  assert(
    PRODUCT_RELATIONSHIPS.some(
      (rel) => rel.name === "warehouse" && rel.targetKind === "ObjectType",
    ),
    "relationship metadata",
  );

  const expected = JSON.parse(readFileSync(expectedPath, "utf8"));
  assert(canonical(encoded) === canonical(expected), "encode matches canonical wire");
  const redecoded = decodeProduct(encoded);
  assert(
    canonical(encodeProduct(redecoded)) === canonical(expected),
    "decode(encode(x)) canonical equality",
  );
  const [available, moneyTotal] = displayableAvailable(product);
  const [againAvailable, againTotal] = displayableAvailable(redecoded);
  assert(available === againAvailable && moneyTotal === againTotal, "exact compute stability");

  const { channel: _omittedChannel, lead_time: _omittedLead, ...base } = product;
  const missing: Product = {
    ...base,
    note: DOMAIN_MISSING,
    backorder_reason: "awaiting stock",
  };
  const encMissing = encodeProduct(missing);
  assert(!Object.hasOwn(encMissing.fields, "note"), "missing note omitted");
  assert(!Object.hasOwn(encMissing.fields, "channel"), "missing channel omitted");
  assert(!Object.hasOwn(encMissing.fields, "lead_time"), "missing lead_time omitted");
  assert(encMissing.fields["backorder_reason"] === "awaiting stock", "required nullable value");
  const decMissing = decodeProduct(encMissing);
  assert(decMissing.note.kind === "missing", "missing state preserved");
  assert(decMissing.channel === undefined, "missing-only absent preserved");
  assert(decMissing.lead_time === undefined, "missing-only duration absent");
  assert(decMissing.backorder_reason === "awaiting stock", "nullable value preserved");
  assert(canonical(encodeProduct(decMissing)) === canonical(encMissing), "missing round-trip");

  const nullNote: Product = { ...product, note: DOMAIN_NULL };
  const encNull = encodeProduct(nullNote);
  assert(encNull.fields["note"] === null, "explicit null wire");
  const decNull = decodeProduct(encNull);
  assert(decNull.note.kind === "null", "explicit null state preserved");
  assert(canonical(encodeProduct(decNull)) === canonical(encNull), "null round-trip");
  console.log("PRESENCE_OK");

  const subunits: readonly (readonly [string, string, string])[] = [
    ["0", "0.00", "0.0000"],
    ["5", "0.05", "450359962737049.0250"],
    ["-5", "-0.05", "-450359962737049.0250"],
    ["99", "0.99", "8917127262193570.6950"],
    ["-99", "-0.99", "-8917127262193570.6950"],
    ["100", "1.00", "9007199254740980.5000"],
    ["1250", "12.50", "112589990684262256.2500"],
    ["-1250", "-12.50", "-112589990684262256.2500"],
  ];
  for (const [minor, expectedAmount, expectedTotal] of subunits) {
    const variant = structuredClone(expected);
    variant.fields.unit_price.minor_units = minor;
    const decoded = decodeProduct(variant);
    assert(decoded.unit_price.minorUnits === BigInt(minor), "exact minor_units");
    const amount = displayDecimal(decoded.unit_price.minorUnits, decoded.unit_price.minorUnitScale);
    const total = displayableAvailable(decoded)[1];
    assert(amount === expectedAmount && total === expectedTotal, "sub-unit exact compute");
    assert(canonical(encodeProduct(decoded)) === canonical(variant), "sub-unit canonical wire");
    console.log("SUBUNIT=" + minor + ":" + amount + ":" + total);
  }
  console.log(
    "AVAILABLE=" + available
    + " MONEY_TOTAL=" + moneyTotal
    + " COMPUTE_CALLS=" + computeCalls,
  );
}

function reject(casePath: string): void {
  const rawText = readFileSync(casePath, "utf8");
  try {
    const product = decodeProductText(rawText);
    displayableAvailable(product);
    console.log("UNEXPECTED_ACCEPT");
    process.exit(1);
  } catch (error) {
    if (!(error instanceof StructuralIrError)) {
      console.log("UNEXPECTED_ERROR " + String(error));
      process.exit(1);
    }
    console.log(
      "REJECTED code=" + error.code
      + " path=" + error.path
      + " compute_calls=" + computeCalls,
    );
  }
}

const args = process.argv.slice(2);
if (args[0] === "valid") valid(args[1]!, args[2]!);
else if (args[0] === "reject") reject(args[1]!);
else throw new Error("mode");
"""

MAIN_CONSUMER_SOURCE = r"""
import { readFileSync } from "node:fs";
import { decodeProduct, decodeProductText, encodeProduct } from "./codec.js";
import {
  DOMAIN_MISSING,
  DOMAIN_NULL,
  PRODUCT_CHANNEL_ENUM_OPEN,
  PRODUCT_STATUS_ENUM_MEMBERS,
  domainValue,
  type DomainFieldState,
  type Product,
  type WarehouseRef,
} from "./domain.js";

function assert(condition: boolean, message: string): void {
  if (!condition) throw new Error(message);
}
function canonical(value: unknown): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  const entries = Object.entries(value as Record<string, unknown>).sort(
    (left, right) => (left[0] < right[0] ? -1 : left[0] > right[0] ? 1 : 0),
  );
  return "{" + entries
    .map(([key, item]) => JSON.stringify(key) + ":" + canonical(item))
    .join(",") + "}";
}

const text = readFileSync(process.argv[2]!, "utf8");
const fromText: unknown = JSON.parse(text);
const product = decodeProduct(fromText);
assert(
  canonical(encodeProduct(product)) === canonical(encodeProduct(decodeProductText(text))),
  "decode parity",
);
assert(product.on_hand === 9007199254740993n, "int64 exact");
assert(product.price.amount === 1999n, "named value int64");
assert(product.dimensions.size === 3n, "inline value int64");
assert(
  product.status === "back_order" && !PRODUCT_STATUS_ENUM_MEMBERS.includes("bogus"),
  "closed enum",
);
assert(product.channel === "partner" && PRODUCT_CHANNEL_ENUM_OPEN, "open enum");
assert(product.note.kind === "value" && product.note.value === "rush", "three-state value");
assert(product.backorder_reason === null, "nullable-only null");
assert(product.order_id === "ORD-7" && product.type === "physical", "escaped fields");
const warehouse: WarehouseRef = product.warehouse;
assert(warehouse.key === "WH-01", "branded ref from factory");
assert(product.backups.length === 2, "link set cardinality");
assert(
  product.backups[0]!.key === "WH-01" && product.backups[1]!.key === "WH-02",
  "canonical link order",
);

const encoded = encodeProduct(product);
assert(canonical(encodeProduct(decodeProduct(encoded))) === canonical(encoded), "round-trip");

const { channel: _omitted, ...base } = product;
const missing: Product = { ...base, note: DOMAIN_MISSING, backorder_reason: "awaiting stock" };
const encMissing = encodeProduct(missing);
assert(
  !Object.hasOwn(encMissing.fields, "channel")
  && !Object.hasOwn(encMissing.fields, "note"),
  "missing omitted",
);
assert(decodeProduct(encMissing).note.kind === "missing", "missing state");
const nullNote: Product = { ...product, note: DOMAIN_NULL };
assert(decodeProduct(encodeProduct(nullNote)).note.kind === "null", "null state");
console.log("MAIN_CONSUMER_OK");
"""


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
    fields["backups"] = list(reversed(cast(list[object], fields["backups"])))
    return wire


def _main_wire() -> dict[str, Any]:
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
            "on_hand": "9007199254740993",
            "status": "back_order",
            "channel": "partner",
            "note": "rush",
            "backorder_reason": None,
            "type": "physical",
            "order-id": "ORD-7",
            "price": {"amount": "1999", "currency": "USD"},
            "dimensions": {"size": "3", "label": {"type": "box"}},
            "backups": [{**warehouse, "key": "WH-02"}, copy.deepcopy(warehouse)],
            "supplier": {
                "kind": "ObjectType",
                "identity": "domain.supplier",
                "version": "1.0.0",
                "key": "SU-01",
            },
            "warehouse": warehouse,
        },
    }


def _scratch(prefix: str) -> Path:
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=scratch_root))


def _toolchain() -> tuple[str, str]:
    node = shutil.which("node")
    if node is None or not TSC.is_file():
        pytest.skip("TypeScript toolchain is not installed")
    return node, str(TSC)


def _write_project(
    root: Path,
    source: str | bytes,
    consumer: str | None = None,
) -> None:
    files = generate_ts_codec_package(source)
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    (root / "package.json").write_text('{"type": "module"}\n', encoding="utf-8")
    modules = root / "node_modules" / "@codology"
    modules.mkdir(parents=True, exist_ok=True)
    link = modules / "minimal-ir"
    if not link.exists():
        link.symlink_to(IR_PACKAGE.resolve(), target_is_directory=True)
    if consumer is not None:
        (root / "consumer.ts").write_text(consumer, encoding="utf-8")


def _compile(root: Path, files: tuple[str, ...]) -> subprocess.CompletedProcess[str]:
    node, tsc = _toolchain()
    args = [
        node,
        tsc,
        "--strict",
        "--target",
        "es2022",
        "--module",
        "nodenext",
        "--moduleResolution",
        "nodenext",
        "--exactOptionalPropertyTypes",
        "--noUncheckedIndexedAccess",
        "--skipLibCheck",
        "--types",
        "node",
        "--typeRoots",
        str(TYPES),
        "--noEmitOnError",
        *files,
    ]
    result = subprocess.run(args, cwd=root, capture_output=True, text=True, check=False)
    return subprocess.CompletedProcess(
        result.args, result.returncode, result.stdout, result.stdout + result.stderr
    )


def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    node, _ = _toolchain()
    result = subprocess.run(
        [node, "consumer.js", *args], cwd=root, capture_output=True, text=True, check=False
    )
    return subprocess.CompletedProcess(
        result.args, result.returncode, result.stdout, result.stdout + result.stderr
    )


def _rejection_cases() -> list[tuple[str, str, str, str | dict[str, Any] | list[object]]]:
    def mutate(
        change: Callable[[dict[str, Any]], None], code: str, path: str, label: str
    ) -> tuple[str, str, str, dict[str, Any]]:
        wire = _valid_wire()
        change(cast(dict[str, Any], wire["fields"]))
        return (label, code, path, wire)

    cases: list[tuple[str, str, str, str | dict[str, Any] | list[object]]] = [
        mutate(
            lambda f: f.update({"status": "bogus"}),
            "closed_enum_unknown_member",
            "/fields/status",
            "closed_enum",
        ),
        mutate(
            lambda f: f["dimensions"]["label"].update({"type": 99}),
            "invalid_value",
            "/fields/dimensions/label/type",
            "nested_wrong_type",
        ),
        mutate(
            lambda f: f["warehouse"].update({"kind": "Value"}),
            "wrong_ref_kind",
            "/fields/warehouse/kind",
            "wrong_ref_kind",
        ),
        mutate(
            lambda f: f["warehouse"].update({"identity": "domain.supplier"}),
            "wrong_ref_identity",
            "/fields/warehouse/identity",
            "wrong_ref_identity",
        ),
        mutate(
            lambda f: f["warehouse"].update({"version": "2.0.0"}),
            "wrong_ref_version",
            "/fields/warehouse/version",
            "wrong_ref_version",
        ),
        mutate(
            lambda f: f["warehouse"].update({"key": 7}),
            "invalid_value",
            "/fields/warehouse/key",
            "wrong_ref_key_type",
        ),
        mutate(lambda f: f.pop("sku"), "missing_required", "/fields/sku", "missing_required"),
        mutate(
            lambda f: f.update({"sku": None}),
            "null_not_allowed",
            "/fields/sku",
            "null_non_nullable",
        ),
        mutate(
            lambda f: f.update({"seq": "9223372036854775808"}),
            "invalid_value",
            "/fields/seq",
            "int64_overflow",
        ),
        mutate(
            lambda f: f.update({"seq": 9007199254740993}),
            "invalid_value",
            "/fields/seq",
            "int64_unsafe_number",
        ),
        mutate(
            lambda f: f.update({"on_hand": "9007199254740993.2"}),
            "invalid_value",
            "/fields/on_hand",
            "decimal_scale",
        ),
        mutate(
            lambda f: f.update({"on_hand": "999999999999999999.99"}),
            "invalid_value",
            "/fields/on_hand",
            "decimal_precision",
        ),
        mutate(
            lambda f: f["unit_price"].update({"currency": "EUR"}),
            "invalid_value",
            "/fields/unit_price",
            "money_currency",
        ),
        mutate(
            lambda f: f["unit_price"].update({"minor_unit_scale": "3"}),
            "invalid_value",
            "/fields/unit_price",
            "money_scale",
        ),
        mutate(
            lambda f: f["unit_price"].update({"minor_units": "12.5"}),
            "invalid_value",
            "/fields/unit_price/minor_units",
            "money_uncanonical",
        ),
        mutate(
            lambda f: f["lead_time"].update({"unit": "second"}),
            "invalid_value",
            "/fields/lead_time/unit",
            "duration_unit",
        ),
        mutate(
            lambda f: f.update({"received_on": 20261228}),
            "invalid_value",
            "/fields/received_on",
            "date_non_string",
        ),
        mutate(
            lambda f: f.update({"unknown_extra": "x"}),
            "unknown_field",
            "/fields/unknown_extra",
            "unknown_field",
        ),
        mutate(
            lambda f: f["backups"].append({**f["warehouse"], "key": "WH-01"}),
            "duplicate_collection_item",
            "/fields/backups/2",
            "duplicate_link",
        ),
        mutate(
            lambda f: f.update({"backups": {"key": "WH-01"}}),
            "invalid_cardinality",
            "/fields/backups",
            "link_cardinality",
        ),
        mutate(
            lambda f: f["warehouse"].update({"key": {"kind": "composite", "members": {}}}),
            "invalid_value",
            "/fields/warehouse/key",
            "wrong_key_shape",
        ),
        mutate(
            lambda f: f["stock"].update({"reserved": "-0.00"}),
            "invalid_value",
            "/fields/stock/reserved",
            "decimal_negative_zero",
        ),
    ]
    cases.append(("malformed_root_array", "invalid_value", "", [1, 2, 3]))
    valid_text = json.dumps(_valid_wire())
    duplicate = valid_text.replace('"sku": "SKU-1"', '"sku": "SKU-1", "sku": "SKU-2"')
    cases.append(("duplicate_json_member", "duplicate_json_member", "/fields/sku", duplicate))
    cases.append(("malformed_json_text", "invalid_json", "", "{broken"))
    return cases


def test_consumer_valid_round_trip_and_exact_compute() -> None:
    source = CODEC_FIXTURE.read_text(encoding="utf-8")
    scratch = _scratch("ts-codec-valid-")
    try:
        _write_project(scratch, source, CONSUMER_SOURCE)
        compile = _compile(scratch, ("domain.ts", "codec.ts", "consumer.ts"))
        assert compile.returncode == 0, compile.stderr
        (scratch / "wire.json").write_text(json.dumps(_valid_wire()), encoding="utf-8")
        (scratch / "canonical.json").write_text(
            json.dumps(_expected_canonical_wire()), encoding="utf-8"
        )
        run = _run(scratch, "valid", "wire.json", "canonical.json")
        assert run.returncode == 0, run.stderr
        assert (
            "AVAILABLE=9007199254740980.50 MONEY_TOTAL=112589990684262256.2500 COMPUTE_CALLS=10"
            in run.stdout
        )
        assert "PRESENCE_OK" in run.stdout
        assert "SUBUNIT=0:0.00:0.0000" in run.stdout
        assert "SUBUNIT=-1250:-12.50:-112589990684262256.2500" in run.stdout
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.fixture(scope="module")
def reject_project() -> Iterator[Path]:
    scratch = _scratch("ts-codec-reject-")
    _write_project(scratch, CODEC_FIXTURE.read_text(encoding="utf-8"), CONSUMER_SOURCE)
    compile = _compile(scratch, ("domain.ts", "codec.ts", "consumer.ts"))
    assert compile.returncode == 0, compile.stderr
    yield scratch
    shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.parametrize(
    "label,code,path,payload", _rejection_cases(), ids=[c[0] for c in _rejection_cases()]
)
def test_rejected_fixtures_are_structured_and_prevent_compute(
    label: str,
    code: str,
    path: str,
    payload: str | dict[str, Any] | list[object],
    reject_project: Path,
) -> None:
    case_path = reject_project / "case.json"
    case_path.write_text(
        payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8"
    )
    run = _run(reject_project, "reject", "case.json")
    assert run.returncode == 0, f"{label}: {run.stderr}"
    assert f"REJECTED code={code} path={path} compute_calls=0" in run.stdout, (
        f"{label}: unexpected diagnostic {run.stdout!r}"
    )


def test_t04_main_fixture_consumer_proves_branded_refs_and_presence() -> None:
    scratch = _scratch("ts-codec-main-")
    try:
        _write_project(scratch, MAIN_FIXTURE.read_text(encoding="utf-8"), MAIN_CONSUMER_SOURCE)
        compile = _compile(scratch, ("domain.ts", "codec.ts", "consumer.ts"))
        assert compile.returncode == 0, compile.stderr
        (scratch / "wire.json").write_text(json.dumps(_main_wire()), encoding="utf-8")
        run = _run(scratch, "wire.json")
        assert run.returncode == 0, run.stderr
        assert "MAIN_CONSUMER_OK" in run.stdout
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_generated_output_has_no_any_unknown_or_casts_and_t04_bytes_are_unchanged() -> None:
    expected_hashes = {
        "main": "7a3647adbf700ea11b032a7a40dbaf072031e121c63b66e25d91b4a8bd3cd210",
        "codec": "27c3d391c898a46d913bf56012fbe538cb93be4b6f296f22f14bd811b64c6579",
        "scalars": "5f1c15a21af38e067d6f22a84ce6d77a9a8b20c23f6e452d712e72ccdc3ca6bd",
        "export": "deb48589528be5e30c428bb167c0de74e97366cd0e74777c073b5543c791fd54",
    }
    for name, path in (
        ("main", MAIN_FIXTURE),
        ("codec", CODEC_FIXTURE),
        ("scalars", SCALARS_FIXTURE),
        ("export", EXPORT_FIXTURE),
    ):
        domain = generate_ts_type_model(path.read_text(encoding="utf-8"))
        assert hashlib.sha256(domain.encode("utf-8")).hexdigest() == expected_hashes[name]
        assert _FORBIDDEN.search(domain) is None
    for path in (CODEC_FIXTURE, MAIN_FIXTURE):
        package = generate_ts_codec_package(path.read_text(encoding="utf-8"))
        assert package["domain.ts"] == generate_ts_type_model(path.read_text(encoding="utf-8"))
        for name, text in package.items():
            assert _FORBIDDEN.search(text) is None
            assert "as any" not in text and "as unknown" not in text
            assert re.search(r"\bS\d{2}-T\d{2}\b", text) is None
            assert re.search(r"[A-Za-z]:/", text) is None
            if name == "codec.ts":
                assert re.search(r"\bas\b", text) is None


def test_non_portable_and_cyclic_shapes_fail_closed() -> None:
    with pytest.raises(TsCodecError) as exc:
        generate_ts_codec_module(SCALARS_FIXTURE.read_text(encoding="utf-8"))
    # Scalar names are rejected values; the diagnostic tokenizes them while keeping the pointer.
    assert exc.value.code == "unsupported_scalar"
    assert "<redacted>" in str(exc.value) and "/objectTypes/0/fields/7" in str(exc.value)

    cyclic = _valid_wire()
    document = json.loads(CODEC_FIXTURE.read_text(encoding="utf-8"))
    product = next(
        item
        for item in cast(list[dict[str, Any]], document["objectTypes"])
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
    read_structural_ir(json.dumps(document))
    with pytest.raises(TsCodecError) as exc:
        generate_ts_codec_module(json.dumps(document))
    assert "cyclic named Value projection" in str(exc.value) and "/values/1/fields/1" in str(
        exc.value
    )
    assert cyclic["fields"]["sku"] == "SKU-1"


def test_native_codec_tree_and_historical_pins_are_unchanged() -> None:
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
        "native/typescript/ir/src/structural-codec.ts": (
            "d0806a312ddbd8fd1e793e268b819b66cacf433c2faaab635c864ed53b2ed6a2"
        ),
        "native/typescript/ir/src/structural-codec-scalars.ts": (
            "10b30f15d76bb03fddcdddd94d2c51ee55f260246220e462295076fc220635e4"
        ),
        "native/typescript/ir/src/structural-codec-containers.ts": (
            "97348d37796f48ed51c079aeb0ee51d95a9e463adc73b3b7038f172b858d60c8"
        ),
        "native/typescript/ir/src/structural-codec-types.ts": (
            "148d3ef60f57ffe76aaa8e111df4b902955aa89ecf48c246ebec559e4f295565"
        ),
        "native/typescript/ir/src/structural-payload-validation.ts": (
            "a7554ba8474186cbd673cd37390f11b5fd056bd16deafda3f84b8fa0937ae986"
        ),
    }
    for path, digest in expected.items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest


def test_malformed_json_raises_structured_diagnostic() -> None:
    for bad in ("", "{", b"\xff\xfe"):
        with pytest.raises(StructuralIrError) as exc:
            generate_ts_codec_module(bad)
        assert exc.value.code == "invalid_json"
