import type { ScalarProfileDescriptor } from "./structural-payload-validation.js";
import { wellFormedUnicode } from "./structural-parser.js";
import {
  fail,
  isRecord,
  pointer,
  type StructuralIrErrorCode,
  type StructuralKind,
  type StructuralReference,
} from "./structural-types.js";

export const WIRE_FORMAT = "codology.wire.structural/1" as const;
export const INT64_MIN = -9223372036854775808n;
export const INT64_MAX = 9223372036854775807n;
export const MAX_PRECISION = 38;
export const MAX_SCALE = 38;

export interface CodecEnumDescriptor {
  readonly kind: "enum";
  readonly open: boolean | undefined;
  readonly members: readonly string[] | undefined;
}

export interface CodecValueDescriptor {
  readonly kind: "value";
  readonly fields: readonly CodecField[];
}

export interface CodecCollectionDescriptor {
  readonly kind: "collection";
  readonly collectionKind: "sequence" | "set" | undefined;
  readonly element: CodecFieldType | undefined;
}

export interface CodecLinkDescriptor {
  readonly kind: "link";
  readonly cardinality: "one" | "many" | undefined;
  readonly target: StructuralReference | undefined;
  readonly keyShape: CodecKeyShape | undefined;
}

export type CodecFieldType =
  | ScalarProfileDescriptor
  | CodecEnumDescriptor
  | CodecValueDescriptor
  | CodecCollectionDescriptor
  | CodecLinkDescriptor;

export interface CodecField {
  readonly name: string;
  readonly type: CodecFieldType;
  readonly required: boolean | undefined;
  readonly nullable: boolean | undefined;
}

export interface CodecDefinition {
  readonly identity: string;
  readonly version: string;
  readonly fields: readonly CodecField[];
}

export interface ScalarKeyShape {
  readonly kind: "scalar";
  readonly name: ScalarProfileDescriptor["name"];
}

export interface CompositeKeyShape {
  readonly kind: "composite";
  readonly members: readonly (readonly [string, ScalarProfileDescriptor["name"]])[];
}

export type CodecKeyShape = ScalarKeyShape | CompositeKeyShape;

/** Exact Decimal text at declared precision and scale; no binary float. */
export class ExactDecimal {
  readonly #text: string;
  readonly precision: number;
  readonly scale: number;

  constructor(text: string, precision: number, scale: number) {
    this.#text = text;
    this.precision = precision;
    this.scale = scale;
  }

  asWire(): string {
    return this.#text;
  }
}

/** Validated proleptic Gregorian calendar day, YYYY-MM-DD, no timezone. */
export class ExactDate {
  readonly #text: string;

  constructor(text: string) {
    this.#text = text;
  }

  asWire(): string {
    return this.#text;
  }
}

/** Exact UTC-normalized instant at microsecond resolution. */
export class ExactInstant {
  readonly utcMicros: bigint;
  readonly #utcText: string;

  constructor(utcMicros: bigint, utcText: string) {
    this.utcMicros = utcMicros;
    this.#utcText = utcText;
  }

  asWire(): string {
    return this.#utcText;
  }
}

/** Exact minor-unit count, uppercase ASCII currency and decimal quantum scale. */
export class ExactMoney {
  readonly minorUnits: bigint;
  readonly currency: string;
  readonly minorUnitScale: number;

  constructor(minorUnits: bigint, currency: string, minorUnitScale: number) {
    this.minorUnits = minorUnits;
    this.currency = currency;
    this.minorUnitScale = minorUnitScale;
  }

  asWire(): { readonly minor_units: string; readonly currency: string; readonly minor_unit_scale: string } {
    return {
      minor_units: this.minorUnits.toString(),
      currency: this.currency,
      minor_unit_scale: String(this.minorUnitScale),
    };
  }
}

/** Exact signed microsecond count with the fixed microsecond unit. */
export class ExactDuration {
  readonly micros: bigint;
  readonly unit = "microsecond" as const;

  constructor(micros: bigint) {
    this.micros = micros;
  }

  asWire(): { readonly value: string; readonly unit: "microsecond" } {
    return { value: this.micros.toString(), unit: this.unit };
  }
}

/** Explicit three-state presence; never collapses missing with null. */
export type FieldState<T> =
  | { readonly kind: "missing" }
  | { readonly kind: "null" }
  | { readonly kind: "value"; readonly value: T };

export const MISSING: FieldState<never> = { kind: "missing" };
export const NULL: FieldState<never> = { kind: "null" };

export function present<T>(value: T): FieldState<T> {
  return { kind: "value", value };
}

export type NativeRecord = { [name: string]: FieldState<NativeValue> | undefined };

export interface NativeCollection {
  readonly kind: "sequence" | "set";
  readonly items: readonly NativeValue[];
}

