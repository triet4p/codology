import {
  decodeCollection,
  decodeLink,
  encodeCollection,
  encodeLink,
  type CodecDispatch,
} from "./structural-codec-containers.js";
import { decodeScalar, encodeScalar } from "./structural-codec-scalars.js";
import {
  codecFail,
  jsonType,
  MISSING,
  nativeTypeName,
  NULL,
  pointer,
  present,
  WIRE_FORMAT,
  type CodecDefinition,
  type CodecEnumDescriptor,
  type CodecField,
  type CodecFieldType,
  type CodecKeyShape,
  type NativeRecord,
  type NativeValue,
  type WireEnvelope,
  type WireValue,
} from "./structural-codec-types.js";
import { scanJsonSource, wellFormedUnicode } from "./structural-parser.js";
import {
  StructuralIrError,
  isRecord,
  type StructuralInterface,
  type StructuralKey,
  type StructuralObjectType,
  type StructuralValue,
} from "./structural-types.js";
import type { StructuralIrDocument } from "./structural.js";

type CodecStructuralDefinition = StructuralObjectType | StructuralValue | StructuralInterface;

const ENVELOPE_KEYS: readonly string[] = ["wireFormat", "identity", "version", "fields"];

export function decodePayloadText(input: string, definition: CodecDefinition): NativeRecord {
  try {
    scanJsonSource(input);
  } catch (error) {
    if (error instanceof StructuralIrError && error.message.endsWith("duplicate JSON object property")) {
      codecFail("duplicate_json_member", error.path, "duplicate JSON object member is rejected", "unique member name", "string");
    }
    codecFail("invalid_json", error instanceof StructuralIrError ? error.path : "", "payload is not valid JSON", "JSON text", "string");
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(input);
  } catch {
    codecFail("invalid_json", "", "payload is not valid JSON", "JSON text", "string");
  }
  return decodePayload(parsed, definition);
}

export function decodePayload(wire: unknown, definition: CodecDefinition): NativeRecord {
  if (!isRecord(wire)) {
    codecFail("invalid_value", "", "payload must be a JSON object", "object", jsonType(wire));
  }
  checkMemberUndefined(wire, "");
  checkUnknown(wire, ENVELOPE_KEYS, "");
  checkEnvelopeMember(wire, "wireFormat", WIRE_FORMAT, "unsupported_wire_format", "exact structural wire format");
  checkEnvelopeMember(wire, "identity", definition.identity, "wrong_definition", "declared identity");
  checkEnvelopeMember(wire, "version", definition.version, "wrong_definition", "declared version");
  const fields = Object.hasOwn(wire, "fields") ? wire["fields"] : undefined;
  if (!isRecord(fields)) {
    codecFail("invalid_value", "/fields", "fields must be a JSON object", "object", jsonType(fields));
  }
  return decodeRecord(fields, definition.fields, "/fields");
}

export function encodePayload(record: unknown, definition: CodecDefinition): WireEnvelope {
  if (!isRecord(record)) {
    codecFail("invalid_value", "", "payload must be a native object", "object", jsonType(record));
  }
  checkMemberUndefined(record, "");
  checkUnknown(record, ENVELOPE_KEYS, "");
  checkEnvelopeMember(record, "wireFormat", WIRE_FORMAT, "unsupported_wire_format", "exact structural wire format");
  checkEnvelopeMember(record, "identity", definition.identity, "wrong_definition", "declared identity");
  checkEnvelopeMember(record, "version", definition.version, "wrong_definition", "declared version");
  const fields = Object.hasOwn(record, "fields") ? record["fields"] : undefined;
  if (!isRecord(fields)) {
    codecFail("invalid_value", "/fields", "fields must be a native object", "object", jsonType(fields));
  }
  return {
    wireFormat: WIRE_FORMAT,
    identity: definition.identity,
    version: definition.version,
    fields: encodeRecord(fields, definition.fields, "/fields"),
  };
}

export function encodeFields(fields: unknown, definition: CodecDefinition): WireValue {
  if (!isRecord(fields)) {
    codecFail("invalid_value", "/fields", "fields must be a native object", "object", jsonType(fields));
  }
  return encodeRecord(fields, definition.fields, "/fields");
}

const dispatch: CodecDispatch = {
  decodeType: decodeFieldType,
  encodeType: encodeFieldType,
};

function checkEnvelopeMember(
  wire: Record<string, unknown>,
  name: string,
  expected: string,
  code: "unsupported_wire_format" | "wrong_definition",
  domain: string,
): void {
  if (!Object.hasOwn(wire, name) || wire[name] !== expected) {
    const actual = Object.hasOwn(wire, name) ? jsonType(wire[name]) : "missing";
    codecFail(code, pointer("", name), "envelope member does not match the exact definition", domain, actual);
  }
}

