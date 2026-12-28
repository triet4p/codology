import { parseStructuralShape } from "./structural-parser.js";
import { validateStructuralGraph } from "./structural-graph.js";
import {
  keyOf,
  type DescriptorFormat,
  type StructuralComposition,
  type StructuralDefinition,
  type StructuralField,
  type StructuralFieldType,
  type StructuralInterface,
  type StructuralIrShape,
  type StructuralModule,
  type StructuralObjectType,
  type StructuralReference,
  type StructuralValue,
} from "./structural-types.js";

export {
  DESCRIPTOR_FORMAT_V1,
  DESCRIPTOR_FORMAT_V2,
  STRUCTURAL_IR_FORMAT,
  StructuralIrError,
} from "./structural-types.js";
export { validateScalarPayload } from "./structural-payload-validation.js";
export {
  codecDefinitionFromStructural,
  decodePayload,
  decodePayloadText,
  encodeFields,
  encodePayload,
} from "./structural-codec.js";
export {
  ExactDate,
  ExactDecimal,
  ExactDuration,
  ExactInstant,
  ExactMoney,
  MISSING,
  NULL,
  WIRE_FORMAT,
  canonicalBytes,
  present,
} from "./structural-codec-types.js";
export type {
  CodecCollectionDescriptor,
  CodecDefinition,
  CodecEnumDescriptor,
  CodecField,
  CodecFieldType,
  CodecKeyShape,
  CodecLinkDescriptor,
  CompositeKeyShape,
  NativeCollection,
  NativeKey,
  NativeRecord,
  NativeValue,
  ScalarKeyShape,
  WireEnvelope,
  WireRef,
} from "./structural-codec-types.js";
export type {
  DescriptorFormat,
  StructuralDescriptorScalarFieldType,
  StructuralDescriptorScalarName,
  StructuralDurationFieldType,
  StructuralEnumFieldType,
  StructuralInt64FieldType,
  StructuralMoneyFieldType,
  StructuralDecimalFieldType,
  StructuralDateFieldType,
  StructuralInstantFieldType,
  StructuralCardinality,
  StructuralComposition,
  StructuralDefinition,
  StructuralField,
  StructuralFieldType,
  StructuralInlineValueType,
  StructuralInterface,
  StructuralIrErrorCode,
  StructuralKey,
  StructuralKind,
  StructuralLink,
  StructuralModule,
  StructuralObjectType,
  StructuralReference,
  StructuralScalarFieldType,
  StructuralScalarName,
  StructuralValue,
  StructuralValueReferenceType,
  StructuralVisibility,
} from "./structural-types.js";

function compareText(left: string, right: string): number {
  let leftIndex = 0;
  let rightIndex = 0;
  while (leftIndex < left.length && rightIndex < right.length) {
    const leftCode = left.codePointAt(leftIndex) ?? -1;
    const rightCode = right.codePointAt(rightIndex) ?? -1;
    if (leftCode !== rightCode) return leftCode < rightCode ? -1 : 1;
    leftIndex += leftCode > 0xffff ? 2 : 1;
    rightIndex += rightCode > 0xffff ? 2 : 1;
  }
  if (leftIndex === left.length && rightIndex === right.length) return 0;
  return leftIndex === left.length ? -1 : 1;
}

function compareKey(left: { identity: string; version: string }, right: { identity: string; version: string }): number {
  return compareText(left.identity, right.identity) || compareText(left.version, right.version);
}

function compareReference(left: StructuralReference, right: StructuralReference): number {
  return compareText(left.kind, right.kind) || compareKey(left, right);
}

function normalizeFieldType(fieldType: StructuralFieldType): StructuralFieldType {
  if (fieldType.kind !== "inlineValue") return fieldType;
  return Object.freeze({
    kind: "inlineValue",
    fields: Object.freeze(fieldType.fields.map(normalizeField).sort((left, right) => compareText(left.name, right.name))),
  });
}

function normalizeField(field: StructuralField): StructuralField {
  const type = normalizeFieldType(field.type);
  return Object.freeze({
    name: field.name,
    type,
    ...(field.required === undefined ? {} : { required: field.required }),
    ...(field.nullable === undefined ? {} : { nullable: field.nullable }),
    ...(field.unit === undefined ? {} : { unit: field.unit }),
  });
}

