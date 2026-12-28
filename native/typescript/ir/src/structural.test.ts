import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  IrDocument,
  IrError,
  StructuralIrDocument,
  StructuralIrError,
  type StructuralIrErrorCode,
} from "./index.js";

interface JsonObject {
  [property: string]: JsonValue;
}
type JsonValue = string | number | boolean | null | JsonValue[] | JsonObject;

const fixturePath = fileURLToPath(
  new URL("../../../../tests/fixtures/structural-ir-v2-reader.json", import.meta.url),
);
const fixtureText = readFileSync(fixturePath, "utf8");
const exportedFixturePath = fileURLToPath(
  new URL("../../../../tests/fixtures/structural-ir-v2-export.json", import.meta.url),
);
const exportedFixtureText = readFileSync(exportedFixturePath, "utf8");


function extensionPurpose(value: string): string {
  const updated = fixtureText.replace('"purpose": "documentation-only"', `"purpose": ${value}`);
  if (updated === fixtureText) throw new Error("shared fixture extension purpose is missing");
  return updated;
}

function isJsonValue(value: unknown): value is JsonValue {
  if (value === null || typeof value === "string" || typeof value === "boolean" || typeof value === "number") {
    return true;
  }
  if (Array.isArray(value)) return value.every(isJsonValue);
  return typeof value === "object" && Object.values(value).every(isJsonValue);
}

function jsonObject(value: JsonValue | undefined): JsonObject {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error("expected fixture object");
  }
  return value;
}

function jsonArray(value: JsonValue | undefined): JsonValue[] {
  if (!Array.isArray(value)) throw new Error("expected fixture array");
  return value;
}

function rawDocument(): JsonObject {
  const value: unknown = JSON.parse(fixtureText);
  if (!isJsonValue(value)) throw new Error("fixture was not valid JSON data");
  return jsonObject(value);
}

function findObject(values: JsonValue[], property: string, expected: string): JsonObject {
  const found = values.map((value) => jsonObject(value)).find((item) => item[property] === expected);
  if (found === undefined) throw new Error(`fixture item ${property}=${expected} is missing`);
  return found;
}

function expectError(run: () => unknown, code: StructuralIrErrorCode, path: string): void {
  assert.throws(run, (error: unknown) => {
    assert.ok(error instanceof StructuralIrError);
    assert.equal(error.code, code);
    assert.equal(error.path, path);
    return true;
  });
}

function exportedRawDocument(): JsonObject {
  const value: unknown = JSON.parse(exportedFixtureText);
  if (!isJsonValue(value)) throw new Error("exporter fixture was not valid JSON data");
  return jsonObject(value);
}

