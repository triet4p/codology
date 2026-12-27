import {
  isScalarName,
  isStructuralKind,
  type StructuralKey,
  type StructuralReference,
} from "./structural-types.js";
import type { StructuralIrDocument } from "./structural.js";
import { collectNumberKinds, parseApproval } from "./behavior-approval-parser.js";
import { behaviorArray, behaviorString, closedBehaviorObject } from "./behavior-parse-common.js";
import {
  behaviorCompareText,
  behaviorFail,
  behaviorPointer,
  behaviorReferenceKey,
  behaviorValueType,
  isBehaviorRecord,
  type ActionDefinition,
  type BehaviorKind,
  type BehaviorParameter,
  type BehaviorReference,
  type BehaviorReferenceType,
  type BehaviorTypeDescriptor,
  type EffectDefinition,
  type FunctionDefinition,
} from "./behavior-types.js";

const EXTENSION = "org.codology.behavior/1";
const BEHAVIOR_PREFIX = "org.codology.behavior/";
const ALL_BEHAVIOR_KINDS: readonly BehaviorKind[] = ["Action", "Effect", "Function"];
type DescriptorKind = "scalar" | "valueRef" | "objectRef" | "objectType";

function isBehaviorKind(value: string): value is BehaviorKind {
  return ALL_BEHAVIOR_KINDS.some((kind) => kind === value);
}

function isDescriptorKind(value: string): value is DescriptorKind {
  return ["scalar", "valueRef", "objectRef", "objectType"].some((kind) => kind === value);
}


export interface ParsedBehaviorCatalog {
  readonly behaviorExports: readonly BehaviorReference[];
  readonly functions: readonly FunctionDefinition[];
  readonly actions: readonly ActionDefinition[];
  readonly effects: readonly EffectDefinition[];
  readonly recordPaths: ReadonlyMap<string, string>;
}

interface RecordHeader {
  readonly identity: string;
  readonly version: string;
  readonly owner: StructuralKey;
}


function compareReference(left: BehaviorReference, right: BehaviorReference): number {
  return (
    behaviorCompareText(left.kind, right.kind) ||
    behaviorCompareText(left.identity, right.identity) ||
    behaviorCompareText(left.version, right.version)
  );
}

function parseOwner(value: unknown, path: string): StructuralKey {
  const record = closedBehaviorObject(value, path, ["identity", "version"], "behavior owner");
  return Object.freeze({
    identity: behaviorString(record.identity, behaviorPointer(path, "identity")),
    version: behaviorString(record.version, behaviorPointer(path, "version")),
  });
}

function parseHeader(
  record: Record<string, unknown>,
  path: string,
  expectedKind: BehaviorKind,
): RecordHeader {
  const identity = behaviorString(record.identity, behaviorPointer(path, "identity"));
  const version = behaviorString(record.version, behaviorPointer(path, "version"));
  const kindPath = behaviorPointer(path, "kind");
  if (record.kind !== expectedKind) {
    return behaviorFail("invalid_behavior_kind", kindPath, "the record discriminator does not match its definition array.", {
      identity,
      version,
      kind: expectedKind,
      expected: expectedKind,
      actual: record.kind,
    });
  }
  return {
    identity,
    version,
    owner: parseOwner(record.owner, behaviorPointer(path, "owner")),
  };
}

function parseBehaviorReference(
  raw: unknown,
  path: string,
  allowedKinds: readonly BehaviorKind[],
): BehaviorReference {
  const record = closedBehaviorObject(raw, path, ["kind", "identity", "version"], "behavior reference");
  const kind = record.kind;
  if (typeof kind !== "string" || !isBehaviorKind(kind) || !allowedKinds.includes(kind)) {
    return behaviorFail("invalid_reference_kind", behaviorPointer(path, "kind"), "the behavior reference kind is not allowed for this edge.", {
      expected: [...allowedKinds].sort(behaviorCompareText),
      actual: kind,
    });
  }
  return Object.freeze({
    kind,
    identity: behaviorString(record.identity, behaviorPointer(path, "identity")),
    version: behaviorString(record.version, behaviorPointer(path, "version")),
  });
}

