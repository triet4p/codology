import type { StructuralKey } from "./structural-types.js";
import {
  behaviorCompareText,
  behaviorFail,
  behaviorPointer,
  behaviorValueType,
  isBehaviorRecord,
} from "./behavior-types.js";

export interface BehaviorParseContext {
  readonly identity: string;
  readonly version: string;
  readonly owner: StructuralKey;
  readonly kind: string;
}

export function closedBehaviorObject(
  value: unknown,
  path: string,
  required: readonly string[],
  description: string,
  details: BehaviorParseContext | undefined = undefined,
): Record<string, unknown> {
  if (!isBehaviorRecord(value)) {
    return behaviorFail("invalid_behavior_document", path, `${description} must be an object.`, {
      ...details,
      expected: "object",
      actual: behaviorValueType(value),
    });
  }
  const allowed = new Set(required);
  const unknown = Object.keys(value).filter((property) => !allowed.has(property)).sort(behaviorCompareText);
  const unknownProperty = unknown[0];
  if (unknownProperty !== undefined) {
    return behaviorFail("unknown_behavior_field", behaviorPointer(path, unknownProperty), `unknown property in ${description}.`, {
      ...details,
      expected: [...required].sort(behaviorCompareText),
      actual: unknownProperty,
    });
  }
  const missing = required.filter((property) => !Object.hasOwn(value, property)).sort(behaviorCompareText);
  const missingProperty = missing[0];
  if (missingProperty !== undefined) {
    return behaviorFail(
      "missing_behavior_field",
      behaviorPointer(path, missingProperty),
      `required property is missing from ${description}.`,
      { ...details, expected: "present property", actual: "missing" },
    );
  }
  return value;
}

export function behaviorArray(value: unknown, path: string, description: string): readonly unknown[] {
  if (!Array.isArray(value)) {
    return behaviorFail("invalid_behavior_document", path, `${description} must be an array.`, {
      expected: "array",
      actual: behaviorValueType(value),
    });
  }
  return value;
}

export function behaviorString(
  value: unknown,
  path: string,
  details: BehaviorParseContext | undefined = undefined,
): string {
  if (typeof value !== "string" || value.trim().length === 0) {
    return behaviorFail("invalid_behavior_value", path, "behavior strings must be non-empty.", {
      ...details,
      expected: "non-empty string",
      actual: value,
    });
  }
  return value;
}