function indexOfIdentity(values: JsonValue[], identity: string): number {
  return values.findIndex((value) => jsonObject(value).identity === identity);
}
test("shared hand-authored fixture exposes every structural metadata family", () => {
  const document = StructuralIrDocument.parse(fixtureText);
  const catalog = document.module("inventory.catalog", "1.0.0");
  assert.ok(catalog);
  assert.deepEqual(
    new Set(catalog.exports.map(({ kind, identity, version }) => `${kind}:${identity}@${version}`)),
    new Set([
      "ObjectType:inventory.product@1.0.0",
      "ObjectType:inventory.supplier@1.0.0",
      "Value:inventory.money@1.0.0",
      "Value:inventory.money_alt@1.0.0",
      "Value:inventory.tree_node@1.0.0",
    ]),
  );

  const product = document.objectType("inventory.product", "1.0.0");
  assert.ok(product);
  assert.equal(product.keyType, "SKU");
  assert.deepEqual(product.owner, { identity: "inventory.catalog", version: "1.0.0" });
  const fields = new Map(product.fields.map((field) => [field.name, field]));
  assert.deepEqual(fields.get("credit_limit")?.type, {
    kind: "valueRef",
    target: { identity: "inventory.money", version: "1.0.0" },
  });
  const receipt = fields.get("receipt_label");
  const shipping = fields.get("shipping_label");
  assert.ok(receipt?.type.kind === "inlineValue");
  assert.ok(shipping?.type.kind === "inlineValue");
  assert.deepEqual(receipt.type.fields[0], {
    name: "code",
    type: { kind: "scalar", name: "str" },
    required: true,
    nullable: false,
  });
  assert.deepEqual(shipping.type.fields[0], {
    name: "code",
    type: { kind: "scalar", name: "str" },
    required: false,
    nullable: true,
  });
  assert.equal(receipt.required, false);
  assert.equal(receipt.nullable, true);
  assert.notDeepEqual(receipt.type, shipping.type);
  assert.deepEqual(fields.get("tree")?.type, {
    kind: "valueRef",
    target: { identity: "inventory.tree_node", version: "1.0.0" },
  });

  const links = new Map(product.links.map((link) => [link.name, link]));
  assert.deepEqual(links.get("warehouse")?.target, {
    kind: "ObjectType",
    identity: "inventory.warehouse",
    version: "1.0.0",
  });
  assert.equal(links.get("warehouse")?.cardinality, "one");
  assert.equal(links.get("warehouse")?.required, true);
  assert.equal(links.get("warehouse")?.navigable, true);
  assert.equal(links.get("warehouse")?.visibility, "exported");
  assert.equal(links.get("audit")?.visibility, "internal");
  assert.equal(links.get("audit")?.cardinality, "many");
  assert.equal(links.get("audit")?.navigable, false);

  const supplier = document.objectType("inventory.supplier", "1.0.0");
  const warehouse = document.objectType("inventory.warehouse", "1.0.0");
  const lookalike = document.objectType("inventory.lookalike", "1.0.0");
  const privateNote = document.objectType("inventory.private_note", "1.0.0");
  assert.ok(supplier && warehouse && lookalike && privateNote);
  assert.equal(supplier.fields[0]?.required, true);
  assert.equal(supplier.fields[0]?.nullable, false);
  assert.deepEqual(supplier.implements, [{ identity: "inventory.supply_head", version: "1.0.0" }]);
  assert.equal(warehouse.keyType, "WH");
  assert.deepEqual(warehouse.owner, { identity: "inventory.supply", version: "1.0.0" });
  assert.deepEqual(warehouse.implements, supplier.implements);
  assert.notDeepEqual(warehouse.owner, supplier.owner);
  assert.deepEqual(lookalike.fields[0]?.type, supplier.fields[0]?.type);
  assert.deepEqual(lookalike.implements, []);
  assert.equal(privateNote.fields[0]?.required, undefined);
  assert.equal(privateNote.fields[0]?.nullable, undefined);

  const money = document.value("inventory.money", "1.0.0");
  const tree = document.value("inventory.tree_node", "1.0.0");
  assert.ok(money && tree);
  assert.equal(money.fields.find((field) => field.name === "amount")?.unit, "cents");
  assert.deepEqual(tree.fields.find((field) => field.name === "next")?.type, {
    kind: "valueRef",
    target: { identity: "inventory.tree_node", version: "1.0.0" },
  });

  const contract = document.interface("inventory.supply_head", "1.0.0");
  const composition = document.composition("inventory.supply_heads", "1.0.0");
  assert.ok(contract && composition);
  assert.deepEqual(composition.contract, { identity: contract.identity, version: contract.version });
  assert.deepEqual(composition.members, [
    { identity: "inventory.supplier", version: "1.0.0" },
    { identity: "inventory.warehouse", version: "1.0.0" },
  ]);
  assert.equal(document.lookup("inventory.warehouse", "1.1.0"), undefined);
  assert.equal(document.value("inventory.product", "1.0.0"), undefined);
});

test("JSON container depth matches shared reader boundary fixtures", () => {
  for (const shape of ["array", "object"] as const) {
    for (const depth of [1023, 1024, 1025] as const) {
      const fixturePath = fileURLToPath(
        new URL(
          `../../../../tests/fixtures/structural-ir-v2-depth-${shape}-${depth}.json`,
          import.meta.url,
        ),
      );
      const source = readFileSync(fixturePath, "utf8");
      const parse = () => StructuralIrDocument.parse(source);
      if (depth < 1025) {
        parse();
        continue;
      }

      const segment = shape === "array" ? "/0" : "/next";
      const path = `/extensions/org.example.depth~11${segment.repeat(depth - 3)}`;
      assert.throws(parse, (error: unknown) => {
        assert.ok(error instanceof StructuralIrError);
        assert.equal(error.code, "invalid_json");
        assert.equal(error.path, path);
        assert.equal(error.expected, "at most 1024 JSON container levels");
        assert.equal(error.actual, "1025");
        return true;
      });
    }
  }
});

test("extreme mixed JSON depth reports the first excess container", () => {
  const fixturePath = fileURLToPath(
    new URL(
      "../../../../tests/fixtures/structural-ir-v2-depth-mixed-4999.json",
      import.meta.url,
    ),
  );
  const source = readFileSync(fixturePath, "utf8");

  assert.throws(() => StructuralIrDocument.parse(source), (error: unknown) => {
    assert.ok(error instanceof StructuralIrError);
    assert.equal(error.code, "invalid_json");
    assert.equal(
      error.path,
      `/extensions/org.example.depth~11${"/0/next".repeat(511)}`,
    );
    assert.equal(error.expected, "at most 1024 JSON container levels");
    assert.equal(error.actual, "1025");
    return true;
  });
});

