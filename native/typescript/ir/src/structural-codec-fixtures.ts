import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  ExactDate,
  ExactDecimal,
  ExactDuration,
  ExactInstant,
  ExactMoney,
  MISSING,
  NULL,
  present,
  WIRE_FORMAT,
  type CodecDefinition,
  type CodecField,
  type CodecFieldType,
  type CodecKeyShape,
  type NativeKey,
  type NativeRecord,
  type NativeValue,
} from "./structural-codec-types.js";
import { decodeScalar } from "./structural-codec-scalars.js";
import { StructuralIrError, isRecord, type StructuralKind } from "./structural-types.js";

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

function loadFixture(name: string): { [key: string]: Json } {
  const text = readFileSync(new URL(`../../../../tests/fixtures/${name}`, import.meta.url), "utf8");
  return JSON.parse(text) as { [key: string]: Json };
}

export const NUMERIC_FIXTURE = loadFixture("numeric-unit-time-vectors.json");
export const STRUCTURAL_FIXTURE = loadFixture("structural-wire-vectors.json");
export const DESCRIPTOR_FIXTURE = loadFixture("structural-ir-v2-descriptor.json");

export const DEFAULT_LINK_TARGET = {
  kind: "ObjectType" as StructuralKind,
  identity: "replenishment.warehouse",
  version: "1.0.0",
};
export const DEFAULT_KEY_SHAPE: CodecKeyShape = {
  kind: "composite",
  members: [["name", "str"]],
};

export const TYPE_ONLY_ACTUALS: Record<string, true> = {
  null: true, boolean: true, number: true, string: true, array: true, object: true,
  integer: true, decimal: true, money: true, date: true, instant: true, duration: true,
  WireRef: true, undefined: true, missing: true,
};

export function expectCodecError(
  run: () => unknown,
  code: string,
  path: string | readonly string[],
): StructuralIrError {
  const paths = typeof path === "string" ? [path] : path;
  try {
    run();
  } catch (error) {
    if (!(error instanceof StructuralIrError)) throw error;
    assert.strictEqual(error.code, code, `expected code ${code}`);
    assert.ok(paths.includes(error.path), `expected one of ${paths.join(", ")}, got ${error.path}`);
    assert.ok(typeof error.message === "string" && error.message.length > 0);
    assert.ok(typeof error.expected === "string" && error.expected.length > 0, "expected domain is required");
    assert.ok(
      typeof error.actual === "string" && TYPE_ONLY_ACTUALS[error.actual] === true,
      `actual must be a type name, got ${String(error.actual)}`,
    );
    return error;
  }
  assert.fail(`expected StructuralIrError ${code} at ${path}`);
}

function normalizeForComparison(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(normalizeForComparison);
  if (value !== null && typeof value === "object") {
    const proto = Object.getPrototypeOf(value);
    if (proto === null || proto === Object.prototype) {
      const out: { [key: string]: unknown } = {};
      for (const key of Object.keys(value)) {
        Object.defineProperty(out, key, {
          value: normalizeForComparison((value as { [key: string]: unknown })[key]),
          enumerable: true, writable: true, configurable: true,
        });
      }
      return out;
    }
    if (value instanceof ExactDecimal) {
      return { __native: "ExactDecimal", wire: value.asWire(), precision: value.precision, scale: value.scale };
    }
    if (value instanceof ExactDate) return { __native: "ExactDate", wire: value.asWire() };
    if (value instanceof ExactInstant) {
      return { __native: "ExactInstant", micros: value.utcMicros, wire: value.asWire() };
    }
    if (value instanceof ExactMoney) {
      return { __native: "ExactMoney", minorUnits: value.minorUnits, currency: value.currency, minorUnitScale: value.minorUnitScale };
    }
    if (value instanceof ExactDuration) return { __native: "ExactDuration", micros: value.micros };
    return value;
  }
  return value;
}

/** Deep equality that ignores null-vs-standard prototype while preserving exact native values. */
export function assertJsonEqual(actual: unknown, expected: unknown, message?: string): void {
  assert.deepStrictEqual(normalizeForComparison(actual), normalizeForComparison(expected), message);
}

