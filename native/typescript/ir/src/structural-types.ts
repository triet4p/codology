export const STRUCTURAL_IR_FORMAT = "codology.ir.minimal/2" as const;
export const DESCRIPTOR_FORMAT_V1 = "codology.ir.descriptor/1" as const;
export const DESCRIPTOR_FORMAT_V2 = "codology.ir.descriptor/2" as const;

export type StructuralIrErrorCode =
  | "invalid_json"
  | "unsupported_ir_format"
  | "unsupported_descriptor_format"
  | "invalid_descriptor"
  | "payload_invalid"
  | "invalid_document"
  | "duplicate_identity"
  | "missing_target"
  | "wrong_kind"
  | "not_exported"
  | "unsupported_fact"
  | "unsupported_wire_format"
  | "wrong_definition"
  | "missing_required"
  | "null_not_allowed"
  | "invalid_value"
  | "unsupported_descriptor"
  | "closed_enum_unknown_member"
  | "wrong_ref_kind"
  | "wrong_ref_identity"
  | "wrong_ref_version"
  | "invalid_key_shape"
  | "invalid_cardinality"
  | "invalid_collection_item"
  | "duplicate_collection_item"
  | "unknown_field"
  | "duplicate_json_member"
  | "undefined_not_json";

export interface StructuralKey {
  readonly identity: string;
  readonly version: string;
}

export type StructuralKind = "ObjectType" | "Value" | "Interface" | "Composition";
export type DescriptorFormat = typeof DESCRIPTOR_FORMAT_V1 | typeof DESCRIPTOR_FORMAT_V2;
export type StructuralScalarName = "bool" | "bytes" | "float" | "int" | "str";
export type StructuralDescriptorScalarName = "int64" | "decimal" | "money" | "date" | "instant" | "duration";
export type StructuralCardinality = "one" | "many";
export type StructuralVisibility = "exported" | "internal";

export interface StructuralReference extends StructuralKey {
  readonly kind: StructuralKind;
}

export interface StructuralModule extends StructuralKey {
  readonly exports: readonly StructuralReference[];
}

export interface StructuralScalarFieldType {
  readonly kind: "scalar";
  readonly name: StructuralScalarName;
}

export interface StructuralInt64FieldType {
  readonly kind: "scalar";
  readonly name: "int64";
}

export interface StructuralDecimalFieldType {
  readonly kind: "scalar";
  readonly name: "decimal";
  readonly precision: number;
  readonly scale: number;
}

export interface StructuralMoneyFieldType {
  readonly kind: "scalar";
  readonly name: "money";
  readonly currency: string;
  readonly minorUnitScale: number;
}

export interface StructuralDateFieldType {
  readonly kind: "scalar";
  readonly name: "date";
}

export interface StructuralInstantFieldType {
  readonly kind: "scalar";
  readonly name: "instant";
}

export interface StructuralDurationFieldType {
  readonly kind: "scalar";
  readonly name: "duration";
}

export type StructuralDescriptorScalarFieldType =
  | StructuralInt64FieldType
  | StructuralDecimalFieldType
  | StructuralMoneyFieldType
  | StructuralDateFieldType
  | StructuralInstantFieldType
  | StructuralDurationFieldType;

export interface StructuralEnumFieldType {
  readonly kind: "enum";
  readonly open: boolean;
  readonly members: readonly string[];
}

export interface StructuralValueReferenceType {
  readonly kind: "valueRef";
  readonly target: StructuralKey;
}

export interface StructuralInlineValueType {
  readonly kind: "inlineValue";
  readonly fields: readonly StructuralField[];
}

export type StructuralFieldType =
  | StructuralScalarFieldType
  | StructuralDescriptorScalarFieldType
  | StructuralEnumFieldType
  | StructuralValueReferenceType
  | StructuralInlineValueType;

export interface StructuralField {
  readonly name: string;
  readonly type: StructuralFieldType;
  readonly required?: boolean;
  readonly nullable?: boolean;
  readonly unit?: string;
}

