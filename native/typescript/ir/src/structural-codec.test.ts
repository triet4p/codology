import assert from "node:assert/strict";
import test from "node:test";
import {
  codecDefinitionFromStructural,
  decodePayload,
  decodePayloadText,
  encodePayload,
  ExactDate,
  ExactDecimal,
  ExactDuration,
  ExactInstant,
  ExactMoney,
  MISSING,
  NULL,
  present,
  StructuralIrDocument,
  WIRE_FORMAT,
  canonicalBytes,
} from "./structural.js";
import {
  assertJsonEqual,
  assertJsonSafe,
  definitionFromContract,
  DESCRIPTOR_FIXTURE,
  expectCodecError,
  nativeFieldsFromWire,
  NUMERIC_FIXTURE,
  numericDefinition,
  STRUCTURAL_FIXTURE,
  wireEnvelope,
  type Json,
} from "./structural-codec-fixtures.js";
import {
  INT64_MAX,
  INT64_MIN,
  type CodecDefinition,
  type NativeRecord,
  type WireValue,
} from "./structural-codec-types.js";
import { isRecord } from "./structural-types.js";

type Vector = { [key: string]: Json };

function numericVectors(): Vector[] {
  const vectors = NUMERIC_FIXTURE["vectors"];
  if (!Array.isArray(vectors)) assert.fail("numeric fixture missing vectors");
  return vectors as Vector[];
}

function structuralVectors(): Vector[] {
  const vectors = STRUCTURAL_FIXTURE["vectors"];
  if (!Array.isArray(vectors)) assert.fail("structural fixture missing vectors");
  return vectors as Vector[];
}

function envelope(fields: WireValue, definition: CodecDefinition): WireValue {
  return { wireFormat: WIRE_FORMAT, identity: definition.identity, version: definition.version, fields };
}

test("all 87 numeric/unit/time vectors decode and encode in TypeScript", () => {
  const vectors = numericVectors();
  assert.strictEqual(vectors.length, 87);
  let accepted = 0;
  let rejected = 0;
  for (const vector of vectors) {
    const id = String(vector["id"]);
    const definition = numericDefinition(vector);
    const expected = vector["expected"];
    if (!isRecord(expected)) assert.fail(`missing expected for ${id}`);
    const wire = envelope({ value: vector["wire"] as WireValue }, definition);
    if (expected["decision"] === "reject") {
      rejected += 1;
      const code = vector["wire"] === null ? "null_not_allowed" : "invalid_value";
      const subpaths = ["/fields/value/minor_units", "/fields/value/minor_unit_scale", "/fields/value/currency", "/fields/value/unit", "/fields/value/value"];
      expectCodecError(() => decodePayload(wire, definition), code, ["/fields/value", ...subpaths]);
      continue;
    }
    accepted += 1;
    const native = decodePayload(wire, definition);
    const state = native["value"];
    assert.ok(state !== undefined && state.kind === "value", `native value missing for ${id}`);
    const exact = expected["exact"];
    switch (String(vector["type"])) {
      case "Int64":
        assert.strictEqual(typeof state.value, "bigint", id);
        assert.strictEqual(state.value, BigInt(String(exact)), id);
        break;
      case "Decimal": {
        assert.ok(state.value instanceof ExactDecimal, id);
        assert.strictEqual(state.value.asWire(), String(exact), id);
        assert.strictEqual(state.value.scale, Number(expected["scale"]), id);
        assert.strictEqual(state.value.precision, Number(expected["precision"]), id);
        break;
      }
      case "Money": {
        assert.ok(state.value instanceof ExactMoney, id);
        assert.ok(isRecord(exact), id);
        assert.strictEqual(state.value.minorUnits, BigInt(String(exact["minor_units"])), id);
        assert.strictEqual(state.value.currency, String(exact["currency"]), id);
        assert.strictEqual(state.value.minorUnitScale, Number(exact["minor_unit_scale"]), id);
        break;
      }
      case "Date":
        assert.ok(state.value instanceof ExactDate, id);
        assert.strictEqual(state.value.asWire(), String(exact), id);
        break;
      case "Instant":
        assert.ok(state.value instanceof ExactInstant, id);
        assert.strictEqual(state.value.asWire(), String(exact), id);
        assert.strictEqual(typeof state.value.utcMicros, "bigint", id);
        break;
      case "Duration": {
        assert.ok(state.value instanceof ExactDuration, id);
        assert.ok(isRecord(exact), id);
        assert.strictEqual(state.value.micros, BigInt(String(exact["value"])), id);
        assert.strictEqual(state.value.unit, "microsecond", id);
        break;
      }
      default:
        assert.fail(`unexpected numeric type for ${id}`);
    }
    const encoded = encodePayload(envelope(native as unknown as WireValue, definition), definition);
    assertJsonSafe(encoded, id);
    assert.doesNotThrow(() => JSON.stringify(encoded), `JSON.stringify failed for ${id}`);
    assert.ok(isRecord(encoded["fields"]), id);
    assertJsonEqual(encoded["fields"]["value"], exact, `wire mismatch for ${id}`);
    const redecoded = decodePayload(encoded, definition);
    assertJsonEqual(redecoded, native, `native round-trip mismatch for ${id}`);
    const reencoded = encodePayload(envelope(redecoded as unknown as WireValue, definition), definition);
    assertJsonEqual(reencoded, encoded, `wire round-trip mismatch for ${id}`);
    assert.strictEqual(canonicalBytes(encoded, "").toString("utf8"), canonicalBytes(reencoded, "").toString("utf8"));
  }
  assert.strictEqual(accepted, 37);
  assert.strictEqual(rejected, 50);
});

