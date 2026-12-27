import type { StructuralIrDocument, StructuralKey, StructuralReference } from "./structural.js";
import {
  behaviorFail,
  behaviorPointer,
  behaviorReferenceKey,
  behaviorCompareText,
  type ActionDefinition,
  type BehaviorDefinition,
  type BehaviorReference,
  type BehaviorTypeDescriptor,
  type EffectDefinition,
  type FunctionDefinition,
} from "./behavior-types.js";
import type { ParsedBehaviorCatalog } from "./behavior-parser.js";

const EXTENSION_PATH = "/extensions/org.codology.behavior~11";

function referenceAtPath(reference: BehaviorReference, paths: ReadonlyMap<string, string>): string {
  return paths.get(behaviorReferenceKey(reference)) ?? EXTENSION_PATH;
}

function sourceDetails(source: BehaviorDefinition): {
  identity: string;
  version: string;
  kind: string;
  owner: StructuralKey;
} {
  return {
    identity: source.identity,
    version: source.version,
    kind: source.kind,
    owner: source.owner,
  };
}

function validateStructuralReference(
  reference: StructuralReference,
  owner: StructuralKey,
  structural: StructuralIrDocument,
  path: string,
  source: BehaviorDefinition,
): void {
  const details = sourceDetails(source);
  const definition = structural.lookup(reference.identity, reference.version);
  if (definition === undefined) {
    behaviorFail("missing_structural_reference", path, "behavior edge must target an exact structural definition revision.", {
      ...details,
      expected: reference,
      actual: "missing exact target",
    });
  }
  if (definition.kind !== reference.kind) {
    behaviorFail("wrong_structural_reference_kind", path, "behavior edge target kind does not match the exact definition.", {
      ...details,
      expected: reference.kind,
      actual: definition.kind,
    });
  }
  if (definition.owner.identity !== owner.identity || definition.owner.version !== owner.version) {
    const module = structural.module(definition.owner.identity, definition.owner.version);
    const exported = module?.exports.some((item) =>
      item.kind === reference.kind && item.identity === reference.identity && item.version === reference.version,
    ) ?? false;
    if (!exported) {
      behaviorFail("structural_target_not_exported", path, "cross-module structural targets must be exported by their owner module.", {
        ...details,
        expected: "exported exact structural target",
        actual: reference,
      });
    }
  }
}

function validateBehaviorReference(
  reference: BehaviorReference,
  owner: StructuralKey,
  records: ReadonlyMap<string, BehaviorDefinition>,
  exports: ReadonlySet<string>,
  path: string,
  source: BehaviorDefinition,
): void {
  const details = sourceDetails(source);
  const target = records.get(behaviorReferenceKey(reference));
  if (target === undefined) {
    const otherKind = [...records.values()].find(
      (candidate) => candidate.identity === reference.identity && candidate.version === reference.version,
    );
    if (otherKind !== undefined) {
      behaviorFail("wrong_behavior_reference_kind", path, "behavior edge target kind does not match the exact definition.", {
        ...details,
        expected: reference.kind,
        actual: otherKind.kind,
      });
    }
    behaviorFail("missing_behavior_reference", path, "behavior edge must target an exact behavior definition revision.", {
      ...details,
      expected: reference,
      actual: "missing exact target",
    });
  }
  if ((target.owner.identity !== owner.identity || target.owner.version !== owner.version) && !exports.has(behaviorReferenceKey(reference))) {
    behaviorFail("behavior_target_not_exported", path, "cross-module behavior targets must be listed in behaviorExports.", {
      ...details,
      expected: "exported behavior target",
      actual: reference,
    });
  }
}

function validateDescriptor(
  descriptor: BehaviorTypeDescriptor,
  owner: StructuralKey,
  structural: StructuralIrDocument,
  path: string,
  source: BehaviorDefinition,
): void {
  if (descriptor.kind !== "scalar") {
    validateStructuralReference(descriptor.target, owner, structural, behaviorPointer(path, "target"), source);
  }
}

function validateParameters(
  params: FunctionDefinition["params"] | ActionDefinition["params"],
  owner: StructuralKey,
  structural: StructuralIrDocument,
  recordPath: string,
  source: BehaviorDefinition,
): void {
  for (const [index, parameter] of params.entries()) {
    validateDescriptor(parameter.type, owner, structural, behaviorPointer(behaviorPointer(recordPath, "params"), index) + "/type", source);
  }
}