export interface StructuralLink {
  readonly name: string;
  readonly target: StructuralReference;
  readonly cardinality: StructuralCardinality;
  readonly required: boolean;
  readonly navigable: boolean;
  readonly visibility: StructuralVisibility;
}

export interface StructuralObjectType extends StructuralKey {
  readonly kind: "ObjectType";
  readonly owner: StructuralKey;
  readonly keyType?: string;
  readonly fields: readonly StructuralField[];
  readonly links: readonly StructuralLink[];
  readonly implements: readonly StructuralKey[];
}

export interface StructuralValue extends StructuralKey {
  readonly kind: "Value";
  readonly owner: StructuralKey;
  readonly fields: readonly StructuralField[];
}

export interface StructuralInterface extends StructuralKey {
  readonly kind: "Interface";
  readonly owner: StructuralKey;
  readonly fields: readonly StructuralField[];
}

export interface StructuralComposition extends StructuralKey {
  readonly kind: "Composition";
  readonly owner: StructuralKey;
  readonly contract: StructuralKey;
  readonly members: readonly StructuralKey[];
}

export type StructuralDefinition =
  | StructuralObjectType
  | StructuralValue
  | StructuralInterface
  | StructuralComposition;

export class StructuralIrError extends Error {
  readonly code: StructuralIrErrorCode;
  readonly path: string;
  readonly identity?: string;
  readonly version?: string;
  readonly kind?: string;
  readonly owner?: StructuralKey;
  readonly expected?: string;
  readonly actual?: string;

  constructor(
    code: StructuralIrErrorCode,
    path: string,
    message: string,
    details: ErrorDetails = {},
  ) {
    super(`${path || "/"}: ${message}`);
    this.name = "StructuralIrError";
    this.code = code;
    this.path = path;
    if (details.identity !== undefined) this.identity = details.identity;
    if (details.version !== undefined) this.version = details.version;
    if (details.kind !== undefined) this.kind = details.kind;
    if (details.owner !== undefined) this.owner = details.owner;
    if (details.expected !== undefined) this.expected = details.expected;
    if (details.actual !== undefined) this.actual = details.actual;
  }
}

export interface ErrorDetails {
  identity?: string;
  version?: string;
  kind?: string;
  owner?: StructuralKey;
  expected?: string;
  actual?: string;
}

export interface PendingEdge {
  readonly sourceOwner: StructuralKey;
  readonly target: StructuralKey;
  readonly expectedKind: StructuralKind;
  readonly declaredKind?: StructuralKind;
  readonly path: string;
  readonly kindPath?: string;
  readonly visibility?: StructuralVisibility;
  readonly visibilityPath?: string;
}

export interface StructuralIrShape {
  readonly descriptorFormat: DescriptorFormat;
  readonly modules: readonly StructuralModule[];
  readonly objectTypes: readonly StructuralObjectType[];
  readonly values: readonly StructuralValue[];
  readonly interfaces: readonly StructuralInterface[];
  readonly compositions: readonly StructuralComposition[];
}

export interface DefinitionEntry {
  readonly definition: StructuralDefinition;
  readonly path: string;
}

export const STRUCTURAL_KINDS: readonly StructuralKind[] = [
  "ObjectType",
  "Value",
  "Interface",
  "Composition",
];
export const SCALAR_NAMES: readonly StructuralScalarName[] = ["bool", "bytes", "float", "int", "str"];
export const MAX_INLINE_VALUE_DEPTH = 128;
export const EXTENSION_KEY = /^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+\/[0-9]+$/;

