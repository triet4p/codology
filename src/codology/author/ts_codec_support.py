"""Shared TypeScript conversion declarations emitted into every generated codec adapter."""

from __future__ import annotations

from typing import Final

SUPPORT_TS: Final[str] = """\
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
  parseStructuralIrDocument,
  present,
  StructuralIrError,
  WIRE_FORMAT,
  type CodecDefinition,
  type CodecKeyShape,
  type NativeCollection,
  type NativeKey,
  type NativeRecord,
  type NativeValue,
  type StructuralKey,
  type StructuralKind,
  type WireEnvelope,
  type WireRef,
} from "@codology/minimal-ir";
import {
  DOMAIN_MISSING,
  DOMAIN_NULL,
  domainRelationshipMetadata,
  domainValue,
  type DomainDate,
  type DomainDecimal,
  type DomainDuration,
  type DomainFieldState,
  type DomainInstant,
  type DomainMoney,
  type DomainRelationshipMetadata,
} from "./domain.js";

export { StructuralIrError };
export type { WireEnvelope };

type UntrustedWire = Parameters<typeof decodePayload>[0];

type CodecFieldState<T> =
  | { readonly kind: "missing" }
  | { readonly kind: "null" }
  | { readonly kind: "value"; readonly value: T };

type CodecFailCode =
  | "invalid_value"
  | "unsupported_descriptor"
  | "invalid_cardinality"
  | "wrong_ref_kind"
  | "wrong_ref_identity"
  | "wrong_ref_version"
  | "closed_enum_unknown_member"
  | "invalid_key_shape"
  | "missing_required"
  | "null_not_allowed";

const STRUCTURAL_KINDS: readonly StructuralKind[] = [
  "ObjectType", "Value", "Interface", "Composition",
];

function codecSeamFail(
  code: CodecFailCode, path: string, expected: string, actual: string,
): never {
  throw new StructuralIrError(code, path, "value violates its exact domain", { expected, actual });
}

function codecFieldPath(path: string, name: string): string {
  return `${path}/${name.replace(/~/g, "~0").replace(/\\//g, "~1")}`;
}

function codecStructuralKind(value: string, path: string): StructuralKind {
  for (const kind of STRUCTURAL_KINDS) {
    if (kind === value) return kind;
  }
  return codecSeamFail("unsupported_descriptor", path, "declared target kind", "string");
}

function codecIsNativeCollection(value: NativeValue): value is NativeCollection {
  return typeof value === "object" && value !== null
    && "kind" in value && (value.kind === "sequence" || value.kind === "set");
}

function codecIsWireRef(value: NativeValue): value is WireRef {
  return typeof value === "object" && value !== null
    && "kind" in value && (
      value.kind === "ObjectType" || value.kind === "Value"
      || value.kind === "Interface" || value.kind === "Composition"
    );
}

function codecNativeTag(native: NativeValue): string {
  if (typeof native === "string") return "string";
  if (typeof native === "boolean") return "boolean";
  if (typeof native === "bigint") return "bigint";
  if (native instanceof ExactDecimal) return "decimal";
  if (native instanceof ExactDate) return "date";
  if (native instanceof ExactInstant) return "instant";
  if (native instanceof ExactMoney) return "money";
  if (native instanceof ExactDuration) return "duration";
  if (codecIsNativeCollection(native)) return native.kind;
  if (codecIsWireRef(native)) return native.kind;
  return "object";
}

function codecIsNativeRecord(value: NativeValue): value is NativeRecord {
  return (
    typeof value === "object" && value !== null && !Array.isArray(value)
    && !(value instanceof ExactDecimal) && !(value instanceof ExactDate)
    && !(value instanceof ExactInstant) && !(value instanceof ExactMoney)
    && !(value instanceof ExactDuration)
    && !codecIsNativeCollection(value) && !codecIsWireRef(value)
  );
}

function codecPresentNative(
  state: CodecFieldState<NativeValue> | undefined, path: string,
): NativeValue {
  if (state === undefined || state.kind === "missing") {
    return codecSeamFail("missing_required", path, "present value", "missing");
  }
  if (state.kind === "null") {
    return codecSeamFail("null_not_allowed", path, "non-null value", "null");
  }
  return state.value;
}

function codecDomainState<T>(
  state: CodecFieldState<NativeValue> | undefined,
  path: string,
  fromNative: (native: NativeValue, path: string) => T,
): DomainFieldState<T> {
  if (state === undefined || state.kind === "missing") return DOMAIN_MISSING;
  if (state.kind === "null") return DOMAIN_NULL;
  return domainValue(fromNative(state.value, path));
}

function codecOptionalState<T>(
  state: CodecFieldState<NativeValue> | undefined,
  path: string,
  fromNative: (native: NativeValue, path: string) => T,
): T | undefined {
  if (state === undefined || state.kind === "missing") return undefined;
  if (state.kind === "null") {
    return codecSeamFail("null_not_allowed", path, "non-null value", "null");
  }
  return fromNative(state.value, path);
}

function codecNullableState<T>(
  state: CodecFieldState<NativeValue> | undefined,
  path: string,
  fromNative: (native: NativeValue, path: string) => T,
): T | null {
  if (state === undefined || state.kind === "missing") {
    return codecSeamFail("missing_required", path, "present value", "missing");
  }
  if (state.kind === "null") return null;
  return fromNative(state.value, path);
}

function codecRequiredState<T>(
  state: CodecFieldState<NativeValue> | undefined,
  path: string,
  fromNative: (native: NativeValue, path: string) => T,
): T {
  return fromNative(codecPresentNative(state, path), path);
}

function codecToDomainState<T>(
  state: DomainFieldState<T>,
  path: string,
  toNative: (value: T, path: string) => NativeValue,
): CodecFieldState<NativeValue> {
  if (state.kind === "missing") return MISSING;
  if (state.kind === "null") return NULL;
  return present(toNative(state.value, path));
}

function codecToOptionalState<T>(
  value: T | undefined,
  path: string,
  toNative: (value: T, path: string) => NativeValue,
): CodecFieldState<NativeValue> | undefined {
  return value === undefined ? undefined : present(toNative(value, path));
}

function codecToNullableState<T>(
  value: T | null,
  path: string,
  toNative: (value: T, path: string) => NativeValue,
): CodecFieldState<NativeValue> {
  return value === null ? NULL : present(toNative(value, path));
}

function codecRelationship(
  ownerIdentity: string, ownerVersion: string, name: string,
): DomainRelationshipMetadata {
  const rel = domainRelationshipMetadata(ownerIdentity, ownerVersion, name);
  if (rel === undefined) {
    return codecSeamFail(
      "unsupported_descriptor", codecFieldPath("/links", name), "declared relationship", "missing",
    );
  }
  return rel;
}

function codecKeyStrFromNative(key: NativeKey, path: string): string {
  if (key.kind !== "scalar") {
    return codecSeamFail("invalid_key_shape", path, "scalar key", key.kind);
  }
  return codecScalarStrFromNative(key.value, path);
}

function codecScalarStrFromNative(native: NativeValue, path: string): string {
  if (typeof native !== "string") {
    return codecSeamFail("invalid_value", path, "string", codecNativeTag(native));
  }
  return native;
}

function codecScalarStrToNative(value: string, _path: string): NativeValue {
  return value;
}

function codecScalarBoolFromNative(native: NativeValue, path: string): boolean {
  if (typeof native !== "boolean") {
    return codecSeamFail("invalid_value", path, "boolean", codecNativeTag(native));
  }
  return native;
}

function codecScalarBoolToNative(value: boolean, _path: string): NativeValue {
  return value;
}

function codecScalarInt64FromNative(native: NativeValue, path: string): bigint {
  if (typeof native !== "bigint") {
    return codecSeamFail("invalid_value", path, "Int64 string", codecNativeTag(native));
  }
  return native;
}

function codecScalarInt64ToNative(value: bigint, _path: string): NativeValue {
  return value;
}

function codecScalarDecimalFromNative(native: NativeValue, path: string): DomainDecimal {
  if (!(native instanceof ExactDecimal)) {
    return codecSeamFail("invalid_value", path, "Decimal string", codecNativeTag(native));
  }
  return native;
}

function codecScalarDecimalToNative(value: DomainDecimal, path: string): NativeValue {
  const text = value.asWire();
  if (typeof text !== "string") {
    return codecSeamFail("invalid_value", path, "Decimal string", typeof text);
  }
  return new ExactDecimal(text, 38, 38);
}

function codecScalarMoneyFromNative(native: NativeValue, path: string): DomainMoney {
  if (!(native instanceof ExactMoney)) {
    return codecSeamFail("invalid_value", path, "money", codecNativeTag(native));
  }
  return native;
}

function codecScalarMoneyToNative(value: DomainMoney, path: string): NativeValue {
  if (typeof value.minorUnits !== "bigint") {
    return codecSeamFail(
      "invalid_value", codecFieldPath(path, "minor_units"), "Int64 string", typeof value.minorUnits,
    );
  }
  if (typeof value.currency !== "string") {
    return codecSeamFail(
      "invalid_value", codecFieldPath(path, "currency"), "[A-Z]{3}", typeof value.currency,
    );
  }
  if (typeof value.minorUnitScale !== "number") {
    return codecSeamFail(
      "invalid_value", codecFieldPath(path, "minor_unit_scale"),
      "0..38", typeof value.minorUnitScale,
    );
  }
  return new ExactMoney(value.minorUnits, value.currency, value.minorUnitScale);
}

function codecScalarDateFromNative(native: NativeValue, path: string): DomainDate {
  if (!(native instanceof ExactDate)) {
    return codecSeamFail("invalid_value", path, "YYYY-MM-DD", codecNativeTag(native));
  }
  return native;
}

function codecScalarDateToNative(value: DomainDate, path: string): NativeValue {
  const text = value.asWire();
  if (typeof text !== "string") {
    return codecSeamFail("invalid_value", path, "YYYY-MM-DD", typeof text);
  }
  return new ExactDate(text);
}

function codecScalarInstantFromNative(native: NativeValue, path: string): DomainInstant {
  if (!(native instanceof ExactInstant)) {
    return codecSeamFail(
      "invalid_value", path, "offset-qualified microsecond timestamp", codecNativeTag(native),
    );
  }
  return native;
}

function codecScalarInstantToNative(value: DomainInstant, path: string): NativeValue {
  if (typeof value.utcMicros !== "bigint") {
    return codecSeamFail("invalid_value", path, "microsecond", typeof value.utcMicros);
  }
  const text = value.asWire();
  if (typeof text !== "string") {
    return codecSeamFail(
      "invalid_value", path, "offset-qualified microsecond timestamp", typeof text,
    );
  }
  return new ExactInstant(value.utcMicros, text);
}

function codecScalarDurationFromNative(native: NativeValue, path: string): DomainDuration {
  if (!(native instanceof ExactDuration)) {
    return codecSeamFail("invalid_value", path, "duration", codecNativeTag(native));
  }
  return native;
}

function codecScalarDurationToNative(value: DomainDuration, path: string): NativeValue {
  if (typeof value.micros !== "bigint") {
    return codecSeamFail(
      "invalid_value", codecFieldPath(path, "value"), "microsecond", typeof value.micros,
    );
  }
  return new ExactDuration(value.micros);
}

function codecDefinition(
  irText: string, identity: string, version: string,
): CodecDefinition {
  const document = parseStructuralIrDocument(irText);
  const declaredKeys = new Map<string, CodecKeyShape>();
  for (const objectType of document.objectTypes) {
    if (objectType.keyType !== undefined) {
      declaredKeys.set(JSON.stringify([objectType.identity, objectType.version]), {
        kind: "scalar", name: "str",
      });
    }
  }
  const keyShapes = new Map<StructuralKey, CodecKeyShape>();
  for (const objectType of document.objectTypes) {
    for (const link of objectType.links) {
      const shape = declaredKeys.get(JSON.stringify([link.target.identity, link.target.version]));
      if (shape !== undefined) keyShapes.set(link.target, shape);
    }
  }
  const definition = document.objectType(identity, version);
  if (definition === undefined) {
    return codecSeamFail("unsupported_descriptor", "", "declared ObjectType", "missing");
  }
  return codecDefinitionFromStructural(definition, document, keyShapes);
}
"""

__all__ = ["SUPPORT_TS"]