function checkUnknown(wire: Record<string, unknown>, declared: readonly string[], path: string): void {
  for (const key of Object.keys(wire).sort()) {
    if (!declared.includes(key)) {
      codecFail("unknown_field", pointer(path, key), "undeclared property is rejected under the strict unknown-field policy", "declared property", "string");
    }
  }
}

function checkMemberUndefined(wire: Record<string, unknown>, path: string): void {
  for (const key of Object.keys(wire).sort()) {
    if (wire[key] === undefined) {
      codecFail("undefined_not_json", pointer(path, key), "undefined is not a JSON value", "JSON value", "undefined");
    }
  }
}

function checkPresence(field: CodecField, path: string): { readonly required: boolean; readonly nullable: boolean } {
  if (typeof field.required !== "boolean" || typeof field.nullable !== "boolean") {
    codecFail("unsupported_descriptor", path, "required and nullable facts must be declared explicitly", "explicit required and nullable booleans", "missing");
  }
  return { required: field.required, nullable: field.nullable };
}

function decodeRecord(
  wire: Record<string, unknown>,
  fields: readonly CodecField[],
  path: string,
): NativeRecord {
  checkUnknown(wire, fields.map((item) => item.name), path);
  checkMemberUndefined(wire, path);
  const result: NativeRecord = Object.create(null) as NativeRecord;
  for (const field of fields) {
    const fieldPath = pointer(path, field.name);
    const { required, nullable } = checkPresence(field, fieldPath);
    if (!Object.hasOwn(wire, field.name)) {
      if (required) {
        codecFail("missing_required", fieldPath, "required field is absent", "present value", "missing");
      }
      result[field.name] = MISSING;
      continue;
    }
    const value = wire[field.name];
    if (value === undefined) {
      codecFail("undefined_not_json", fieldPath, "undefined is not a JSON value", "JSON value", "undefined");
    }
    if (value === null) {
      if (!nullable) {
        codecFail("null_not_allowed", fieldPath, "field is not nullable", "non-null value", "null");
      }
      result[field.name] = NULL;
    } else {
      result[field.name] = present(decodeFieldType(field.type, value, fieldPath));
    }
  }
  return result;
}

function encodeRecord(
  record: Record<string, unknown>,
  fields: readonly CodecField[],
  path: string,
): { readonly [key: string]: WireValue } {
  checkUnknown(record, fields.map((item) => item.name), path);
  checkMemberUndefined(record, path);
  const result: Record<string, WireValue> = Object.create(null) as Record<string, WireValue>;
  for (const field of fields) {
    const fieldPath = pointer(path, field.name);
    const { required, nullable } = checkPresence(field, fieldPath);
    if (!Object.hasOwn(record, field.name)) {
      if (required) {
        codecFail("missing_required", fieldPath, "required field is absent", "present value", "missing");
      }
      continue;
    }
    const state = record[field.name];
    if (isMissingState(state)) {
      if (required) {
        codecFail("missing_required", fieldPath, "required field is absent", "present value", "missing");
      }
      continue;
    }
    if (isNullState(state)) {
      if (!nullable) {
        codecFail("null_not_allowed", fieldPath, "field is not nullable", "non-null value", "null");
      }
      result[field.name] = null;
      continue;
    }
    if (!isValueState(state)) {
      codecFail("invalid_value", fieldPath, "field state must be missing, null, or a native value", "three-state field value", nativeTypeName(state));
    }
    result[field.name] = encodeFieldType(field.type, state.value, fieldPath);
  }
  return result;
}

function isMissingState(value: unknown): boolean {
  return value === MISSING || (isRecord(value) && value["kind"] === "missing");
}

function isNullState(value: unknown): boolean {
  return value === NULL || (isRecord(value) && value["kind"] === "null");
}

function isValueState(value: unknown): value is { readonly kind: "value"; readonly value: unknown } {
  return isRecord(value) && value["kind"] === "value" && Object.hasOwn(value, "value");
}

function decodeFieldType(type: CodecFieldType, wire: unknown, path: string): NativeValue {
  switch (type.kind) {
    case "scalar":
      return decodeScalar(type, wire, path);
    case "enum":
      return decodeEnum(type, wire, path);
    case "value":
      if (!isRecord(wire)) {
        codecFail("invalid_value", path, "nested Value must be a JSON object", "object", jsonType(wire));
      }
      return decodeRecord(wire, type.fields, path);
    case "collection":
      return decodeCollection(dispatch, type, wire, path);
    case "link":
      return decodeLink(dispatch, type, wire, path);
  }
}

