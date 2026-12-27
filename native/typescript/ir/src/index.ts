export const IR_FORMAT = "codology.ir.minimal/1" as const;

export type IrErrorCode =
  | "PARSE_ERROR"
  | "WRONG_FORMAT"
  | "MISSING_FACT"
  | "UNKNOWN_DEFINITION"
  | "DUPLICATE_IDENTITY"
  | "NOT_EXPORTED"
  | "WRONG_KIND"
  | "UNSUPPORTED_FACT"
  | "TARGET_MISMATCH"
  | "NON_CANONICAL_VALUE";

export class IrError extends Error {
  readonly code: IrErrorCode;
  readonly path: string;
  readonly expected?: string;
  readonly actual?: string;

  constructor(
    code: IrErrorCode,
    path: string,
    message: string,
    details: { expected?: string; actual?: string } = {},
  ) {
    super(`${path}: ${message}`);
    this.name = "IrError";
    this.code = code;
    this.path = path;
    if (details.expected !== undefined) this.expected = details.expected;
    if (details.actual !== undefined) this.actual = details.actual;
  }
}

export interface DefinitionReference {
  readonly identity: string;
  readonly version: string;
}

export interface Owner extends DefinitionReference {}

export interface FieldFact {
  readonly name: string;
  readonly logicalType: string;
  readonly required?: boolean;
  readonly nullable?: boolean;
  readonly unit?: string;
}

export interface LinkTarget extends DefinitionReference {
  readonly kind: string;
}

export interface Link {
  readonly name: string;
  readonly cardinality: string;
  readonly required: boolean;
  readonly navigable: boolean;
  readonly visibility: string;
  readonly target: LinkTarget;
}

export interface ExportFact extends DefinitionReference {
  readonly kind: string;
}

export interface Module {
  readonly identity: string;
  readonly version: string;
  readonly exports: readonly ExportFact[];
}

export interface ObjectType {
  readonly kind: "ObjectType";
  readonly identity: string;
  readonly version: string;
  readonly owner: Owner;
  readonly exported: boolean;
  readonly fields: readonly FieldFact[];
  readonly links: readonly Link[];
  readonly implements: readonly DefinitionReference[];
}

export interface Interface {
  readonly kind: "Interface";
  readonly identity: string;
  readonly version: string;
  readonly owner: Owner;
  readonly exported: boolean;
  readonly fieldSpecs: readonly FieldFact[];
}

export interface Composition {
  readonly kind: "Composition";
  readonly identity: string;
  readonly version: string;
  readonly owner: Owner;
  readonly exported: boolean;
  readonly contract: DefinitionReference;
  readonly members: readonly DefinitionReference[];
}

export interface IrDocumentShape {
  readonly irFormat: typeof IR_FORMAT;
  readonly modules: readonly Module[];
  readonly objectTypes: readonly ObjectType[];
  readonly interfaces: readonly Interface[];
  readonly compositions: readonly Composition[];
}

type RecordValue = Record<string, unknown>;
type Definition = ObjectType | Interface | Composition;
type DefinitionKind = Definition["kind"];

const DEFINITION_KINDS: readonly DefinitionKind[] = ["ObjectType", "Interface", "Composition"];
const LINK_KINDS: readonly DefinitionKind[] = ["ObjectType"];

function fail(
  code: IrErrorCode,
  path: string,
  message: string,
  details: { expected?: string; actual?: string } = {},
): never {
  throw new IrError(code, path, message, details);
}

function asRecord(value: unknown, path: string): RecordValue {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return fail("MISSING_FACT", path, "expected an object");
  }
  return value as RecordValue;
}

function requiredString(record: RecordValue, key: string, parentPath: string): string {
  const path = `${parentPath}.${key}`;
  const value = record[key];
  if (typeof value !== "string" || value.length === 0) {
    return fail("MISSING_FACT", path, `required non-empty string fact '${key}' is missing`);
  }
  return value;
}

