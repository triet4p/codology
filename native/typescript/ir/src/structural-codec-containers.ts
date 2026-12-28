import {
  canonicalBytes,
  codecFail,
  isNativeCollection,
  isWireRef,
  jsonType,
  nativeTypeName,
  present,
  pointer,
  type CodecFieldType,
  type CodecKeyShape,
  type CodecLinkDescriptor,
  type CodecCollectionDescriptor,
  type NativeCollection,
  type NativeKey,
  type NativeRecord,
  type NativeValue,
  type WireRef,
  type WireValue,
} from "./structural-codec-types.js";
import { StructuralIrError, isRecord } from "./structural-types.js";

export interface CodecDispatch {
  decodeType(type: CodecFieldType, wire: unknown, path: string): NativeValue;
  encodeType(type: CodecFieldType, native: unknown, path: string): WireValue;
}

const REF_MEMBERS = ["kind", "identity", "version", "key"] as const;
const SAFE_ACTUALS: Record<string, true> = {
  null: true, boolean: true, number: true, string: true, array: true, object: true,
  integer: true, decimal: true, money: true, date: true, instant: true, duration: true,
  WireRef: true, undefined: true, missing: true,
};

function safeActual(actual: string | undefined, fallback: string): string {
  return actual !== undefined && SAFE_ACTUALS[actual] === true ? actual : fallback;
}

function recodeItem(error: unknown, itemPath: string, fallbackActual: string): never {
  if (!(error instanceof StructuralIrError)) throw error;
  if (error.code !== "invalid_value" && error.code !== "payload_invalid") throw error;
  codecFail(
    "invalid_collection_item",
    error.path || itemPath,
    "collection element violates its exact domain",
    "array element",
    safeActual(error.actual, fallbackActual),
  );
}

export function decodeCollection(
  dispatch: CodecDispatch,
  descriptor: CodecCollectionDescriptor,
  wire: unknown,
  path: string,
): NativeCollection {
  if (descriptor.collectionKind === undefined || descriptor.element === undefined) {
    codecFail("unsupported_descriptor", path, "collection kind and element type are required", "sequence or set and element type", "missing");
  }
  if (!Array.isArray(wire)) {
    codecFail("invalid_cardinality", path, "collection wire value must be an array", "array", jsonType(wire));
  }
  const natives: NativeValue[] = [];
  const paired: { readonly bytes: Buffer; readonly native: NativeValue }[] = [];
  for (const [index, item] of wire.entries()) {
    const itemPath = pointer(path, index);
    let native: NativeValue;
    try {
      native = dispatch.decodeType(descriptor.element, item, itemPath);
    } catch (error) {
      recodeItem(error, itemPath, jsonType(item));
    }
    natives.push(native);
    if (descriptor.collectionKind === "set") {
      // Canonical identity of the decoded typed value, not its incoming spelling.
      const canonicalWire = dispatch.encodeType(descriptor.element, native, itemPath);
      const bytes = canonicalBytes(canonicalWire, itemPath);
      if (paired.some((entry) => entry.bytes.equals(bytes))) {
        codecFail("duplicate_collection_item", itemPath, "set contains duplicate exact wire values", "distinct elements", jsonType(item));
      }
      paired.push({ bytes, native });
    }
  }
  if (descriptor.collectionKind === "sequence") {
    return { kind: "sequence", items: natives };
  }
  paired.sort((left, right) => Buffer.compare(left.bytes, right.bytes));
  return { kind: "set", items: paired.map((entry) => entry.native) };
}