function parseStructuralReference(
  raw: unknown,
  path: string,
  allowedKinds: readonly ("ObjectType" | "Value" | "Interface" | "Composition")[],
): StructuralReference {
  const record = closedBehaviorObject(raw, path, ["kind", "identity", "version"], "structural reference");
  const kind = record.kind;
  if (typeof kind !== "string" || !isStructuralKind(kind) || !allowedKinds.includes(kind)) {
    return behaviorFail("invalid_reference_kind", behaviorPointer(path, "kind"), "the structural reference kind is not allowed for this edge.", {
      expected: [...allowedKinds].sort(behaviorCompareText),
      actual: kind,
    });
  }
  return Object.freeze({
    kind,
    identity: behaviorString(record.identity, behaviorPointer(path, "identity")),
    version: behaviorString(record.version, behaviorPointer(path, "version")),
  });
}

function parseDescriptor(
  raw: unknown,
  path: string,
  allowedKinds: readonly ("scalar" | "valueRef" | "objectRef" | "objectType")[],
): BehaviorTypeDescriptor {
  if (!isBehaviorRecord(raw)) {
    return behaviorFail("invalid_behavior_document", path, "behavior type descriptor must be an object.", {
      expected: "object",
      actual: behaviorValueType(raw),
    });
  }
  const discriminator = raw.kind;
  const record = closedBehaviorObject(
    raw,
    path,
    discriminator === "scalar" ? ["kind", "name"] : ["kind", "target"],
    "behavior type descriptor",
  );
  if (
    typeof discriminator !== "string" ||
    !isDescriptorKind(discriminator) ||
    !allowedKinds.some((kind) => kind === discriminator)
  ) {
    return behaviorFail("unsupported_behavior_descriptor", behaviorPointer(path, "kind"), "the descriptor kind is not supported in this position.", {
      expected: [...allowedKinds].sort(behaviorCompareText),
      actual: discriminator,
    });
  }
  if (discriminator === "scalar") {
    const name = record.name;
    if (typeof name !== "string" || !isScalarName(name)) {
      return behaviorFail("unsupported_scalar_type", behaviorPointer(path, "name"), "the scalar descriptor has an unknown name.", {
        expected: ["bool", "bytes", "float", "int", "str"],
        actual: name,
      });
    }
    return Object.freeze({ kind: "scalar", name });
  }

  const targetKind = discriminator === "valueRef" ? "Value" : "ObjectType";
  const target = parseStructuralReference(record.target, behaviorPointer(path, "target"), [targetKind]);
  const result: BehaviorReferenceType = Object.freeze({
    kind: discriminator,
    target,
  });
  return result;
}

function parseReferenceSet<T extends BehaviorReference | StructuralReference>(
  raw: unknown,
  path: string,
  parse: (value: unknown, itemPath: string) => T,
): readonly T[] {
  const values = behaviorArray(raw, path, "behavior set");
  const seen = new Set<string>();
  const refs: T[] = [];
  for (const [index, value] of values.entries()) {
    const itemPath = behaviorPointer(path, index);
    const reference = parse(value, itemPath);
    const key = JSON.stringify([reference.kind, reference.identity, reference.version]);
    if (seen.has(key)) {
      return behaviorFail("duplicate_behavior_reference", itemPath, "behavior edge arrays are sets and cannot contain duplicate references.", {
        kind: reference.kind,
        identity: reference.identity,
        version: reference.version,
        expected: "unique exact reference",
        actual: reference,
      });
    }
    seen.add(key);
    refs.push(reference);
  }
  return Object.freeze(refs.sort((left, right) => {
    const kindCompare = behaviorCompareText(left.kind, right.kind);
    return kindCompare || behaviorCompareText(left.identity, right.identity) || behaviorCompareText(left.version, right.version);
  }));
}