test("all 57 structural wire vectors decode and encode in TypeScript", () => {
  const vectors = structuralVectors();
  assert.strictEqual(vectors.length, 57);
  let accepted = 0;
  let rejected = 0;
  for (const vector of vectors) {
    const id = String(vector["id"]);
    const contract = vector["contract"];
    if (!isRecord(contract)) assert.fail(`missing contract for ${id}`);
    const definition = definitionFromContract(contract);
    const expected = vector["expected"];
    if (!isRecord(expected)) assert.fail(`missing expected for ${id}`);
    const payload = wireEnvelope(vector, definition);
    if (vector["operation"] === "encode") {
      const fields = nativeFieldsFromWire(isRecord(vector["fields"]) ? vector["fields"] : {}, definition);
      if (vector["hostState"] === "undefined" && typeof contract["field"] === "string") {
        (fields as { [key: string]: unknown })[contract["field"]] = undefined;
      }
      const encodedEnvelope = envelope(fields as unknown as WireValue, definition);
      expectCodecError(
        () => encodePayload(encodedEnvelope, definition),
        String(expected["code"]),
        String(expected["path"]),
      );
      if (vector["hostState"] === "undefined" && typeof contract["field"] === "string") {
        const decodedWire = { ...(payload as { [key: string]: Json }) };
        const decodedFields = isRecord(decodedWire["fields"]) ? { ...decodedWire["fields"] } : {};
        (decodedFields as { [key: string]: unknown })[contract["field"]] = undefined;
        decodedWire["fields"] = decodedFields as Json;
        expectCodecError(() => decodePayload(decodedWire, definition), "undefined_not_json", String(expected["path"]));
      }
      rejected += 1;
      continue;
    }
    const read = (): unknown =>
      typeof payload === "string" ? decodePayloadText(payload, definition) : decodePayload(payload, definition);
    if (expected["decision"] === "reject") {
      rejected += 1;
      expectCodecError(read, String(expected["code"]), String(expected["path"]));
      continue;
    }
    accepted += 1;
    const native = read() as NativeRecord;
    const encoded = encodePayload(envelope(native as unknown as WireValue, definition), definition);
    assertJsonSafe(encoded, id);
    assert.doesNotThrow(() => JSON.stringify(encoded), `JSON.stringify failed for ${id}`);
    assert.ok(isRecord(encoded["fields"]), id);
    assertJsonEqual(encoded["fields"], expected["exactFields"], `exactFields mismatch for ${id}`);
    assertJsonEqual(encoded["fields"], expected["reencodedFields"], `reencodedFields mismatch for ${id}`);
    assertJsonEqual(decodePayload(encoded, definition), native, `native round-trip mismatch for ${id}`);
    assertJsonEqual(
      encodePayload(envelope(decodePayload(encoded, definition) as unknown as WireValue, definition), definition),
      encoded,
      `wire round-trip mismatch for ${id}`,
    );
  }
  assert.strictEqual(accepted, 20);
  assert.strictEqual(rejected, 37);
});

