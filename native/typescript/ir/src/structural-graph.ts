import {
  fail,
  key,
  keyOf,
  pointer,
  referenceOf,
  sameOwner,
  type DefinitionEntry,
  type PendingEdge,
  type StructuralDefinition,
  type StructuralField,
  type StructuralFieldType,
  type StructuralIrShape,
  type StructuralModule,
} from "./structural-types.js";

function definitionEntries(document: StructuralIrShape): DefinitionEntry[] {
  const result: DefinitionEntry[] = [];
  for (const [index, definition] of document.objectTypes.entries()) {
    result.push({ definition, path: pointer("/objectTypes", index) });
  }
  for (const [index, definition] of document.values.entries()) {
    result.push({ definition, path: pointer("/values", index) });
  }
  for (const [index, definition] of document.interfaces.entries()) {
    result.push({ definition, path: pointer("/interfaces", index) });
  }
  for (const [index, definition] of document.compositions.entries()) {
    result.push({ definition, path: pointer("/compositions", index) });
  }
  return result;
}

export function validateStructuralGraph(
  document: StructuralIrShape,
  pending: readonly PendingEdge[],
): void {
  const modules = new Map<string, StructuralModule>();
  const moduleVersions = new Map<string, string>();
  for (const [index, module] of document.modules.entries()) {
    const path = pointer("/modules", index);
    const previous = moduleVersions.get(module.identity);
    if (previous !== undefined) {
      fail("duplicate_identity", pointer(path, "identity"), "a document may contain one module revision per identity", {
        identity: module.identity,
        version: module.version,
        expected: previous,
        actual: module.version,
      });
    }
    moduleVersions.set(module.identity, module.version);
    modules.set(keyOf(module), module);
  }

  const definitions = new Map<string, StructuralDefinition>();
  const definitionPaths = new Map<string, string>();
  const definitionVersions = new Map<string, string>();
  const entries = definitionEntries(document);
  for (const entry of entries) {
    const definition = entry.definition;
    const previous = definitionVersions.get(definition.identity);
    if (previous !== undefined) {
      fail("duplicate_identity", pointer(entry.path, "identity"), "a document may contain one definition revision per identity", {
        identity: definition.identity,
        version: definition.version,
        kind: definition.kind,
        owner: definition.owner,
        expected: previous,
        actual: definition.version,
      });
    }
    definitionVersions.set(definition.identity, definition.version);
    const exact = keyOf(definition);
    definitions.set(exact, definition);
    definitionPaths.set(exact, entry.path);
  }

  const exportSets = new Map<string, Set<string>>();
  for (const [moduleIndex, module] of document.modules.entries()) {
    const moduleKey = keyOf(module);
    const exports = new Set<string>();
    const modulePath = pointer("/modules", moduleIndex);
    for (const [exportIndex, exported] of module.exports.entries()) {
      const exportPath = pointer(pointer(modulePath, "exports"), exportIndex);
      const target = definitions.get(keyOf(exported));
      if (target === undefined) {
        fail("missing_target", pointer(exportPath, "version"), "module export does not resolve to a definition", {
          identity: exported.identity,
          version: exported.version,
          kind: exported.kind,
          owner: key(module.identity, module.version),
          expected: exported.kind,
          actual: "missing definition",
        });
      }
      if (target.kind !== exported.kind) {
        fail("wrong_kind", pointer(exportPath, "kind"), "module export kind differs from its exact target", {
          identity: exported.identity,
          version: exported.version,
          kind: target.kind,
          owner: module,
          expected: exported.kind,
          actual: target.kind,
        });
      }
      if (!sameOwner(target.owner, module)) {
        fail("invalid_document", exportPath, "a module can export only definitions it owns", {
          identity: target.identity,
          version: target.version,
          kind: target.kind,
          owner: target.owner,
          expected: `${module.identity}@${module.version}`,
          actual: `${target.owner.identity}@${target.owner.version}`,
        });
      }
      exports.add(referenceOf(exported));
    }
    exportSets.set(moduleKey, exports);
  }

  for (const entry of entries) {
    const definition = entry.definition;
    if (!modules.has(keyOf(definition.owner))) {
      fail("missing_target", pointer(pointer(entry.path, "owner"), "version"), "definition owner is absent from the document", {
        identity: definition.owner.identity,
        version: definition.owner.version,
        kind: definition.kind,
        owner: definition.owner,
        expected: "module revision in document",
        actual: "missing module",
      });
    }
  }

  for (const edge of pending) {
    if (edge.declaredKind !== undefined && edge.declaredKind !== edge.expectedKind) {
      fail("wrong_kind", edge.kindPath ?? edge.path, "Link declares a target kind that is not allowed", {
        identity: edge.target.identity,
        version: edge.target.version,
        kind: edge.declaredKind,
        owner: edge.sourceOwner,
        expected: edge.expectedKind,
        actual: edge.declaredKind,
      });
    }
    const target = definitions.get(keyOf(edge.target));
    if (target === undefined) {
      fail("missing_target", pointer(edge.path, "version"), "structural dependency does not resolve to the exact revision", {
        identity: edge.target.identity,
        version: edge.target.version,
        kind: edge.expectedKind,
        owner: edge.sourceOwner,
        expected: edge.expectedKind,
        actual: "missing definition",
      });
    }
    if (target.kind !== edge.expectedKind) {
      fail("wrong_kind", edge.kindPath ?? edge.path, "structural dependency resolves to a different kind", {
        identity: edge.target.identity,
        version: edge.target.version,
        kind: target.kind,
        owner: target.owner,
        expected: edge.expectedKind,
        actual: target.kind,
      });
    }
    const ownerExports = exportSets.get(keyOf(target.owner));
    const exported = ownerExports?.has(referenceOf({
      kind: target.kind,
      identity: target.identity,
      version: target.version,
    })) ?? false;
    if (!sameOwner(edge.sourceOwner, target.owner) && !exported) {
      fail("not_exported", pointer(edge.path, "version"), "cross-module dependencies must target an exact owner export", {
        identity: target.identity,
        version: target.version,
        kind: target.kind,
        owner: target.owner,
        expected: "target in owner exports",
        actual: "not exported",
      });
    }
    if (edge.visibility !== undefined) {
      const expected = exported ? "exported" : "internal";
      if (edge.visibility !== expected) {
        fail("invalid_document", edge.visibilityPath ?? edge.path, "Link visibility must match its owner's export set", {
          identity: target.identity,
          version: target.version,
          kind: target.kind,
          owner: target.owner,
          expected,
          actual: edge.visibility,
        });
      }
    }
  }

  validateInterfaceConformance(document, definitions, definitionPaths);
  validateCompositions(document, definitions);
}