test("historical v1 reader rejects v2 without reinterpreting the document", () => {
  assert.throws(() => IrDocument.parse(fixtureText), (error: unknown) => {
    assert.ok(error instanceof IrError);
    assert.equal(error.code, "WRONG_FORMAT");
    assert.equal(error.path, "$.irFormat");
    return true;
  });
});

test("valid changes remain visible and set-valued metadata can be reordered", () => {
  const changed = rawDocument();
  const product = findObject(jsonArray(changed.objectTypes), "identity", "inventory.product");
  const warehouseLink = findObject(jsonArray(product.links), "name", "warehouse");
  warehouseLink.required = false;
  const reserve = findObject(jsonArray(product.fields), "name", "reserve_limit");
  jsonObject(reserve.type).target = { identity: "inventory.money_alt", version: "1.0.0" };
  const parsedChange = StructuralIrDocument.parse(JSON.stringify(changed));
  const changedProduct = parsedChange.objectType("inventory.product", "1.0.0");
  assert.ok(changedProduct);
  assert.equal(changedProduct.links.find((link) => link.name === "warehouse")?.required, false);
  assert.deepEqual(
    changedProduct.fields.find((field) => field.name === "reserve_limit")?.type,
    { kind: "valueRef", target: { identity: "inventory.money_alt", version: "1.0.0" } },
  );

  const reordered = rawDocument();
  jsonArray(reordered.modules).reverse();
  jsonArray(reordered.objectTypes).reverse();
  jsonArray(reordered.values).reverse();
  jsonArray(reordered.interfaces).reverse();
  jsonArray(reordered.compositions).reverse();
  for (const module of jsonArray(reordered.modules)) jsonArray(jsonObject(module).exports).reverse();
  for (const item of jsonArray(reordered.objectTypes)) {
    const objectType = jsonObject(item);
    jsonArray(objectType.fields).reverse();
    jsonArray(objectType.links).reverse();
    jsonArray(objectType.implements).reverse();
  }
  for (const item of jsonArray(reordered.values)) jsonArray(jsonObject(item).fields).reverse();
  for (const item of jsonArray(reordered.interfaces)) jsonArray(jsonObject(item).fields).reverse();
  for (const item of jsonArray(reordered.compositions)) jsonArray(jsonObject(item).members).reverse();
  const reorderedDocument = StructuralIrDocument.parse(JSON.stringify(reordered));
  assert.deepEqual(reorderedDocument.modules, StructuralIrDocument.parse(fixtureText).modules);
  assert.deepEqual(reorderedDocument.objectTypes, StructuralIrDocument.parse(fixtureText).objectTypes);
  assert.deepEqual(reorderedDocument.values, StructuralIrDocument.parse(fixtureText).values);
  assert.deepEqual(reorderedDocument.interfaces, StructuralIrDocument.parse(fixtureText).interfaces);
  assert.deepEqual(reorderedDocument.compositions, StructuralIrDocument.parse(fixtureText).compositions);
});

test("rejects unsupported profile and missing required facts without reinterpretation", () => {
  const wrongProfile = rawDocument();
  wrongProfile.irFormat = "codology.ir.minimal/1";
  assert.throws(() => StructuralIrDocument.parse(JSON.stringify(wrongProfile)), (error: unknown) => {
    assert.ok(error instanceof StructuralIrError);
    assert.equal(error.code, "unsupported_ir_format");
    assert.equal(error.path, "/irFormat");
    assert.equal(error.expected, "codology.ir.minimal/2");
    assert.equal(error.actual, "string");
    return true;
  });

  const missingFact = rawDocument();
  const product = findObject(jsonArray(missingFact.objectTypes), "identity", "inventory.product");
  delete product.implements;
  expectError(() => StructuralIrDocument.parse(JSON.stringify(missingFact)), "invalid_document", "/objectTypes/0/implements");
  expectError(() => StructuralIrDocument.parse("null"), "invalid_document", "");
});

