import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  BehaviorIrDocument,
  BehaviorIrError,
  StructuralIrDocument,
  type ActionDefinition,
  type ApprovalDefinition,
  type ApprovalPredicate,
  type BehaviorTypeDescriptor,
  type EffectDefinition,
  type FunctionDefinition,
} from "./index.js";

const fixturePath = fileURLToPath(new URL("../../../../tests/fixtures/behavior-ir-reader.json", import.meta.url));
const functionOraclePath = fileURLToPath(new URL("../../../../tests/fixtures/behavior-ir-function-query.json", import.meta.url));
const actionOraclePath = fileURLToPath(new URL("../../../../tests/fixtures/behavior-ir-action-query.json", import.meta.url));
const effectOraclePath = fileURLToPath(new URL("../../../../tests/fixtures/behavior-ir-effect-query.json", import.meta.url));
const approvalOraclePath = fileURLToPath(new URL("../../../../tests/fixtures/behavior-ir-approval-query.json", import.meta.url));
const numericFixturePath = fileURLToPath(new URL("../../../../tests/fixtures/behavior-ir-approval-jcs-numbers.json", import.meta.url));
const EXTENSION = "org.codology.behavior/1";
const EXTENSION_PATH = "/extensions/org.codology.behavior~11";

interface JsonObject {
  [property: string]: unknown;
}

