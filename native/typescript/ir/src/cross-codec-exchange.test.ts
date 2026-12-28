import assert from "node:assert/strict";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import test from "node:test";
import {
  canonicalBytes,
  decodePayloadText,
  encodePayload,
  MISSING,
  StructuralIrDocument,
  StructuralIrError,
  WIRE_FORMAT,
} from "./structural.js";
import {
  assertJsonEqual,
  definitionFromContract,
  expectCodecError,
  nativeFieldsFromWire,
  type Json,
} from "./structural-codec-fixtures.js";
import type { CodecFieldType, WireEnvelope } from "./structural-codec-types.js";
import { isRecord } from "./structural-types.js";

const FIXTURES = new URL("../../../../tests/fixtures/", import.meta.url);
const ORACLE_PATH = new URL("cross-codec-exchange-vectors.json", FIXTURES);
const EXCHANGE_DIR = new URL("exchange/", FIXTURES);
const WRITERS = ["python", "rust", "typescript"] as const;

interface ExchangeDoc {
  readonly caseId: string;
  readonly payload: string;
}
interface Expected {
  readonly decision: "accept" | "reject";
  readonly code?: string;
  readonly path?: string;
  readonly byLanguage?: { readonly [language: string]: string };
  readonly reencodedFields?: Json;
  readonly nativeKinds?: { readonly [name: string]: string };
}
interface Case {
  readonly id: string;
  readonly readerKind?: "descriptor";
  readonly contract?: { readonly [key: string]: Json };
  readonly descriptorDocument?: string;
  readonly expected: Expected;
  readonly native?: { readonly [key: string]: Json };
  readonly rawWire?: string;
}
interface Oracle {
  readonly profile: string;
  readonly definition: { readonly identity: string; readonly version: string };
  readonly caseCount: number;
  readonly cases: readonly Case[];
  readonly oracleDocuments: readonly ExchangeDoc[];
}

const SCALAR_CONSTRAINTS: Record<string, readonly string[]> = {
  str: [],
  bool: [],
  int64: [],
  decimal: ["precision", "scale"],
  money: ["currency", "minor_unit_scale"],
  date: [],
  instant: [],
  duration: [],
};
const CONTRACT_NAME_BY_TYPE: Record<string, string> = {
  String: "str",
  Boolean: "bool",
  Int64: "int64",
  Decimal: "decimal",
  Money: "money",
  Date: "date",
  Instant: "instant",
  Duration: "duration",
};
const ENUM_CONTRACT_KEYS: Record<string, true> = {
  type: true,
  field: true,
  name: true,
  required: true,
  nullable: true,
  open: true,
  members: true,
};

function assertKnownConstraints(node: Json, path = ""): void {
  if (Array.isArray(node)) {
    for (const [index, item] of node.entries()) {
      assertKnownConstraints(item, `${path}/${index}`);
    }
    return;
  }
  if (!isRecord(node)) return;
  const rawType = node["type"];
  if (typeof rawType === "string") {
    if (rawType === "Enum") {
      for (const key of Object.keys(node)) {
        assert.ok(
          Object.hasOwn(ENUM_CONTRACT_KEYS, key),
          `harness erased foreign enum constraints at ${path}/${key}`,
        );
      }
    } else if (Object.hasOwn(CONTRACT_NAME_BY_TYPE, rawType)) {
      const canonical = CONTRACT_NAME_BY_TYPE[rawType] ?? rawType;
      const allowed = SCALAR_CONSTRAINTS[canonical];
      assert.ok(allowed !== undefined, `unexpected harness scalar ${rawType}`);
      const raw = node["constraints"];
      if (raw !== undefined) {
        assert.ok(isRecord(raw), `constraints must be an object at ${path}/constraints`);
        for (const key of Object.keys(raw)) {
          assert.ok(
            allowed.includes(key),
            `harness erased foreign constraints at ${path}/constraints/${key} for ${canonical}`,
          );
        }
      }
    }
  }
  for (const [key, value] of Object.entries(node)) {
    if (key === "constraints") continue;
    assertKnownConstraints(value, `${path}/${key}`);
  }
}