function parseBehaviorExports(raw: unknown, path: string): readonly BehaviorReference[] {
  const values = behaviorArray(raw, path, "behaviorExports");
  const seen = new Set<string>();
  const refs: BehaviorReference[] = [];
  for (const [index, value] of values.entries()) {
    const itemPath = behaviorPointer(path, index);
    const reference = parseBehaviorReference(value, itemPath, ALL_BEHAVIOR_KINDS);
    const key = behaviorReferenceKey(reference);
    if (seen.has(key)) {
      return behaviorFail("duplicate_behavior_reference", itemPath, "behaviorExports is a set and cannot contain duplicate references.", {
        kind: reference.kind,
        identity: reference.identity,
        version: reference.version,
        expected: "unique exact behavior reference",
        actual: reference,
      });
    }
    seen.add(key);
    refs.push(reference);
  }
  return Object.freeze(refs.sort(compareReference));
}

function uniqueRecord(reference: BehaviorReference, seen: Set<string>, path: string): void {
  const key = behaviorReferenceKey(reference);
  if (seen.has(key)) {
    behaviorFail("duplicate_behavior_definition", path, "behavior definition arrays are sets and cannot contain duplicate records.", {
      kind: reference.kind,
      identity: reference.identity,
      version: reference.version,
      expected: "unique definition key",
      actual: reference,
    });
  }
  seen.add(key);
}

function parseParameters(raw: unknown, path: string): readonly BehaviorParameter[] {
  const values = behaviorArray(raw, path, "behavior parameters");
  const names = new Set<string>();
  const params: BehaviorParameter[] = [];
  for (const [index, value] of values.entries()) {
    const itemPath = behaviorPointer(path, index);
    const record = closedBehaviorObject(value, itemPath, ["name", "type"], "behavior parameter");
    const name = behaviorString(record.name, behaviorPointer(itemPath, "name"));
    if (names.has(name)) {
      behaviorFail("duplicate_parameter", behaviorPointer(itemPath, "name"), "parameter names must be unique within a signature.", {
        expected: "unique parameter name",
        actual: name,
      });
    }
    names.add(name);
    const descriptor = parseDescriptor(record.type, behaviorPointer(itemPath, "type"), ["scalar", "valueRef", "objectRef"]);
    if (descriptor.kind === "objectType") {
      behaviorFail("unsupported_behavior_descriptor", behaviorPointer(behaviorPointer(itemPath, "type"), "kind"), "the descriptor kind is not supported in this position.", {
        expected: ["objectRef", "scalar", "valueRef"],
        actual: descriptor.kind,
      });
    }
    params.push(Object.freeze({ name, type: descriptor }));
  }
  return Object.freeze(params);
}

function parseFunction(raw: unknown, path: string, seen: Set<string>): FunctionDefinition {
  const record = closedBehaviorObject(raw, path, ["identity", "version", "kind", "owner", "params", "result", "reads", "calls", "permission", "dependency"], "Function");
  const header = parseHeader(record, path, "Function");
  const params = parseParameters(record.params, behaviorPointer(path, "params"));
  const result = parseDescriptor(record.result, behaviorPointer(path, "result"), ["scalar", "valueRef", "objectType"]);
  const reads = parseReferenceSet(record.reads, behaviorPointer(path, "reads"), (value, itemPath) =>
    parseStructuralReference(value, itemPath, ["ObjectType"]),
  );
  const calls = parseReferenceSet(record.calls, behaviorPointer(path, "calls"), (value, itemPath) =>
    parseBehaviorReference(value, itemPath, ["Action", "Function"]),
  );
  const permission = behaviorString(record.permission, behaviorPointer(path, "permission"));
  const dependency = record.dependency === null
    ? null
    : parseStructuralReference(record.dependency, behaviorPointer(path, "dependency"), ["Composition"]);
  const definition: FunctionDefinition = Object.freeze({
    kind: "Function",
    ...header,
    params,
    result,
    reads,
    calls,
    permission,
    dependency,
  });
  uniqueRecord({ kind: definition.kind, identity: definition.identity, version: definition.version }, seen, path);
  return definition;
}

