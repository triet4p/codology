import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { formatStructuralMetadata } from "./structural-consumer.js";

interface JsonObject {
  [property: string]: JsonValue;
}
type JsonValue = string | number | boolean | null | JsonValue[] | JsonObject;

const fixturePath = fileURLToPath(
  new URL("../../../../tests/fixtures/structural-ir-v2-reader.json", import.meta.url),
);
const fixtureText = readFileSync(fixturePath, "utf8");

function isJsonValue(value: unknown): value is JsonValue {
  if (value === null || typeof value === "string" || typeof value === "boolean" || typeof value === "number") {
    return true;
  }
  if (Array.isArray(value)) return value.every(isJsonValue);
  return typeof value === "object" && Object.values(value).every(isJsonValue);
}

function jsonObject(value: JsonValue | undefined): JsonObject {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error("expected fixture object");
  }
  return value;
}

function jsonArray(value: JsonValue | undefined): JsonValue[] {
  if (!Array.isArray(value)) throw new Error("expected fixture array");
  return value;
}

function readFixtureObject(): JsonObject {
  const value: unknown = JSON.parse(fixtureText);
  if (!isJsonValue(value)) throw new Error("fixture was not valid JSON data");
  return jsonObject(value);
}

test("consumer renders exact v2 definition metadata from the shared fixture", () => {
  const output = formatStructuralMetadata(fixtureText, "inventory.product", "1.0.0");
  assert.match(output, /^definition ObjectType inventory\.product@1\.0\.0$/m);
  assert.match(output, /^owner inventory\.catalog@1\.0\.0$/m);
  assert.match(output, /^field credit_limit type=valueRef:inventory\.money@1\.0\.0 required=true nullable=false unit=absent$/m);
  assert.match(
    output,
    /^link warehouse target=ObjectType:inventory\.warehouse@1\.0\.0 cardinality=one required=true navigable=true visibility=exported$/m,
  );
});

test("valid IR metadata mutations are observable in the consumer output", () => {
  const changed = readFixtureObject();
  const product = jsonArray(changed.objectTypes)
    .map((item) => jsonObject(item))
    .find((item) => item.identity === "inventory.product");
  if (product === undefined) throw new Error("fixture Product is missing");
  const warehouse = jsonArray(product.links)
    .map((item) => jsonObject(item))
    .find((item) => item.name === "warehouse");
  if (warehouse === undefined) throw new Error("fixture warehouse Link is missing");
  warehouse.required = false;

  const output = formatStructuralMetadata(JSON.stringify(changed), "inventory.product", "1.0.0");
  assert.match(
    output,
    /^link warehouse target=ObjectType:inventory\.warehouse@1\.0\.0 cardinality=one required=false navigable=true visibility=exported$/m,
  );
});

test("standalone consumer command reads and queries the shared fixture", () => {
  const commandPath = fileURLToPath(new URL("./structural-reader.js", import.meta.url));
  const result = spawnSync(
    process.execPath,
    [commandPath, "--ir", fixturePath, "--identity", "inventory.product", "--version", "1.0.0"],
    { encoding: "utf8" },
  );
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /^definition ObjectType inventory\.product@1\.0\.0$/m);
  assert.match(result.stdout, /^link warehouse target=ObjectType:inventory\.warehouse@1\.0\.0/m);
});
