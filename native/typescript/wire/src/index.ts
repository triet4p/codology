import type { IrDocument } from "@codology/minimal-ir";

export const WIRE_FORMAT = "codology.wire.seed/1";

const I64_MIN = -(1n << 63n);
const I64_MAX = (1n << 63n) - 1n;
const INT64 = /^-?(?:0|[1-9][0-9]*)$/;

export type WireErrorCode =
  | "UnsupportedWireFormat"
  | "UnknownDefinition"
  | "UnknownField"
  | "MissingRequired"
  | "NullNotAllowed"
  | "BadInt64Value"
  | "WrongValueType"
  | "RefMismatch"
  | "BadRefKey"
  | "UnsupportedLogicalType";

export class WireSeedError extends Error {
  constructor(
    readonly code: WireErrorCode,
    readonly path: string,
    message: string,
  ) {
    super(`wire seed path ${JSON.stringify(path)}: ${message}`);
    this.name = code;
  }
}

export class UnsupportedWireFormat extends WireSeedError {
  constructor(path: string, message: string) {
    super("UnsupportedWireFormat", path, message);
  }
}
export class UnknownDefinition extends WireSeedError {
  constructor(path: string, message: string) {
    super("UnknownDefinition", path, message);
  }
}
export class UnknownField extends WireSeedError {
  constructor(path: string, message: string) {
    super("UnknownField", path, message);
  }
}
export class MissingRequired extends WireSeedError {
  constructor(path: string, message: string) {
    super("MissingRequired", path, message);
  }
}
export class NullNotAllowed extends WireSeedError {
  constructor(path: string, message: string) {
    super("NullNotAllowed", path, message);
  }
}
export class BadInt64Value extends WireSeedError {
  constructor(path: string, message: string) {
    super("BadInt64Value", path, message);
  }
}
export class WrongValueType extends WireSeedError {
  constructor(path: string, message: string) {
    super("WrongValueType", path, message);
  }
}
export class RefMismatch extends WireSeedError {
  constructor(path: string, message: string) {
    super("RefMismatch", path, message);
  }
}
export class BadRefKey extends WireSeedError {
  constructor(path: string, message: string) {
    super("BadRefKey", path, message);
  }
}
export class UnsupportedLogicalType extends WireSeedError {
  constructor(path: string, message: string) {
    super("UnsupportedLogicalType", path, message);
  }
}

export type SeedScalar = string | bigint | boolean | null;
export type SeedValue = SeedScalar | SeedRef;

export interface SeedRef {
  kind: string;
  identity: string;
  version: string;
  key: Record<string, SeedScalar>;
}

export interface SeedInstance {
  identity: string;
  version: string;
  values: Record<string, SeedValue>;
}

interface DefinitionRef {
  identity: string;
  version: string;
}

interface LinkTarget extends DefinitionRef {
  kind: string;
}

interface FieldDefinition {
  name: string;
  logicalType?: string;
  required?: boolean;
  nullable?: boolean;
}

interface LinkDefinition {
  name: string;
  required?: boolean;
  target?: LinkTarget;
}

interface ObjectTypeDefinition extends DefinitionRef {
  kind: string;
  fields?: FieldDefinition[];
  links?: LinkDefinition[];
}