export function encodeCollection(
  dispatch: CodecDispatch,
  descriptor: CodecCollectionDescriptor,
  native: unknown,
  path: string,
): WireValue[] {
  if (descriptor.collectionKind === undefined || descriptor.element === undefined) {
    codecFail("unsupported_descriptor", path, "collection kind and element type are required", "sequence or set and element type", "missing");
  }
  if (!isNativeCollection(native)) {
    codecFail("invalid_cardinality", path, "collection native value must have the declared kind", descriptor.collectionKind, nativeTypeName(native));
  }
  if (native.kind !== descriptor.collectionKind) {
    codecFail("invalid_cardinality", path, "collection native value must have the declared kind", descriptor.collectionKind, "array");
  }
  const wireItems: WireValue[] = [];
  const paired: { readonly bytes: Buffer; readonly wire: WireValue }[] = [];
  for (const [index, item] of native.items.entries()) {
    const itemPath = pointer(path, index);
    let wireItem: WireValue;
    try {
      wireItem = dispatch.encodeType(descriptor.element, item, itemPath);
    } catch (error) {
      recodeItem(error, itemPath, nativeTypeName(item));
    }
    wireItems.push(wireItem);
    if (descriptor.collectionKind === "set") {
      const bytes = canonicalBytes(wireItem, itemPath);
      if (paired.some((entry) => entry.bytes.equals(bytes))) {
        codecFail("duplicate_collection_item", itemPath, "set contains duplicate exact wire values", "distinct elements", nativeTypeName(item));
      }
      paired.push({ bytes, wire: wireItem });
    }
  }
  if (descriptor.collectionKind === "sequence") return wireItems;
  paired.sort((left, right) => Buffer.compare(left.bytes, right.bytes));
  return paired.map((entry) => entry.wire);
}

export function decodeLink(
  dispatch: CodecDispatch,
  descriptor: CodecLinkDescriptor,
  wire: unknown,
  path: string,
): NativeValue {
  if (descriptor.cardinality === undefined) {
    codecFail("unsupported_descriptor", path, "Link cardinality is required", "one or many", "missing");
  }
  if (descriptor.cardinality === "one") {
    if (!isRecord(wire)) {
      codecFail("invalid_cardinality", path, "Link with cardinality one requires one ref object", "ref object", jsonType(wire));
    }
    return decodeRef(dispatch, descriptor, wire, path);
  }
  if (!Array.isArray(wire)) {
    codecFail("invalid_cardinality", path, "Link with cardinality many requires an array of refs", "array of refs", jsonType(wire));
  }
  const refs: NativeValue[] = [];
  const paired: { readonly bytes: Buffer; readonly native: NativeValue }[] = [];
  for (const [index, item] of wire.entries()) {
    const itemPath = pointer(path, index);
    if (!isRecord(item)) {
      codecFail("invalid_value", itemPath, "typed ref must be a JSON object", "ref object", jsonType(item));
    }
    const native = decodeRef(dispatch, descriptor, item, itemPath);
    const canonicalWire = dispatch.encodeType(
      { kind: "link", cardinality: "one", target: descriptor.target, keyShape: descriptor.keyShape },
      native,
      itemPath,
    );
    const bytes = canonicalBytes(canonicalWire, itemPath);
    if (paired.some((entry) => entry.bytes.equals(bytes))) {
      codecFail("duplicate_collection_item", itemPath, "Link with cardinality many requires distinct refs", "distinct refs", jsonType(item));
    }
    paired.push({ bytes, native });
    refs.push(native);
  }
  paired.sort((left, right) => Buffer.compare(left.bytes, right.bytes));
  return { kind: "set", items: paired.map((entry) => entry.native) } satisfies NativeCollection;
}

export function encodeLink(
  dispatch: CodecDispatch,
  descriptor: CodecLinkDescriptor,
  native: unknown,
  path: string,
): WireValue {
  if (descriptor.cardinality === undefined) {
    codecFail("unsupported_descriptor", path, "Link cardinality is required", "one or many", "missing");
  }
  if (descriptor.cardinality === "one") {
    if (!isWireRef(native)) {
      codecFail("invalid_value", path, "Link with cardinality one requires a WireRef", "WireRef", nativeTypeName(native));
    }
    return encodeRef(dispatch, descriptor, native, path);
  }
  if (!isNativeCollection(native) || native.kind !== "set") {
    codecFail("invalid_cardinality", path, "Link with cardinality many requires a collection of refs", "collection of WireRef", nativeTypeName(native));
  }
  const paired: { readonly bytes: Buffer; readonly wire: WireValue }[] = [];
  for (const [index, item] of native.items.entries()) {
    const itemPath = pointer(path, index);
    if (!isWireRef(item)) {
      codecFail("invalid_value", itemPath, "Link with cardinality many requires WireRef elements", "WireRef", nativeTypeName(item));
    }
    const wire = encodeRef(dispatch, descriptor, item, itemPath);
    const bytes = canonicalBytes(wire, itemPath);
    if (paired.some((entry) => entry.bytes.equals(bytes))) {
      codecFail("duplicate_collection_item", itemPath, "Link with cardinality many requires distinct refs", "distinct refs", "WireRef");
    }
    paired.push({ bytes, wire });
  }
  paired.sort((left, right) => Buffer.compare(left.bytes, right.bytes));
  return paired.map((entry) => entry.wire);
}