test("rejects duplicate identities, wrong kinds, and exact missing revisions", () => {
  const duplicate = rawDocument();
  const objects = jsonArray(duplicate.objectTypes);
  const product = findObject(objects, "identity", "inventory.product");
  objects.push(product);
  expectError(() => StructuralIrDocument.parse(JSON.stringify(duplicate)), "duplicate_identity", "/objectTypes/5/identity");

  const wrongKind = rawDocument();
  const wrongProduct = findObject(jsonArray(wrongKind.objectTypes), "identity", "inventory.product");
  const warehouseLink = findObject(jsonArray(wrongProduct.links), "name", "warehouse");
  jsonObject(warehouseLink.target).kind = "Value";
  expectError(() => StructuralIrDocument.parse(JSON.stringify(wrongKind)), "wrong_kind", "/objectTypes/0/links/2/target/kind");

  const missingVersion = rawDocument();
  const missingProduct = findObject(jsonArray(missingVersion.objectTypes), "identity", "inventory.product");
  const missingWarehouse = findObject(jsonArray(missingProduct.links), "name", "warehouse");
  jsonObject(missingWarehouse.target).version = "9.9.9";
  assert.throws(() => StructuralIrDocument.parse(JSON.stringify(missingVersion)), (error: unknown) => {
    assert.ok(error instanceof StructuralIrError);
    assert.equal(error.code, "missing_target");
    assert.equal(error.path, "/objectTypes/0/links/2/target/version");
    assert.equal(error.identity, "inventory.warehouse");
    assert.equal(error.version, "9.9.9");
    assert.equal(error.expected, "ObjectType");
    assert.equal(error.actual, "missing definition");
    return true;
  });
});

test("checks owner exports and Link visibility before exposing graph metadata", () => {
  const illegalVisibility = rawDocument();
  const product = findObject(jsonArray(illegalVisibility.objectTypes), "identity", "inventory.product");
  const audit = findObject(jsonArray(product.links), "name", "audit");
  audit.visibility = "public";
  expectError(
    () => StructuralIrDocument.parse(JSON.stringify(illegalVisibility)),
    "invalid_document",
    "/objectTypes/0/links/0/visibility",
  );

  const hidden = rawDocument();
  const supply = findObject(jsonArray(hidden.modules), "identity", "inventory.supply");
  const exports = jsonArray(supply.exports);
  const warehouseIndex = exports.findIndex(
    (item) => jsonObject(item).identity === "inventory.warehouse",
  );
  assert.notEqual(warehouseIndex, -1);
  exports.splice(warehouseIndex, 1);
  expectError(() => StructuralIrDocument.parse(JSON.stringify(hidden)), "not_exported", "/objectTypes/0/links/2/target/version");

  const missingOwner = rawDocument();
  const privateNote = findObject(jsonArray(missingOwner.objectTypes), "identity", "inventory.private_note");
  jsonObject(privateNote.owner).version = "9.9.9";
  expectError(() => StructuralIrDocument.parse(JSON.stringify(missingOwner)), "missing_target", "/objectTypes/1/owner/version");
});

test("rejects invalid exports and unknown core properties while preserving extension rules", () => {
  const wrongExportKind = rawDocument();
  const catalog = findObject(jsonArray(wrongExportKind.modules), "identity", "inventory.catalog");
  const exportedProduct = findObject(jsonArray(catalog.exports), "identity", "inventory.product");
  exportedProduct.kind = "Value";
  expectError(() => StructuralIrDocument.parse(JSON.stringify(wrongExportKind)), "wrong_kind", "/modules/0/exports/0/kind");

  const unknownProperty = rawDocument();
  findObject(jsonArray(unknownProperty.objectTypes), "identity", "inventory.product").unexpected = true;
  expectError(() => StructuralIrDocument.parse(JSON.stringify(unknownProperty)), "invalid_document", "/objectTypes/0/unexpected");

  const invalidExtension = rawDocument();
  invalidExtension.extensions = { note: { purpose: "not namespaced" } };
  expectError(() => StructuralIrDocument.parse(JSON.stringify(invalidExtension)), "invalid_document", "/extensions/note");
  const nullExtension = rawDocument();
  nullExtension.extensions = null;
  expectError(() => StructuralIrDocument.parse(JSON.stringify(nullExtension)), "invalid_document", "/extensions");
  assert.equal(StructuralIrDocument.parse(fixtureText).irFormat, "codology.ir.minimal/2");
});

test("rejects duplicate JSON properties and unsupported nested JSON edge cases", () => {
  assert.throws(
    () => StructuralIrDocument.parse('{"document":{"a/b":{"~identity":1,"~identity":2}}}'),
    (error: unknown) => {
      assert.ok(error instanceof StructuralIrError);
      assert.equal(error.code, "invalid_json");
      assert.equal(error.path, "/document/a~1b/~0identity");
      assert.equal(error.actual, "string");
      return true;
    },
  );
});

