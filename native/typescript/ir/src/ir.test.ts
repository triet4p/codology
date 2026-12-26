import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { IrDocument, IrError, parseIrDocument } from "./index.js";

interface MutableReference {
  identity: string;
  version: string;
}

interface MutableField {
  name: string;
  logicalType: string;
  required?: boolean;
  nullable?: boolean;
  unit?: string;
}

interface MutableLink {
  name: string;
  cardinality: string;
  required: boolean;
  navigable: boolean;
  visibility: string;
  target: MutableReference & { kind: string };
}

interface MutableDefinition {
  identity: string;
  version: string;
  kind: string;
  owner: MutableReference;
  exported: boolean;
  fields: MutableField[];
  links?: MutableLink[];
  implements?: MutableReference[];
}

interface MutableCorpus {
  irFormat: string;
  modules: Array<{
    identity: string;
    version: string;
    exports: Array<MutableReference & { kind: string }>;
  }>;
  objectTypes: MutableDefinition[];
  interfaces: Array<{
    identity: string;
    version: string;
    kind: string;
    owner: MutableReference;
    exported: boolean;
    fieldSpecs: MutableField[];
  }>;
  compositions: Array<{
    identity: string;
    version: string;
    kind: string;
    owner: MutableReference;
    exported: boolean;
    contract: MutableReference;
    members: MutableReference[];
  }>;
}

const corpusPath = fileURLToPath(
  new URL("../../../../conformance/corpus-a/ir/replenishment.ir.json", import.meta.url),
);
const corpusText = readFileSync(corpusPath, "utf8");
const corpus = JSON.parse(corpusText) as MutableCorpus;

function copyCorpus(): MutableCorpus {
  return JSON.parse(corpusText) as MutableCorpus;
}

function expectIrError(run: () => unknown, code: IrError["code"], path: string): void {
  assert.throws(run, (error: unknown) => {
    assert.ok(error instanceof IrError);
    assert.equal(error.code, code);
    assert.equal(error.path, path);
    return true;
  });
}

test("loads corpus A and resolves exact definitions and facts", () => {
  const document = parseIrDocument(corpusText);
  const product = document.objectType("replenishment.product", "1.0.0");
  assert.equal(document.irFormat, "codology.ir.minimal/1");
  assert.equal(document.module("replenishment.catalog", "1.0.0").exports.length, 5);
  assert.equal(product.owner.identity, "replenishment.catalog");
  assert.deepEqual(
    product.fields.map(({ name, logicalType }) => [name, logicalType]),
    [
      ["name", "str"],
      ["on_hand", "int"],
      ["reserved_stock", "int"],
      ["target_stock", "int"],
    ],
  );
  assert.deepEqual(
    product.links.map(({ name, target }) => [name, target.kind, target.identity, target.version]),
    [
      ["supplier", "ObjectType", "replenishment.supplier", "1.0.0"],
      ["warehouse", "ObjectType", "replenishment.warehouse", "1.0.0"],
    ],
  );
  assert.equal(document.objectType("replenishment.warehouse", "1.0.0").links.length, 0);
});

test("reads changed facts from a mutated document copy", () => {
  const changed = copyCorpus();
  changed.objectTypes[0]!.fields[0]!.name = "product_label";
  changed.objectTypes[0]!.links!.push({
    name: "backup_warehouse",
    cardinality: "one",
    required: false,
    navigable: true,
    visibility: "exported",
    target: {
      kind: "ObjectType",
      identity: "replenishment.warehouse",
      version: "1.0.0",
    },
  });

  const document = IrDocument.parse(JSON.stringify(changed));
  const product = document.objectType("replenishment.product", "1.0.0");
  assert.equal(product.fields[0]?.name, "product_label");
  assert.equal(product.links.at(-1)?.name, "backup_warehouse");
});

test("rejects unsupported IR format and non-object JSON roots", () => {
  const changed = copyCorpus();
  changed.irFormat = "codology.ir.minimal/latest";
  expectIrError(() => IrDocument.parse(JSON.stringify(changed)), "WRONG_FORMAT", "$.irFormat");
  expectIrError(() => IrDocument.parse("null"), "PARSE_ERROR", "$");
});

