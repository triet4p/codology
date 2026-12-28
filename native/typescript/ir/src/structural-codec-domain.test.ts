import assert from "node:assert/strict";
import test from "node:test";
import {
  decodePayload,
  encodePayload,
  ExactDecimal,
  ExactInstant,
  present,
  WIRE_FORMAT,
} from "./structural.js";
import {
  assertJsonEqual,
  assertJsonSafe,
  definitionFromContract,
  expectCodecError,
  nativeFieldsFromWire,
  type Json,
} from "./structural-codec-fixtures.js";
import type { CodecDefinition, WireValue } from "./structural-codec-types.js";

function envelope(fields: WireValue, definition: CodecDefinition): WireValue {
  return { wireFormat: WIRE_FORMAT, identity: definition.identity, version: definition.version, fields };
}

test("Instant normalizes to exact UTC microseconds without Date.parse truncation", () => {
  const def = definitionFromContract({ field: "at", type: "Instant", required: true, nullable: false });
  const cases: { wire: string; exact: string; micros: bigint }[] = [
    { wire: "2026-01-01T00:00:00Z", exact: "2026-01-01T00:00:00.000000Z", micros: 1767225600000000n },
    { wire: "2026-01-01T00:30:00+07:00", exact: "2025-12-31T17:30:00.000000Z", micros: 1767202200000000n },
    { wire: "2026-01-01T00:00:00.1Z", exact: "2026-01-01T00:00:00.100000Z", micros: 1767225600100000n },
    { wire: "2026-01-01T00:00:00.123456Z", exact: "2026-01-01T00:00:00.123456Z", micros: 1767225600123456n },
    { wire: "2026-01-01T14:00:00+14:00", exact: "2026-01-01T00:00:00.000000Z", micros: 1767225600000000n },
    { wire: "2026-01-01T00:00:00.999999-14:00", exact: "2026-01-01T14:00:00.999999Z", micros: 1767276000999999n },
  ];
  for (const item of cases) {
    const native = decodePayload(envelope({ at: item.wire } as WireValue, def), def);
    const state = native["at"];
    assert.ok(state?.kind === "value" && state.value instanceof ExactInstant, item.wire);
    assert.strictEqual(state.value.asWire(), item.exact, item.wire);
    assert.strictEqual(state.value.utcMicros, item.micros, item.wire);
    const encoded = encodePayload(envelope(native as unknown as WireValue, def), def);
    assertJsonSafe(encoded);
    assertJsonEqual(encoded["fields"], { at: item.exact });
  }
  for (const bad of [
    "0001-01-01T00:00:00+14:00",
    "9999-12-31T23:59:59-14:00",
    "2026-01-01T00:00:00.1234567Z",
    "2026-01-01T00:00:00-00:00",
    "2026-01-01T00:00:00",
    "2026-01-01T00:00:60Z",
  ]) {
    expectCodecError(() => decodePayload(envelope({ at: bad } as WireValue, def), def), "invalid_value", "/fields/at");
  }
});

test("strict unknown fields on read and write, including inherited properties", () => {
  const def = definitionFromContract({
    fields: [
      { name: "cost", type: "Decimal", required: false, nullable: false },
      { name: "price", type: "Value", required: false, nullable: false, valueFields: [
        { name: "amount", type: "Decimal", required: true, nullable: false },
      ] },
    ],
  });
  expectCodecError(
    () => decodePayload(envelope({ future: true } as WireValue, def), def),
    "unknown_field",
    "/fields/future",
  );
  expectCodecError(
    () => decodePayload(envelope({ price: { amount: "12.50", extra: "x" } } as WireValue, def), def),
    "unknown_field",
    "/fields/price/extra",
  );
  expectCodecError(
    () => decodePayload({
      wireFormat: WIRE_FORMAT, identity: def.identity, version: def.version,
      fields: {}, future: true,
    } as WireValue, def),
    "unknown_field",
    "/future",
  );
  const nativeInherited = Object.assign(Object.create({ future: true }), {
    cost: present(new ExactDecimal("12.50", 4, 2)),
  }) as unknown as WireValue;
  const inheritedEncoded = encodePayload(envelope(nativeInherited, def), def);
  assertJsonEqual(inheritedEncoded["fields"], { cost: "12.50" });
  const wireWithUndefined = { cost: undefined, price: { amount: "12.50", extra: undefined } } as unknown as WireValue;
  expectCodecError(() => decodePayload(envelope(wireWithUndefined, def), def), "undefined_not_json", "/fields/cost");
});