test("presence matrix, falsy values and prototype-inherited fields", () => {
  for (const required of [true, false]) {
    for (const nullable of [true, false]) {
      const definition: CodecDefinition = {
        identity: "fixture.presence",
        version: "1.0.0",
        fields: [{ name: "cost", required, nullable, type: { kind: "scalar", name: "decimal" } }],
      };
      const states: { wire: { [key: string]: Json }; native: NativeRecord; expect: { [key: string]: Json } }[] = [
        { wire: {}, native: { cost: MISSING }, expect: {} },
        { wire: { cost: null }, native: { cost: NULL }, expect: { cost: null } },
        { wire: { cost: "12.50" }, native: { cost: present(new ExactDecimal("12.50", 4, 2)) }, expect: { cost: "12.50" } },
      ];
      for (const state of states) {
        const accepts = (state.wire.cost === undefined && !required) ||
          (state.wire.cost === null && nullable) ||
          (state.wire.cost !== undefined && state.wire.cost !== null);
        if (accepts) {
          const native = decodePayload(envelope(state.wire as WireValue, definition), definition);
          assertJsonEqual(native, state.native);
          const encoded = encodePayload(envelope(native as unknown as WireValue, definition), definition);
          assert.ok(isRecord(encoded["fields"]));
          assertJsonEqual(encoded["fields"], state.expect);
        } else {
          expectCodecError(
            () => decodePayload(envelope(state.wire as WireValue, definition), definition),
            state.wire.cost === null ? "null_not_allowed" : "missing_required",
            "/fields/cost",
          );
          expectCodecError(
            () => encodePayload(envelope(state.native as unknown as WireValue, definition), definition),
            state.native.cost === NULL ? "null_not_allowed" : "missing_required",
            "/fields/cost",
          );
        }
      }
    }
  }
  const falsy: CodecDefinition = {
    identity: "fixture.falsy", version: "1.0.0",
    fields: [
      { name: "cost", required: true, nullable: false, type: { kind: "scalar", name: "int64" } },
      { name: "enabled", required: true, nullable: false, type: { kind: "scalar", name: "bool" } },
      { name: "label", required: true, nullable: false, type: { kind: "scalar", name: "str" } },
    ],
  };
  const wire = envelope({ cost: "0", enabled: false, label: "" } as WireValue, falsy);
  const native = decodePayload(wire, falsy);
  assertJsonEqual(native, {
    cost: present(0n), enabled: present(false), label: present(""),
  });
  assertJsonEqual(encodePayload(envelope(native as unknown as WireValue, falsy), falsy), wire);

  const inherited = Object.assign(Object.create({ cost: "12.50" }), {}) as { [key: string]: Json };
  const requiredDef: CodecDefinition = {
    identity: "fixture.proto", version: "1.0.0",
    fields: [{ name: "cost", required: true, nullable: false, type: { kind: "scalar", name: "decimal" } }],
  };
  expectCodecError(() => decodePayload(envelope(inherited as WireValue, requiredDef), requiredDef), "missing_required", "/fields/cost");
  const optionalDef: CodecDefinition = { ...requiredDef, fields: [{ ...requiredDef.fields[0]!, required: false }] };
  const decoded = decodePayload(envelope(inherited as WireValue, optionalDef), optionalDef);
  assert.strictEqual(decoded["cost"], MISSING);
  assertJsonEqual(encodePayload(envelope(decoded as unknown as WireValue, optionalDef), optionalDef)["fields"], {});
});