function isJsonObject(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function object(value: unknown): JsonObject {
  if (!isJsonObject(value)) throw new Error("expected fixture object");
  return value;
}

function array(value: unknown): unknown[] {
  if (!Array.isArray(value)) throw new Error("expected fixture array");
  return value;
}

function rawDocument(): JsonObject {
  const raw: unknown = JSON.parse(readFileSync(fixturePath, "utf8"));
  return object(raw);
}

function fixture(path: string): unknown {
  return JSON.parse(readFileSync(path, "utf8"));
}

function behavior(document: JsonObject): JsonObject {
  return object(object(document.extensions)[EXTENSION]);
}

function record(document: JsonObject, section: string, identity: string): JsonObject {
  const found = array(behavior(document)[section])
    .map(object)
    .find((candidate) => candidate.identity === identity);
  if (found === undefined) throw new Error(`fixture record ${section}/${identity} is missing`);
  return found;
}

function recordPath(document: JsonObject, section: string, identity: string): string {
  const index = array(behavior(document)[section]).findIndex((value) => object(value).identity === identity);
  if (index < 0) throw new Error(`fixture record ${section}/${identity} is missing`);
  return `${EXTENSION_PATH}/${section}/${index}`;
}

function documentText(document: JsonObject): string {
  return JSON.stringify(document);
}

function behaviorReferenceWire(reference: { readonly kind: string; readonly identity: string; readonly version: string }): JsonObject {
  return { kind: reference.kind, identity: reference.identity, version: reference.version };
}

function descriptorWire(descriptor: BehaviorTypeDescriptor): JsonObject {
  if (descriptor.kind === "scalar") return { kind: descriptor.kind, name: descriptor.name };
  return { kind: descriptor.kind, target: behaviorReferenceWire(descriptor.target) };
}

function functionWire(definition: FunctionDefinition): JsonObject {
  return {
    identity: definition.identity,
    version: definition.version,
    kind: definition.kind,
    owner: { identity: definition.owner.identity, version: definition.owner.version },
    params: definition.params.map((parameter) => ({ name: parameter.name, type: descriptorWire(parameter.type) })),
    result: descriptorWire(definition.result),
    reads: definition.reads.map(behaviorReferenceWire),
    calls: definition.calls.map(behaviorReferenceWire),
    permission: definition.permission,
    dependency: definition.dependency === null ? null : behaviorReferenceWire(definition.dependency),
  };
}

function actionWire(definition: ActionDefinition): JsonObject {
  return {
    identity: definition.identity,
    version: definition.version,
    kind: definition.kind,
    owner: { identity: definition.owner.identity, version: definition.owner.version },
    params: definition.params.map((parameter) => ({ name: parameter.name, type: descriptorWire(parameter.type) })),
    reads: definition.reads.map(behaviorReferenceWire),
    writes: definition.writes.map(behaviorReferenceWire),
    calls: definition.calls.map(behaviorReferenceWire),
    permission: definition.permission,
    commitRequirement: definition.commitRequirement,
    approval: definition.approval === null ? null : approvalWire(definition.approval),
    effects: definition.effects.map(behaviorReferenceWire),
  };
}

function effectWire(definition: EffectDefinition): JsonObject {
  return {
    identity: definition.identity,
    version: definition.version,
    kind: definition.kind,
    owner: { identity: definition.owner.identity, version: definition.owner.version },
    payload: behaviorReferenceWire(definition.payload),
    dedupKey: [...definition.dedupKey],
  };
}

function predicateWire(predicate: ApprovalPredicate): JsonObject {
  if (predicate.op === "compare") {
    const operand = predicate.right.kind === "field"
      ? { kind: "field", parameter: predicate.right.parameter, path: [...predicate.right.path] }
      : { kind: "literal", type: { kind: "scalar", name: predicate.right.type }, value: predicate.right.value };
    return {
      op: predicate.op,
      operator: predicate.operator,
      left: { kind: "field", parameter: predicate.left.parameter, path: [...predicate.left.path] },
      right: operand,
    };
  }
  if (predicate.op === "not") return { op: predicate.op, operand: predicateWire(predicate.operand) };
  return { op: predicate.op, parts: predicate.parts.map(predicateWire) };
}

function approvalWire(approval: ApprovalDefinition): JsonObject {
  return { role: approval.role, selfApproval: approval.selfApproval, when: predicateWire(approval.when) };
}
function numericLiteralResults(document: BehaviorIrDocument): readonly { readonly type: string; readonly value: unknown }[] {
  const approval = document.approval("behavior.review_request", "1.0.0");
  if (approval === null || approval === undefined || approval.when.op !== "all") {
    throw new Error("numeric fixture approval query is missing");
  }
  return approval.when.parts.map((part) => {
    if (part.op !== "compare" || part.right.kind !== "literal") {
      throw new Error("numeric fixture comparison literal is missing");
    }
    return { type: part.right.type, value: part.right.value };
  });
}

function numericParts(document: JsonObject): unknown[] {
  const approval = object(record(document, "actions", "behavior.review_request").approval);
  return array(object(approval.when).parts);
}

function noncanonicalNumericText(): string {
  let text = readFileSync(numericFixturePath, "utf8");
  const replacements: readonly (readonly [string, string])[] = [
    ["\"name\":\"float\"},\"value\":1}", "\"name\":\"float\"},\"value\":1.0}"],
    ["\"name\":\"float\"},\"value\":100000000000000000000}", "\"name\":\"float\"},\"value\":1e20}"],
    ["\"name\":\"float\"},\"value\":1e-7}", "\"name\":\"float\"},\"value\":0.0000001}"],
    ["\"name\":\"float\"},\"value\":0}", "\"name\":\"float\"},\"value\":-0.0}"],
    ["\"name\":\"int\"},\"value\":1}", "\"name\":\"int\"},\"value\":1e0}"],
    ["\"name\":\"int\"},\"value\":-7}", "\"name\":\"int\"},\"value\":-7.0}"],
  ];
  for (const [canonical, handwritten] of replacements) {
    if (!text.includes(canonical)) throw new Error("numeric fixture token is missing");
    text = text.replace(canonical, handwritten);
  }
  return text;
}

function firstApprovalComparison(document: JsonObject): JsonObject {
  const approval = object(record(document, "actions", "behavior.review_request").approval);
  const when = object(approval.when);
  const first = array(when.parts)[0];
  return object(first);
}

test("reads exporter JCS numeric literals by value and rejects invalid typed values", () => {
  const expected = [
    { type: "float", value: 1 },
    { type: "float", value: 1e20 },
    { type: "float", value: 1e-7 },
    { type: "float", value: 0 },
    { type: "int", value: 1 },
    { type: "int", value: -7 },
    { type: "int", value: 9007199254740991 },
  ];
  for (const payload of [readFileSync(numericFixturePath, "utf8"), noncanonicalNumericText()]) {
    assert.deepEqual(
      numericLiteralResults(BehaviorIrDocument.parse(payload)),
      expected,
    );
  }

  const nonintegral = object(JSON.parse(readFileSync(numericFixturePath, "utf8")));
  const parts = numericParts(nonintegral);
  object(object(parts[4]).right).value = 1.5;
  assert.throws(() => BehaviorIrDocument.parse(documentText(nonintegral)), (error: unknown) => {
    assert.ok(error instanceof BehaviorIrError);
    assert.equal(error.code, "invalid_behavior_value");
    assert.ok(error.path.endsWith("/approval/when/parts/4/right/value"));
    return true;
  });

  const unsafe = object(JSON.parse(readFileSync(numericFixturePath, "utf8")));
  const unsafeParts = numericParts(unsafe);
  object(object(unsafeParts[6]).right).value = 9007199254740992;
  assert.throws(() => BehaviorIrDocument.parse(documentText(unsafe)), (error: unknown) => {
    assert.ok(error instanceof BehaviorIrError);
    assert.equal(error.code, "invalid_behavior_value");
    return true;
  });

  const nonfinite = readFileSync(numericFixturePath, "utf8").replace(
    "\"name\":\"float\"},\"value\":1}",
    "\"name\":\"float\"},\"value\":1e400}",
  );
  assert.throws(() => BehaviorIrDocument.parse(nonfinite));
});

test("hand-authored catalog returns typed Function, Action, Effect, Approval, and permission queries", () => {
  const document = BehaviorIrDocument.parse(readFileSync(fixturePath, "utf8"));
  const functionDefinition = document.function("behavior.available_stock", "1.0.0");
  const actionDefinition = document.action("behavior.place_order", "1.0.0");
  const effectDefinition = document.effect("behavior.submit_order", "1.0.0");
  assert.ok(functionDefinition);
  assert.ok(actionDefinition);
  assert.ok(effectDefinition);
  assert.deepEqual(functionWire(functionDefinition), fixture(functionOraclePath));
  assert.deepEqual(actionWire(actionDefinition), fixture(actionOraclePath));
  assert.deepEqual(effectWire(effectDefinition), object(fixture(effectOraclePath)).effect);
  assert.equal(document.permission("Function", functionDefinition.identity, functionDefinition.version), "behavior.read_stock");
  assert.equal(document.permission("Action", actionDefinition.identity, actionDefinition.version), "behavior.orders.place");
  assert.equal(document.permission("Action", "behavior.send_order", "1.0.0"), "behavior.orders.submit");
  const approval = document.approval("behavior.review_request", "1.0.0");
  assert.ok(approval && approval !== null);
  assert.deepEqual(approvalWire(approval), fixture(approvalOraclePath));
  assert.equal(document.approval("behavior.place_order", "1.0.0"), null);
  assert.equal(document.approval("behavior.place_order", "2.0.0"), undefined);
  assert.equal(document.lookup("Effect", "behavior.submit_order", "2.0.0"), undefined);
  assert.equal(document.function("behavior.available_stock", "2.0.0"), undefined);
});

test("single-fixture metadata changes remain visible in exact queries", () => {
  const permissionChange = rawDocument();
  record(permissionChange, "functions", "behavior.available_stock").permission = "behavior.read_stock_alt";
  const permissionDocument = BehaviorIrDocument.parse(documentText(permissionChange));
  assert.equal(permissionDocument.function("behavior.available_stock", "1.0.0")?.permission, "behavior.read_stock_alt");

  const approvalChange = rawDocument();
  firstApprovalComparison(approvalChange).operator = ">";
  const approvalDocument = BehaviorIrDocument.parse(documentText(approvalChange));
  const approval = approvalDocument.approval("behavior.review_request", "1.0.0");
  assert.ok(approval && approval !== null && approval.when.op === "all");
  const first = approval.when.parts[0];
  assert.ok(first && first.op === "compare");
  assert.equal(first.operator, ">");

  const dedupChange = rawDocument();
  record(dedupChange, "effects", "behavior.submit_order").dedupKey = ["request_key"];
  const effectDocument = BehaviorIrDocument.parse(documentText(dedupChange));
  assert.deepEqual(effectDocument.effect("behavior.submit_order", "1.0.0")?.dedupKey, ["request_key"]);
});

test("behavior reader rejects the shared cross-language negative matrix with matching locations", () => {
  const cases: readonly {
    readonly mutate: (document: JsonObject) => string;
    readonly code: string;
  }[] = [
    {
      mutate: (document) => {
        behavior(document).future = true;
        return `${EXTENSION_PATH}/future`;
      },
      code: "unknown_behavior_field",
    },
    {
      mutate: (document) => {
        record(document, "functions", "behavior.available_stock").future = true;
        return `${recordPath(document, "functions", "behavior.available_stock")}/future`;
      },
      code: "unknown_behavior_field",
    },
    {
      mutate: (document) => {
        const params = array(record(document, "functions", "behavior.available_stock").params);
        object(object(params[0]).type).kind = "opaque";
        return `${recordPath(document, "functions", "behavior.available_stock")}/params/0/type/kind`;
      },
      code: "unsupported_behavior_descriptor",
    },
    {
      mutate: (document) => {
        const reads = array(record(document, "functions", "behavior.available_stock").reads);
        reads.push(JSON.parse(JSON.stringify(reads[0])));
        return `${recordPath(document, "functions", "behavior.available_stock")}/reads/1`;
      },
      code: "duplicate_behavior_reference",
    },
    {
      mutate: (document) => {
        record(document, "functions", "behavior.available_stock").kind = "Unknown";
        return `${recordPath(document, "functions", "behavior.available_stock")}/kind`;
      },
      code: "invalid_behavior_kind",
    },
    {
      mutate: (document) => {
        const params = array(record(document, "functions", "behavior.available_stock").params);
        const target = object(object(params[0]).type).target;
        object(target).kind = "Value";
        return `${recordPath(document, "functions", "behavior.available_stock")}/params/0/type/target/kind`;
      },
      code: "invalid_reference_kind",
    },
    {
      mutate: (document) => {
        const params = array(record(document, "functions", "behavior.available_stock").params);
        const target = object(object(params[1]).type).target;
        object(target).version = "2.0.0";
        return `${recordPath(document, "functions", "behavior.available_stock")}/params/1/type/target`;
      },
      code: "missing_structural_reference",
    },
    {
      mutate: (document) => {
        const calls = array(record(document, "actions", "behavior.place_order").calls);
        object(calls[0]).kind = "Effect";
        return `${recordPath(document, "actions", "behavior.place_order")}/calls/0/kind`;
      },
      code: "invalid_reference_kind",
    },
    {
      mutate: (document) => {
        const calls = array(record(document, "actions", "behavior.place_order").calls);
        calls.push(JSON.parse(JSON.stringify(calls[0])));
        return `${recordPath(document, "actions", "behavior.place_order")}/calls/1`;
      },
      code: "duplicate_behavior_reference",
    },
    {
      mutate: (document) => {
        const exports = array(behavior(document).behaviorExports);
        exports.push(JSON.parse(JSON.stringify(exports[0])));
        return `${EXTENSION_PATH}/behaviorExports/${exports.length - 1}`;
      },
      code: "duplicate_behavior_reference",
    },
    {
      mutate: (document) => {
        firstApprovalComparison(document).operator = "contains";
        return `${recordPath(document, "actions", "behavior.review_request")}/approval/when/parts/0/operator`;
      },
      code: "invalid_behavior_value",
    },
    {
      mutate: (document) => {
        const right = object(firstApprovalComparison(document).right);
        right.value = true;
        return `${recordPath(document, "actions", "behavior.review_request")}/approval/when/parts/0/right/value`;
      },
      code: "invalid_behavior_value",
    },
    {
      mutate: (document) => {
        const left = object(firstApprovalComparison(document).left);
        left.path = ["missing"];
        return `${recordPath(document, "actions", "behavior.review_request")}/approval/when/parts/0/left/path`;
      },
      code: "invalid_behavior_value",
    },
    {
      mutate: (document) => {
        object(record(document, "functions", "behavior.available_stock").dependency).version = "9.0.0";
        return `${recordPath(document, "functions", "behavior.available_stock")}/dependency`;
      },
      code: "missing_structural_reference",
    },
    {
      mutate: (document) => {
        object(record(document, "functions", "behavior.available_stock").dependency).kind = "Value";
        return `${recordPath(document, "functions", "behavior.available_stock")}/dependency/kind`;
      },
      code: "invalid_reference_kind",
    },
    {
      mutate: (document) => {
        delete record(document, "actions", "behavior.place_order").commitRequirement;
        return `${recordPath(document, "actions", "behavior.place_order")}/commitRequirement`;
      },
      code: "missing_behavior_field",
    },
    {
      mutate: (document) => {
        record(document, "effects", "behavior.submit_order").dedupKey = ["request_id"];
        return `${recordPath(document, "effects", "behavior.submit_order")}/dedupKey/0`;
      },
      code: "invalid_dedup_key",
    },
    {
      mutate: (document) => {
        const calls = array(record(document, "actions", "behavior.place_order").calls);
        object(calls[0]).version = "2.0.0";
        return `${recordPath(document, "actions", "behavior.place_order")}/calls`;
      },
      code: "missing_behavior_reference",
    },
    {
      mutate: (document) => {
        const right = object(firstApprovalComparison(document).right);
        object(right.type).name = "str";
        return `${recordPath(document, "actions", "behavior.review_request")}/approval/when/parts/0/right/value`;
      },
      code: "invalid_behavior_value",
    },
  ];

  for (const entry of cases) {
    const document = rawDocument();
    const expectedPath = entry.mutate(document);
    assert.throws(() => BehaviorIrDocument.parse(documentText(document)), (error: unknown) => {
      assert.ok(error instanceof BehaviorIrError);
      assert.equal(error.code, entry.code);
      assert.equal(error.path, expectedPath);
      return true;
    });
  }
});

test("behavior reader rejects executable and live authority fields", () => {
  const cases: readonly {
    readonly mutate: (document: JsonObject) => string;
  }[] = [
    {
      mutate: (document) => {
        behavior(document).handler = "inert test data";
        return `${EXTENSION_PATH}/handler`;
      },
    },
    {
      mutate: (document) => {
        record(document, "functions", "behavior.available_stock").code = "inert test data";
        return `${recordPath(document, "functions", "behavior.available_stock")}/code`;
      },
    },
    {
      mutate: (document) => {
        record(document, "actions", "behavior.place_order").credentials = "inert test data";
        return `${recordPath(document, "actions", "behavior.place_order")}/credentials`;
      },
    },
    {
      mutate: (document) => {
        record(document, "actions", "behavior.place_order").session = "inert test data";
        return `${recordPath(document, "actions", "behavior.place_order")}/session`;
      },
    },
    {
      mutate: (document) => {
        record(document, "actions", "behavior.place_order").grants = "inert test data";
        return `${recordPath(document, "actions", "behavior.place_order")}/grants`;
      },
    },
    {
      mutate: (document) => {
        record(document, "effects", "behavior.submit_order").connection = "inert test data";
        return `${recordPath(document, "effects", "behavior.submit_order")}/connection`;
      },
    },
    {
      mutate: (document) => {
        record(document, "effects", "behavior.submit_order").configSecret = "inert test data";
        return `${recordPath(document, "effects", "behavior.submit_order")}/configSecret`;
      },
    },
    {
      mutate: (document) => {
        behavior(document).intent = "inert test data";
        return `${EXTENSION_PATH}/intent`;
      },
    },
    {
      mutate: (document) => {
        behavior(document).ledger = "inert test data";
        return `${EXTENSION_PATH}/ledger`;
      },
    },
    {
      mutate: (document) => {
        behavior(document).receipt = "inert test data";
        return `${EXTENSION_PATH}/receipt`;
      },
    },
    {
      mutate: (document) => {
        behavior(document).execution = "inert test data";
        return `${EXTENSION_PATH}/execution`;
      },
    },
  ];

  for (const entry of cases) {
    const document = rawDocument();
    const expectedPath = entry.mutate(document);
    assert.throws(() => BehaviorIrDocument.parse(documentText(document)), (error: unknown) => {
      assert.ok(error instanceof BehaviorIrError);
      assert.equal(error.code, "unknown_behavior_field");
      assert.equal(error.path, expectedPath);
      return true;
    });
  }

  for (const field of [
    "password",
    "secret",
    "token",
    "apiKey",
    "privateKey",
    "principal",
    "database",
    "connectionString",
    "liveGrant",
    "authorization",
    "roleBinding",
  ]) {
    const document = rawDocument();
    behavior(document)[field] = "inert test data";
    assert.throws(() => BehaviorIrDocument.parse(documentText(document)), (error: unknown) => {
      assert.ok(error instanceof BehaviorIrError);
      assert.equal(error.code, "unknown_behavior_field");
      assert.equal(error.path, `${EXTENSION_PATH}/${field}`);
      return true;
    });
  }
});

test("structural-only and future behavior documents do not yield silent catalogs", () => {
  const structuralOnly = rawDocument();
  delete structuralOnly.extensions;
  const source = documentText(structuralOnly);
  assert.ok(StructuralIrDocument.parse(source).modules.length > 0);
  assert.throws(() => BehaviorIrDocument.parse(source), (error: unknown) => {
    assert.ok(error instanceof BehaviorIrError);
    assert.equal(error.code, "behavior_extension_missing");
    assert.equal(error.path, "/extensions");
    return true;
  });

  const future = rawDocument();
  const extensions = object(future.extensions);
  extensions["org.codology.behavior/2"] = extensions[EXTENSION];
  delete extensions[EXTENSION];
  assert.throws(() => BehaviorIrDocument.parse(documentText(future)), (error: unknown) => {
    assert.ok(error instanceof BehaviorIrError);
    assert.equal(error.code, "unsupported_behavior_extension");
    assert.equal(error.path, "/extensions/org.codology.behavior~12");
    return true;
  });

  const unknownField = rawDocument();
  behavior(unknownField).future = true;
  assert.ok(StructuralIrDocument.parse(documentText(unknownField)).modules.length > 0);
});

test("explicit empty catalog and exact owner/version edge checks remain typed", () => {
  const empty = rawDocument();
  const extension = behavior(empty);
  extension.behaviorExports = [];
  extension.functions = [];
  extension.actions = [];
  extension.effects = [];
  const catalog = BehaviorIrDocument.parse(documentText(empty));
  assert.deepEqual(catalog.behaviorExports, []);
  assert.deepEqual(catalog.functions, []);
  assert.deepEqual(catalog.actions, []);
  assert.deepEqual(catalog.effects, []);
});