test("JSON scanner and parse diagnostics never embed input sentinels", () => {
  const secretDup = "SECRET_DUP_438";
  const duplicateText = `${fixtureText.trimEnd().slice(0, -1)},"${secretDup}":1,"${secretDup}":2}`;
  assert.throws(
    () => StructuralIrDocument.parse(duplicateText),
    (error: unknown) => {
      assert.ok(error instanceof StructuralIrError);
      assert.equal(error.code, "invalid_json");
      assert.equal(error.path, `/${secretDup}`);
      assert.equal(error.actual, "string");
      const prefix = `/${secretDup}: `;
      assert.ok(error.message.startsWith(prefix));
      assert.ok(!error.message.slice(prefix.length).includes(secretDup), error.message);
      return true;
    },
  );

  assert.throws(
    () => StructuralIrDocument.parse('{"SECRET_PARSE_438": [1,'),
    (error: unknown) => {
      assert.ok(error instanceof StructuralIrError);
      assert.equal(error.code, "invalid_json");
      assert.equal(error.path, "/SECRET_PARSE_438");
      assert.equal(error.actual, undefined);
      const prefix = "/SECRET_PARSE_438: ";
      assert.ok(error.message.startsWith(prefix));
      assert.ok(!error.message.slice(prefix.length).includes("SECRET_PARSE_438"), error.message);
      return true;
    },
  );
});

test("rejects unsupported nested JSON edge cases", () => {
  const tooDeep = rawDocument();
  const product = findObject(jsonArray(tooDeep.objectTypes), "identity", "inventory.product");
  const receipt = findObject(jsonArray(product.fields), "name", "receipt_label");
  let nested: JsonValue = { kind: "scalar", name: "str" };
  for (let index = 0; index < 129; index += 1) {
    nested = { kind: "inlineValue", fields: [{ name: "child", type: nested }] };
  }
  receipt.type = nested;
  assert.throws(() => StructuralIrDocument.parse(JSON.stringify(tooDeep)), (error: unknown) => {
    assert.ok(error instanceof StructuralIrError);
    assert.equal(error.code, "invalid_document");
    assert.ok(error.path.startsWith("/objectTypes/0/fields/2/type/fields"));
    assert.equal(error.identity, "inventory.product");
    assert.equal(error.version, "1.0.0");
    assert.equal(error.expected, "at most 128 inlineValue levels");
    return true;
  });

  const overflow = fixtureText.replace('"documentation-only"', "1e999");
  expectError(
    () => StructuralIrDocument.parse(overflow),
    "invalid_json",
    "/extensions/org.example.note~11/purpose",
  );
  expectError(() => StructuralIrDocument.parse('{"identity":"\\ud800"}'), "invalid_json", "/identity");
});

test("accepts finite JCS number values beyond integer safe range", () => {
  const accepted = [
    "9007199254740991",
    "-9007199254740991",
    "9007199254740992",
    "9007199254740993",
    "-9007199254740992",
    "-9007199254740993",
    "18446744073709551615",
    "18446744073709551616",
    "9999999999999999999999999999999999999999",
    "9007199254740993.0",
    "9007199254740993e0",
    "1.5",
    "1e308",
    "-0",
  ];
  for (const token of accepted) {
    assert.equal(StructuralIrDocument.parse(extensionPurpose(token)).irFormat, "codology.ir.minimal/2");
  }

  assert.throws(() => StructuralIrDocument.parse(extensionPurpose("1e999")), (error: unknown) => {
    assert.ok(error instanceof StructuralIrError);
    assert.equal(error.code, "invalid_json");
    assert.equal(error.path, "/extensions/org.example.note~11/purpose");
    return true;
  });
});

test("rejects whitespace-only structural strings but preserves nonblank spelling", () => {
  const blankKeyType = rawDocument();
  findObject(jsonArray(blankKeyType.objectTypes), "identity", "inventory.product").keyType = " \t";
  expectError(() => StructuralIrDocument.parse(JSON.stringify(blankKeyType)), "invalid_document", "/objectTypes/0/keyType");

  const blankUnit = rawDocument();
  const money = findObject(jsonArray(blankUnit.values), "identity", "inventory.money");
  findObject(jsonArray(money.fields), "name", "amount").unit = " ";
  expectError(() => StructuralIrDocument.parse(JSON.stringify(blankUnit)), "invalid_document", "/values/0/fields/0/unit");

  const blankIdentity = rawDocument();
  jsonObject(jsonArray(blankIdentity.modules)[0]).identity = " ";
  expectError(() => StructuralIrDocument.parse(JSON.stringify(blankIdentity)), "invalid_document", "/modules/0/identity");

  const padded = rawDocument();
  findObject(jsonArray(padded.objectTypes), "identity", "inventory.product").keyType = " SKU ";
  findObject(
    jsonArray(findObject(jsonArray(padded.values), "identity", "inventory.money").fields),
    "name",
    "amount",
  ).unit = " cents ";
  const paddedDocument = StructuralIrDocument.parse(JSON.stringify(padded));
  assert.equal(paddedDocument.objectType("inventory.product", "1.0.0")?.keyType, " SKU ");
  assert.equal(paddedDocument.value("inventory.money", "1.0.0")?.fields.find((field) => field.name === "amount")?.unit, " cents ");
});