export function assertJsonSafe(value: unknown, path = "/"): void {
  if (value === undefined || typeof value === "bigint" || typeof value === "symbol" || typeof value === "function") {
    assert.fail(`non-JSON value ${typeof value} at ${path}`);
  }
  if (value instanceof Date) assert.fail(`Date object at ${path}`);
  if (typeof value === "number" && !Number.isFinite(value)) assert.fail(`non-finite number at ${path}`);
  if (Array.isArray(value)) {
    value.forEach((item, index) => assertJsonSafe(item, `${path}/${index}`));
    return;
  }
  if (isRecord(value)) {
    if (Object.getPrototypeOf(value) !== Object.prototype && Object.getPrototypeOf(value) !== null) {
      assert.fail(`non-plain object at ${path}`);
    }
    for (const key of Object.keys(value)) {
      assertJsonSafe(value[key], `${path}/${key}`);
    }
  }
  assert.doesNotThrow(() => JSON.stringify(value), `JSON.stringify failed at ${path}`);
}

type ScalarName = "str" | "bool" | "int64" | "decimal" | "money" | "date" | "instant" | "duration";
const SCALAR_NAMES: Record<string, ScalarName> = {
  String: "str", Boolean: "bool", Int64: "int64", Decimal: "decimal",
  Money: "money", Date: "date", Instant: "instant", Duration: "duration",
};
const SCALAR_CODE_NAMES: Record<string, true> = {
  str: true, bool: true, int64: true, decimal: true,
  money: true, date: true, instant: true, duration: true,
};

export function scalarName(name: string): ScalarName {
  const canonical = SCALAR_NAMES[name] ?? name;
  if (SCALAR_CODE_NAMES[canonical] !== true) assert.fail(`unsupported scalar name ${name}`);
  return canonical as ScalarName;
}

export function scalarType(
  name: string,
  constraints: { [key: string]: Json } | undefined = undefined,
): CodecFieldType {
  const codeName = scalarName(name);
  if (codeName === "decimal") {
    return {
      kind: "scalar",
      name: "decimal",
      precision: typeof constraints?.["precision"] === "number" ? constraints["precision"] : undefined,
      scale: typeof constraints?.["scale"] === "number" ? constraints["scale"] : undefined,
    };
  }
  if (codeName === "money") {
    return {
      kind: "scalar",
      name: "money",
      currency: typeof constraints?.["currency"] === "string" ? constraints["currency"] : undefined,
      minorUnitScale: typeof constraints?.["minor_unit_scale"] === "number" ? constraints["minor_unit_scale"] : undefined,
    };
  }
  return { kind: "scalar", name: codeName };
}

function keyShape(raw: Json | undefined): CodecKeyShape | undefined {
  if (raw === undefined || raw === null) return undefined;
  if (typeof raw === "string") return { kind: "scalar", name: scalarName(raw) };
  if (isRecord(raw)) {
    const members: (readonly [string, ScalarName])[] = [];
    for (const [name, grammar] of Object.entries(raw)) {
      if (typeof grammar !== "string") assert.fail("bad key grammar");
      members.push([name, scalarName(grammar)]);
    }
    return { kind: "composite", members };
  }
  assert.fail("bad key shape");
}