function encodeFieldType(type: CodecFieldType, native: unknown, path: string): WireValue {
  switch (type.kind) {
    case "scalar":
      return encodeScalar(type, native, path);
    case "enum":
      return encodeEnum(type, native, path);
    case "value":
      if (!isRecord(native)) {
        codecFail("invalid_value", path, "nested Value must be a native object", "object", nativeTypeName(native));
      }
      return encodeRecord(native, type.fields, path);
    case "collection":
      return encodeCollection(dispatch, type, native, path);
    case "link":
      return encodeLink(dispatch, type, native, path);
  }
}

function checkEnumPolicy(descriptor: CodecEnumDescriptor, path: string): { readonly open: boolean; readonly members: readonly string[] } {
  if (typeof descriptor.open !== "boolean" || descriptor.members === undefined) {
    codecFail("unsupported_descriptor", path, "enum open/closed policy and member list are required", "explicit open boolean and member list", "missing");
  }
  return { open: descriptor.open, members: descriptor.members };
}

function decodeEnum(descriptor: CodecEnumDescriptor, wire: unknown, path: string): string {
  const { open, members } = checkEnumPolicy(descriptor, path);
  if (typeof wire !== "string") {
    codecFail("invalid_value", path, "enum wire value must be a string", "string member", jsonType(wire));
  }
  if (!wellFormedUnicode(wire)) {
    codecFail("invalid_value", path, "enum member contains invalid Unicode", "well-formed Unicode string", "string");
  }
  if (!open && !members.includes(wire)) {
    codecFail("closed_enum_unknown_member", path, "closed enum does not declare this member", "declared enum member", "string");
  }
  return wire;
}

function encodeEnum(descriptor: CodecEnumDescriptor, native: unknown, path: string): string {
  const { open, members } = checkEnumPolicy(descriptor, path);
  if (typeof native !== "string") {
    codecFail("invalid_value", path, "enum native value must be a string member", "string member", nativeTypeName(native));
  }
  if (!wellFormedUnicode(native)) {
    codecFail("invalid_value", path, "enum member contains invalid Unicode", "well-formed Unicode string", "string");
  }
  if (!open && !members.includes(native)) {
    codecFail("closed_enum_unknown_member", path, "closed enum does not declare this member", "declared enum member", "string");
  }
  return native;
}

/** Project a validated structural IR definition into an exact codec descriptor. */
export function codecDefinitionFromStructural(
  definition: CodecStructuralDefinition,
  document?: StructuralIrDocument,
  keyShapes: ReadonlyMap<StructuralKey, CodecKeyShape> = new Map(),
): CodecDefinition {
  const fields: CodecField[] = definition.fields.map((field) => ({
    name: field.name,
    required: field.required,
    nullable: field.nullable,
    type: projectFieldType(field.type, pointer("/fields", field.name), document),
  }));
  if (definition.kind === "ObjectType") {
    for (const link of definition.links) {
      const path = pointer("/links", link.name);
      if (link.cardinality !== "one" && link.cardinality !== "many") {
        codecFail("unsupported_descriptor", path, "Link cardinality is unsupported", "one or many", "string");
      }
      fields.push({
        name: link.name,
        required: link.required,
        nullable: false,
        type: {
          kind: "link",
          cardinality: link.cardinality,
          target: link.target,
          keyShape: keyShapes.get(link.target),
        },
      });
    }
  }
  return { identity: definition.identity, version: definition.version, fields };
}

function projectFieldType(
  type: CodecStructuralDefinition["fields"][number]["type"],
  path: string,
  document?: StructuralIrDocument,
): CodecFieldType {
  if (type.kind === "enum") {
    return { kind: "enum", open: type.open, members: type.members };
  }
  if (type.kind === "scalar") {
    if (type.name === "bytes" || type.name === "float" || type.name === "int") {
      codecFail("unsupported_descriptor", path, "scalar has no exact payload grammar", "supported scalar", "string");
    }
    return {
      kind: "scalar",
      name: type.name,
      precision: "precision" in type ? type.precision : undefined,
      scale: "scale" in type ? type.scale : undefined,
      currency: "currency" in type ? type.currency : undefined,
      minorUnitScale: "minorUnitScale" in type ? type.minorUnitScale : undefined,
    };
  }
  if (type.kind === "inlineValue") {
    return {
      kind: "value",
      fields: type.fields.map((field) => ({
        name: field.name,
        required: field.required,
        nullable: field.nullable,
        type: projectFieldType(field.type, pointer(path, field.name), document),
      })),
    };
  }
  const target = document?.value(type.target.identity, type.target.version);
  if (target === undefined) {
    codecFail("unsupported_descriptor", path, "Value target is not resolved by the document", "resolved Value", "missing");
  }
  return {
    kind: "value",
    fields: target.fields.map((field) => ({
      name: field.name,
      required: field.required,
      nullable: field.nullable,
      type: projectFieldType(field.type, pointer(path, field.name), document),
    })),
  };
}