test("enum open retention, closed rejection and missing policy fail closed", () => {
  const openDef = definitionFromContract({
    fields: [
      { name: "state", type: "Enum", open: true, members: ["pending", "posted"], required: true, nullable: false },
      { name: "closed", type: "Enum", open: false, members: ["ok"], required: false, nullable: false },
    ],
  });
  const unknownToken = "legacy-value";
  const native = decodePayload(envelope({ state: unknownToken, closed: "ok" } as WireValue, openDef), openDef);
  assertJsonEqual(native["state"], present(unknownToken));
  const encoded = encodePayload(envelope(native as unknown as WireValue, openDef), openDef);
  assertJsonEqual(encoded["fields"], { state: unknownToken, closed: "ok" });
  expectCodecError(
    () => decodePayload(envelope({ state: "pending", closed: unknownToken } as WireValue, openDef), openDef),
    "closed_enum_unknown_member",
    "/fields/closed",
  );
  const noPolicy = definitionFromContract({ field: "state", type: "Enum", open: "missing", members: ["pending"] });
  expectCodecError(
    () => decodePayload(envelope({ state: "pending" } as WireValue, noPolicy), noPolicy),
    "unsupported_descriptor",
    "/fields/state",
  );
});

test("typed refs and Link cardinality reject wrong identity, version, key and shape on encode", () => {
  const def = definitionFromContract({
    field: "warehouse", type: "Link", cardinality: "one", required: true,
    target: { kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0", key: { name: "String" } },
  });
  const ref = {
    kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0",
    key: { name: "WH-01" },
  };
  const native = nativeFieldsFromWire({ warehouse: ref }, def);
  const encoded = encodePayload(envelope(native as unknown as WireValue, def), def);
  assertJsonEqual(encoded["fields"], { warehouse: ref });
  const wrongKind = { ...native, warehouse: present({ ...ref, kind: "Interface" }) } as unknown as WireValue;
  expectCodecError(() => encodePayload(envelope(wrongKind, def), def), "wrong_ref_kind", "/fields/warehouse/kind");
  const wrongIdentity = { ...native, warehouse: present({ ...ref, identity: "replenishment.supplier" }) } as unknown as WireValue;
  expectCodecError(() => encodePayload(envelope(wrongIdentity, def), def), "wrong_ref_identity", "/fields/warehouse/identity");
  const wrongVersion = { ...native, warehouse: present({ ...ref, version: "2.0.0" }) } as unknown as WireValue;
  expectCodecError(() => encodePayload(envelope(wrongVersion, def), def), "wrong_ref_version", "/fields/warehouse/version");
  const wrongKey = { ...native, warehouse: present({ ...ref, key: { code: "WH-01" } }) } as unknown as WireValue;
  expectCodecError(() => encodePayload(envelope(wrongKey, def), def), "invalid_key_shape", "/fields/warehouse/key");
  const arrayForOne = { ...native, warehouse: present({ kind: "set", items: [] }) } as unknown as WireValue;
  expectCodecError(() => encodePayload(envelope(arrayForOne, def), def), "invalid_value", "/fields/warehouse");

  const manyDef = definitionFromContract({
    field: "warehouses", type: "Link", cardinality: "many", required: true, manySemantics: "set",
    target: { kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0", key: { name: "String" } },
  });
  const manyNative = nativeFieldsFromWire({ warehouses: [ref] }, manyDef);
  expectCodecError(
    () => encodePayload(envelope({ ...manyNative, warehouses: native["warehouse"] } as unknown as WireValue, manyDef), manyDef),
    "invalid_cardinality",
    "/fields/warehouses",
  );
  const manyEncoded = encodePayload(envelope(manyNative as unknown as WireValue, manyDef), manyDef);
  assertJsonSafe(manyEncoded);
  assertJsonEqual(manyEncoded["fields"], { warehouses: [ref] });
});

test("undefined-valued own property is rejected in every JSON object shape", () => {
  const def = definitionFromContract({
    fields: [
      { name: "money", type: "Money", required: true, nullable: false },
      { name: "elapsed", type: "Duration", required: true, nullable: false },
    ],
  });
  const moneyUndefined: { [key: string]: Json } = {
    money: { minor_units: "1", currency: "USD" },
    elapsed: { value: "1", unit: "microsecond" },
  };
  (moneyUndefined["money"] as { [key: string]: unknown })["minor_unit_scale"] = undefined;
  expectCodecError(() => decodePayload(envelope(moneyUndefined as WireValue, def), def), "undefined_not_json", "/fields/money/minor_unit_scale");

  const durationUndefined: { [key: string]: Json } = {
    money: { minor_units: "1", currency: "USD", minor_unit_scale: "2" },
    elapsed: { value: "1" },
  };
  (durationUndefined["elapsed"] as { [key: string]: unknown })["unit"] = undefined;
  expectCodecError(() => decodePayload(envelope(durationUndefined as WireValue, def), def), "undefined_not_json", "/fields/elapsed/unit");
});
