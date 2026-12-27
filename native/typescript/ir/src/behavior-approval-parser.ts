import type { StructuralField, StructuralFieldType, StructuralScalarName } from "./structural-types.js";
import type { StructuralIrDocument } from "./structural.js";
import {
  behaviorCompareText,
  behaviorFail,
  behaviorPointer,
  behaviorValueType,
  isBehaviorRecord,
  type ApprovalDefinition,
  type ApprovalField,
  type ApprovalLiteral,
  type ApprovalOperand,
  type ApprovalPredicate,
  type BehaviorParameter,
  type BehaviorReferenceType,
} from "./behavior-types.js";
import { behaviorArray, behaviorString, closedBehaviorObject, type BehaviorParseContext } from "./behavior-parse-common.js";

const LITERAL_SCALAR_NAMES = ["bool", "float", "int", "str"] as const;
const APPROVAL_OPERATORS = ["!=", "<", "<=", "==", ">", ">="] as const;
type LiteralScalar = (typeof LITERAL_SCALAR_NAMES)[number];
type ApprovalOperator = (typeof APPROVAL_OPERATORS)[number];

function isApprovalOperator(value: string): value is ApprovalOperator {
  return APPROVAL_OPERATORS.some((operator) => operator === value);
}

function isLiteralScalar(value: string): value is LiteralScalar {
  return LITERAL_SCALAR_NAMES.some((name) => name === value);
}

export function parseApproval(
  raw: unknown,
  path: string,
  params: readonly BehaviorParameter[],
  structural: StructuralIrDocument,
  header: Omit<BehaviorParseContext, "kind">,
  numberKinds: ReadonlyMap<string, "int" | "float">,
): ApprovalDefinition {
  const context: BehaviorParseContext = { ...header, kind: "Action" };
  const record = closedBehaviorObject(raw, path, ["role", "selfApproval", "when"], "approval record", context);
  const role = behaviorString(record.role, behaviorPointer(path, "role"), context);
  const selfApproval = record.selfApproval;
  if (typeof selfApproval !== "boolean") {
    behaviorFail("invalid_behavior_value", behaviorPointer(path, "selfApproval"), "selfApproval must be a boolean.", {
      ...context,
      expected: "boolean",
      actual: selfApproval,
    });
  }
  const when = parsePredicate(record.when, behaviorPointer(path, "when"), params, structural, context, numberKinds);
  return Object.freeze({ role, selfApproval, when });
}

interface PredicateVisit {
  readonly phase: "visit";
  readonly raw: unknown;
  readonly path: string;
}
interface PredicateBuildGroup {
  readonly phase: "build-group";
  readonly op: "all" | "any";
  readonly count: number;
}
interface PredicateBuildNot {
  readonly phase: "build-not";
}
type PredicateTask = PredicateVisit | PredicateBuildGroup | PredicateBuildNot;