function parseAction(
  raw: unknown,
  path: string,
  seen: Set<string>,
  structural: StructuralIrDocument,
  numberKinds: ReadonlyMap<string, "int" | "float">,
): ActionDefinition {
  const record = closedBehaviorObject(raw, path, ["identity", "version", "kind", "owner", "params", "reads", "writes", "calls", "permission", "commitRequirement", "approval", "effects"], "Action");
  const header = parseHeader(record, path, "Action");
  const params = parseParameters(record.params, behaviorPointer(path, "params"));
  const reads = parseReferenceSet(record.reads, behaviorPointer(path, "reads"), (value, itemPath) =>
    parseStructuralReference(value, itemPath, ["ObjectType"]),
  );
  const writes = parseReferenceSet(record.writes, behaviorPointer(path, "writes"), (value, itemPath) =>
    parseStructuralReference(value, itemPath, ["ObjectType"]),
  );
  const calls = parseReferenceSet(record.calls, behaviorPointer(path, "calls"), (value, itemPath) =>
    parseBehaviorReference(value, itemPath, ["Action", "Function"]),
  );
  const permission = behaviorString(record.permission, behaviorPointer(path, "permission"));
  const commitRaw = record.commitRequirement;
  if (commitRaw !== null && commitRaw !== "ATOMIC") {
    behaviorFail("invalid_behavior_value", behaviorPointer(path, "commitRequirement"), "commitRequirement must be `ATOMIC` or explicit null.", {
      kind: "Action",
      identity: header.identity,
      version: header.version,
      owner: header.owner,
      expected: ["ATOMIC", null],
      actual: commitRaw,
    });
  }
  const approval = record.approval === null
    ? null
    : parseApproval(record.approval, behaviorPointer(path, "approval"), params, structural, header, numberKinds);
  const effects = parseReferenceSet(record.effects, behaviorPointer(path, "effects"), (value, itemPath) =>
    parseBehaviorReference(value, itemPath, ["Effect"]),
  );
  const definition: ActionDefinition = Object.freeze({
    kind: "Action",
    ...header,
    params,
    reads,
    writes,
    calls,
    permission,
    commitRequirement: commitRaw,
    approval,
    effects,
  });
  uniqueRecord({ kind: definition.kind, identity: definition.identity, version: definition.version }, seen, path);
  return definition;
}

function parseEffect(raw: unknown, path: string, seen: Set<string>): EffectDefinition {
  const record = closedBehaviorObject(raw, path, ["identity", "version", "kind", "owner", "payload", "dedupKey"], "Effect");
  const header = parseHeader(record, path, "Effect");
  const payload = parseStructuralReference(record.payload, behaviorPointer(path, "payload"), ["Value"]);
  const dedupRaw = behaviorArray(record.dedupKey, behaviorPointer(path, "dedupKey"), "ordered string sequence");
  const dedupKey = Object.freeze(dedupRaw.map((value, index) => behaviorString(value, behaviorPointer(behaviorPointer(path, "dedupKey"), index))));
  const definition: EffectDefinition = Object.freeze({ kind: "Effect", ...header, payload, dedupKey });
  uniqueRecord({ kind: definition.kind, identity: definition.identity, version: definition.version }, seen, path);
  return definition;
}

function parseRecordArray<T>(
  raw: unknown,
  path: string,
  kind: BehaviorKind,
  parse: (value: unknown, itemPath: string, seen: Set<string>) => T,
  seen: Set<string>,
): readonly T[] {
  const values = behaviorArray(raw, path, `${kind} definitions`);
  const definitions = values.map((value, index) => parse(value, behaviorPointer(path, index), seen));
  return Object.freeze(definitions);
}

