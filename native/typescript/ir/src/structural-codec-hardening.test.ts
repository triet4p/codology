import assert from "node:assert/strict";
import test from "node:test";
import {
  canonicalBytes,
  codecDefinitionFromStructural,
  decodePayload,
  encodeFields,
  encodePayload,
  present,
  StructuralIrDocument,
  WIRE_FORMAT,
} from "./structural.js";
import {
  assertJsonEqual,
  assertJsonSafe,
  definitionFromContract,
  DESCRIPTOR_FIXTURE,
  expectCodecError,
  nativeFieldsFromWire,
  type Json,
} from "./structural-codec-fixtures.js";
import { isNativeCollection, type CodecDefinition, type NativeRecord, type WireRef, type WireValue } from "./structural-codec-types.js";
import { isRecord } from "./structural-types.js";

function envelope(fields: WireValue, definition: CodecDefinition): WireValue {
  return { wireFormat: WIRE_FORMAT, identity: definition.identity, version: definition.version, fields };
}

function assertDiagnosticPrivate(error: Error, secret: string): void {
  const path = (error as unknown as { path?: string }).path ?? "";
  const prefix = `${path || "/"}: `;
  const staticMessage = error.message.startsWith(prefix) ? error.message.slice(prefix.length) : error.message;
  const text = [
    staticMessage,
    (error as unknown as { expected?: string }).expected ?? "",
    (error as unknown as { actual?: string }).actual ?? "",
  ].join(" | ");
  assert.ok(!text.includes(secret), `diagnostic leaked ${JSON.stringify(secret)}: ${text}`);
}