test("rejects duplicate identities independently in every definition kind", () => {
  const duplicateObject = copyCorpus();
  duplicateObject.objectTypes.push(structuredClone(duplicateObject.objectTypes[0]!));
  expectIrError(
    () => IrDocument.parse(JSON.stringify(duplicateObject)),
    "DUPLICATE_IDENTITY",
    "$.objectTypes[3]",
  );

  const duplicateInterface = copyCorpus();
  duplicateInterface.interfaces.push(structuredClone(duplicateInterface.interfaces[0]!));
  expectIrError(
    () => IrDocument.parse(JSON.stringify(duplicateInterface)),
    "DUPLICATE_IDENTITY",
    "$.interfaces[1]",
  );

  const duplicateComposition = copyCorpus();
  duplicateComposition.compositions.push(structuredClone(duplicateComposition.compositions[0]!));
  expectIrError(
    () => IrDocument.parse(JSON.stringify(duplicateComposition)),
    "DUPLICATE_IDENTITY",
    "$.compositions[1]",
  );
});

test("rejects identities duplicated across kinds and module definitions", () => {
  const crossKind = copyCorpus();
  crossKind.objectTypes.push({
    identity: "replenishment.supply_head",
    version: "1.0.0",
    kind: "ObjectType",
    owner: { identity: "replenishment.catalog", version: "1.0.0" },
    exported: true,
    fields: [],
  });
  expectIrError(
    () => IrDocument.parse(JSON.stringify(crossKind)),
    "DUPLICATE_IDENTITY",
    "$.interfaces[0]",
  );

  const moduleCollision = copyCorpus();
  moduleCollision.modules[0]!.identity = "replenishment.product";
  expectIrError(
    () => IrDocument.parse(JSON.stringify(moduleCollision)),
    "DUPLICATE_IDENTITY",
    "$.objectTypes[0]",
  );

  const interfaceLink = copyCorpus();
  interfaceLink.objectTypes[0]!.links![0]!.target = {
    kind: "Interface",
    identity: "replenishment.supply_head",
    version: "1.0.0",
  };
  expectIrError(
    () => IrDocument.parse(JSON.stringify(interfaceLink)),
    "WRONG_KIND",
    "$.objectTypes[0].links[0].target",
  );
});

test("checks owner exports only across owner boundaries", () => {
  const unexported = copyCorpus();
  const warehouseModule = {
    identity: "replenishment.warehouse_owner",
    version: "1.0.0",
    exports: [] as Array<MutableReference & { kind: string }>,
  };
  unexported.modules.push(warehouseModule);
  const unexportedWarehouse = unexported.objectTypes.find(
    (item) => item.identity === "replenishment.warehouse",
  )!;
  unexportedWarehouse.owner = {
    identity: warehouseModule.identity,
    version: warehouseModule.version,
  };
  unexportedWarehouse.exported = false;
  expectIrError(
    () => IrDocument.parse(JSON.stringify(unexported)),
    "NOT_EXPORTED",
    "$.objectTypes[0].links[1].target",
  );

  const exported = copyCorpus();
  const exportedModule = {
    identity: "replenishment.warehouse_owner",
    version: "1.0.0",
    exports: [
      {
        identity: "replenishment.warehouse",
        version: "1.0.0",
        kind: "ObjectType",
      },
    ],
  };
  exported.modules.push(exportedModule);
  const exportedWarehouse = exported.objectTypes.find(
    (item) => item.identity === "replenishment.warehouse",
  )!;
  exportedWarehouse.owner = {
    identity: exportedModule.identity,
    version: exportedModule.version,
  };
  exportedWarehouse.exported = true;
  assert.equal(
    IrDocument.parse(JSON.stringify(exported)).objectType("replenishment.warehouse", "1.0.0").exported,
    true,
  );

  const missingOwner = copyCorpus();
  missingOwner.objectTypes.find((item) => item.identity === "replenishment.warehouse")!.owner.identity =
    "replenishment.missing_module";
  expectIrError(
    () => IrDocument.parse(JSON.stringify(missingOwner)),
    "UNKNOWN_DEFINITION",
    "$.objectTypes[0].links[1].target",
  );

  const sameOwner = copyCorpus();
  sameOwner.objectTypes.find((item) => item.identity === "replenishment.warehouse")!.exported = false;
  sameOwner.modules[0]!.exports = sameOwner.modules[0]!.exports.filter(
    (item) => item.identity !== "replenishment.warehouse",
  );
  assert.equal(
    IrDocument.parse(JSON.stringify(sameOwner)).objectType("replenishment.warehouse", "1.0.0").exported,
    false,
  );
});