export function fail(
  code: StructuralIrErrorCode,
  path: string,
  message: string,
  details: ErrorDetails = {},
): never {
  throw new StructuralIrError(code, path, message, details);
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function isStructuralKind(value: string): value is StructuralKind {
  return STRUCTURAL_KINDS.some((kind) => kind === value);
}

export function isScalarName(value: string): value is StructuralScalarName {
  return SCALAR_NAMES.some((name) => name === value);
}

export function pointer(path: string, part: string | number): string {
  return `${path}/${String(part).replace(/~/g, "~0").replace(/\//g, "~1")}`;
}

export function hasOwn(record: Record<string, unknown>, property: string): boolean {
  return Object.hasOwn(record, property);
}

export function object(
  value: unknown,
  path: string,
  required: readonly string[],
  optional: readonly string[] = [],
  details: ErrorDetails = {},
): Record<string, unknown> {
  if (!isRecord(value)) {
    return fail("invalid_document", path, "expected an object", {
      ...details,
      expected: "object",
      actual: value === null ? "null" : Array.isArray(value) ? "array" : typeof value,
    });
  }
  const allowed = new Set([...required, ...optional]);
  for (const property of Object.keys(value)) {
    if (!allowed.has(property)) {
      fail("invalid_document", pointer(path, property), "unknown core property", {
        ...details,
        expected: [...allowed].join(", "),
        actual: "string",
      });
    }
  }
  for (const property of required) {
    if (!hasOwn(value, property)) {
      fail("invalid_document", pointer(path, property), `required property '${property}' is missing`, {
        ...details,
        expected: property,
        actual: "missing",
      });
    }
  }
  return value;
}

export function array(value: unknown, path: string, details: ErrorDetails = {}): readonly unknown[] {
  if (!Array.isArray(value)) {
    return fail("invalid_document", path, "expected an array", {
      ...details,
      expected: "array",
      actual: value === null ? "null" : typeof value,
    });
  }
  return value;
}

export function text(value: unknown, path: string, details: ErrorDetails = {}): string {
  if (typeof value !== "string" || value.trim().length === 0) {
    return fail("invalid_document", path, "expected a non-empty, non-whitespace string", {
      ...details,
      expected: "non-empty, non-whitespace string",
      actual: value === null ? "null" : Array.isArray(value) ? "array" : typeof value,
    });
  }
  return value;
}

export function optionalText(
  record: Record<string, unknown>,
  property: string,
  path: string,
  details: ErrorDetails = {},
): string | undefined {
  if (!hasOwn(record, property)) return undefined;
  return text(record[property], pointer(path, property), details);
}

export function boolean(value: unknown, path: string, details: ErrorDetails = {}): boolean {
  if (typeof value !== "boolean") {
    return fail("invalid_document", path, "expected a boolean", {
      ...details,
      expected: "boolean",
      actual: value === null ? "null" : typeof value,
    });
  }
  return value;
}

export function optionalBoolean(
  record: Record<string, unknown>,
  property: string,
  path: string,
  details: ErrorDetails = {},
): boolean | undefined {
  if (!hasOwn(record, property)) return undefined;
  return boolean(record[property], pointer(path, property), details);
}

export function key(identity: string, version: string): StructuralKey {
  return Object.freeze({ identity, version });
}

export function keyOf(value: StructuralKey): string {
  return JSON.stringify([value.identity, value.version]);
}

export function referenceOf(value: StructuralReference): string {
  return JSON.stringify([value.kind, value.identity, value.version]);
}

export function sameOwner(left: StructuralKey, right: StructuralKey): boolean {
  return left.identity === right.identity && left.version === right.version;
}

export function parseKey(value: unknown, path: string, details: ErrorDetails = {}): StructuralKey {
  const record = object(value, path, ["identity", "version"], [], details);
  return key(
    text(record.identity, pointer(path, "identity"), details),
    text(record.version, pointer(path, "version"), details),
  );
}

export function parseReference(
  value: unknown,
  path: string,
  details: ErrorDetails = {},
): StructuralReference {
  const record = object(value, path, ["kind", "identity", "version"], [], details);
  const kind = text(record.kind, pointer(path, "kind"), details);
  if (!isStructuralKind(kind)) {
    return fail("unsupported_fact", pointer(path, "kind"), "unknown structural kind", {
      ...details,
      expected: STRUCTURAL_KINDS.join(" or "),
      actual: "string",
    });
  }
  return Object.freeze({
    kind,
    identity: text(record.identity, pointer(path, "identity"), details),
    version: text(record.version, pointer(path, "version"), details),
  });
}