/** Typed wire target key; never an in-process VersionedRef. */
export interface WireRef {
  readonly kind: StructuralKind;
  readonly identity: string;
  readonly version: string;
  readonly key: NativeKey;
}

export type NativeKey =
  | { readonly kind: "scalar"; readonly value: NativeValue }
  | { readonly kind: "composite"; readonly members: NativeRecord };

export type NativeValue =
  | string
  | boolean
  | bigint
  | ExactDecimal
  | ExactMoney
  | ExactDate
  | ExactInstant
  | ExactDuration
  | NativeRecord
  | NativeCollection
  | WireRef;

/** JSON-safe wire value tree; bigint and undefined are excluded by construction. */
export type WireValue =
  | null
  | boolean
  | string
  | number
  | readonly WireValue[]
  | { readonly [key: string]: WireValue | undefined };

export interface WireEnvelope {
  readonly wireFormat: typeof WIRE_FORMAT;
  readonly identity: string;
  readonly version: string;
  readonly fields: { readonly [key: string]: WireValue };
}

export type CodecErrorCode = StructuralIrErrorCode;

/** Single sanitizing boundary: message is static, expected is descriptor/constant, actual is type-only. */
export function codecFail(
  code: CodecErrorCode,
  path: string,
  message: string,
  expected: string,
  actual: string,
): never {
  return fail(code, path, message, { expected, actual });
}

export function jsonType(value: unknown): string {
  if (value === null) return "null";
  if (Array.isArray(value)) return "array";
  return typeof value;
}

export function nativeTypeName(value: unknown): string {
  if (value === undefined) return "undefined";
  if (value instanceof ExactDecimal) return "decimal";
  if (value instanceof ExactMoney) return "money";
  if (value instanceof ExactDate) return "date";
  if (value instanceof ExactInstant) return "instant";
  if (value instanceof ExactDuration) return "duration";
  if (isWireRef(value)) return "WireRef";
  if (isNativeCollection(value)) return "array";
  if (value !== null && typeof value === "object" && !Array.isArray(value)) return "object";
  if (typeof value === "bigint") return "integer";
  return jsonType(value);
}

export function isWireRef(value: unknown): value is WireRef {
  return (
    typeof value === "object" &&
    value !== null &&
    "kind" in value &&
    "identity" in value &&
    "version" in value &&
    "key" in value
  );
}

export function isNativeCollection(value: unknown): value is NativeCollection {
  return (
    typeof value === "object" &&
    value !== null &&
    "kind" in value &&
    (value.kind === "sequence" || value.kind === "set") &&
    "items" in value &&
    Array.isArray(value.items)
  );
}

/** RFC 8785-style canonical bytes: UTF-16 code-unit key order, compact separators, lowercase control hex. */
export function canonicalBytes(value: unknown, path: string): Buffer {
  return Buffer.from(canonicalText(value, path), "utf8");
}

function canonicalText(value: unknown, path: string): string {
  if (value === null) return "null";
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "string") return canonicalString(value, path);
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  if (Array.isArray(value)) {
    return `[${value.map((item, index) => canonicalText(item, pointer(path, index))).join(",")}]`;
  }
  if (!isRecord(value)) {
    codecFail("invalid_value", path, "canonical form requires a JSON-safe value", "JSON-safe value", jsonType(value));
  }
  const keys = Object.keys(value).sort();
  const parts: string[] = [];
  for (const key of keys) {
    const member = value[key];
    if (member === undefined) {
      codecFail("undefined_not_json", pointer(path, key), "undefined is not a JSON value", "JSON value", "undefined");
    }
    parts.push(`${canonicalString(key, pointer(path, key))}:${canonicalText(member, pointer(path, key))}`);
  }
  return `{${parts.join(",")}}`;
}

/** Escape from decoded string characters, never by rewriting already-escaped text. */
function canonicalString(text: string, path: string): string {
  if (!wellFormedUnicode(text)) {
    codecFail("invalid_value", path, "string contains invalid Unicode", "well-formed Unicode string", "string");
  }
  let out = '"';
  for (const ch of text) {
    switch (ch) {
      case '"':
        out += '\\"';
        break;
      case "\\":
        out += "\\\\";
        break;
      case "\u{0008}":
        out += "\\b";
        break;
      case "\u{000C}":
        out += "\\f";
        break;
      case "\n":
        out += "\\n";
        break;
      case "\r":
        out += "\\r";
        break;
      case "\t":
        out += "\\t";
        break;
      default: {
        const code = ch.codePointAt(0) ?? 0;
        out += code < 0x20 ? `\\u${code.toString(16).padStart(4, "0")}` : ch;
      }
    }
  }
  return `${out}"`;
}

export { pointer };