test("JSON.stringify(encoded) succeeds with no bigint or undefined anywhere", () => {
  const definition: CodecDefinition = {
    identity: "fixture.composite", version: "1.0.0",
    fields: [
      { name: "count", required: true, nullable: false, type: { kind: "scalar", name: "int64" } },
      { name: "amount", required: true, nullable: false, type: { kind: "scalar", name: "decimal" } },
      { name: "price", required: true, nullable: false, type: { kind: "scalar", name: "money" } },
      { name: "elapsed", required: true, nullable: false, type: { kind: "scalar", name: "duration" } },
      { name: "at", required: true, nullable: false, type: { kind: "scalar", name: "instant" } },
      { name: "day", required: true, nullable: false, type: { kind: "scalar", name: "date" } },
      { name: "optional", required: false, nullable: true, type: { kind: "scalar", name: "str" } },
      {
        name: "price_nested",
        required: true,
        nullable: false,
        type: {
          kind: "value",
          fields: [{ name: "amount", required: true, nullable: false, type: { kind: "scalar", name: "decimal" } }],
        },
      },
      {
        name: "tags", required: true, nullable: false,
        type: { kind: "collection", collectionKind: "set", element: { kind: "scalar", name: "str" } },
      },
      {
        name: "warehouse", required: true, nullable: false,
        type: {
          kind: "link", cardinality: "one",
          target: { kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0" },
          keyShape: { kind: "composite", members: [["name", "str"]] },
        },
      },
    ],
  };
  const wireFields: { [key: string]: Json } = {
    count: "9007199254740993",
    amount: "0.0000123456789",
    price: { minor_units: "1250", currency: "USD", minor_unit_scale: "2" },
    elapsed: { value: "1000000", unit: "microsecond" },
    at: "2026-01-01T00:30:00+07:00",
    day: "2024-02-29",
    price_nested: { amount: "12.50" },
    tags: ["z", "a"],
    warehouse: {
      kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0",
      key: { name: "WH-01" },
    },
  };
  const native = decodePayload(envelope(wireFields as WireValue, definition), definition);
  assert.strictEqual((native["count"] as { value: bigint }).value, 9007199254740993n);
  const encoded = encodePayload(envelope(native as unknown as WireValue, definition), definition);
  assertJsonSafe(encoded);
  const text = JSON.stringify(encoded);
  assert.ok(typeof text === "string");
  assert.ok(text.includes('"9007199254740993"'));
  assertJsonEqual(encodePayload(envelope(decodePayload(encoded, definition) as unknown as WireValue, definition), definition), encoded);
});

test("native encode rejects out-of-domain values without coercion", () => {
  const def = (name: "int64" | "decimal" | "date" | "instant" | "duration" | "money"): CodecDefinition => ({
    identity: "fixture.native", version: "1.0.0",
    fields: [{ name: "value", required: true, nullable: false, type: { kind: "scalar", name } }],
  });
  const encodeValue = (definition: CodecDefinition, value: unknown): void => {
    encodePayload(envelope({ value: present(value as never) }, definition), definition);
  };
  expectCodecError(() => encodeValue(def("int64"), 9007199254740993), "invalid_value", "/fields/value");
  expectCodecError(() => encodeValue(def("int64"), "9007199254740993"), "invalid_value", "/fields/value");
  expectCodecError(() => encodeValue(def("int64"), INT64_MAX + 1n), "invalid_value", "/fields/value");
  expectCodecError(() => encodeValue(def("int64"), INT64_MIN - 1n), "invalid_value", "/fields/value");
  expectCodecError(() => encodeValue(def("decimal"), 12.5), "invalid_value", "/fields/value");
  expectCodecError(() => encodeValue(def("decimal"), "12.50"), "invalid_value", "/fields/value");
  expectCodecError(() => encodeValue(def("decimal"), new ExactDecimal("123456789012345678901234567890123456789", 39, 0)), "invalid_value", "/fields/value");
  expectCodecError(() => encodeValue(def("money"), new ExactMoney(9223372036854775808n, "USD", 2)), "invalid_value", "/fields/value/minor_units");
  expectCodecError(() => encodeValue(def("money"), new ExactMoney(1250n, "usd", 2)), "invalid_value", "/fields/value/currency");
  expectCodecError(() => encodeValue(def("date"), new Date("2024-02-29T00:00:00Z")), "invalid_value", "/fields/value");
  expectCodecError(() => encodeValue(def("instant"), new Date("2026-01-01T00:00:00Z")), "invalid_value", "/fields/value");
  expectCodecError(() => encodeValue(def("duration"), new ExactDuration(9223372036854775808n)), "invalid_value", "/fields/value/value");

  const withUndefined: CodecDefinition = {
    identity: "fixture.undefined", version: "1.0.0",
    fields: [{ name: "value", required: false, nullable: true, type: { kind: "scalar", name: "int64" } }],
  };
  const record = { value: undefined } as unknown as WireValue;
  expectCodecError(() => encodePayload(envelope(record, withUndefined), withUndefined), "undefined_not_json", "/fields/value");
});

test("descriptor projection from structural IR /2 drives exact codec decode and encode", () => {
  const document = StructuralIrDocument.parse(JSON.stringify(DESCRIPTOR_FIXTURE));
  const record = document.objectType("descriptor.record", "1.0.0");
  assert.ok(record);
  const definition = codecDefinitionFromStructural(record, document);
  const wireFields: { [key: string]: Json } = {
    amount: "12.50",
    count: "9007199254740993",
    money: { minor_units: "1250", currency: "USD", minor_unit_scale: "2" },
    day: "2024-02-29",
    occurred: "2026-01-01T00:30:00+07:00",
    elapsed: { value: "1000000", unit: "microsecond" },
    status: "ready",
    legacy_status: "future-status",
  };
  const wire = envelope(wireFields as WireValue, definition);
  const native = decodePayload(wire, definition);
  const encoded = encodePayload(envelope(native as unknown as WireValue, definition), definition);
  assertJsonSafe(encoded);
  assertJsonEqual(encoded, {
    wireFormat: WIRE_FORMAT,
    identity: "descriptor.record",
    version: "1.0.0",
    fields: {
      amount: "12.50",
      count: "9007199254740993",
      money: { minor_units: "1250", currency: "USD", minor_unit_scale: "2" },
      day: "2024-02-29",
      occurred: "2025-12-31T17:30:00.000000Z",
      elapsed: { value: "1000000", unit: "microsecond" },
      status: "ready",
      legacy_status: "future-status",
    },
  });
  expectCodecError(
    () => decodePayload(envelope({ ...wireFields, amount: "12.5" } as WireValue, definition), definition),
    "invalid_value",
    "/fields/amount",
  );
  expectCodecError(
    () => decodePayload(envelope({ ...wireFields, status: "unknown" } as WireValue, definition), definition),
    "closed_enum_unknown_member",
    "/fields/status",
  );
});