test("compares inline Interface field types as sets and keeps fact mismatches strict", () => {
  const reordered = rawDocument();
  const contract = findObject(jsonArray(reordered.interfaces), "identity", "inventory.supply_head");
  findObject(jsonArray(contract.fields), "name", "name").type = {
    kind: "inlineValue",
    fields: [
      { name: "alpha", type: { kind: "scalar", name: "str" }, required: true, nullable: false },
      { name: "beta", type: { kind: "scalar", name: "int" }, required: false, nullable: true },
    ],
  };
  for (const identity of ["inventory.supplier", "inventory.warehouse"]) {
    const implementation = findObject(jsonArray(reordered.objectTypes), "identity", identity);
    findObject(jsonArray(implementation.fields), "name", "name").type = {
      kind: "inlineValue",
      fields: [
        { name: "beta", type: { kind: "scalar", name: "int" }, required: false, nullable: true },
        { name: "alpha", type: { kind: "scalar", name: "str" }, required: true, nullable: false },
      ],
    };
  }
  const parsed = StructuralIrDocument.parse(JSON.stringify(reordered));
  const nested = parsed.objectType("inventory.supplier", "1.0.0")?.fields[0]?.type;
  assert.ok(nested?.kind === "inlineValue");
  assert.deepEqual(nested.fields.map((field) => field.name), ["alpha", "beta"]);

  const mutations: Array<[string, (field: JsonObject) => void]> = [
    ["type", (field) => { jsonObject(field.type).name = "int"; }],
    ["required", (field) => { field.required = false; }],
    ["nullable", (field) => { field.nullable = true; }],
    ["unit", (field) => { field.unit = "kg"; }],
    ["presence", (field) => { delete field.nullable; }],
  ];
  for (const [, mutate] of mutations) {
    const invalid = rawDocument();
    const supplier = findObject(jsonArray(invalid.objectTypes), "identity", "inventory.supplier");
    mutate(findObject(jsonArray(supplier.fields), "name", "name"));
    expectError(
      () => StructuralIrDocument.parse(JSON.stringify(invalid)),
      "invalid_document",
      "/objectTypes/3/fields/0",
    );
  }
});

test("deep untrusted JSON returns a located invalid_json error instead of overflowing the stack", () => {
  const depth = 8000;
  const nestedArrays = `${"[".repeat(depth)}"deep"${"]".repeat(depth)}`;
  assert.throws(() => StructuralIrDocument.parse(extensionPurpose(nestedArrays)), (error: unknown) => {
    assert.ok(error instanceof StructuralIrError);
    assert.equal(error.code, "invalid_json");
    assert.ok(error.path.startsWith("/extensions/org.example.note~11/purpose"));
    return true;
  });
});

test("rejects empty and nonconforming composition membership", () => {
  const empty = rawDocument();
  const composition = findObject(jsonArray(empty.compositions), "identity", "inventory.supply_heads");
  composition.members = [];
  expectError(() => StructuralIrDocument.parse(JSON.stringify(empty)), "invalid_document", "/compositions/0/members");

  const invalidMember = rawDocument();
  const invalidComposition = findObject(jsonArray(invalidMember.compositions), "identity", "inventory.supply_heads");
  jsonArray(invalidComposition.members).push({ identity: "inventory.lookalike", version: "1.0.0" });
  assert.throws(() => StructuralIrDocument.parse(JSON.stringify(invalidMember)), (error: unknown) => {
    assert.ok(error instanceof StructuralIrError);
    assert.equal(error.code, "invalid_document");
    assert.equal(error.path, "/compositions/0/members/2/version");
    assert.equal(error.identity, "inventory.lookalike");
    return true;
  });

  const interfaceMismatch = rawDocument();
  const supplier = findObject(jsonArray(interfaceMismatch.objectTypes), "identity", "inventory.supplier");
  jsonObject(jsonArray(supplier.fields)[0]).nullable = true;
  assert.throws(() => StructuralIrDocument.parse(JSON.stringify(interfaceMismatch)), (error: unknown) => {
    assert.ok(error instanceof StructuralIrError);
    assert.equal(error.code, "invalid_document");
    assert.equal(error.identity, "inventory.supplier");
    assert.ok(error.path.startsWith("/objectTypes/"));
    return true;
  });
});