function sameFieldFacts(left: StructuralField, right: StructuralField): boolean {
  return (
    left.name === right.name &&
    left.required === right.required &&
    left.nullable === right.nullable &&
    left.unit === right.unit &&
    sameFieldType(left.type, right.type)
  );
}

function sameFieldType(left: StructuralFieldType, right: StructuralFieldType): boolean {
  if (left.kind !== right.kind) return false;
  switch (left.kind) {
    case "scalar":
      if (right.kind !== "scalar" || left.name !== right.name) return false;
      if (left.name === "decimal") {
        return right.name === "decimal" && left.precision === right.precision && left.scale === right.scale;
      }
      if (left.name === "money") {
        return right.name === "money" && left.currency === right.currency && left.minorUnitScale === right.minorUnitScale;
      }
      return true;
    case "enum":
      return (
        right.kind === "enum" &&
        left.open === right.open &&
        left.members.length === right.members.length &&
        left.members.every((member) => right.members.includes(member))
      );
    case "valueRef":
      return (
        right.kind === "valueRef" &&
        left.target.identity === right.target.identity &&
        left.target.version === right.target.version
      );
    case "inlineValue":
      if (right.kind !== "inlineValue" || left.fields.length !== right.fields.length) return false;
      return left.fields.every((field) => {
        const matching = right.fields.find((candidate) => candidate.name === field.name);
        return matching !== undefined && sameFieldFacts(field, matching);
      });
  }
}

function validateInterfaceConformance(
  document: StructuralIrShape,
  definitions: ReadonlyMap<string, StructuralDefinition>,
  paths: ReadonlyMap<string, string>,
): void {
  for (const objectType of document.objectTypes) {
    const objectPath = paths.get(keyOf(objectType)) ?? "/objectTypes";
    for (const implementation of objectType.implements) {
      const target = definitions.get(keyOf(implementation));
      if (target?.kind !== "Interface") continue;
      for (const contractField of target.fields) {
        const linkIndex = objectType.links.findIndex((link) => link.name === contractField.name);
        if (linkIndex >= 0) {
          fail("invalid_document", pointer(pointer(pointer(objectPath, "links"), linkIndex), "name"), "an Interface field conflicts with an ObjectType Link", {
            identity: objectType.identity,
            version: objectType.version,
            kind: objectType.kind,
            owner: objectType.owner,
            expected: "field declaration",
            actual: "Link",
          });
        }
        const fieldIndex = objectType.fields.findIndex((field) => field.name === contractField.name);
        if (fieldIndex < 0) {
          fail("invalid_document", pointer(objectPath, "fields"), "ObjectType is missing a required Interface field", {
            identity: objectType.identity,
            version: objectType.version,
            kind: objectType.kind,
            owner: objectType.owner,
            expected: contractField.name,
            actual: "missing field",
          });
        }
        const actualField = objectType.fields[fieldIndex];
        if (actualField === undefined || !sameFieldFacts(actualField, contractField)) {
          fail("invalid_document", pointer(pointer(objectPath, "fields"), fieldIndex), "Interface field facts do not match exactly", {
            identity: objectType.identity,
            version: objectType.version,
            kind: objectType.kind,
            owner: objectType.owner,
            expected: JSON.stringify([contractField.type, contractField.required, contractField.nullable, contractField.unit]),
            actual: actualField === undefined
              ? "missing field"
              : JSON.stringify([actualField.type, actualField.required, actualField.nullable, actualField.unit]),
          });
        }
      }
    }
  }
}

function validateCompositions(
  document: StructuralIrShape,
  definitions: ReadonlyMap<string, StructuralDefinition>,
): void {
  for (const [compositionIndex, composition] of document.compositions.entries()) {
    const compositionPath = pointer("/compositions", compositionIndex);
    if (composition.members.length === 0) {
      fail("invalid_document", pointer(compositionPath, "members"), "Composition members must be non-empty", {
        identity: composition.identity,
        version: composition.version,
        kind: composition.kind,
        owner: composition.owner,
        expected: "one or more ObjectType members",
        actual: "empty set",
      });
    }
    for (const [memberIndex, member] of composition.members.entries()) {
      const target = definitions.get(keyOf(member));
      if (target?.kind !== "ObjectType") continue;
      if (!target.implements.some((item) => keyOf(item) === keyOf(composition.contract))) {
        fail("invalid_document", pointer(pointer(pointer(compositionPath, "members"), memberIndex), "version"), "Composition member must explicitly implement its pinned contract", {
          identity: target.identity,
          version: target.version,
          kind: target.kind,
          owner: target.owner,
          expected: `implements ${composition.contract.identity}@${composition.contract.version}`,
          actual: "missing implements edge",
        });
      }
    }
  }
}