test("declared __proto__ field and composite key member round-trip with own properties", () => {
  const definition: CodecDefinition = {
    identity: "fixture.proto", version: "1.0.0",
    fields: [
      { name: "__proto__", required: true, nullable: false, type: { kind: "scalar", name: "str" } },
      { name: "enabled", required: true, nullable: false, type: { kind: "scalar", name: "bool" } },
      {
        name: "warehouse", required: true, nullable: false,
        type: {
          kind: "link", cardinality: "one",
          target: { kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0" },
          keyShape: { kind: "composite", members: [["__proto__", "str"]] },
        },
      },
      {
        name: "nested", required: true, nullable: false,
        type: { kind: "value", fields: [
          { name: "__proto__", required: true, nullable: false, type: { kind: "scalar", name: "str" } },
        ] },
      },
    ],
  };
  const wireFields = JSON.parse(
    '{"__proto__":"proto-value","enabled":false,' +
    '"warehouse":{"kind":"ObjectType","identity":"replenishment.warehouse","version":"1.0.0","key":{"__proto__":"KEY-1"}},' +
    '"nested":{"__proto__":"inner-proto"}}',
  ) as WireValue;
  const wire = envelope(wireFields, definition);
  const native = decodePayload(wire, definition);
  assert.strictEqual(Object.getPrototypeOf(native), null);
  assert.ok(Object.hasOwn(native, "__proto__"));
  assertJsonEqual(native["__proto__"], present("proto-value"));
  const ref = native["warehouse"];
  assert.ok(ref?.kind === "value");
  const key = (ref.value as WireRef).key;
  assert.strictEqual(key.kind, "composite");
  assert.strictEqual(Object.getPrototypeOf(key.members), null);
  assert.ok(Object.hasOwn(key.members, "__proto__"));
  const nested = native["nested"];
  assert.ok(nested?.kind === "value" && isRecord(nested.value));
  assert.strictEqual(Object.getPrototypeOf(nested.value), null);
  assert.ok(Object.hasOwn(nested.value, "__proto__"));

  const encoded = encodePayload(envelope(native as unknown as WireValue, definition), definition);
  assertJsonSafe(encoded);
  const text = JSON.stringify(encoded);
  assert.ok(text.includes('"__proto__":"proto-value"'));
  assert.ok(text.includes('"__proto__":"KEY-1"'));
  assert.ok(text.includes('"__proto__":"inner-proto"'));
  assertJsonEqual(encoded["fields"], wireFields);
  assertJsonEqual(decodePayload(encoded, definition), native);

  const subDef: CodecDefinition = {
    identity: "fixture.proto", version: "1.0.0",
    fields: [
      { name: "__proto__", required: true, nullable: false, type: { kind: "scalar", name: "str" } },
      { name: "enabled", required: true, nullable: false, type: { kind: "scalar", name: "bool" } },
    ],
  };
  const manualFields: NativeRecord = Object.create(null) as NativeRecord;
  Object.defineProperty(manualFields, "__proto__", { value: present("independent"), enumerable: true });
  manualFields["enabled"] = present(true);
  const manualWire = encodeFields(manualFields, subDef);
  assert.ok(isRecord(manualWire));
  assert.strictEqual(Object.getPrototypeOf(manualWire), null);
  assert.ok(Object.hasOwn(manualWire, "__proto__"));
  assert.ok(JSON.stringify(manualWire).includes('"__proto__":"independent"'));
  assertJsonEqual(decodePayload(envelope(manualWire, subDef), subDef), manualFields);
});

test("descriptor /2 projection accepts str and bool scalars and rejects legacy scalar names", () => {
  const cloned = JSON.parse(JSON.stringify(DESCRIPTOR_FIXTURE)) as {
    objectTypes: { fields: { [key: string]: Json }[] }[];
  };
  cloned.objectTypes[0]?.fields.push(
    { name: "label", type: { kind: "scalar", name: "str" }, required: true, nullable: false },
    { name: "active", type: { kind: "scalar", name: "bool" }, required: true, nullable: false },
  );
  const document = StructuralIrDocument.parse(JSON.stringify(cloned));
  const record = document.objectType("descriptor.record", "1.0.0");
  assert.ok(record);
  const definition = codecDefinitionFromStructural(record, document);
  const wireFields: { [key: string]: Json } = {
    amount: "12.50",
    count: "9007199254740993",
    money: { minor_units: "1250", currency: "USD", minor_unit_scale: "2" },
    day: "2024-02-29",
    occurred: "2025-12-31T17:30:00.000000Z",
    elapsed: { value: "1000000", unit: "microsecond" },
    status: "ready",
    legacy_status: "future-status",
    label: "hello",
    active: false,
  };
  const wire = envelope(wireFields, definition);
  const native = decodePayload(wire, definition);
  assertJsonEqual(native["label"], present("hello"));
  assertJsonEqual(native["active"], present(false));
  const encoded = encodePayload(envelope(native as unknown as WireValue, definition), definition);
  assertJsonSafe(encoded);
  assertJsonEqual(encoded, wire);
  expectCodecError(
    () => decodePayload(envelope({ ...wireFields, label: 7 } as WireValue, definition), definition),
    "invalid_value", "/fields/label",
  );
  expectCodecError(
    () => decodePayload(envelope({ ...wireFields, active: "true" } as WireValue, definition), definition),
    "invalid_value", "/fields/active",
  );

  const legacy = JSON.parse(JSON.stringify(DESCRIPTOR_FIXTURE)) as {
    objectTypes: { fields: { [key: string]: Json }[] }[];
  };
  legacy.objectTypes[0]?.fields.push(
    { name: "legacy", type: { kind: "scalar", name: "float" }, required: false, nullable: false },
  );
  const legacyDoc = StructuralIrDocument.parse(JSON.stringify(legacy));
  const legacyRecord = legacyDoc.objectType("descriptor.record", "1.0.0");
  assert.ok(legacyRecord);
  expectCodecError(
    () => codecDefinitionFromStructural(legacyRecord, legacyDoc),
    "unsupported_descriptor", "/fields/legacy",
  );
});

test("Instant set duplicate identity is symmetric between decode and encode", () => {
  const def = definitionFromContract({
    field: "s", type: "Collection", collectionKind: "set", elementType: "Instant", required: true,
  });
  const spellings = ["2026-01-01T00:00:00Z", "2026-01-01T01:00:00+01:00"];
  for (const order of [spellings, [...spellings].reverse()]) {
    const err = expectCodecError(
      () => decodePayload(envelope({ s: order } as WireValue, def), def),
      "duplicate_collection_item", "/fields/s/1",
    );
    assert.strictEqual(err.actual, "string");
  }
  const first = decodePayload(envelope({ s: [spellings[0]] } as WireValue, def), def)["s"];
  const second = decodePayload(envelope({ s: [spellings[1]] } as WireValue, def), def)["s"];
  assert.ok(first?.kind === "value" && isNativeCollection(first.value));
  assert.ok(second?.kind === "value" && isNativeCollection(second.value));
  const combined: NativeRecord = Object.create(null) as NativeRecord;
  combined["s"] = present({
    kind: "set",
    items: [...first.value.items, ...second.value.items],
  } as never);
  const encodeErr = expectCodecError(
    () => encodePayload(envelope(combined as unknown as WireValue, def), def),
    "duplicate_collection_item", "/fields/s/1",
  );
  assert.strictEqual(encodeErr.actual, "instant");

  const unique = decodePayload(envelope({ s: ["2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"] } as WireValue, def), def);
  const uniqueEncoded = encodePayload(envelope(unique as unknown as WireValue, def), def);
  assertJsonEqual(uniqueEncoded["fields"], { s: ["2026-01-01T00:00:00.000000Z", "2026-01-02T00:00:00.000000Z"] });
  assertJsonEqual(decodePayload(uniqueEncoded, def), unique);
});

test("inherited envelope and ref members never satisfy required wire members", () => {
  const def = definitionFromContract({ field: "cost", type: "Decimal", required: false, nullable: false });
  const inheritedEnvelope = Object.assign(Object.create({
    wireFormat: WIRE_FORMAT, identity: def.identity, version: def.version,
  }), { fields: {} }) as WireValue;
  for (const run of [
    () => decodePayload(inheritedEnvelope, def),
    () => encodePayload(inheritedEnvelope, def),
  ]) {
    const err = expectCodecError(run, "unsupported_wire_format", "/wireFormat");
    assert.strictEqual(err.actual, "missing");
  }

  const linkDef = definitionFromContract({
    field: "warehouse", type: "Link", cardinality: "one", required: true,
    target: { kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0", key: { name: "String" } },
  });
  const ref = {
    kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0",
    key: { name: "WH-01" },
  };
  const inheritedRefWire = Object.assign(Object.create({
    kind: ref.kind, identity: ref.identity, version: ref.version,
  }), { key: ref.key }) as WireValue;
  const decodeErr = expectCodecError(
    () => decodePayload(envelope({ warehouse: inheritedRefWire }, linkDef), linkDef),
    "wrong_ref_kind", "/fields/warehouse/kind",
  );
  assert.strictEqual(decodeErr.actual, "missing");

  const native = nativeFieldsFromWire({ warehouse: ref }, linkDef);
  const inheritedNativeRef = Object.assign(Object.create({
    kind: ref.kind, identity: ref.identity, version: ref.version,
  }), { key: native["warehouse"] }) as unknown as WireValue;
  const encodeErr = expectCodecError(
    () => encodePayload(envelope({ warehouse: present(inheritedNativeRef) } as WireValue, linkDef), linkDef),
    "wrong_ref_kind", "/fields/warehouse/kind",
  );
  assert.strictEqual(encodeErr.actual, "missing");

  const inheritedKeyRef = Object.assign(Object.create({ key: ref.key }), {
    kind: ref.kind, identity: ref.identity, version: ref.version,
  }) as unknown as WireValue;
  const keyErr = expectCodecError(
    () => encodePayload(envelope({ warehouse: present(inheritedKeyRef) } as WireValue, linkDef), linkDef),
    "invalid_key_shape", "/fields/warehouse/key",
  );
  assert.strictEqual(keyErr.actual, "missing");
});

test("strict write rejects unknown native ref members and native envelope members", () => {
  const linkDef = definitionFromContract({
    field: "warehouse", type: "Link", cardinality: "one", required: true,
    target: { kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0", key: { name: "String" } },
  });
  const ref = {
    kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0",
    key: { name: "WH-01" },
  };
  const native = nativeFieldsFromWire({ warehouse: ref }, linkDef);
  const state = native["warehouse"];
  assert.ok(state?.kind === "value");
  const dirtyRef = Object.assign({}, state.value, { extra: "SECRET-REF-EXTRA" });
  const dirtyFields: NativeRecord = Object.create(null) as NativeRecord;
  dirtyFields["warehouse"] = present(dirtyRef);
  const err = expectCodecError(
    () => encodePayload(envelope(dirtyFields as unknown as WireValue, linkDef), linkDef),
    "unknown_field", "/fields/warehouse/extra",
  );
  assert.strictEqual(err.actual, "string");
  assertDiagnosticPrivate(err, "SECRET-REF-EXTRA");

  const nativeEnvelope = envelope(native as unknown as WireValue, linkDef) as { [key: string]: unknown };
  nativeEnvelope["extra"] = "SECRET-ENVELOPE-EXTRA";
  const envelopeErr = expectCodecError(
    () => encodePayload(nativeEnvelope as WireValue, linkDef),
    "unknown_field", "/extra",
  );
  assertDiagnosticPrivate(envelopeErr, "SECRET-ENVELOPE-EXTRA");
});

test("lone surrogates are rejected as invalid Unicode and never collapsed by canonical bytes", () => {
  const strDef = definitionFromContract({ field: "text", type: "String", required: true, nullable: false });
  for (const lone of ["\ud800", "\ud801", "\udc00", "a\ud800b"]) {
    const decodeErr = expectCodecError(
      () => decodePayload(envelope({ text: lone } as WireValue, strDef), strDef),
      "invalid_value", "/fields/text",
    );
    assert.strictEqual(decodeErr.expected, "well-formed Unicode string");
    assert.strictEqual(decodeErr.actual, "string");
    assert.ok(!decodeErr.message.includes("\ufffd"));
    const encodeErr = expectCodecError(
      () => encodePayload(envelope({ text: present(lone) } as unknown as WireValue, strDef), strDef),
      "invalid_value", "/fields/text",
    );
    assert.strictEqual(encodeErr.actual, "string");
  }
  expectCodecError(() => canonicalBytes("\ud800", ""), "invalid_value", "");

  const enumDef = definitionFromContract({
    field: "state", type: "Enum", open: true, members: ["ok"], required: true, nullable: false,
  });
  expectCodecError(
    () => decodePayload(envelope({ state: "\udc00" } as WireValue, enumDef), enumDef),
    "invalid_value", "/fields/state",
  );
  expectCodecError(
    () => encodePayload(envelope({ state: present("\udc00") } as unknown as WireValue, enumDef), enumDef),
    "invalid_value", "/fields/state",
  );

  const setDef = definitionFromContract({
    field: "s", type: "Collection", collectionKind: "set", elementType: "String", required: true,
  });
  const setErr = expectCodecError(
    () => decodePayload(envelope({ s: ["\ud800", "\ud801"] } as WireValue, setDef), setDef),
    "invalid_collection_item", "/fields/s/0",
  );
  assert.strictEqual(setErr.actual, "string");
  assert.ok(!setErr.message.includes("\ufffd"));

  const emoji = "\ud83d\ude00";
  const valid = decodePayload(envelope({ text: emoji } as WireValue, strDef), strDef);
  const encoded = encodePayload(envelope(valid as unknown as WireValue, strDef), strDef);
  assert.ok(JSON.stringify(encoded).includes(emoji));
  assert.strictEqual(canonicalBytes(emoji, "").toString("utf8"), `"${emoji}"`);
  assert.ok(!canonicalBytes(emoji, "").toString("utf8").includes("\ufffd"));
  const validSet = decodePayload(envelope({ s: [emoji, "\ud83d\ude01"] } as WireValue, setDef), setDef);
  const validSetEncoded = encodePayload(envelope(validSet as unknown as WireValue, setDef), setDef);
  assertJsonSafe(validSetEncoded);
  assertJsonEqual(decodePayload(validSetEncoded, setDef), validSet);
});
