import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  DESCRIPTOR_FORMAT_V1,
  DESCRIPTOR_FORMAT_V2,
  StructuralIrDocument,
  StructuralIrError,
  validateScalarPayload,
  type StructuralIrErrorCode,
} from "./index.js";

interface JsonObject {
  [property: string]: JsonValue;
}
type JsonValue = string | number | boolean | null | JsonValue[] | JsonObject;

const fixturePath = fileURLToPath(
  new URL("../../../../tests/fixtures/structural-ir-v2-descriptor.json", import.meta.url),
);
const fixtureText = readFileSync(fixturePath, "utf8");
const legacyFixturePath = fileURLToPath(
  new URL("../../../../tests/fixtures/structural-ir-v2-reader.json", import.meta.url),
);
const legacyFixtureText = readFileSync(legacyFixturePath, "utf8");

function isJsonValue(value: unknown): value is JsonValue {
  if (value === null || typeof value === "string" || typeof value === "boolean" || typeof value === "number") {
    return true;
  }
  if (Array.isArray(value)) return value.every(isJsonValue);
  return typeof value === "object" && Object.values(value).every(isJsonValue);
}

function jsonObject(value: JsonValue | undefined): JsonObject {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error("expected descriptor fixture object");
  }
  return value;
}

function jsonArray(value: JsonValue | undefined): JsonValue[] {
  if (!Array.isArray(value)) throw new Error("expected descriptor fixture array");
  return value;
}

function descriptorRawDocument(): JsonObject {
  const value: unknown = JSON.parse(fixtureText);
  if (!isJsonValue(value)) throw new Error("descriptor fixture was not valid JSON data");
  return jsonObject(value);
}

function findObject(values: JsonValue[], property: string, expected: string): JsonObject {
  const found = values.map(jsonObject).find((item) => item[property] === expected);
  if (found === undefined) throw new Error(`descriptor fixture ${property}=${expected} is missing`);
  return found;
}

function descriptorField(raw: JsonObject, name: string): JsonObject {
  const record = findObject(jsonArray(raw.objectTypes), "identity", "descriptor.record");
  return findObject(jsonArray(record.fields), "name", name);
}

function expectError(run: () => unknown, code: StructuralIrErrorCode, path: string): void {
  assert.throws(run, (error: unknown) => {
    assert.ok(error instanceof StructuralIrError);
    assert.equal(error.code, code);
    assert.equal(error.path, path);
    return true;
  });
}

function field(name: string, type: JsonObject, required: boolean, nullable: boolean, unit?: string): JsonObject {
  return { name, type, required, nullable, ...(unit === undefined ? {} : { unit }) };
}

function attachInterface(raw: JsonObject, fields: JsonObject[]): void {
  const key = { identity: "descriptor.contract", version: "1.0.0" };
  const module = jsonObject(jsonArray(raw.modules)[0]);
  jsonArray(module.exports).push({ kind: "Interface", ...key });
  const record = findObject(jsonArray(raw.objectTypes), "identity", "descriptor.record");
  jsonArray(record.implements).push(key);
  jsonArray(raw.interfaces).push({
    ...key,
    kind: "Interface",
    owner: { identity: "descriptor.example", version: "1.0.0" },
    fields,
  });
}

test("descriptor /2 preserves exact typed metadata while omitted format stays v1", () => {
  const document = StructuralIrDocument.parse(fixtureText);
  assert.equal(document.descriptorFormat, DESCRIPTOR_FORMAT_V2);
  const record = document.objectType("descriptor.record", "1.0.0");
  assert.ok(record);
  const fields = new Map(record.fields.map((item) => [item.name, item]));
  assert.deepEqual(fields.get("amount")?.type, {
    kind: "scalar",
    name: "decimal",
    precision: 10,
    scale: 2,
  });
  assert.deepEqual(fields.get("money")?.type, {
    kind: "scalar",
    name: "money",
    currency: "USD",
    minorUnitScale: 2,
  });
  assert.deepEqual(fields.get("status")?.type, {
    kind: "enum",
    open: false,
    members: ["ready", "done"],
  });
  assert.deepEqual(fields.get("legacy_status")?.type, {
    kind: "enum",
    open: true,
    members: ["ready"],
  });
  assert.equal(StructuralIrDocument.parse(legacyFixtureText).descriptorFormat, DESCRIPTOR_FORMAT_V1);
});