export function typeFromContract(spec: { [key: string]: Json }): CodecFieldType {
  const kind = spec["type"];
  if (typeof kind === "string" && SCALAR_NAMES[kind] !== undefined) {
    const constraints = isRecord(spec["constraints"]) ? spec["constraints"] : undefined;
    return scalarType(kind, constraints);
  }
  if (kind === "Enum") {
    const rawOpen = spec["open"];
    const rawMembers = spec["members"];
    return {
      kind: "enum",
      open: typeof rawOpen === "boolean" ? rawOpen : undefined,
      members: Array.isArray(rawMembers) ? rawMembers.filter((item): item is string => typeof item === "string") : undefined,
    };
  }
  if (kind === "Value") {
    const rawFields = spec["valueFields"];
    if (!Array.isArray(rawFields)) assert.fail("missing valueFields");
    return {
      kind: "value",
      fields: rawFields.map((item) => fieldFromContract(item as { [key: string]: Json })),
    };
  }
  if (kind === "Collection") {
    const rawElement = spec["elementType"];
    const element = typeof rawElement === "string"
      ? scalarType(rawElement)
      : typeFromContract(rawElement as { [key: string]: Json });
    const rawKind = spec["collectionKind"];
    return {
      kind: "collection",
      collectionKind: rawKind === "sequence" || rawKind === "set" ? rawKind : undefined,
      element,
    };
  }
  if (kind === "Link") {
    const rawTarget = spec["target"];
    let target = DEFAULT_LINK_TARGET;
    let shape: CodecKeyShape | undefined = DEFAULT_KEY_SHAPE;
    if (isRecord(rawTarget)) {
      target = {
        kind: rawTarget["kind"] as StructuralKind,
        identity: String(rawTarget["identity"]),
        version: String(rawTarget["version"]),
      };
      shape = keyShape(rawTarget["key"]);
    }
    const cardinality = spec["cardinality"];
    return {
      kind: "link",
      cardinality: cardinality === "one" || cardinality === "many" ? cardinality : undefined,
      target,
      keyShape: shape,
    };
  }
  assert.fail(`unsupported contract type ${String(kind)}`);
}

export function fieldFromContract(spec: { [key: string]: Json }): CodecField {
  const name = typeof spec["field"] === "string"
    ? spec["field"]
    : typeof spec["name"] === "string"
      ? spec["name"]
      : "value";
  return {
    name,
    required: typeof spec["required"] === "boolean" ? spec["required"] : false,
    nullable: typeof spec["nullable"] === "boolean" ? spec["nullable"] : false,
    type: typeFromContract(spec),
  };
}

export function definitionFromContract(
  contract: { [key: string]: Json },
  identity: string = "fixture.structural_wire",
  version = "1.0.0",
): CodecDefinition {
  const rawFields = contract["fields"];
  const fields = Array.isArray(rawFields)
    ? rawFields.map((item) => fieldFromContract(item as { [key: string]: Json }))
    : contract["field"] !== undefined
      ? [fieldFromContract(contract)]
      : [];
  return { identity, version, fields };
}

export function wireEnvelope(vector: { [key: string]: Json }, definition: CodecDefinition): Json {
  if (typeof vector["rawPayload"] === "string") return vector["rawPayload"];
  const payload: { [key: string]: Json } = {
    wireFormat: typeof vector["wireFormat"] === "string" ? vector["wireFormat"] : WIRE_FORMAT,
    identity: definition.identity,
    version: typeof vector["definitionVersion"] === "string" ? vector["definitionVersion"] : definition.version,
    fields: isRecord(vector["fields"]) ? { ...vector["fields"] } : {},
  };
  if (Array.isArray(vector["envelopeFieldsOmitted"])) {
    for (const key of vector["envelopeFieldsOmitted"]) {
      if (typeof key === "string") delete payload[key];
    }
  }
  if (isRecord(vector["extraTopLevel"])) {
    Object.assign(payload, vector["extraTopLevel"]);
  }
  return payload;
}

function nativeScalar(type: CodecFieldType, wire: Json, path: string): NativeValue {
  if (type.kind !== "scalar") {
    throw new Error(`expected scalar at ${path}`);
  }
  return decodeScalar(type, wire, path);
}

function nativeKey(shape: CodecKeyShape | undefined, wire: Json, path: string): NativeKey {
  if (shape === undefined) throw new Error("missing key shape");
  if (shape.kind === "scalar") {
    return { kind: "scalar", value: nativeScalar({ kind: "scalar", name: shape.name }, wire, path) };
  }
  if (!isRecord(wire)) throw new Error("expected composite key object");
  const members: NativeRecord = Object.create(null) as NativeRecord;
  for (const [name, grammar] of shape.members) {
    members[name] = present(nativeScalar({ kind: "scalar", name: grammar }, wire[name] ?? null, `${path}/${name}`));
  }
  return { kind: "composite", members };
}