function requiredBoolean(record: RecordValue, key: string, parentPath: string): boolean {
  const path = `${parentPath}.${key}`;
  const value = record[key];
  if (typeof value !== "boolean") {
    return fail("MISSING_FACT", path, `required boolean fact '${key}' is missing`);
  }
  return value;
}

function optionalBoolean(record: RecordValue, key: string, parentPath: string): boolean | undefined {
  if (!(key in record)) return undefined;
  const value = record[key];
  if (typeof value !== "boolean") {
    return fail("MISSING_FACT", `${parentPath}.${key}`, `fact '${key}' must be a boolean`);
  }
  return value;
}

function optionalString(record: RecordValue, key: string, parentPath: string): string | undefined {
  if (!(key in record)) return undefined;
  const value = record[key];
  if (typeof value !== "string") {
    return fail("MISSING_FACT", `${parentPath}.${key}`, `fact '${key}' must be a string`);
  }
  return value;
}

function requiredArray(record: RecordValue, key: string, parentPath: string): unknown[] {
  const value = record[key];
  if (!Array.isArray(value)) {
    return fail("MISSING_FACT", `${parentPath}.${key}`, `required array fact '${key}' is missing`);
  }
  return value;
}

function optionalArray(record: RecordValue, key: string, parentPath: string): unknown[] {
  if (!(key in record)) return [];
  const value = record[key];
  if (!Array.isArray(value)) {
    return fail("MISSING_FACT", `${parentPath}.${key}`, `fact '${key}' must be an array`);
  }
  return value;
}

function parseReference(value: unknown, path: string): DefinitionReference {
  const record = asRecord(value, path);
  return {
    identity: requiredString(record, "identity", path),
    version: requiredString(record, "version", path),
  };
}

function parseOwner(value: unknown, path: string): Owner {
  return parseReference(value, path);
}

function parseField(value: unknown, path: string): FieldFact {
  const record = asRecord(value, path);
  const required = optionalBoolean(record, "required", path);
  const nullable = optionalBoolean(record, "nullable", path);
  const unit = optionalString(record, "unit", path);
  return {
    name: requiredString(record, "name", path),
    logicalType: requiredString(record, "logicalType", path),
    ...(required === undefined ? {} : { required }),
    ...(nullable === undefined ? {} : { nullable }),
    ...(unit === undefined ? {} : { unit }),
  };
}

function parseExport(value: unknown, path: string): ExportFact {
  const record = asRecord(value, path);
  return {
    identity: requiredString(record, "identity", path),
    version: requiredString(record, "version", path),
    kind: requiredString(record, "kind", path),
  };
}

function parseModule(value: unknown, index: number): Module {
  const path = `$.modules[${index}]`;
  const record = asRecord(value, path);
  return {
    identity: requiredString(record, "identity", path),
    version: requiredString(record, "version", path),
    exports: requiredArray(record, "exports", path).map((item, exportIndex) =>
      parseExport(item, `${path}.exports[${exportIndex}]`),
    ),
  };
}

function parseLink(value: unknown, path: string): Link {
  const record = asRecord(value, path);
  const targetRecord = asRecord(record.target, `${path}.target`);
  const target: LinkTarget = {
    kind: requiredString(targetRecord, "kind", `${path}.target`),
    identity: requiredString(targetRecord, "identity", `${path}.target`),
    version: requiredString(targetRecord, "version", `${path}.target`),
  };
  return {
    name: requiredString(record, "name", path),
    cardinality: requiredString(record, "cardinality", path),
    required: requiredBoolean(record, "required", path),
    navigable: requiredBoolean(record, "navigable", path),
    visibility: requiredString(record, "visibility", path),
    target,
  };
}

