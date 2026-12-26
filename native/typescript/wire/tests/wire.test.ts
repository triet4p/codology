import { readFileSync } from "node:fs";
import { test } from "node:test";
import { parseIrDocument, type IrDocument } from "@codology/minimal-ir";
import { WireSeedError, decode, encode } from "../src/index.js";

const irText = fixture("conformance/corpus-a/ir/replenishment.ir.json");
const validText = fixture("conformance/corpus-a/payloads/valid-product.json");

function fixture(path: string): string {
  return readFileSync(new URL(`../../../../../${path}`, import.meta.url), "utf8");
}

function document(): IrDocument {
  return parseIrDocument(irText);
}

function payload(text = validText): Record<string, unknown> {
  return JSON.parse(text) as Record<string, unknown>;
}

function fieldsOf(value: Record<string, unknown>): Record<string, unknown> {
  return value.fields as Record<string, unknown>;
}

function expectError(code: string, path: string, action: () => unknown): void {
  try {
    action();
  } catch (error) {
    if (!(error instanceof WireSeedError)) {
      throw new Error(`expected ${code}, received ${String(error)}`);
    }
    if (error.code !== code || error.path !== path) {
      throw new Error(`expected ${code} at ${path}, received ${error.code} at ${error.path}`);
    }
    return;
  }
  throw new Error(`expected ${code} at ${path}, but the operation succeeded`);
}

function normalizedJson(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map(normalizedJson).join(",")}]`;
  }
  if (value !== null && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record).sort().map((key) => `${JSON.stringify(key)}:${normalizedJson(record[key])}`).join(",")}}`;
  }
  const json = JSON.stringify(value);
  if (json === undefined) throw new Error("value could not be represented as JSON");
  return json;
}

function checkRoundTrip(text: string, ir: IrDocument): void {
  const instance = decode(text, ir);
  const encoded = encode(instance, ir);
  if (normalizedJson(JSON.parse(encoded)) !== normalizedJson(JSON.parse(text))) {
    throw new Error("wire payload changed during decode/encode round-trip");
  }
}

test("corpus product decodes exact bigint values and round-trips", () => {
  const instance = decode(validText, document());
  if (instance.identity !== "replenishment.product" || instance.version !== "1.0.0") {
    throw new Error("decoded definition identity/version did not match the payload");
  }
  if (instance.values.on_hand !== 9007199254740993n) {
    throw new Error("the integer above Number.MAX_SAFE_INTEGER lost precision");
  }
  if (instance.values.reserved_stock !== 3n || instance.values.target_stock !== 10n) {
    throw new Error("integer fields did not decode as bigint");
  }
  checkRoundTrip(validText, document());
});

test("corpus bounds and Int64 maximum remain exact", () => {
  const boundsText = fixture("conformance/corpus-a/payloads/valid-product-bounds.json");
  const bounds = decode(boundsText, document());
  if (bounds.values.on_hand !== -(1n << 63n) || bounds.values.reserved_stock !== 0n) {
    throw new Error("Int64 minimum or canonical zero changed");
  }
  if (bounds.values.target_stock !== 9007199254740993n) {
    throw new Error("large Int64 value changed");
  }
  checkRoundTrip(boundsText, document());

  const max = payload();
  fieldsOf(max).target_stock = "9223372036854775807";
  const instance = decode(JSON.stringify(max), document());
  if (instance.values.target_stock !== (1n << 63n) - 1n) {
    throw new Error("Int64 maximum was not decoded exactly");
  }
  if (!encode(instance, document()).includes('"target_stock":"9223372036854775807"')) {
    throw new Error("Int64 maximum did not encode as its exact decimal string");
  }
});

test("corpus errors retain Python wire-seed error codes and paths", () => {
  const cases: Array<[string, string, string]> = [
    ["error-missing-link.json", "MissingRequired", "fields.supplier"],
    ["error-overflow.json", "BadInt64Value", "fields.on_hand"],
    ["error-wrong-kind-ref.json", "RefMismatch", "fields.warehouse"],
    ["error-wrong-version-ref.json", "RefMismatch", "fields.supplier"],
  ];
  for (const [name, code, path] of cases) {
    expectError(code, path, () => decode(fixture(`conformance/corpus-a/payloads/${name}`), document()));
  }
});

