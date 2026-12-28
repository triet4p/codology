import assert from "node:assert/strict";
import test from "node:test";
import {
  canonicalBytes,
  decodePayload,
  decodePayloadText,
  encodePayload,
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

function assertPrivate(error: Error, secrets: readonly string[], label: string): void {
  const fullMessage = error.message;
  const path = (error as unknown as { path?: string }).path ?? "";
  const prefix = `${path || "/"}: `;
  const staticMessage = fullMessage.startsWith(prefix) ? fullMessage.slice(prefix.length) : fullMessage;
  const text = [
    error.name,
    staticMessage,
    (error as unknown as { expected?: string }).expected ?? "",
    (error as unknown as { actual?: string }).actual ?? "",
  ].join(" | ");
  for (const secret of secrets) {
    assert.ok(!text.includes(secret), `${label}: diagnostic leaked ${JSON.stringify(secret)}: ${text}`);
  }
}

const PRIVACY_PROBES: readonly string[] = [
  "TOPSECRET-99999999999",
  "SECRET-CURRENCY",
  "SECRET-ENUM-TOKEN",
  "SECRET-DESCRIPTOR",
  "SECRET-WAREHOUSE-ID",
  "SECRET-KEY-VALUE",
];

test("diagnostics never embed nested objects or short secret scalars", () => {
  const nestedDef = definitionFromContract({
    field: "price", type: "Value", required: true, nullable: false,
    valueFields: [
      { name: "amount", type: "Decimal", required: true, nullable: false },
      { name: "note", type: "String", required: false, nullable: true },
    ],
  });
  const nestedBad = envelope({ price: { amount: "TOPSECRET-99999999999" } } as WireValue, nestedDef);
  const nestedErr = expectCodecError(() => decodePayload(nestedBad, nestedDef), "invalid_value", "/fields/price/amount");
  assertPrivate(nestedErr, PRIVACY_PROBES, "nested decimal");
  assert.strictEqual(nestedErr.actual, "string");

  const nestedUnknown = envelope(
    { price: { amount: "12.50", "SECRET-FIELD-NAME": { inner: "TOPSECRET-99999999999" } } } as WireValue,
    nestedDef,
  );
  const unknownErr = expectCodecError(() => decodePayload(nestedUnknown, nestedDef), "unknown_field", "/fields/price/SECRET-FIELD-NAME");
  assertPrivate(unknownErr, [...PRIVACY_PROBES, "SECRET-FIELD-NAME"], "nested unknown member");

  const shortScalars: { name: string; wire: Json; type: string }[] = [
    { name: "int64", wire: "01", type: "Int64" },
    { name: "int64-negative-zero", wire: "-0", type: "Int64" },
    { name: "int64-overflow", wire: "9223372036854775808", type: "Int64" },
    { name: "decimal-negative-zero", wire: "-0.00", type: "Decimal" },
    { name: "date", wire: "2024-02-30", type: "Date" },
    { name: "instant", wire: "2026-01-01T00:00:00.1234567Z", type: "Instant" },
    { name: "money-scale", wire: { minor_units: "1", currency: "USD", minor_unit_scale: "39" }, type: "Money" },
  ];
  for (const probe of shortScalars) {
    const def = definitionFromContract({ field: "value", type: probe.type, required: true, nullable: false });
    const err = expectCodecError(
      () => decodePayload(envelope({ value: probe.wire } as WireValue, def), def),
      "invalid_value",
      ["/fields/value", "/fields/value/minor_unit_scale", "/fields/value/minor_units", "/fields/value/currency", "/fields/value/unit", "/fields/value/value"],
    );
    const scalarText = typeof probe.wire === "string" ? [probe.wire] : Object.values(probe.wire as { [key: string]: Json }).map(String);
    assertPrivate(err, [...PRIVACY_PROBES, ...scalarText], `short scalar ${probe.name}`);
    assert.ok(err.actual === "string" || err.actual === "object" || err.actual === "number", `type-only actual for ${probe.name}`);
  }

  const moneyDef = definitionFromContract({ field: "value", type: "Money", required: true, nullable: false });
  const moneyErr = expectCodecError(
    () => decodePayload(
      envelope({ value: { minor_units: "1", currency: "SECRET-CURRENCY", minor_unit_scale: "2" } } as WireValue, moneyDef),
      moneyDef,
    ),
    "invalid_value",
    "/fields/value/currency",
  );
  assertPrivate(moneyErr, PRIVACY_PROBES, "money currency");
  assert.strictEqual(moneyErr.actual, "object");
  assert.strictEqual(moneyErr.expected, "[A-Z]{3}");

  const enumDef = definitionFromContract({
    field: "state", type: "Enum", open: false, members: ["pending", "posted"],
  });
  const enumErr = expectCodecError(
    () => decodePayload(envelope({ state: "SECRET-ENUM-TOKEN" } as WireValue, enumDef), enumDef),
    "closed_enum_unknown_member",
    "/fields/state",
  );
  assertPrivate(enumErr, PRIVACY_PROBES, "closed enum");
  assert.strictEqual(enumErr.actual, "string");
  assert.strictEqual(enumErr.expected, "declared enum member");

  const linkDef = definitionFromContract({
    field: "warehouse", type: "Link", cardinality: "one", required: true,
    target: { kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0", key: { name: "String" } },
  });
  const identityErr = expectCodecError(
    () => decodePayload(
      envelope({
        warehouse: {
          kind: "ObjectType", identity: "SECRET-WAREHOUSE-ID", version: "1.0.0",
          key: { name: "SECRET-KEY-VALUE" },
        },
      } as WireValue, linkDef),
      linkDef,
    ),
    "wrong_ref_identity",
    "/fields/warehouse/identity",
  );
  assertPrivate(identityErr, PRIVACY_PROBES, "ref identity");
  assert.strictEqual(identityErr.actual, "string");
  assert.strictEqual(identityErr.expected, "declared ref identity");

  const envelopeDef = definitionFromContract({ field: "cost", type: "Decimal", required: false, nullable: false });
  const descriptorErr = expectCodecError(
    () => decodePayload({
      wireFormat: WIRE_FORMAT, identity: "SECRET-DESCRIPTOR", version: envelopeDef.version, fields: {},
    } as WireValue, envelopeDef),
    "wrong_definition",
    "/identity",
  );
  assertPrivate(descriptorErr, PRIVACY_PROBES, "envelope identity");
  assert.strictEqual(descriptorErr.actual, "string");

  const duplicateText =
    `{"wireFormat":"${WIRE_FORMAT}","SECRET-FIELD-NAME":"TOPSECRET-99999999999","SECRET-FIELD-NAME":"TOPSECRET-99999999999",` +
    `"identity":"fixture.structural_wire","version":"1.0.0","fields":{}}`;
  const duplicateErr = expectCodecError(
    () => decodePayloadText(duplicateText, envelopeDef),
    "duplicate_json_member",
    "/SECRET-FIELD-NAME",
  );
  assertPrivate(duplicateErr, [...PRIVACY_PROBES, "SECRET-FIELD-NAME"], "duplicate JSON member");
  assert.strictEqual(duplicateErr.actual, "string");
});

test("duplicate diagnostics report element type, never index or input", () => {
  const setDef = definitionFromContract({
    field: "labels", type: "Collection", collectionKind: "set", elementType: "String", required: true,
  });
  const setErr = expectCodecError(
    () => decodePayload(envelope({ labels: ["TOPSECRET-99999999999", "TOPSECRET-99999999999"] } as WireValue, setDef), setDef),
    "duplicate_collection_item",
    "/fields/labels/1",
  );
  assertPrivate(setErr, PRIVACY_PROBES, "set duplicate");
  assert.strictEqual(setErr.actual, "string");

  const linkDef = definitionFromContract({
    field: "warehouses", type: "Link", cardinality: "many", required: true, manySemantics: "set",
    target: { kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0", key: { name: "String" } },
  });
  const ref = {
    kind: "ObjectType", identity: "replenishment.warehouse", version: "1.0.0",
    key: { name: "SECRET-KEY-VALUE" },
  };
  const linkErr = expectCodecError(
    () => decodePayload(envelope({ warehouses: [ref, ref] } as WireValue, linkDef), linkDef),
    "duplicate_collection_item",
    "/fields/warehouses/1",
  );
  assertPrivate(linkErr, PRIVACY_PROBES, "link duplicate");
  assert.strictEqual(linkErr.actual, "object");
  const nativeLink = nativeFieldsFromWire({ warehouses: [ref, ref] }, linkDef);
  const linkEncodeErr = expectCodecError(
    () => encodePayload(envelope(nativeLink as unknown as WireValue, linkDef), linkDef),
    "duplicate_collection_item",
    "/fields/warehouses/1",
  );
  assertPrivate(linkEncodeErr, PRIVACY_PROBES, "link duplicate encode");
  assert.strictEqual(linkEncodeErr.actual, "WireRef");

  const nestedCollectionDef = definitionFromContract({
    field: "items", type: "Collection", collectionKind: "sequence",
    elementType: {
      type: "Value",
      valueFields: [{ name: "amount", type: "Decimal", required: true, nullable: false }],
    },
    required: true,
  });
  const nestedPointerErr = expectCodecError(
    () => decodePayload(
      envelope({ items: [{ amount: "12.50" }, { amount: "TOPSECRET-99999999999" }] } as WireValue, nestedCollectionDef),
      nestedCollectionDef,
    ),
    "invalid_collection_item",
    "/fields/items/1/amount",
  );
  assertPrivate(nestedPointerErr, PRIVACY_PROBES, "nested collection element");
  assert.strictEqual(nestedPointerErr.actual, "string");

  const nativeFields = nativeFieldsFromWire({ labels: ["TOPSECRET-99999999999", "TOPSECRET-99999999999"] }, setDef);
  const encodeErr = expectCodecError(
    () => encodePayload(envelope(nativeFields as unknown as WireValue, setDef), setDef),
    "duplicate_collection_item",
    "/fields/labels/1",
  );
  assertPrivate(encodeErr, PRIVACY_PROBES, "set duplicate encode");
  assert.strictEqual(encodeErr.actual, "string");
});

test("canonicalization is injective: literal \\u00af vs U+00AF in set read+write", () => {
  const literalEscape = "\\u00af";
  const macron = "\u00af";
  assert.notStrictEqual(literalEscape, macron);
  assert.notStrictEqual(
    canonicalBytes(literalEscape, "").toString("utf8"),
    canonicalBytes(macron, "").toString("utf8"),
    "literal escape and decoded macron must have distinct canonical bytes",
  );
  assert.strictEqual(canonicalBytes(literalEscape, "").toString("utf8"), '"\\\\u00af"');
  assert.strictEqual(canonicalBytes(macron, "").toString("utf8"), '"\u00af"');

  const setDef = definitionFromContract({
    field: "labels", type: "Collection", collectionKind: "set", elementType: "String", required: true,
  });
  const wire = envelope({ labels: [literalEscape, macron] } as WireValue, setDef);
  const native = decodePayload(wire, setDef);
  const encoded = encodePayload(envelope(native as unknown as WireValue, setDef), setDef);
  assertJsonSafe(encoded);
  const fields = encoded["fields"];
  assert.ok(fields !== null && typeof fields === "object" && !Array.isArray(fields));
  const labels = fields["labels"];
  assert.ok(Array.isArray(labels) && labels.length === 2);
  assertJsonEqual([...labels].sort(), [literalEscape, macron].sort());
  assertJsonEqual(decodePayload(encoded, setDef), native);
  assert.doesNotThrow(() => JSON.stringify(encoded));

  for (const duplicate of [literalEscape, macron]) {
    const err = expectCodecError(
      () => decodePayload(envelope({ labels: [duplicate, duplicate] } as WireValue, setDef), setDef),
      "duplicate_collection_item",
      "/fields/labels/1",
    );
    assert.strictEqual(err.actual, "string");
    const nativeDup = nativeFieldsFromWire({ labels: [duplicate, duplicate] }, setDef);
    expectCodecError(
      () => encodePayload(envelope(nativeDup as unknown as WireValue, setDef), setDef),
      "duplicate_collection_item",
      "/fields/labels/1",
    );
  }

  const control = "\u0001";
  const literalControl = "\\u0001";
  assert.notStrictEqual(
    canonicalBytes(control, "").toString("utf8"),
    canonicalBytes(literalControl, "").toString("utf8"),
  );
  assert.strictEqual(canonicalBytes(control, "").toString("utf8"), '"\\u0001"');
  assert.strictEqual(canonicalBytes(literalControl, "").toString("utf8"), '"\\\\u0001"');
  const controlWire = envelope({ labels: [control, literalControl] } as WireValue, setDef);
  const controlNative = decodePayload(controlWire, setDef);
  const controlEncoded = encodePayload(envelope(controlNative as unknown as WireValue, setDef), setDef);
  assertJsonSafe(controlEncoded);
  assertJsonEqual(decodePayload(controlEncoded, setDef), controlNative);
});