function parsePredicate(
  raw: unknown,
  path: string,
  params: readonly BehaviorParameter[],
  structural: StructuralIrDocument,
  context: BehaviorParseContext,
  numberKinds: ReadonlyMap<string, "int" | "float">,
): ApprovalPredicate {
  const stack: PredicateTask[] = [{ phase: "visit", raw, path }];
  const results: ApprovalPredicate[] = [];
  while (stack.length > 0) {
    const task = stack.pop();
    if (task === undefined) break;
    if (task.phase === "build-group") {
      const parts = Object.freeze(results.splice(results.length - task.count, task.count));
      results.push(Object.freeze({ op: task.op, parts }));
      continue;
    }
    if (task.phase === "build-not") {
      const operand = results.pop();
      if (operand === undefined) throw new Error("approval parser stack invariant failed");
      results.push(Object.freeze({ op: "not", operand }));
      continue;
    }

    const node = predicateObject(task.raw, task.path, context);
    if (!Object.hasOwn(node, "op")) {
      behaviorFail("missing_behavior_field", behaviorPointer(task.path, "op"), "required property is missing from approval predicate.", {
        ...context,
        expected: "present property",
        actual: "missing",
      });
    }
    const op = node.op;
    if (typeof op !== "string") {
      behaviorFail("invalid_behavior_value", behaviorPointer(task.path, "op"), "approval op must be a string.", {
        ...context,
        expected: "predicate tag",
        actual: op,
      });
    }
    if (op === "compare") {
      const comparison = closedBehaviorObject(task.raw, task.path, ["op", "operator", "left", "right"], "approval comparison", context);
      const operator = comparison.operator;
      if (typeof operator !== "string" || !isApprovalOperator(operator)) {
        behaviorFail("invalid_behavior_value", behaviorPointer(task.path, "operator"), "unknown approval comparison operator.", {
          ...context,
          expected: [...APPROVAL_OPERATORS],
          actual: operator,
        });
      }
      const left = parseFieldOperand(comparison.left, behaviorPointer(task.path, "left"), params, structural, context);
      const rightPath = behaviorPointer(task.path, "right");
      const operandKind = parseOperandKind(comparison.right, rightPath, context);
      const right: ApprovalOperand = operandKind === "field"
        ? parseFieldOperand(comparison.right, rightPath, params, structural, context)
        : parseLiteralOperand(comparison.right, rightPath, context, numberKinds);
      const rightScalar = right.kind === "field" ? right.scalarType : right.type;
      if (left.scalarType !== rightScalar) {
        behaviorFail("invalid_behavior_value", rightPath, "approval operands must have the same exact scalar type.", {
          ...context,
          expected: left.scalarType,
          actual: rightScalar,
        });
      }
      if ([">", ">=", "<", "<="].some((candidate) => candidate === operator) && left.scalarType !== "int" && left.scalarType !== "float") {
        behaviorFail("invalid_behavior_value", behaviorPointer(task.path, "operator"), "ordered approval operators require int or float operands.", {
          ...context,
          expected: ["float", "int"],
          actual: left.scalarType,
        });
      }
      results.push(Object.freeze({ op: "compare", operator, left, right }));
      continue;
    }
    if (op === "all" || op === "any") {
      const group = closedBehaviorObject(task.raw, task.path, ["op", "parts"], "approval predicate group", context);
      const partsPath = behaviorPointer(task.path, "parts");
      const parts = approvalArray(group.parts, partsPath, context);
      if (parts.length < 2) {
        behaviorFail("invalid_behavior_value", partsPath, "all and any require at least two predicate parts.", {
          ...context,
          expected: "at least two predicates",
          actual: parts.length,
        });
      }
      stack.push({ phase: "build-group", op, count: parts.length });
      for (let index = parts.length - 1; index >= 0; index -= 1) {
        stack.push({ phase: "visit", raw: parts[index], path: behaviorPointer(partsPath, index) });
      }
      continue;
    }
    if (op === "not") {
      const negation = closedBehaviorObject(task.raw, task.path, ["op", "operand"], "approval negation", context);
      stack.push({ phase: "build-not" });
      stack.push({ phase: "visit", raw: negation.operand, path: behaviorPointer(task.path, "operand") });
      continue;
    }
    behaviorFail("invalid_behavior_value", behaviorPointer(task.path, "op"), "unknown approval predicate operator.", {
      ...context,
      expected: ["all", "any", "compare", "not"],
      actual: op,
    });
  }
  const predicate = results[0];
  if (predicate === undefined) throw new Error("approval parser produced no predicate");
  return predicate;
}

function predicateObject(raw: unknown, path: string, context: BehaviorParseContext): Record<string, unknown> {
  if (!isBehaviorRecord(raw)) {
    return behaviorFail("invalid_behavior_value", path, "approval predicate must be an object.", {
      ...context,
      expected: "object",
      actual: behaviorValueType(raw),
    });
  }
  return raw;
}

function approvalArray(raw: unknown, path: string, context: BehaviorParseContext): readonly unknown[] {
  if (!Array.isArray(raw)) {
    return behaviorFail("invalid_behavior_value", path, "approval parts must be an array.", {
      ...context,
      expected: "array",
      actual: behaviorValueType(raw),
    });
  }
  return raw;
}

function parseOperandKind(raw: unknown, path: string, context: BehaviorParseContext): "field" | "literal" {
  if (!isBehaviorRecord(raw)) {
    return behaviorFail("invalid_behavior_value", path, "approval operand must be an object.", {
      ...context,
      expected: "object",
      actual: behaviorValueType(raw),
    });
  }
  if (!Object.hasOwn(raw, "kind")) {
    behaviorFail("missing_behavior_field", behaviorPointer(path, "kind"), "required property is missing from approval operand.", {
      ...context,
      expected: "present property",
      actual: "missing",
    });
  }
  if (raw.kind !== "field" && raw.kind !== "literal") {
    behaviorFail("invalid_behavior_value", behaviorPointer(path, "kind"), "unknown approval operand kind.", {
      ...context,
      expected: ["field", "literal"],
      actual: raw.kind,
    });
  }
  return raw.kind;
}