function parseObjectType(value: unknown, index: number): ObjectType {
  const path = `$.objectTypes[${index}]`;
  const record = asRecord(value, path);
  const kind = requiredString(record, "kind", path);
  if (kind !== "ObjectType") {
    return fail("WRONG_KIND", `${path}.kind`, "definition kind does not match its collection", {
      expected: "ObjectType",
      actual: kind,
    });
  }
  return {
    kind,
    identity: requiredString(record, "identity", path),
    version: requiredString(record, "version", path),
    owner: parseOwner(record.owner, `${path}.owner`),
    exported: requiredBoolean(record, "exported", path),
    fields: requiredArray(record, "fields", path).map((item, fieldIndex) =>
      parseField(item, `${path}.fields[${fieldIndex}]`),
    ),
    links: optionalArray(record, "links", path).map((item, linkIndex) =>
      parseLink(item, `${path}.links[${linkIndex}]`),
    ),
    implements: optionalArray(record, "implements", path).map((item, refIndex) =>
      parseReference(item, `${path}.implements[${refIndex}]`),
    ),
  };
}

function parseInterface(value: unknown, index: number): Interface {
  const path = `$.interfaces[${index}]`;
  const record = asRecord(value, path);
  const kind = requiredString(record, "kind", path);
  if (kind !== "Interface") {
    return fail("WRONG_KIND", `${path}.kind`, "definition kind does not match its collection", {
      expected: "Interface",
      actual: kind,
    });
  }
  return {
    kind,
    identity: requiredString(record, "identity", path),
    version: requiredString(record, "version", path),
    owner: parseOwner(record.owner, `${path}.owner`),
    exported: requiredBoolean(record, "exported", path),
    fieldSpecs: requiredArray(record, "fieldSpecs", path).map((item, fieldIndex) =>
      parseField(item, `${path}.fieldSpecs[${fieldIndex}]`),
    ),
  };
}

function parseComposition(value: unknown, index: number): Composition {
  const path = `$.compositions[${index}]`;
  const record = asRecord(value, path);
  const kind = requiredString(record, "kind", path);
  if (kind !== "Composition") {
    return fail("WRONG_KIND", `${path}.kind`, "definition kind does not match its collection", {
      expected: "Composition",
      actual: kind,
    });
  }
  return {
    kind,
    identity: requiredString(record, "identity", path),
    version: requiredString(record, "version", path),
    owner: parseOwner(record.owner, `${path}.owner`),
    exported: requiredBoolean(record, "exported", path),
    contract: parseReference(record.contract, `${path}.contract`),
    members: requiredArray(record, "members", path).map((item, memberIndex) =>
      parseReference(item, `${path}.members[${memberIndex}]`),
    ),
  };
}

function definitionKey(identity: string, version: string): string {
  return JSON.stringify([identity, version]);
}

function validateGlobalIdentities(document: IrDocumentShape): void {
  const seen = new Map<string, string>();
  const check = (identity: string, version: string, kind: string, path: string): void => {
    const key = definitionKey(identity, version);
    const previous = seen.get(key);
    if (previous !== undefined) {
      fail(
        "DUPLICATE_IDENTITY",
        path,
        `identity ${identity}@${version} is already used by ${previous}`,
        { actual: `${identity}@${version}` },
      );
    }
    seen.set(key, `${kind} at ${path}`);
  };

  document.modules.forEach((item, index) =>
    check(item.identity, item.version, "Module", `$.modules[${index}]`),
  );
  document.objectTypes.forEach((item, index) =>
    check(item.identity, item.version, "ObjectType", `$.objectTypes[${index}]`),
  );
  document.interfaces.forEach((item, index) =>
    check(item.identity, item.version, "Interface", `$.interfaces[${index}]`),
  );
  document.compositions.forEach((item, index) =>
    check(item.identity, item.version, "Composition", `$.compositions[${index}]`),
  );
}

function indexDefinitions<T extends Definition>(values: readonly T[]): Map<string, T> {
  const index = new Map<string, T>();
  for (const value of values) index.set(definitionKey(value.identity, value.version), value);
  return index;
}