test("Python-exported structural fixture matches the complete independent ledger oracle", () => {
  const document = StructuralIrDocument.parse(exportedFixtureText);
  const catalog = document.module("inventory.catalog", "1.0.0");
  const supply = document.module("inventory.supply", "1.0.0");
  assert.ok(catalog && supply);
  assert.equal(catalog.exports.length, 6);
  assert.equal(supply.exports.length, 5);
  assert.equal(document.module("inventory.supply", "1.1.0"), undefined);

  const product = document.objectType("inventory.product", "1.0.0");
  assert.ok(product);
  assert.equal(product.keyType, "SKU");
  assert.deepEqual(product.owner, { identity: "inventory.catalog", version: "1.0.0" });
  const fields = new Map(product.fields.map((field) => [field.name, field]));
  assert.deepEqual(fields.get("credit_limit")?.type, {
    kind: "valueRef",
    target: { identity: "inventory.money", version: "1.0.0" },
  });
  assert.equal(fields.get("credit_limit")?.required, true);
  assert.equal(fields.get("credit_limit")?.nullable, false);
  assert.deepEqual(fields.get("backup_limit")?.type, {
    kind: "valueRef",
    target: { identity: "inventory.money_alt", version: "1.0.0" },
  });
  const receipt = fields.get("receipt_label");
  const shipping = fields.get("shipping_label");
  assert.ok(receipt?.type.kind === "inlineValue" && shipping?.type.kind === "inlineValue");
  assert.deepEqual(receipt.type.fields[0], {
    name: "code",
    type: { kind: "scalar", name: "str" },
    required: true,
    nullable: false,
  });
  assert.deepEqual(shipping.type.fields[0], {
    name: "code",
    type: { kind: "scalar", name: "str" },
    required: false,
    nullable: true,
  });
  assert.equal(receipt.required, false);
  assert.equal(receipt.nullable, true);
  assert.equal(shipping.required, false);
  assert.equal(shipping.nullable, true);
  assert.deepEqual(fields.get("tree")?.type, {
    kind: "valueRef",
    target: { identity: "inventory.tree_node", version: "1.0.0" },
  });

  const links = new Map(product.links.map((link) => [link.name, link]));
  assert.deepEqual(links.get("warehouse")?.target, {
    kind: "ObjectType",
    identity: "inventory.warehouse",
    version: "1.0.0",
  });
  assert.equal(links.get("warehouse")?.cardinality, "one");
  assert.equal(links.get("warehouse")?.required, true);
  assert.equal(links.get("warehouse")?.navigable, true);
  assert.equal(links.get("warehouse")?.visibility, "exported");
  assert.deepEqual(links.get("audit")?.target, {
    kind: "ObjectType",
    identity: "inventory.private_note",
    version: "1.0.0",
  });
  assert.equal(links.get("audit")?.cardinality, "many");
  assert.equal(links.get("audit")?.required, false);
  assert.equal(links.get("audit")?.navigable, false);
  assert.equal(links.get("audit")?.visibility, "internal");

  const catalogWarehouse = document.objectType("inventory.catalog_warehouse", "1.0.0");
  const warehouse = document.objectType("inventory.warehouse", "1.0.0");
  const supplier = document.objectType("inventory.supplier", "1.0.0");
  const alternate = document.objectType("inventory.alternate_supplier", "1.0.0");
  const lookalike = document.objectType("inventory.lookalike", "1.0.0");
  assert.ok(catalogWarehouse && warehouse && supplier && alternate && lookalike);
  assert.equal(catalogWarehouse.keyType, "LOCAL-WH");
  assert.equal(warehouse.keyType, "WH");
  assert.notDeepEqual(catalogWarehouse.owner, warehouse.owner);
  assert.deepEqual(supplier.implements, [{ identity: "inventory.supply_head", version: "1.0.0" }]);
  assert.deepEqual(alternate.implements, supplier.implements);
  assert.deepEqual(lookalike.fields, supplier.fields);
  assert.deepEqual(lookalike.implements, []);

  const money = document.value("inventory.money", "1.0.0");
  const moneyAlt = document.value("inventory.money_alt", "1.0.0");
  const tree = document.value("inventory.tree_node", "1.0.0");
  assert.ok(money && moneyAlt && tree);
  assert.equal(money.fields.find((field) => field.name === "amount")?.unit, "cents");
  assert.deepEqual(tree.fields.find((field) => field.name === "next")?.type, {
    kind: "valueRef",
    target: { identity: "inventory.tree_node", version: "1.0.0" },
  });
  const contract = document.interface("inventory.supply_head", "1.0.0");
  const composition = document.composition("inventory.supply_heads", "1.0.0");
  assert.ok(contract && composition);
  assert.deepEqual(composition.contract, { identity: contract.identity, version: contract.version });
  assert.deepEqual(composition.members, [
    { identity: "inventory.supplier", version: "1.0.0" },
    { identity: "inventory.warehouse", version: "1.0.0" },
  ]);
  assert.equal(
    composition.members.some((member) => member.identity === "inventory.alternate_supplier"),
    false,
  );
  assert.equal(document.objectType("inventory.product", "1.1.0"), undefined);
});