function decodeRef(
  dispatch: CodecDispatch,
  descriptor: CodecLinkDescriptor,
  wire: Record<string, unknown>,
  path: string,
): WireRef {
  checkRefMembers(wire, path, (value, memberPath) => jsonType(value), "undefined_not_json");
  const target = descriptor.target;
  if (target === undefined) {
    codecFail("unsupported_descriptor", path, "Link target is required by the exact definition", "declared target", "missing");
  }
  checkTargetMember(wire, "kind", target.kind, "wrong_ref_kind", "declared ref kind", path);
  checkTargetMember(wire, "identity", target.identity, "wrong_ref_identity", "declared ref identity", path);
  checkTargetMember(wire, "version", target.version, "wrong_ref_version", "declared ref version", path);
  const keyPath = pointer(path, "key");
  if (Object.hasOwn(wire, "key") && wire["key"] === undefined) {
    codecFail("undefined_not_json", keyPath, "undefined is not a JSON value", "JSON value", "undefined");
  }
  if (!Object.hasOwn(wire, "key")) {
    codecFail("invalid_key_shape", keyPath, "typed ref key is required", "declared key shape", "missing");
  }
  const key = decodeKey(dispatch, descriptor.keyShape, wire["key"], keyPath);
  return { kind: target.kind, identity: target.identity, version: target.version, key };
}

function encodeRef(
  dispatch: CodecDispatch,
  descriptor: CodecLinkDescriptor,
  native: WireRef,
  path: string,
): WireValue {
  for (const key of Object.keys(native).sort()) {
    if (!REF_MEMBERS.includes(key as (typeof REF_MEMBERS)[number])) {
      codecFail("unknown_field", pointer(path, key), "undeclared property is rejected under the strict unknown-field policy", "declared property", "string");
    }
  }
  const target = descriptor.target;
  if (target === undefined) {
    codecFail("unsupported_descriptor", path, "Link target is required by the exact definition", "declared target", "missing");
  }
  checkNativeTarget(native, "kind", target.kind, "wrong_ref_kind", "declared ref kind", path);
  checkNativeTarget(native, "identity", target.identity, "wrong_ref_identity", "declared ref identity", path);
  checkNativeTarget(native, "version", target.version, "wrong_ref_version", "declared ref version", path);
  const keyPath = pointer(path, "key");
  if (!Object.hasOwn(native, "key")) {
    codecFail("invalid_key_shape", keyPath, "typed ref key is required", "declared key shape", "missing");
  }
  const key = encodeKey(dispatch, descriptor.keyShape, native.key, keyPath);
  return { kind: target.kind, identity: target.identity, version: target.version, key };
}

function checkRefMembers(
  wire: Record<string, unknown>,
  path: string,
  actualOf: (value: unknown, memberPath: string) => string,
  undefinedCode: "undefined_not_json",
): void {
  for (const key of Object.keys(wire).sort()) {
    if (!REF_MEMBERS.includes(key as (typeof REF_MEMBERS)[number])) {
      codecFail("unknown_field", pointer(path, key), "undeclared property is rejected under the strict unknown-field policy", "declared property", "string");
    }
  }
  for (const key of REF_MEMBERS) {
    if (Object.hasOwn(wire, key) && wire[key] === undefined) {
      codecFail(undefinedCode, pointer(path, key), "undefined is not a JSON value", "JSON value", actualOf(undefined, pointer(path, key)));
    }
  }
}

function checkTargetMember(
  wire: Record<string, unknown>,
  member: "kind" | "identity" | "version",
  expected: string,
  code: "wrong_ref_kind" | "wrong_ref_identity" | "wrong_ref_version",
  domain: string,
  path: string,
): void {
  const memberPath = pointer(path, member);
  if (!Object.hasOwn(wire, member) || wire[member] !== expected) {
    const actual = Object.hasOwn(wire, member) ? jsonType(wire[member]) : "missing";
    codecFail(code, memberPath, "typed ref member does not match the exact target", domain, actual);
  }
}