function indexModules(values: readonly Module[]): Map<string, Module> {
  const index = new Map<string, Module>();
  for (const value of values) index.set(definitionKey(value.identity, value.version), value);
  return index;
}

function findAnyDefinition(
  key: string,
  indexes: ReadonlyMap<DefinitionKind, ReadonlyMap<string, Definition>>,
): Definition | undefined {
  for (const kind of DEFINITION_KINDS) {
    const found = indexes.get(kind)?.get(key);
    if (found !== undefined) return found;
  }
  return undefined;
}

function validateOwnerModule(
  definition: Definition,
  path: string,
  moduleIndex: ReadonlyMap<string, Module>,
): void {
  const ownerKey = definitionKey(definition.owner.identity, definition.owner.version);
  if (!moduleIndex.has(ownerKey)) {
    fail(
      "UNKNOWN_DEFINITION",
      `${path}.owner`,
      `owning module ${definition.owner.identity}@${definition.owner.version} is not in this document`,
      { expected: `${definition.owner.identity}@${definition.owner.version}` },
    );
  }
}

function validateTargetVisibility(
  target: Definition,
  referencingOwner: Owner,
  path: string,
  moduleIndex: ReadonlyMap<string, Module>,
): void {
  if (
    target.owner.identity === referencingOwner.identity &&
    target.owner.version === referencingOwner.version
  ) {
    return;
  }

  const ownerKey = definitionKey(target.owner.identity, target.owner.version);
  const owner = moduleIndex.get(ownerKey);
  if (owner === undefined) {
    fail(
      "UNKNOWN_DEFINITION",
      path,
      `target owning module ${target.owner.identity}@${target.owner.version} is not in this document`,
      { expected: `${target.owner.identity}@${target.owner.version}` },
    );
  }

  const exactExport = owner.exports.some(
    (item) =>
      item.identity === target.identity &&
      item.version === target.version &&
      item.kind === target.kind,
  );
  if (!target.exported || !exactExport) {
    fail(
      "NOT_EXPORTED",
      path,
      `cross-module target ${target.identity}@${target.version} is not exported by its owner`,
      {
        expected: `${target.kind} ${target.identity}@${target.version}`,
        actual: target.exported ? "missing exact owner export" : "exported=false",
      },
    );
  }
}

function resolveDefinition(
  identity: string,
  version: string,
  expectedKinds: readonly DefinitionKind[],
  path: string,
  indexes: ReadonlyMap<DefinitionKind, ReadonlyMap<string, Definition>>,
): Definition {
  const key = definitionKey(identity, version);
  for (const kind of expectedKinds) {
    const found = indexes.get(kind)?.get(key);
    if (found !== undefined) return found;
  }
  const found = findAnyDefinition(key, indexes);
  if (found !== undefined) {
    return fail("WRONG_KIND", path, `target ${identity}@${version} has kind ${found.kind}`, {
      expected: expectedKinds.join(" or "),
      actual: found.kind,
    });
  }
  return fail("UNKNOWN_DEFINITION", path, `target ${identity}@${version} is not in this document`, {
    expected: `${identity}@${version}`,
  });
}