export function nativeFieldsFromWire(
  wire: { [key: string]: Json },
  definition: CodecDefinition,
  path = "/fields",
): NativeRecord {
  const result: NativeRecord = Object.create(null) as NativeRecord;
  for (const [name, value] of Object.entries(wire)) {
    const field = definition.fields.find((item) => item.name === name);
    if (field === undefined) {
      // Unknown host fields are carried verbatim only to drive negative encode tests.
      result[name] = present(value as unknown as NativeValue);
      continue;
    }
    const fieldPath = `${path}/${name}`;
    if (value === null) {
      result[name] = NULL;
      continue;
    }
    const type = field.type;
    if (type.kind === "scalar") {
      result[name] = present(nativeScalar(type, value, fieldPath));
      continue;
    }
    if (type.kind === "enum") {
      if (typeof value !== "string") throw new Error("expected enum string");
      result[name] = present(value);
      continue;
    }
    if (type.kind === "value") {
      if (!isRecord(value)) throw new Error("expected nested value object");
      result[name] = present(nativeFieldsFromWire(value, { identity: "", version: "", fields: type.fields }, fieldPath));
      continue;
    }
    if (type.kind === "collection") {
      if (!Array.isArray(value) || type.collectionKind === undefined || type.element?.kind !== "scalar") {
        throw new Error("expected scalar collection");
      }
      const element = type.element;
      result[name] = present({
        kind: type.collectionKind,
        items: value.map((item, index) => nativeScalar(element, item, `${fieldPath}/${index}`)),
      });
      continue;
    }
    const makeRef = (item: Json, itemPath: string): NativeValue => {
      if (!isRecord(item)) throw new Error("expected ref object");
      return {
        kind: item["kind"] as StructuralKind,
        identity: String(item["identity"]),
        version: String(item["version"]),
        key: nativeKey(type.keyShape, item["key"] ?? null, `${itemPath}/key`),
      };
    };
    if (type.cardinality === "many") {
      if (!Array.isArray(value)) throw new Error("expected ref array");
      result[name] = present({
        kind: "set",
        items: value.map((item, index) => makeRef(item, `${fieldPath}/${index}`)),
      });
    } else {
      result[name] = present(makeRef(value, fieldPath));
    }
  }
  for (const field of definition.fields) {
    if (!Object.hasOwn(wire, field.name)) result[field.name] = MISSING;
  }
  return result;
}

export function numericDefinition(vector: { [key: string]: Json }): CodecDefinition {
  const rawType = String(vector["type"]);
  const expected = isRecord(vector["expected"]) ? vector["expected"] : {};
  const wire = vector["wire"];
  let type: CodecFieldType;
  if (rawType === "Decimal") {
    type = {
      kind: "scalar",
      name: "decimal",
      precision: 38,
      scale: typeof expected["scale"] === "number" ? expected["scale"] : 38,
    };
  } else if (rawType === "Money") {
    const rawMoney = isRecord(wire) ? wire : {};
    const currency = typeof rawMoney["currency"] === "string" && /^[A-Z]{3}$/.test(rawMoney["currency"])
      ? rawMoney["currency"] : undefined;
    const rawScale = typeof rawMoney["minor_unit_scale"] === "string" && /^(?:0|[1-9][0-9]*)$/.test(rawMoney["minor_unit_scale"])
      ? Number(rawMoney["minor_unit_scale"]) : undefined;
    type = { kind: "scalar", name: "money", currency, minorUnitScale: rawScale === undefined || rawScale > 38 ? undefined : rawScale };
  } else {
    type = scalarType(rawType);
  }
  return {
    identity: "fixture.numeric",
    version: "1.0.0",
    fields: [{ name: "value", required: true, nullable: false, type }],
  };
}

export { ExactDate, ExactDecimal, ExactDuration, ExactInstant, ExactMoney, WIRE_FORMAT };