export function parseBehaviorCatalog(
  rawRoot: unknown,
  input: string,
  structural: StructuralIrDocument,
): ParsedBehaviorCatalog {
  if (!isBehaviorRecord(rawRoot)) {
    return behaviorFail("invalid_behavior_document", "", "document must be an object.", {
      expected: "object",
      actual: behaviorValueType(rawRoot),
    });
  }
  const extensionsRaw = Object.hasOwn(rawRoot, "extensions") ? rawRoot.extensions : {};
  if (!isBehaviorRecord(extensionsRaw)) {
    return behaviorFail("invalid_behavior_document", "/extensions", "extensions must be an object.", {
      expected: "object",
      actual: behaviorValueType(extensionsRaw),
    });
  }
  const unsupported = Object.keys(extensionsRaw)
    .filter((key) => key.startsWith(BEHAVIOR_PREFIX) && key !== EXTENSION)
    .sort(behaviorCompareText);
  const unsupportedKey = unsupported[0];
  if (unsupportedKey !== undefined) {
    return behaviorFail("unsupported_behavior_extension", behaviorPointer("/extensions", unsupportedKey), "the behavior reader accepts only the exact `/1` extension.", {
      expected: EXTENSION,
      actual: unsupportedKey,
    });
  }
  if (!Object.hasOwn(extensionsRaw, EXTENSION)) {
    return behaviorFail("behavior_extension_missing", "/extensions", "a behavior-aware read requires the exact behavior `/1` extension.", {
      expected: EXTENSION,
      actual: "missing",
    });
  }
  const extensionPath = behaviorPointer("/extensions", EXTENSION);
  const extension = closedBehaviorObject(extensionsRaw[EXTENSION], extensionPath, ["behaviorExports", "functions", "actions", "effects"], "behavior extension");
  const behaviorExports = parseBehaviorExports(extension.behaviorExports, behaviorPointer(extensionPath, "behaviorExports"));
  const functionPath = behaviorPointer(extensionPath, "functions");
  const actionPath = behaviorPointer(extensionPath, "actions");
  const effectPath = behaviorPointer(extensionPath, "effects");
  const functionSeen = new Set<string>();
  const actionSeen = new Set<string>();
  const effectSeen = new Set<string>();
  const numberKinds = collectNumberKinds(input);
  const functions = parseRecordArray(extension.functions, functionPath, "Function", parseFunction, functionSeen);
  const actions = parseRecordArray(extension.actions, actionPath, "Action", (value, path, seen) =>
    parseAction(value, path, seen, structural, numberKinds), actionSeen);
  const effects = parseRecordArray(extension.effects, effectPath, "Effect", parseEffect, effectSeen);
  const sortedFunctions = Object.freeze([...functions].sort((left, right) => behaviorCompareText(left.identity, right.identity) || behaviorCompareText(left.version, right.version)));
  const sortedActions = Object.freeze([...actions].sort((left, right) => behaviorCompareText(left.identity, right.identity) || behaviorCompareText(left.version, right.version)));
  const sortedEffects = Object.freeze([...effects].sort((left, right) => behaviorCompareText(left.identity, right.identity) || behaviorCompareText(left.version, right.version)));
  const recordPaths = new Map<string, string>();
  for (const [index, definition] of functions.entries()) {
    recordPaths.set(behaviorReferenceKey({ kind: definition.kind, identity: definition.identity, version: definition.version }), behaviorPointer(functionPath, index));
  }
  for (const [index, definition] of actions.entries()) {
    recordPaths.set(behaviorReferenceKey({ kind: definition.kind, identity: definition.identity, version: definition.version }), behaviorPointer(actionPath, index));
  }
  for (const [index, definition] of effects.entries()) {
    recordPaths.set(behaviorReferenceKey({ kind: definition.kind, identity: definition.identity, version: definition.version }), behaviorPointer(effectPath, index));
  }
  return Object.freeze({ behaviorExports, functions: sortedFunctions, actions: sortedActions, effects: sortedEffects, recordPaths });
}