function validateGraph(document: IrDocumentShape): void {
  validateGlobalIdentities(document);
  const moduleIndex = indexModules(document.modules);
  const objectTypes = indexDefinitions(document.objectTypes);
  const interfaces = indexDefinitions(document.interfaces);
  const compositions = indexDefinitions(document.compositions);
  const indexes = new Map<DefinitionKind, ReadonlyMap<string, Definition>>([
    ["ObjectType", objectTypes],
    ["Interface", interfaces],
    ["Composition", compositions],
  ]);

  for (const [itemIndex, objectType] of document.objectTypes.entries()) {
    const path = `$.objectTypes[${itemIndex}]`;
    validateOwnerModule(objectType, path, moduleIndex);
    for (const [linkIndex, link] of objectType.links.entries()) {
      const targetPath = `${path}.links[${linkIndex}].target`;
      if (!LINK_KINDS.includes(link.target.kind as DefinitionKind)) {
        resolveDefinition(link.target.identity, link.target.version, LINK_KINDS, targetPath, indexes);
        fail("WRONG_KIND", targetPath, `link target kind '${link.target.kind}' is not allowed`, {
          expected: LINK_KINDS.join(" or "),
          actual: link.target.kind,
        });
      }
      const target = resolveDefinition(
        link.target.identity,
        link.target.version,
        [link.target.kind as DefinitionKind],
        targetPath,
        indexes,
      );
      validateTargetVisibility(target, objectType.owner, targetPath, moduleIndex);
      if (target.kind !== link.target.kind) {
        fail("WRONG_KIND", targetPath, "declared link target kind does not match the resolved definition", {
          expected: target.kind,
          actual: link.target.kind,
        });
      }
    }
    for (const [refIndex, implementation] of objectType.implements.entries()) {
      const targetPath = `${path}.implements[${refIndex}]`;
      const target = resolveDefinition(
        implementation.identity,
        implementation.version,
        ["Interface"],
        targetPath,
        indexes,
      );
      validateTargetVisibility(target, objectType.owner, targetPath, moduleIndex);
    }
  }

  for (const [itemIndex, interfaceFact] of document.interfaces.entries()) {
    validateOwnerModule(interfaceFact, `$.interfaces[${itemIndex}]`, moduleIndex);
  }

  for (const [itemIndex, composition] of document.compositions.entries()) {
    const path = `$.compositions[${itemIndex}]`;
    validateOwnerModule(composition, path, moduleIndex);
    const contract = resolveDefinition(
      composition.contract.identity,
      composition.contract.version,
      ["Interface"],
      `${path}.contract`,
      indexes,
    );
    validateTargetVisibility(contract, composition.owner, `${path}.contract`, moduleIndex);
    const contractKey = definitionKey(composition.contract.identity, composition.contract.version);
    for (const [memberIndex, member] of composition.members.entries()) {
      const memberPath = `${path}.members[${memberIndex}]`;
      const objectType = resolveDefinition(member.identity, member.version, ["ObjectType"], memberPath, indexes);
      validateTargetVisibility(objectType, composition.owner, memberPath, moduleIndex);
      if (objectType.kind !== "ObjectType") {
        fail("WRONG_KIND", memberPath, "composition members must be object types", {
          expected: "ObjectType",
          actual: objectType.kind,
        });
      }
      if (!objectType.implements.some((implementation) =>
        definitionKey(implementation.identity, implementation.version) === contractKey
      )) {
        fail("MISSING_FACT", memberPath, `member does not implement ${composition.contract.identity}@${composition.contract.version}`);
      }
    }
  }

  for (const [itemIndex, objectType] of document.objectTypes.entries()) {
    const objectPath = `$.objectTypes[${itemIndex}]`;
    for (const implementation of objectType.implements) {
      const interfaceFact = interfaces.get(definitionKey(implementation.identity, implementation.version));
      if (interfaceFact === undefined) continue;
      for (const interfaceField of interfaceFact.fieldSpecs) {
        const fieldIndex = objectType.fields.findIndex((field) => field.name === interfaceField.name);
        if (fieldIndex < 0) {
          fail(
            "MISSING_FACT",
            `${objectPath}.fields`,
            `interface field '${interfaceField.name}' with logicalType '${interfaceField.logicalType}' is missing`,
          );
        }
        const objectField = objectType.fields[fieldIndex];
        if (objectField === undefined) {
          fail("MISSING_FACT", `${objectPath}.fields[${fieldIndex}]`, "field disappeared during validation");
        }
        const comparisons = [
          { key: "logicalType", compare: true },
          {
            key: "required",
            compare: objectField.required !== undefined || interfaceField.required !== undefined,
          },
          {
            key: "nullable",
            compare: objectField.nullable !== undefined || interfaceField.nullable !== undefined,
          },
          { key: "unit", compare: objectField.unit !== undefined || interfaceField.unit !== undefined },
        ] as const;
        for (const { key, compare } of comparisons) {
          const actual = objectField[key];
          const expected = interfaceField[key];
          if (compare && actual !== expected) {
            fail(
              "MISSING_FACT",
              `${objectPath}.fields[${fieldIndex}].${key}`,
              `field '${interfaceField.name}' does not match interface ${key}`,
              { expected: String(expected), actual: actual === undefined ? "<missing>" : String(actual) },
            );
          }
        }
      }
    }
  }
}