interface IrShape {
  objectTypes?: ObjectTypeDefinition[];
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function objectType(
  ir: IrDocument,
  identity: unknown,
  version: unknown,
  path: string,
): ObjectTypeDefinition {
  const definitions = (ir as unknown as IrShape).objectTypes;
  if (Array.isArray(definitions)) {
    for (const definition of definitions) {
      if (
        isRecord(definition) &&
        definition.kind === "ObjectType" &&
        definition.identity === identity &&
        definition.version === version
      ) {
        return definition as unknown as ObjectTypeDefinition;
      }
    }
  }
  throw new UnknownDefinition(
    path,
    `unknown object type ${JSON.stringify(identity)}@${JSON.stringify(version)}`,
  );
}

function namedEntries<T extends { name: string }>(
  definition: object,
  member: "fields" | "links",
  path: string,
): Map<string, T> {
  const candidate = (definition as Record<string, unknown>)[member];
  const raw = candidate === undefined ? [] : candidate;
  if (!Array.isArray(raw)) {
    throw new UnknownDefinition(path, `IR ${member} must be a list`);
  }

  const entries = new Map<string, T>();
  for (const [index, entry] of raw.entries()) {
    const entryPath = `${path}[${index}]`;
    if (!isRecord(entry) || typeof entry.name !== "string") {
      throw new UnknownDefinition(entryPath, "IR entry must have a string name");
    }
    if (entries.has(entry.name)) {
      throw new UnknownDefinition(`${path}.${entry.name}`, "duplicate IR entry name");
    }
    entries.set(entry.name, entry as unknown as T);
  }
  return entries;
}

function required(definition: { required?: unknown }, path: string): boolean {
  const value = definition.required === undefined ? true : definition.required;
  if (typeof value !== "boolean") {
    throw new UnknownDefinition(path, "IR required marker must be a boolean");
  }
  return value;
}

function nullable(definition: { nullable?: unknown }, path: string): boolean {
  const value = definition.nullable === undefined ? false : definition.nullable;
  if (typeof value !== "boolean") {
    throw new UnknownDefinition(path, "IR nullable marker must be a boolean");
  }
  return value;
}

function logicalType(definition: FieldDefinition, path: string): "int" | "str" | "bool" {
  const value: unknown = definition.logicalType;
  if (value !== "int" && value !== "str" && value !== "bool") {
    throw new UnsupportedLogicalType(path, `IR logical type ${JSON.stringify(value)} is unsupported`);
  }
  return value;
}

function decodeScalar(definition: FieldDefinition, value: unknown, path: string): SeedScalar {
  const type = logicalType(definition, path);
  if (value === null) {
    if (nullable(definition, path)) return null;
    throw new NullNotAllowed(path, "null is not allowed");
  }

  if (type === "int") {
    if (typeof value !== "string") {
      throw new BadInt64Value(path, "wire INTEGER must be a canonical decimal string");
    }
    const match = INT64.exec(value);
    if (match === null || match[0] !== value || value === "-0") {
      throw new BadInt64Value(path, "wire INTEGER must be a canonical decimal string");
    }
    const integer = BigInt(value);
    if (integer < I64_MIN || integer > I64_MAX) {
      throw new BadInt64Value(path, "wire INTEGER is outside the signed 64-bit range");
    }
    return integer;
  }
  if (type === "str") {
    if (typeof value !== "string") {
      throw new WrongValueType(path, "wire TEXT values must be JSON strings");
    }
    return value;
  }
  if (typeof value !== "boolean") {
    throw new WrongValueType(path, "wire BOOLEAN values must be JSON booleans");
  }
  return value;
}

function encodeScalar(definition: FieldDefinition, value: unknown, path: string): string | boolean | null {
  const type = logicalType(definition, path);
  if (value === null) {
    if (nullable(definition, path)) return null;
    throw new NullNotAllowed(path, "null is not allowed");
  }

  if (type === "int") {
    if (typeof value !== "bigint") {
      throw new WrongValueType(path, "INTEGER values must be exact bigint values");
    }
    if (value < I64_MIN || value > I64_MAX) {
      throw new BadInt64Value(path, "integer is outside the signed 64-bit range");
    }
    return value.toString(10);
  }
  if (type === "str") {
    if (typeof value !== "string") {
      throw new WrongValueType(path, "TEXT values must be exact string values");
    }
    return value;
  }
  if (typeof value !== "boolean") {
    throw new WrongValueType(path, "BOOLEAN values must be exact boolean values");
  }
  return value;
}

function linkTarget(link: LinkDefinition, path: string): LinkTarget {
  const target: unknown = link.target;
  if (
    !isRecord(target) ||
    typeof target.kind !== "string" ||
    typeof target.identity !== "string" ||
    typeof target.version !== "string"
  ) {
    throw new UnknownDefinition(path, "IR link target must declare kind, identity, and version");
  }
  return target as unknown as LinkTarget;
}

function validateNames(
  values: Record<string, unknown>,
  fields: Map<string, FieldDefinition>,
  links: Map<string, LinkDefinition>,
  path: string,
): void {
  for (const name of Object.keys(values)) {
    if (!fields.has(name) && !links.has(name)) {
      throw new UnknownField(`${path}.${name}`, "unknown field or link");
    }
  }
}

function validateRequired(
  values: Record<string, unknown>,
  definitions: Iterable<[string, { required?: unknown }]>,
  path: string,
): void {
  for (const [name, definition] of definitions) {
    if (required(definition, `${path}.${name}`) && !Object.hasOwn(values, name)) {
      throw new MissingRequired(`${path}.${name}`, "required value is absent");
    }
  }
}

function decodeRef(
  ir: IrDocument,
  link: LinkDefinition,
  value: unknown,
  path: string,
): SeedRef {
  if (!isRecord(value)) {
    throw new BadRefKey(path, "wire reference must be an object");
  }
  const expectedKeys = ["identity", "key", "kind", "version"];
  const actualKeys = Object.keys(value).sort();
  if (
    actualKeys.length !== expectedKeys.length ||
    actualKeys.some((key, index) => key !== expectedKeys[index])
  ) {
    throw new BadRefKey(path, "wire reference must have exactly kind, identity, version, and key");
  }

  const expected = linkTarget(link, path);
  if (value.kind !== expected.kind || value.identity !== expected.identity || value.version !== expected.version) {
    throw new RefMismatch(
      path,
      `reference target ${JSON.stringify([value.kind, value.identity, value.version])} does not match ${JSON.stringify([expected.kind, expected.identity, expected.version])}`,
    );
  }

  const target = objectType(ir, expected.identity, expected.version, `${path}.target`);
  const rawKey = value.key;
  if (!isRecord(rawKey)) {
    throw new BadRefKey(`${path}.key`, "wire reference key must be an object");
  }
  const fields = namedEntries<FieldDefinition>(target, "fields", `${path}.target.fields`);
  validateKeyNames(rawKey, fields, `${path}.key`);
  const key = Object.fromEntries(
    Object.keys(rawKey)
      .sort()
      .map((name) => [name, decodeScalar(fields.get(name)!, rawKey[name], `${path}.key.${name}`)]),
  ) as Record<string, SeedScalar>;
  return { kind: expected.kind, identity: expected.identity, version: expected.version, key };
}

function validateKeyNames(
  key: Record<string, unknown>,
  fields: Map<string, FieldDefinition>,
  path: string,
): void {
  for (const name of Object.keys(key)) {
    if (!fields.has(name)) {
      throw new BadRefKey(`${path}.${name}`, "reference key name is not a target field");
    }
  }
  for (const [name, definition] of fields) {
    if (required(definition, `${path}.${name}`) && !Object.hasOwn(key, name)) {
      throw new BadRefKey(`${path}.${name}`, "required target field is absent from reference key");
    }
  }
}

function encodeRef(ir: IrDocument, link: LinkDefinition, value: unknown, path: string): object {
  if (!isRecord(value)) {
    throw new WrongValueType(path, "link values must be SeedRef objects");
  }
  const expected = linkTarget(link, path);
  if (value.kind !== expected.kind || value.identity !== expected.identity || value.version !== expected.version) {
    throw new RefMismatch(
      path,
      `reference target ${JSON.stringify([value.kind, value.identity, value.version])} does not match ${JSON.stringify([expected.kind, expected.identity, expected.version])}`,
    );
  }

  const target = objectType(ir, expected.identity, expected.version, `${path}.target`);
  const rawKey = value.key;
  if (!isRecord(rawKey)) {
    throw new BadRefKey(`${path}.key`, "reference key must be an object");
  }
  const fields = namedEntries<FieldDefinition>(target, "fields", `${path}.target.fields`);
  validateKeyNames(rawKey, fields, `${path}.key`);
  const key = Object.fromEntries(
    Object.keys(rawKey)
      .sort()
      .map((name) => [name, encodeScalar(fields.get(name)!, rawKey[name], `${path}.${name}`)]),
  );
  return { kind: expected.kind, identity: expected.identity, version: expected.version, key };
}

function decodePayload(ir: IrDocument, payload: unknown): SeedInstance {
  if (!isRecord(payload)) {
    throw new WrongValueType("payload", "payload must be an object");
  }
  const allowed = new Set(["wireFormat", "identity", "version", "fields"]);
  for (const name of Object.keys(payload)) {
    if (!allowed.has(name)) {
      throw new UnknownField(`payload.${name}`, "unknown payload member");
    }
  }
  for (const name of allowed) {
    if (!Object.hasOwn(payload, name)) {
      throw new MissingRequired(`payload.${name}`, "required payload member is absent");
    }
  }
  if (typeof payload.wireFormat !== "string" || payload.wireFormat !== WIRE_FORMAT) {
    throw new UnsupportedWireFormat("wireFormat", "unsupported wire format");
  }
  if (typeof payload.identity !== "string" || typeof payload.version !== "string") {
    throw new UnknownDefinition("payload.identity/version", "definition identity and version must be strings");
  }

  const definition = objectType(ir, payload.identity, payload.version, "payload.identity/version");
  const rawFields = payload.fields;
  if (!isRecord(rawFields)) {
    throw new WrongValueType("fields", "payload fields must be an object");
  }
  const fields = namedEntries<FieldDefinition>(definition, "fields", `${payload.identity}@${payload.version}.fields`);
  const links = namedEntries<LinkDefinition>(definition, "links", `${payload.identity}@${payload.version}.links`);
  validateNames(rawFields, fields, links, "fields");
  validateRequired(rawFields, fields, "fields");
  validateRequired(rawFields, links, "fields");

  const values = Object.fromEntries(
    Object.keys(rawFields)
      .sort()
      .map((name) => {
        const path = `fields.${name}`;
        const value = rawFields[name];
        const field = fields.get(name);
        return [name, field ? decodeScalar(field, value, path) : decodeRef(ir, links.get(name)!, value, path)];
      }),
  ) as Record<string, SeedValue>;
  return { identity: payload.identity, version: payload.version, values };
}

/** Decode and validate one wire JSON payload against the supplied minimal IR. */
export function decode(payloadText: string, ir: IrDocument): SeedInstance {
  let payload: unknown;
  try {
    payload = JSON.parse(payloadText) as unknown;
  } catch {
    throw new WrongValueType("payload", "payload is not valid JSON");
  }
  return decodePayload(ir, payload);
}

/** Encode a validated native instance as deterministic compact wire JSON. */
export function encode(instance: SeedInstance, ir: IrDocument): string {
  if (!isRecord(instance) || typeof instance.identity !== "string" || typeof instance.version !== "string") {
    throw new UnknownDefinition("instance.identity/version", "definition identity and version must be strings");
  }
  const definition = objectType(ir, instance.identity, instance.version, "instance.identity/version");
  if (!isRecord(instance.values)) {
    throw new WrongValueType("values", "instance values must be an object");
  }
  const fields = namedEntries<FieldDefinition>(definition, "fields", `${instance.identity}@${instance.version}.fields`);
  const links = namedEntries<LinkDefinition>(definition, "links", `${instance.identity}@${instance.version}.links`);
  validateNames(instance.values, fields, links, "values");
  validateRequired(instance.values, fields, "values");
  validateRequired(instance.values, links, "values");

  const wireFields = Object.fromEntries(
    Object.keys(instance.values)
      .sort()
      .map((name) => {
        const path = `fields.${name}`;
        const value: unknown = instance.values[name];
        const field = fields.get(name);
        return [name, field ? encodeScalar(field, value, path) : encodeRef(ir, links.get(name)!, value, path)];
      }),
  );
  return JSON.stringify({ wireFormat: WIRE_FORMAT, identity: instance.identity, version: instance.version, fields: wireFields });
}