function checkNativeTarget(
  native: WireRef,
  member: "kind" | "identity" | "version",
  expected: string,
  code: "wrong_ref_kind" | "wrong_ref_identity" | "wrong_ref_version",
  domain: string,
  path: string,
): void {
  if (!Object.hasOwn(native, member) || native[member] !== expected) {
    const actual = Object.hasOwn(native, member) ? "string" : "missing";
    codecFail(code, pointer(path, member), "native ref does not match the exact target", domain, actual);
  }
}

function decodeKey(
  dispatch: CodecDispatch,
  shape: CodecKeyShape | undefined,
  wire: unknown,
  path: string,
): NativeKey {
  if (shape === undefined) {
    codecFail("unsupported_descriptor", path, "target key shape is required by the exact definition", "declared key shape", "missing");
  }
  if (shape.kind === "scalar") {
    return { kind: "scalar", value: dispatch.decodeType({ kind: "scalar", name: shape.name }, wire, path) };
  }
  if (!isRecord(wire)) {
    codecFail("invalid_key_shape", path, "composite key must be a JSON object", "declared key members", jsonType(wire));
  }
  checkExactKeyMembers(wire, shape, path, (memberPath) => {
    codecFail("undefined_not_json", memberPath, "undefined is not a JSON value", "JSON value", "undefined");
  });
  const members: NativeRecord = Object.create(null) as NativeRecord;
  for (const [name, grammar] of shape.members) {
    const memberPath = pointer(path, name);
    members[name] = present(dispatch.decodeType({ kind: "scalar", name: grammar }, wire[name], memberPath));
  }
  return { kind: "composite", members };
}

function encodeKey(
  dispatch: CodecDispatch,
  shape: CodecKeyShape | undefined,
  native: NativeKey | unknown,
  path: string,
): WireValue {
  if (shape === undefined) {
    codecFail("unsupported_descriptor", path, "target key shape is required by the exact definition", "declared key shape", "missing");
  }
  if (shape.kind === "scalar") {
    if (!isNativeScalarKey(native)) {
      codecFail("invalid_key_shape", path, "scalar key must be a native scalar value", "declared key scalar", nativeTypeName(native));
    }
    return dispatch.encodeType({ kind: "scalar", name: shape.name }, native.value, path);
  }
  if (!isNativeCompositeKey(native)) {
    codecFail("invalid_key_shape", path, "composite key must be a native mapping", "declared key members", nativeTypeName(native));
  }
  const declared = new Set(shape.members.map(([name]) => name));
  const actual = Object.keys(native.members);
  if (actual.length !== declared.size || actual.some((name) => !declared.has(name))) {
    codecFail("invalid_key_shape", path, "composite key members must match the exact declared shape", "exact key members", "object");
  }
  const wire: Record<string, WireValue> = Object.create(null) as Record<string, WireValue>;
  for (const [name, grammar] of shape.members) {
    const memberPath = pointer(path, name);
    const state = Object.hasOwn(native.members, name) ? native.members[name] : undefined;
    if (state === undefined || state.kind !== "value") {
      codecFail("invalid_key_shape", memberPath, "composite key members must match the exact declared shape", "exact key members", nativeTypeName(state));
    }
    wire[name] = dispatch.encodeType({ kind: "scalar", name: grammar }, state.value, memberPath);
  }
  return wire;
}

function isNativeScalarKey(value: unknown): value is Extract<NativeKey, { kind: "scalar" }> {
  return isRecord(value) && value["kind"] === "scalar" && "value" in value;
}

function isNativeCompositeKey(value: unknown): value is Extract<NativeKey, { kind: "composite" }> {
  return isRecord(value) && value["kind"] === "composite" && "members" in value && isRecord(value["members"]);
}

function checkExactKeyMembers(
  wire: Record<string, unknown>,
  shape: Extract<CodecKeyShape, { kind: "composite" }>,
  path: string,
  onUndefined: (memberPath: string) => never,
): void {
  const declared = new Set(shape.members.map(([name]) => name));
  const actual = Object.keys(wire);
  if (actual.length !== declared.size || actual.some((name) => !declared.has(name))) {
    codecFail("invalid_key_shape", path, "composite key members must match the exact declared shape", "exact key members", "object");
  }
  for (const name of actual) {
    if (wire[name] === undefined) onUndefined(pointer(path, name));
  }
}