function parseFieldOperand(
  raw: unknown,
  path: string,
  params: readonly BehaviorParameter[],
  structural: StructuralIrDocument,
  context: BehaviorParseContext,
): ApprovalField {
  const item = closedBehaviorObject(raw, path, ["kind", "parameter", "path"], "approval field operand", context);
  if (item.kind !== "field") {
    behaviorFail("invalid_behavior_value", behaviorPointer(path, "kind"), "approval left operand must be a field.", {
      ...context,
      expected: "field",
      actual: item.kind,
    });
  }
  const parameter = behaviorString(item.parameter, behaviorPointer(path, "parameter"), context);
  const descriptor = params.find((candidate) => candidate.name === parameter)?.type;
  if (descriptor === undefined) {
    behaviorFail("invalid_behavior_value", behaviorPointer(path, "parameter"), "approval field names an undeclared parameter.", {
      ...context,
      expected: params.map((candidate) => candidate.name).sort(behaviorCompareText),
      actual: parameter,
    });
  }
  const pathParts = stringSequence(item.path, behaviorPointer(path, "path"));
  const scalarType = resolveParameterScalar(descriptor, pathParts, structural, path, context);
  return Object.freeze({ kind: "field", parameter, path: pathParts, scalarType });
}

function stringSequence(raw: unknown, path: string): readonly string[] {
  const values = behaviorArray(raw, path, "ordered string sequence");
  return Object.freeze(values.map((value, index) => behaviorString(value, behaviorPointer(path, index))));
}

function parseLiteralOperand(
  raw: unknown,
  path: string,
  context: BehaviorParseContext,
  numberKinds: ReadonlyMap<string, "int" | "float">,
): ApprovalLiteral {
  const item = closedBehaviorObject(raw, path, ["kind", "type", "value"], "approval literal operand", context);
  if (item.kind !== "literal") {
    behaviorFail("invalid_behavior_value", behaviorPointer(path, "kind"), "approval right operand kind is invalid.", {
      ...context,
      expected: "literal",
      actual: item.kind,
    });
  }
  const typePath = behaviorPointer(path, "type");
  const descriptor = closedBehaviorObject(item.type, typePath, ["kind", "name"], "approval literal type", context);
  const name = descriptor.name;
  if (descriptor.kind !== "scalar" || typeof name !== "string" || !isLiteralScalar(name)) {
    behaviorFail("invalid_behavior_value", typePath, "approval literal type is unsupported.", {
      ...context,
      expected: [...LITERAL_SCALAR_NAMES],
      actual: name,
    });
  }
  const value = item.value;
  const valuePath = behaviorPointer(path, "value");
  const valid = name === "bool"
    ? typeof value === "boolean"
    : name === "int"
      ? typeof value === "number" && Number.isSafeInteger(value) && numberKinds.get(valuePath) === "int"
      : name === "float"
        ? typeof value === "number" && Number.isFinite(value) && numberKinds.get(valuePath) === "float"
        : typeof value === "string";
  if (!valid) {
    behaviorFail("invalid_behavior_value", valuePath, "approval literal value must have exactly its declared JSON scalar type.", {
      ...context,
      expected: name,
      actual: behaviorValueType(value),
    });
  }
  if (name === "bool" && typeof value === "boolean") {
    return Object.freeze({ kind: "literal", type: name, value });
  }
  if ((name === "int" || name === "float") && typeof value === "number") {
    return Object.freeze({ kind: "literal", type: name, value });
  }
  if (name === "str" && typeof value === "string") {
    return Object.freeze({ kind: "literal", type: name, value });
  }
  return behaviorFail("invalid_behavior_value", valuePath, "approval literal value must have exactly its declared JSON scalar type.", {
    ...context,
    expected: name,
    actual: behaviorValueType(value),
  });
}