test("Python-exported structural fixture keeps valid changes visible and rejects exact edge errors", () => {
  const original = exportedRawDocument();
  const objectTypes = jsonArray(original.objectTypes);
  const productIndex = indexOfIdentity(objectTypes, "inventory.product");
  const product = jsonObject(objectTypes[productIndex]);
  const productPath = `/objectTypes/${productIndex}`;

  const missingOwner = exportedRawDocument();
  const missingOwnerProduct = jsonObject(jsonArray(missingOwner.objectTypes)[productIndex]);
  delete missingOwnerProduct.owner;
  expectError(
    () => StructuralIrDocument.parse(JSON.stringify(missingOwner)),
    "invalid_document",
    `${productPath}/owner`,
  );

  const wrongOwner = exportedRawDocument();
  const wrongOwnerProduct = jsonObject(jsonArray(wrongOwner.objectTypes)[productIndex]);
  wrongOwnerProduct.owner = { identity: "inventory.supply", version: "1.0.0" };
  const modules = jsonArray(wrongOwner.modules);
  const catalogIndex = indexOfIdentity(modules, "inventory.catalog");
  const catalogExports = jsonArray(jsonObject(modules[catalogIndex]).exports);
  const productExportIndex = indexOfIdentity(catalogExports, "inventory.product");
  expectError(
    () => StructuralIrDocument.parse(JSON.stringify(wrongOwner)),
    "invalid_document",
    `/modules/${catalogIndex}/exports/${productExportIndex}`,
  );

  const wrongOwnerVersion = exportedRawDocument();
  const wrongVersionProduct = jsonObject(jsonArray(wrongOwnerVersion.objectTypes)[productIndex]);
  jsonObject(wrongVersionProduct.owner).version = "9.9.9";
  const versionModules = jsonArray(wrongOwnerVersion.modules);
  const versionCatalogIndex = indexOfIdentity(versionModules, "inventory.catalog");
  const versionExports = jsonArray(jsonObject(versionModules[versionCatalogIndex]).exports);
  versionExports.splice(indexOfIdentity(versionExports, "inventory.product"), 1);
  expectError(
    () => StructuralIrDocument.parse(JSON.stringify(wrongOwnerVersion)),
    "missing_target",
    `${productPath}/owner/version`,
  );

  const warehouseIndex = jsonArray(product.links).findIndex(
    (value) => jsonObject(value).name === "warehouse",
  );
  const linkPath = `${productPath}/links/${warehouseIndex}/target`;
  const wrongTarget = exportedRawDocument();
  const wrongTargetProduct = jsonObject(jsonArray(wrongTarget.objectTypes)[productIndex]);
  jsonObject(jsonArray(wrongTargetProduct.links)[warehouseIndex]).target = {
    kind: "ObjectType",
    identity: "inventory.missing_warehouse",
    version: "1.0.0",
  };
  expectError(
    () => StructuralIrDocument.parse(JSON.stringify(wrongTarget)),
    "missing_target",
    `${linkPath}/version`,
  );

  const wrongTargetVersion = exportedRawDocument();
  const wrongVersionLink = jsonObject(
    jsonArray(jsonObject(jsonArray(wrongTargetVersion.objectTypes)[productIndex]).links)[warehouseIndex],
  );
  jsonObject(wrongVersionLink.target).version = "9.9.9";
  expectError(
    () => StructuralIrDocument.parse(JSON.stringify(wrongTargetVersion)),
    "missing_target",
    `${linkPath}/version`,
  );

  const wrongKind = exportedRawDocument();
  const wrongKindLink = jsonObject(
    jsonArray(jsonObject(jsonArray(wrongKind.objectTypes)[productIndex]).links)[warehouseIndex],
  );
  jsonObject(wrongKindLink.target).kind = "Value";
  expectError(
    () => StructuralIrDocument.parse(JSON.stringify(wrongKind)),
    "wrong_kind",
    `${linkPath}/kind`,
  );

  const changed = exportedRawDocument();
  const changedProduct = jsonObject(jsonArray(changed.objectTypes)[productIndex]);
  const credit = findObject(jsonArray(changedProduct.fields), "name", "credit_limit");
  credit.required = false;
  jsonObject(credit.type).target = { identity: "inventory.money_alt", version: "1.0.0" };
  const changedDocument = StructuralIrDocument.parse(JSON.stringify(changed));
  const changedField = changedDocument
    .objectType("inventory.product", "1.0.0")
    ?.fields.find((field) => field.name === "credit_limit");
  assert.equal(changedField?.required, false);
  assert.deepEqual(changedField?.type, {
    kind: "valueRef",
    target: { identity: "inventory.money_alt", version: "1.0.0" },
  });
});