test("rejects missing and wrong-kind link targets", () => {
  const missingTarget = copyCorpus();
  missingTarget.objectTypes[0]!.links![0]!.target.identity = "replenishment.missing";
  expectIrError(
    () => IrDocument.parse(JSON.stringify(missingTarget)),
    "UNKNOWN_DEFINITION",
    "$.objectTypes[0].links[0].target",
  );

  const wrongKind = copyCorpus();
  wrongKind.objectTypes[0]!.links![0]!.target = {
    kind: "Composition",
    identity: "replenishment.supply_heads",
    version: "1.0.0",
  };
  expectIrError(
    () => IrDocument.parse(JSON.stringify(wrongKind)),
    "WRONG_KIND",
    "$.objectTypes[0].links[0].target",
  );
});

test("requires the fields fact and accepts absent links as empty", () => {
  const missingFields = copyCorpus();
  delete (missingFields.objectTypes[0] as Partial<MutableDefinition>).fields;
  expectIrError(
    () => IrDocument.parse(JSON.stringify(missingFields)),
    "MISSING_FACT",
    "$.objectTypes[0].fields",
  );

  const absentLinks = copyCorpus();
  delete absentLinks.objectTypes[0]!.links;
  assert.equal(IrDocument.parse(JSON.stringify(absentLinks)).objectType("replenishment.product", "1.0.0").links.length, 0);
});

test("exact revision lookups fail instead of selecting another version", () => {
  const document = IrDocument.parse(corpusText);
  expectIrError(
    () => document.objectType("replenishment.warehouse", "1.1.0"),
    "UNKNOWN_DEFINITION",
    '$lookup.ObjectType[["replenishment.warehouse","1.1.0"]]',
  );
});

test("validates exact owner modules without requiring same-owner exports", () => {
  const missingModule = copyCorpus();
  missingModule.objectTypes[0]!.owner.version = "9.9.9";
  expectIrError(
    () => IrDocument.parse(JSON.stringify(missingModule)),
    "UNKNOWN_DEFINITION",
    "$.objectTypes[0].owner",
  );

  const absentSameOwnerExport = copyCorpus();
  absentSameOwnerExport.modules[0]!.exports = absentSameOwnerExport.modules[0]!.exports.filter(
    (item) => item.identity !== "replenishment.product",
  );
  assert.equal(
    IrDocument.parse(JSON.stringify(absentSameOwnerExport))
      .objectType("replenishment.product", "1.0.0")
      .identity,
    "replenishment.product",
  );
});

test("validates implements, composition contracts, and interface field conformance", () => {
  const missingInterface = copyCorpus();
  missingInterface.objectTypes[1]!.implements![0]!.version = "9.9.9";
  expectIrError(
    () => IrDocument.parse(JSON.stringify(missingInterface)),
    "UNKNOWN_DEFINITION",
    "$.objectTypes[1].implements[0]",
  );

  const missingContract = copyCorpus();
  missingContract.compositions[0]!.contract.version = "9.9.9";
  expectIrError(
    () => IrDocument.parse(JSON.stringify(missingContract)),
    "UNKNOWN_DEFINITION",
    "$.compositions[0].contract",
  );

  const mismatchedField = copyCorpus();
  mismatchedField.interfaces[0]!.fieldSpecs[0]!.logicalType = "int";
  expectIrError(
    () => IrDocument.parse(JSON.stringify(mismatchedField)),
    "MISSING_FACT",
    "$.objectTypes[1].fields[0].logicalType",
  );
});

test("rejects interface field conformance mismatches for required and unit facts", () => {
  const requiredMismatch = copyCorpus();
  delete requiredMismatch.objectTypes[1]!.fields[0]!.required;
  expectIrError(
    () => IrDocument.parse(JSON.stringify(requiredMismatch)),
    "MISSING_FACT",
    "$.objectTypes[1].fields[0].required",
  );

  const unitMismatch = copyCorpus();
  unitMismatch.interfaces[0]!.fieldSpecs[0]!.unit = "kg";
  expectIrError(
    () => IrDocument.parse(JSON.stringify(unitMismatch)),
    "MISSING_FACT",
    "$.objectTypes[1].fields[0].unit",
  );
});

test("rejects a composition member that does not implement its contract", () => {
  const changed = copyCorpus();
  changed.compositions[0]!.members[0]!.identity = "replenishment.product";
  expectIrError(
    () => IrDocument.parse(JSON.stringify(changed)),
    "MISSING_FACT",
    "$.compositions[0].members[0]",
  );
});