function resolveParameterScalar(
  descriptor: BehaviorParameter["type"],
  pathParts: readonly string[],
  structural: StructuralIrDocument,
  operandPath: string,
  context: BehaviorParseContext,
): StructuralScalarName {
  const path = behaviorPointer(operandPath, "path");
  if (descriptor.kind === "scalar") {
    if (pathParts.length > 0) {
      behaviorFail("invalid_behavior_value", path, "approval field path continues through a scalar.", {
        ...context,
        expected: "empty path for scalar parameter",
        actual: pathParts,
      });
    }
    return descriptor.name;
  }
  let fields = fieldsForDescriptor(descriptor, structural);
  for (const [index, segment] of pathParts.entries()) {
    if (fields === undefined) {
      behaviorFail("invalid_behavior_value", path, "approval field path continues through a scalar.", {
        ...context,
        expected: "structured field",
        actual: segment,
      });
    }
    const field = fields.find((candidate) => candidate.name === segment);
    if (field === undefined) {
      behaviorFail("invalid_behavior_value", path, "approval field path names no declared field.", {
        ...context,
        expected: fields.map((candidate) => candidate.name),
        actual: segment,
      });
    }
    if (index === pathParts.length - 1) {
      if (field.type.kind === "scalar") return field.type.name;
      behaviorFail("invalid_behavior_value", path, "approval field path must resolve to a scalar.", {
        ...context,
        expected: "scalar field",
        actual: field.type.kind,
      });
    }
    fields = fieldsForFieldType(field.type, structural);
  }
  behaviorFail("invalid_behavior_value", path, "approval field path must resolve to a scalar.", {
    ...context,
    expected: "non-empty scalar field path",
    actual: pathParts,
  });
}

function fieldsForDescriptor(
  descriptor: BehaviorReferenceType,
  structural: StructuralIrDocument,
): readonly StructuralField[] | undefined {
  const definition = structural.lookup(descriptor.target.identity, descriptor.target.version);
  if (descriptor.target.kind === "ObjectType" && definition?.kind === "ObjectType") return definition.fields;
  if (descriptor.target.kind === "Value" && definition?.kind === "Value") return definition.fields;
  return undefined;
}

function fieldsForFieldType(
  fieldType: StructuralFieldType,
  structural: StructuralIrDocument,
): readonly StructuralField[] | undefined {
  if (fieldType.kind === "inlineValue") return fieldType.fields;
  if (fieldType.kind === "valueRef") return structural.value(fieldType.target.identity, fieldType.target.version)?.fields;
  return undefined;
}

export function collectNumberKinds(input: string): ReadonlyMap<string, "int" | "float"> {
  const kinds = new Map<string, "int" | "float">();
  let index = 0;

  function whitespace(): void {
    while (index < input.length && /\s/.test(input[index] ?? "")) index += 1;
  }

  function stringToken(): string {
    const start = index;
    index += 1;
    while (index < input.length) {
      const char = input[index];
      index += 1;
      if (char === "\\") {
        index += 1;
      } else if (char === '"') {
        const decoded: unknown = JSON.parse(input.slice(start, index));
        if (typeof decoded !== "string") throw new Error("JSON string token invariant failed");
        return decoded;
      }
    }
    throw new Error("validated JSON string token was not closed");
  }

  function visit(path: string): void {
    whitespace();
    const next = input[index];
    if (next === "{") {
      index += 1;
      whitespace();
      if (input[index] === "}") {
        index += 1;
        return;
      }
      while (index < input.length) {
        whitespace();
        const key = stringToken();
        whitespace();
        index += 1;
        visit(behaviorPointer(path, key));
        whitespace();
        if (input[index] === "}") {
          index += 1;
          return;
        }
        index += 1;
      }
      return;
    }
    if (next === "[") {
      index += 1;
      whitespace();
      if (input[index] === "]") {
        index += 1;
        return;
      }
      let itemIndex = 0;
      while (index < input.length) {
        visit(behaviorPointer(path, itemIndex));
        itemIndex += 1;
        whitespace();
        if (input[index] === "]") {
          index += 1;
          return;
        }
        index += 1;
      }
      return;
    }
    if (next === '"') {
      stringToken();
      return;
    }
    if (next === "-" || (next !== undefined && next >= "0" && next <= "9")) {
      const start = index;
      while (index < input.length && !/[\s,}\]]/.test(input[index] ?? "")) index += 1;
      const token = input.slice(start, index);
      kinds.set(path, token.includes(".") || token.includes("e") || token.includes("E") ? "float" : "int");
      return;
    }
    while (index < input.length && !/[\s,}\]]/.test(input[index] ?? "")) index += 1;
  }

  visit("");
  return kinds;
}