export class IrDocument implements IrDocumentShape {
  readonly irFormat = IR_FORMAT;
  readonly modules: readonly Module[];
  readonly objectTypes: readonly ObjectType[];
  readonly interfaces: readonly Interface[];
  readonly compositions: readonly Composition[];

  private constructor(shape: Omit<IrDocumentShape, "irFormat">) {
    this.modules = shape.modules;
    this.objectTypes = shape.objectTypes;
    this.interfaces = shape.interfaces;
    this.compositions = shape.compositions;
  }

  static parse(input: string): IrDocument {
    let parsed: unknown;
    try {
      parsed = JSON.parse(input) as unknown;
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      return fail("PARSE_ERROR", "$", `invalid JSON: ${message}`);
    }
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      return fail("PARSE_ERROR", "$", "expected a JSON object");
    }
    const root = asRecord(parsed, "$");
    const foundFormat = root.irFormat === undefined ? "<missing>" : String(root.irFormat);
    if (root.irFormat !== IR_FORMAT) {
      return fail("WRONG_FORMAT", "$.irFormat", `expected ${IR_FORMAT}, found ${foundFormat}`, {
        expected: IR_FORMAT,
        actual: foundFormat,
      });
    }
    const shape: IrDocumentShape = {
      irFormat: IR_FORMAT,
      modules: requiredArray(root, "modules", "$").map(parseModule),
      objectTypes: requiredArray(root, "objectTypes", "$").map(parseObjectType),
      interfaces: requiredArray(root, "interfaces", "$").map(parseInterface),
      compositions: requiredArray(root, "compositions", "$").map(parseComposition),
    };
    validateGraph(shape);
    return new IrDocument(shape);
  }

  findObjectType(identity: string, version: string): ObjectType | undefined {
    return this.objectTypes.find((item) => item.identity === identity && item.version === version);
  }

  objectType(identity: string, version: string): ObjectType {
    return this.resolve(this.findObjectType(identity, version), "ObjectType", identity, version);
  }

  findInterface(identity: string, version: string): Interface | undefined {
    return this.interfaces.find((item) => item.identity === identity && item.version === version);
  }

  interface(identity: string, version: string): Interface {
    return this.resolve(this.findInterface(identity, version), "Interface", identity, version);
  }

  findComposition(identity: string, version: string): Composition | undefined {
    return this.compositions.find((item) => item.identity === identity && item.version === version);
  }

  composition(identity: string, version: string): Composition {
    return this.resolve(this.findComposition(identity, version), "Composition", identity, version);
  }

  findModule(identity: string, version: string): Module | undefined {
    return this.modules.find((item) => item.identity === identity && item.version === version);
  }

  module(identity: string, version: string): Module {
    return this.resolve(this.findModule(identity, version), "Module", identity, version);
  }

  private resolve<T>(
    value: T | undefined,
    kind: string,
    identity: string,
    version: string,
  ): T {
    if (value === undefined) {
      fail(
        "UNKNOWN_DEFINITION",
        `$lookup.${kind}[${JSON.stringify([identity, version])}]`,
        `exact definition ${identity}@${version} is not in this document; lookup never falls back to another revision`,
        { expected: `${identity}@${version}` },
      );
    }
    return value;
  }
}

export function parseIrDocument(input: string): IrDocument {
  return IrDocument.parse(input);
}
export * from "./structural.js";
export * from "./behavior.js";