function checkDescriptorCases(root: Oracle): number {
  let checked = 0;
  for (const item of root.cases) {
    if (item.readerKind !== "descriptor" || item.descriptorDocument === undefined) continue;
    const expectedCode = item.expected.byLanguage?.["typescript"] ?? item.expected.code ?? "";
    const path = item.expected.path ?? "";
    try {
      StructuralIrDocument.parse(item.descriptorDocument);
      assert.fail(`${item.id} must fail closed`);
    } catch (error) {
      assert.ok(error instanceof StructuralIrError, `${item.id} diagnostic type`);
      assert.equal(error.code, expectedCode, item.id);
      assert.equal(error.path, path, item.id);
      assert.ok(typeof error.actual !== "string" || error.actual.length <= 32, item.id);
    }
    const baseline = JSON.parse(item.descriptorDocument) as Json;
    const tokens = path.replace(/^\//, "").split("/");
    let node: Json = baseline;
    for (const token of tokens.slice(0, -1)) {
      const index = Number(token);
      if (Array.isArray(node) && Number.isInteger(index)) {
        const next = node[index];
        assert.ok(next !== undefined, `${item.id} pointer traversal`);
        node = next;
      } else if (isRecord(node) && token in node) {
        node = node[token] as Json;
      } else {
        assert.fail(`${item.id} pointer traversal`);
      }
    }
    const last = tokens[tokens.length - 1] ?? "";
    const lastIndex = Number(last);
    if (Array.isArray(node) && Number.isInteger(lastIndex)) {
      node.splice(lastIndex, 1);
    } else if (isRecord(node)) {
      delete node[last];
    } else {
      assert.fail(`${item.id} pointer traversal`);
    }
    assert.ok(StructuralIrDocument.parse(JSON.stringify(baseline)) !== undefined, `${item.id} baseline`);
    checked += 1;
  }
  return checked;
}

function nativeTag(type: CodecFieldType): string {
  switch (type.kind) {
    case "scalar":
      return type.name;
    case "enum":
      return "enum";
    case "value":
      return "value";
    case "link":
      return type.cardinality === "one" ? "WireRef" : "set<WireRef>";
    case "collection": {
      const element = type.element;
      if (element === undefined) assert.fail("missing collection element");
      return `${type.collectionKind}<${nativeTag(element)}>`;
    }
  }
}

function assertError(run: () => unknown, expected: Expected): void {
  const error = expectCodecError(run, expected.code ?? "", expected.path ?? "");
  assert.ok(typeof error.actual !== "string" || error.actual.length <= 32, "value-free diagnostic");
  assert.ok(!error.message.includes("secret"));
}

function envelope(fields: Json, root: Oracle): WireEnvelope {
  return {
    wireFormat: WIRE_FORMAT,
    identity: root.definition.identity,
    version: root.definition.version,
    fields: fields as WireEnvelope["fields"],
  };
}

function typescriptDocuments(root: Oracle): ExchangeDoc[] {
  const documents: ExchangeDoc[] = [];
  for (const item of root.cases) {
    if (item.native === undefined) continue;
    const contract = item.contract ?? {};
    assertKnownConstraints(contract);
    const def = definitionFromContract(contract, root.definition.identity, root.definition.version);
    const native = nativeFieldsFromWire(item.native, def);
    if (item.expected.decision === "reject") {
      assertError(
        () => encodePayload({ ...envelope({} as Json, root), fields: native as unknown as WireEnvelope["fields"] }, def),
        item.expected,
      );
      continue;
    }
    const encoded = encodePayload({ ...envelope({} as Json, root), fields: native as unknown as WireEnvelope["fields"] }, def);
    assertJsonEqual(encoded.fields, item.expected.reencodedFields, item.id);
    const payload = JSON.stringify(encoded);
    assert.equal(
      canonicalBytes(JSON.parse(payload) as Json, "").toString("utf8"),
      canonicalBytes(encoded, "").toString("utf8"),
      `${item.id} canonical decode identity`,
    );
    documents.push({ caseId: item.id, payload });
  }
  return documents;
}

test("TypeScript writer matches checked-in exchange documents", () => {
  const root = JSON.parse(readFileSync(ORACLE_PATH, "utf8")) as unknown as Oracle;
  const documents = typescriptDocuments(root);
  const text = JSON.stringify({ writer: "typescript", documents }, null, 2) + "\n";
  const path = new URL("typescript.json", EXCHANGE_DIR);
  if (process.env["CROSS_CODEC_REGENERATE"] === "1") {
    writeFileSync(path, text, "utf8");
    return;
  }
  assert.equal(readFileSync(path, "utf8"), text);
});

function checkDocuments(documents: readonly ExchangeDoc[], root: Oracle, canonicalIdentity: boolean): void {
  const cases = new Map(root.cases.map((item) => [item.id, item] as const));
  assert.equal(checkDescriptorCases(root), 3);
  for (const doc of documents) {
    const item = cases.get(doc.caseId);
    assert.ok(item !== undefined, `unknown case ${doc.caseId}`);
    const contract = item.contract ?? assert.fail(`${item.id} missing payload contract`);
    assertKnownConstraints(contract);
    const def = definitionFromContract(contract, root.definition.identity, root.definition.version);
    const expected = item.expected;
    if (expected.decision === "reject") {
      assertError(() => decodePayloadText(doc.payload, def), expected);
      continue;
    }
    const native = decodePayloadText(doc.payload, def);
    const encoded = encodePayload({ ...envelope({} as Json, root), fields: native as unknown as WireEnvelope["fields"] }, def);
    assertJsonEqual(encoded.fields, expected.reencodedFields, item.id);
    for (const [name, tag] of Object.entries(expected.nativeKinds ?? {})) {
      const field = def.fields.find((entry) => entry.name === name);
      assert.ok(field !== undefined, `${item.id} missing descriptor field ${name}`);
      const state = native[name];
      if (tag === "missing") {
        assert.equal(state, MISSING, `${item.id} ${name}`);
      } else if (tag === "null") {
        assert.ok(state !== undefined && state.kind === "null", `${item.id} ${name}`);
      } else if (state !== undefined && state.kind === "value") {
        assert.equal(nativeTag(field.type), tag, `${item.id} ${name}`);
      } else {
        assert.fail(`${item.id} ${name} has no native value`);
      }
    }
    if (canonicalIdentity) {
      assert.equal(
        canonicalBytes(JSON.parse(doc.payload) as Json, "").toString("utf8"),
        canonicalBytes(encoded, "").toString("utf8"),
        item.id,
      );
    }
  }
}

test("readers decode all exchange documents from all three writers", () => {
  const root = JSON.parse(readFileSync(ORACLE_PATH, "utf8")) as unknown as Oracle;
  for (const writer of WRITERS) {
    const path = new URL(`${writer}.json`, EXCHANGE_DIR);
    assert.ok(existsSync(path), `missing generated exchange file ${writer}`);
    const fixture = JSON.parse(readFileSync(path, "utf8")) as unknown as { writer: string; documents: readonly ExchangeDoc[] };
    assert.equal(fixture.writer, writer);
    assert.ok(fixture.documents.length > 0);
    checkDocuments(fixture.documents, root, true);
  }
});

test("readers decode all hand-written oracle documents", () => {
  const root = JSON.parse(readFileSync(ORACLE_PATH, "utf8")) as unknown as Oracle;
  assert.equal(root.oracleDocuments.length, 16);
  checkDocuments(root.oracleDocuments, root, false);
});

test("per-scalar foreign constraints are guarded and real descriptor reader fails closed", () => {
  const root = JSON.parse(readFileSync(ORACLE_PATH, "utf8")) as unknown as Oracle;
  const guardProbes: readonly { readonly [key: string]: Json }[] = [
    { type: "Decimal", constraints: { precision: 10, scale: 2, currency: "SECRET_PROBE" } },
    { type: "Money", constraints: { currency: "USD", minor_unit_scale: 2, precision: 4 } },
    { type: "Int64", constraints: { min: 0 } },
    { type: "Enum", open: false, members: ["ready"], format: "SECRET_PROBE" },
  ];
  for (const probe of guardProbes) {
    assert.throws(() => assertKnownConstraints(probe), /harness erased/);
  }

  interface MutableField {
    readonly name: string;
    type: {
      readonly kind: string;
      readonly name?: string;
      constraints?: { [key: string]: Json };
      readonly open?: boolean;
      readonly members?: string[];
      format?: string;
    };
    readonly required: boolean;
    readonly nullable: boolean;
  }
  interface MutableDescriptor {
    readonly objectTypes: { readonly fields: MutableField[] }[];
  }
  const docText = root.cases.find((item) => item.id === "descriptor.unknown-decimal-currency-constraint")?.descriptorDocument;
  assert.ok(docText !== undefined);
  const baseline = JSON.parse(docText) as MutableDescriptor;
  const fields = baseline.objectTypes[0]?.fields;
  assert.ok(fields !== undefined);
  if (fields[0]?.type.constraints !== undefined) delete fields[0].type.constraints["currency"];
  fields[1] = {
    name: "price",
    type: { kind: "scalar", name: "money", constraints: { currency: "USD", minor_unit_scale: 2 } },
    required: true,
    nullable: false,
  };
  fields.push(
    { name: "count", type: { kind: "scalar", name: "int64" }, required: true, nullable: false },
    { name: "status", type: { kind: "enum", open: false, members: ["ready", "done"] }, required: true, nullable: false },
  );
  assert.ok(StructuralIrDocument.parse(JSON.stringify(baseline)) !== undefined);

  const probes: readonly { readonly [key: string]: Json }[] = [
    { name: "Decimal", index: 0, constraints: { precision: 10, scale: 2, currency: "SECRET_PROBE" }, code: "invalid_descriptor", path: "/objectTypes/0/fields/0/type/constraints/currency" },
    { name: "Money", index: 1, constraints: { currency: "USD", minor_unit_scale: 2, precision: 4 }, code: "invalid_descriptor", path: "/objectTypes/0/fields/1/type/constraints/precision" },
    { name: "Int64", index: 2, constraints: { min: 0 }, code: "invalid_descriptor", path: "/objectTypes/0/fields/2/type/constraints" },
    { name: "Enum", index: 3, format: "SECRET_PROBE", code: "invalid_document", path: "/objectTypes/0/fields/3/type/format" },
  ];
  for (const probe of probes) {
    const doc = JSON.parse(JSON.stringify(baseline)) as MutableDescriptor;
    const field = doc.objectTypes[0]?.fields[Number(probe["index"])];
    assert.ok(field !== undefined, String(probe["name"]));
    if (probe["name"] === "Enum") {
      field.type.format = String(probe["format"]);
    } else {
      field.type.constraints = probe["constraints"] as { [key: string]: Json };
    }
    const source = JSON.stringify(doc);
    assert.throws(
      () => StructuralIrDocument.parse(source),
      (error: unknown) => {
        assert.ok(error instanceof StructuralIrError, String(probe["name"]));
        assert.equal(error.code, probe["code"], String(probe["name"]));
        assert.equal(error.path, probe["path"], String(probe["name"]));
        assert.ok(!`${error}`.includes("SECRET_PROBE"), String(probe["name"]));
        return true;
      },
    );
  }
});

test("nested foreign constraints are guarded at every contract level", () => {
  const foreign: { [key: string]: Json } = { precision: 10, scale: 2, currency: "SECRET_PROBE" };
  const elementContract: Json = {
    field: "amounts",
    type: "Collection",
    collectionKind: "set",
    elementType: { type: "Decimal", constraints: foreign },
  };
  const valueContract: Json = {
    field: "detail",
    type: "Value",
    valueFields: [{ field: "amount", type: "Decimal", constraints: foreign }],
  };
  const fieldsContract: Json = {
    fields: [{ field: "amount", type: "Decimal", constraints: foreign }],
  };
  const nested: readonly { readonly name: string; readonly path: string; readonly contract: Json }[] = [
    { name: "Collection element", path: "/fields/0/elementType/constraints/currency", contract: { fields: [elementContract] } },
    { name: "Value nested field", path: "/fields/0/valueFields/0/constraints/currency", contract: { fields: [valueContract] } },
    { name: "fields wrapper", path: "/fields/0/constraints/currency", contract: fieldsContract },
  ];
  for (const probe of nested) {
    assert.throws(
      () => assertKnownConstraints(probe.contract),
      (error: unknown) => {
        assert.ok(error instanceof assert.AssertionError, probe.name);
        assert.ok(error.message.includes(probe.path), `${probe.name}: ${error.message}`);
        assert.ok(error.message.includes("currency"), probe.name);
        return true;
      },
      probe.name,
    );
  }
  const doc = JSON.parse(
    readFileSync(ORACLE_PATH, "utf8"),
  ) as unknown as Oracle;
  const template = doc.cases.find((item) => item.id === "descriptor.unknown-decimal-currency-constraint")?.descriptorDocument;
  assert.ok(template !== undefined);
  const raw = JSON.parse(template) as { objectTypes: { fields: { name: string; type: Json; required: boolean; nullable: boolean }[] }[] };
  const amount = raw.objectTypes[0]?.fields[0];
  assert.ok(amount !== undefined);
  amount.type = { kind: "inlineValue", fields: [{ name: "amount", type: amount.type, required: true, nullable: false }] };
  assert.throws(
    () => StructuralIrDocument.parse(JSON.stringify(raw)),
    (error: unknown) => {
      assert.ok(error instanceof StructuralIrError, "nested descriptor diagnostic type");
      assert.equal(error.code, "invalid_descriptor");
      assert.equal(error.path, "/objectTypes/0/fields/0/type/fields/0/type/constraints/currency");
      assert.ok(!`${error}`.includes("SECRET_PROBE"));
      return true;
    },
  );
});

test("diagnostics stay value-free for invalid Unicode in raw wire", () => {
  const root = JSON.parse(readFileSync(ORACLE_PATH, "utf8")) as unknown as Oracle;
  const item = root.cases.find((caseItem) => caseItem.id === "set.lone-surrogate-raw");
  assert.ok(item?.rawWire !== undefined);
  const contract = item.contract ?? assert.fail("missing contract");
  try {
    decodePayloadText(item.rawWire, definitionFromContract(contract, root.definition.identity, root.definition.version));
    assert.fail("lone surrogate must be rejected");
  } catch (error) {
    assert.ok(error instanceof StructuralIrError);
    assert.equal(error.code, "invalid_json");
    assert.equal(error.path, "/fields/labels/0");
    assert.ok(!error.message.includes("\ud800"));
  }
});