test("descriptor /2 rejects missing required metadata before payload validation", () => {
  const cases: { remove: (raw: JsonObject) => void; path: string }[] = [
    {
      remove: (raw) => {
        delete jsonObject(jsonObject(descriptorField(raw, "amount").type).constraints).scale;
      },
      path: "/objectTypes/0/fields/0/type/constraints/scale",
    },
    {
      remove: (raw) => {
        delete jsonObject(jsonObject(descriptorField(raw, "money").type).constraints).currency;
      },
      path: "/objectTypes/0/fields/2/type/constraints/currency",
    },
    {
      remove: (raw) => {
        delete descriptorField(raw, "amount").required;
      },
      path: "/objectTypes/0/fields/0/required",
    },
    {
      remove: (raw) => {
        delete descriptorField(raw, "elapsed").unit;
      },
      path: "/objectTypes/0/fields/5/unit",
    },
    {
      remove: (raw) => {
        delete jsonObject(descriptorField(raw, "status").type).open;
      },
      path: "/objectTypes/0/fields/6/type/open",
    },
  ];
  for (const item of cases) {
    const raw = descriptorRawDocument();
    item.remove(raw);
    expectError(() => StructuralIrDocument.parse(JSON.stringify(raw)), "invalid_descriptor", item.path);
  }
});

test("valid descriptor /2 reports payload-invalid at the value path for violations", () => {
  const document = StructuralIrDocument.parse(fixtureText);
  const record = document.objectType("descriptor.record", "1.0.0");
  assert.ok(record);
  const fields = new Map(record.fields.map((item) => [item.name, item]));
  const amount = fields.get("amount")?.type;
  const money = fields.get("money")?.type;
  const status = fields.get("status")?.type;
  const openStatus = fields.get("legacy_status")?.type;
  if (amount?.kind !== "scalar" || amount.name !== "decimal") throw new Error("Decimal descriptor is missing");
  if (money?.kind !== "scalar" || money.name !== "money") throw new Error("Money descriptor is missing");
  if (status?.kind !== "enum" || status.open) throw new Error("closed enum descriptor is missing");
  if (openStatus?.kind !== "enum" || !openStatus.open) throw new Error("open enum descriptor is missing");
  expectError(() => validateScalarPayload(amount, "12.5", "/amount"), "payload_invalid", "/amount");
  expectError(
    () => validateScalarPayload(money, { minor_units: "1250", currency: "EUR", minor_unit_scale: "2" }, "/money"),
    "payload_invalid",
    "/money",
  );
  expectError(() => validateScalarPayload(status, "pending", "/status"), "payload_invalid", "/status");
  assert.doesNotThrow(() => validateScalarPayload(openStatus, "future-status", "/legacy_status"));
});

test("interface conformance compares numeric constraints and treats enum members as a set", () => {
  const decimalMismatch = descriptorRawDocument();
  attachInterface(decimalMismatch, [
    field("amount", {
      kind: "scalar",
      name: "decimal",
      constraints: { precision: 10, scale: 3 },
    }, true, false, "USD"),
  ]);
  expectError(
    () => StructuralIrDocument.parse(JSON.stringify(decimalMismatch)),
    "invalid_document",
    "/objectTypes/0/fields/0",
  );

  const moneyMismatch = descriptorRawDocument();
  attachInterface(moneyMismatch, [
    field("money", {
      kind: "scalar",
      name: "money",
      constraints: { currency: "EUR", minor_unit_scale: 2 },
    }, false, true),
  ]);
  expectError(
    () => StructuralIrDocument.parse(JSON.stringify(moneyMismatch)),
    "invalid_document",
    "/objectTypes/0/fields/2",
  );

  const reorderedEnum = descriptorRawDocument();
  attachInterface(reorderedEnum, [
    field("status", { kind: "enum", open: false, members: ["done", "ready"] }, true, false),
  ]);
  assert.doesNotThrow(() => StructuralIrDocument.parse(JSON.stringify(reorderedEnum)));
});

test("descriptorFormat diagnostics never embed untrusted strings or objects", () => {
  const secrets = ["SECRET-DESCRIPTOR-999", "SECRET-NESTED-OBJ", "SECRET-NESTED-ARR"];
  const cases: readonly [JsonValue, StructuralIrErrorCode, string][] = [
    ["SECRET-DESCRIPTOR-999", "unsupported_descriptor_format", "string"],
    [{ note: "SECRET-NESTED-OBJ" }, "invalid_descriptor", "object"],
    [["SECRET-NESTED-ARR"], "invalid_descriptor", "array"],
  ];
  for (const [format, code, actual] of cases) {
    const raw = descriptorRawDocument();
    raw.descriptorFormat = format;
    assert.throws(
      () => StructuralIrDocument.parse(JSON.stringify(raw)),
      (error: unknown) => {
        assert.ok(error instanceof StructuralIrError);
        assert.equal(error.code, code);
        assert.equal(error.path, "/descriptorFormat");
        assert.equal(error.actual, actual);
        const rendered = [error.message, error.expected ?? "", error.actual ?? ""].join(" | ");
        for (const secret of secrets) {
          assert.ok(!rendered.includes(secret), `diagnostic leaked ${secret}: ${rendered}`);
        }
        return true;
      },
    );
  }
});