function validateFunction(
  record: FunctionDefinition,
  recordPath: string,
  structural: StructuralIrDocument,
  records: ReadonlyMap<string, BehaviorDefinition>,
  exports: ReadonlySet<string>,
): void {
  validateParameters(record.params, record.owner, structural, recordPath, record);
  validateDescriptor(record.result, record.owner, structural, behaviorPointer(recordPath, "result"), record);
  for (const reference of record.reads) {
    validateStructuralReference(reference, record.owner, structural, behaviorPointer(recordPath, "reads"), record);
  }
  for (const reference of record.calls) {
    validateBehaviorReference(reference, record.owner, records, exports, behaviorPointer(recordPath, "calls"), record);
  }
  if (record.dependency !== null) {
    validateStructuralReference(record.dependency, record.owner, structural, behaviorPointer(recordPath, "dependency"), record);
  }
}

function validateAction(
  record: ActionDefinition,
  recordPath: string,
  structural: StructuralIrDocument,
  records: ReadonlyMap<string, BehaviorDefinition>,
  exports: ReadonlySet<string>,
): void {
  validateParameters(record.params, record.owner, structural, recordPath, record);
  for (const [field, references] of [["reads", record.reads], ["writes", record.writes]] as const) {
    for (const reference of references) {
      validateStructuralReference(reference, record.owner, structural, behaviorPointer(recordPath, field), record);
    }
  }
  for (const reference of record.calls) {
    validateBehaviorReference(reference, record.owner, records, exports, behaviorPointer(recordPath, "calls"), record);
  }
  for (const reference of record.effects) {
    validateBehaviorReference(reference, record.owner, records, exports, behaviorPointer(recordPath, "effects"), record);
  }
}

function validateEffect(record: EffectDefinition, recordPath: string, structural: StructuralIrDocument): void {
  validateStructuralReference(record.payload, record.owner, structural, behaviorPointer(recordPath, "payload"), record);
  const payload = structural.value(record.payload.identity, record.payload.version);
  if (payload === undefined) return;
  const fields = new Set(payload.fields.map((field) => field.name));
  const expected = [...fields].sort(behaviorCompareText);
  for (const [index, name] of record.dedupKey.entries()) {
    if (!fields.has(name)) {
      behaviorFail("invalid_dedup_key", behaviorPointer(behaviorPointer(recordPath, "dedupKey"), index), "dedupKey entries must name direct fields of the exact payload Value.", {
        ...sourceDetails(record),
        expected,
        actual: name,
      });
    }
  }
}

export function validateBehaviorCatalog(
  structural: StructuralIrDocument,
  catalog: ParsedBehaviorCatalog,
): void {
  const records = new Map<string, BehaviorDefinition>();
  for (const record of [...catalog.functions, ...catalog.actions, ...catalog.effects]) {
    records.set(behaviorReferenceKey({ kind: record.kind, identity: record.identity, version: record.version }), record);
  }
  const exportKeys = new Set(catalog.behaviorExports.map(behaviorReferenceKey));
  const recordPaths = catalog.recordPaths;

  for (const record of records.values()) {
    const key = behaviorReferenceKey({ kind: record.kind, identity: record.identity, version: record.version });
    const recordPath = referenceAtPath({ kind: record.kind, identity: record.identity, version: record.version }, recordPaths);
    if (!exportKeys.has(key)) {
      behaviorFail("behavior_export_mismatch", recordPath, "every behavior definition must appear in behaviorExports.", {
        ...sourceDetails(record),
        expected: "exact behaviorExports member",
        actual: "missing",
      });
    }
    if (structural.module(record.owner.identity, record.owner.version) === undefined) {
      behaviorFail("missing_behavior_owner", behaviorPointer(recordPath, "owner"), "behavior owner must be an exact module revision in the structural document.", {
        ...sourceDetails(record),
        expected: "existing module revision",
        actual: record.owner,
      });
    }
  }

  for (const reference of catalog.behaviorExports) {
    if (!records.has(behaviorReferenceKey(reference))) {
      behaviorFail("missing_behavior_definition", EXTENSION_PATH + "/behaviorExports", "every behaviorExports member must have exactly one behavior record.", {
        kind: reference.kind,
        identity: reference.identity,
        version: reference.version,
        expected: "exact behavior definition",
        actual: "missing",
      });
    }
  }

  for (const record of catalog.functions) {
    const reference = { kind: record.kind, identity: record.identity, version: record.version };
    validateFunction(record, referenceAtPath(reference, recordPaths), structural, records, exportKeys);
  }
  for (const record of catalog.actions) {
    const reference = { kind: record.kind, identity: record.identity, version: record.version };
    validateAction(record, referenceAtPath(reference, recordPaths), structural, records, exportKeys);
  }
  for (const record of catalog.effects) {
    const reference = { kind: record.kind, identity: record.identity, version: record.version };
    validateEffect(record, referenceAtPath(reference, recordPaths), structural);
  }
}