function normalizeShape(shape: StructuralIrShape): StructuralIrShape {
  const modules = shape.modules
    .map((module) =>
      Object.freeze({
        identity: module.identity,
        version: module.version,
        exports: Object.freeze([...module.exports].sort(compareReference)),
      }),
    )
    .sort(compareKey);
  const objectTypes = shape.objectTypes
    .map((definition) =>
      Object.freeze({
        kind: definition.kind,
        identity: definition.identity,
        version: definition.version,
        owner: definition.owner,
        ...(definition.keyType === undefined ? {} : { keyType: definition.keyType }),
        fields: Object.freeze(definition.fields.map(normalizeField).sort((left, right) => compareText(left.name, right.name))),
        links: Object.freeze([...definition.links].sort((left, right) => compareText(left.name, right.name))),
        implements: Object.freeze([...definition.implements].sort(compareKey)),
      }),
    )
    .sort(compareKey);
  const values = shape.values
    .map((definition) =>
      Object.freeze({
        kind: definition.kind,
        identity: definition.identity,
        version: definition.version,
        owner: definition.owner,
        fields: Object.freeze(definition.fields.map(normalizeField).sort((left, right) => compareText(left.name, right.name))),
      }),
    )
    .sort(compareKey);
  const interfaces = shape.interfaces
    .map((definition) =>
      Object.freeze({
        kind: definition.kind,
        identity: definition.identity,
        version: definition.version,
        owner: definition.owner,
        fields: Object.freeze(definition.fields.map(normalizeField).sort((left, right) => compareText(left.name, right.name))),
      }),
    )
    .sort(compareKey);
  const compositions = shape.compositions
    .map((definition) =>
      Object.freeze({
        kind: definition.kind,
        identity: definition.identity,
        version: definition.version,
        owner: definition.owner,
        contract: definition.contract,
        members: Object.freeze([...definition.members].sort(compareKey)),
      }),
    )
    .sort(compareKey);
  return Object.freeze({
    descriptorFormat: shape.descriptorFormat,
    modules: Object.freeze(modules),
    objectTypes: Object.freeze(objectTypes),
    values: Object.freeze(values),
    interfaces: Object.freeze(interfaces),
    compositions: Object.freeze(compositions),
  });
}

export class StructuralIrDocument implements StructuralIrShape {
  readonly irFormat = "codology.ir.minimal/2" as const;
  readonly descriptorFormat: DescriptorFormat;
  readonly modules: readonly StructuralModule[];
  readonly objectTypes: readonly StructuralObjectType[];
  readonly values: readonly StructuralValue[];
  readonly interfaces: readonly StructuralInterface[];
  readonly compositions: readonly StructuralComposition[];
  readonly #definitions: ReadonlyMap<string, StructuralDefinition>;
  readonly #moduleIndex: ReadonlyMap<string, StructuralModule>;

  private constructor(shape: StructuralIrShape) {
    this.descriptorFormat = shape.descriptorFormat;
    this.modules = shape.modules;
    this.objectTypes = shape.objectTypes;
    this.values = shape.values;
    this.interfaces = shape.interfaces;
    this.compositions = shape.compositions;
    const definitions = new Map<string, StructuralDefinition>();
    for (const definition of [
      ...shape.objectTypes,
      ...shape.values,
      ...shape.interfaces,
      ...shape.compositions,
    ]) {
      definitions.set(keyOf(definition), definition);
    }
    this.#definitions = definitions;
    const modules = new Map<string, StructuralModule>();
    for (const module of shape.modules) modules.set(keyOf(module), module);
    this.#moduleIndex = modules;
    Object.freeze(this);
  }

  static parse(input: string): StructuralIrDocument {
    const { shape, pending } = parseStructuralShape(input);
    validateStructuralGraph(shape, pending);
    return new StructuralIrDocument(normalizeShape(shape));
  }

  lookup(identity: string, version: string): StructuralDefinition | undefined {
    return this.#definitions.get(keyOf({ identity, version }));
  }

  objectType(identity: string, version: string): StructuralObjectType | undefined {
    const definition = this.lookup(identity, version);
    return definition?.kind === "ObjectType" ? definition : undefined;
  }

  value(identity: string, version: string): StructuralValue | undefined {
    const definition = this.lookup(identity, version);
    return definition?.kind === "Value" ? definition : undefined;
  }

  interface(identity: string, version: string): StructuralInterface | undefined {
    const definition = this.lookup(identity, version);
    return definition?.kind === "Interface" ? definition : undefined;
  }

  composition(identity: string, version: string): StructuralComposition | undefined {
    const definition = this.lookup(identity, version);
    return definition?.kind === "Composition" ? definition : undefined;
  }

  module(identity: string, version: string): StructuralModule | undefined {
    return this.#moduleIndex.get(keyOf({ identity, version }));
  }
}

export function parseStructuralIrDocument(input: string): StructuralIrDocument {
  return StructuralIrDocument.parse(input);
}