test("JSON numbers and booleans cannot stand in for Int64 strings", () => {
  for (const value of [12, true]) {
    const input = payload();
    fieldsOf(input).on_hand = value;
    expectError("BadInt64Value", "fields.on_hand", () => decode(JSON.stringify(input), document()));
  }
});

test("required null and a missing fields envelope are rejected distinctly", () => {
  const nullInput = payload();
  fieldsOf(nullInput).target_stock = null;
  expectError("NullNotAllowed", "fields.target_stock", () => decode(JSON.stringify(nullInput), document()));

  const missingFields = payload();
  delete missingFields.fields;
  expectError("MissingRequired", "payload.fields", () => decode(JSON.stringify(missingFields), document()));
});

test("optional absent values stay absent through encoding", () => {
  const mutableIr = JSON.parse(irText) as {
    objectTypes: Array<Record<string, unknown>>;
  };
  const product = mutableIr.objectTypes.find((item) => item.identity === "replenishment.product");
  if (product === undefined || !Array.isArray(product.fields)) {
    throw new Error("corpus Product definition was not found");
  }
  (product.fields as Array<Record<string, unknown>>).push({
    name: "safety_stock",
    logicalType: "int",
    required: false,
    nullable: false,
  });

  const ir = parseIrDocument(JSON.stringify(mutableIr));
  const instance = decode(validText, ir);
  if (Object.hasOwn(instance.values, "safety_stock")) {
    throw new Error("absent optional field was materialized");
  }
  const encoded = JSON.parse(encode(instance, ir)) as { fields: Record<string, unknown> };
  if (Object.hasOwn(encoded.fields, "safety_stock")) {
    throw new Error("absent optional field was emitted");
  }
});

test("reference key values use declared scalar error classes", () => {
  const wrongType = payload();
  const warehouse = fieldsOf(wrongType).warehouse as Record<string, unknown>;
  (warehouse.key as Record<string, unknown>).name = 7;
  expectError("WrongValueType", "fields.warehouse.key.name", () => decode(JSON.stringify(wrongType), document()));

  const missingKey = payload();
  const missingWarehouse = fieldsOf(missingKey).warehouse as Record<string, unknown>;
  missingWarehouse.key = {};
  expectError("BadRefKey", "fields.warehouse.key.name", () => decode(JSON.stringify(missingKey), document()));

  const unknownKey = payload();
  const unknownWarehouse = fieldsOf(unknownKey).warehouse as Record<string, unknown>;
  unknownWarehouse.key = { unknown: "WH-01" };
  expectError("BadRefKey", "fields.warehouse.key.unknown", () => decode(JSON.stringify(unknownKey), document()));

  const intKeyIr = JSON.parse(irText) as {
    objectTypes: Array<Record<string, unknown>>;
  };
  const warehouseDefinition = intKeyIr.objectTypes.find((item) => item.identity === "replenishment.warehouse");
  if (warehouseDefinition === undefined || !Array.isArray(warehouseDefinition.fields)) {
    throw new Error("corpus Warehouse definition was not found");
  }
  const name = (warehouseDefinition.fields as Array<Record<string, unknown>>).find((field) => field.name === "name");
  if (name === undefined) throw new Error("Warehouse.name field was not found");
  name.logicalType = "int";
  const badIntKey = payload();
  const badIntWarehouse = fieldsOf(badIntKey).warehouse as Record<string, unknown>;
  (badIntWarehouse.key as Record<string, unknown>).name = 12;
  expectError("BadInt64Value", "fields.warehouse.key.name", () =>
    decode(JSON.stringify(badIntKey), intKeyIr as unknown as IrDocument),
  );
});

test("noncanonical and out-of-range Int64 strings are rejected", () => {
  for (const value of ["-0", "01", "+1", "9223372036854775808", "-9223372036854775809"]) {
    const input = payload();
    fieldsOf(input).on_hand = value;
    expectError("BadInt64Value", "fields.on_hand", () => decode(JSON.stringify(input), document()));
  }

  const newline = payload();
  fieldsOf(newline).on_hand = `12${String.fromCharCode(10)}`;
  expectError("BadInt64Value", "fields.on_hand", () => decode(JSON.stringify(newline), document()));
});
