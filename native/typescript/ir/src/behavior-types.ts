import type { StructuralKey, StructuralReference, StructuralScalarName } from "./structural-types.js";

export type BehaviorKind = "Action" | "Effect" | "Function";
export type BehaviorIrErrorCode =
  | "behavior_extension_missing"
  | "behavior_export_mismatch"
  | "behavior_target_not_exported"
  | "duplicate_behavior_definition"
  | "duplicate_behavior_reference"
  | "duplicate_parameter"
  | "invalid_behavior_document"
  | "invalid_behavior_kind"
  | "invalid_behavior_value"
  | "invalid_dedup_key"
  | "invalid_reference_kind"
  | "missing_behavior_definition"
  | "missing_behavior_field"
  | "missing_behavior_owner"
  | "missing_behavior_reference"
  | "missing_structural_reference"
  | "structural_target_not_exported"
  | "unknown_behavior_field"
  | "unsupported_behavior_descriptor"
  | "unsupported_behavior_extension"
  | "unsupported_scalar_type"
  | "wrong_behavior_reference_kind"
  | "wrong_structural_reference_kind";

export interface BehaviorReference extends StructuralKey {
  readonly kind: BehaviorKind;
}

export interface BehaviorScalarType {
  readonly kind: "scalar";
  readonly name: StructuralScalarName;
}

export type BehaviorReferenceType =
  | { readonly kind: "valueRef"; readonly target: StructuralReference }
  | { readonly kind: "objectRef"; readonly target: StructuralReference }
  | { readonly kind: "objectType"; readonly target: StructuralReference };

export type BehaviorTypeDescriptor = BehaviorScalarType | BehaviorReferenceType;

export type BehaviorParameterType =
  | BehaviorScalarType
  | Extract<BehaviorReferenceType, { readonly kind: "valueRef" | "objectRef" }>;

export interface BehaviorParameter {
  readonly name: string;
  readonly type: BehaviorParameterType;
}

export interface ApprovalField {
  readonly kind: "field";
  readonly parameter: string;
  readonly path: readonly string[];
  readonly scalarType: StructuralScalarName;
}

export interface ApprovalLiteral {
  readonly kind: "literal";
  readonly type: "bool" | "float" | "int" | "str";
  readonly value: boolean | number | string;
}

export type ApprovalOperand = ApprovalField | ApprovalLiteral;

export interface ApprovalComparison {
  readonly op: "compare";
  readonly operator: ">" | ">=" | "<" | "<=" | "==" | "!=";
  readonly left: ApprovalField;
  readonly right: ApprovalOperand;
}

export interface ApprovalAll {
  readonly op: "all";
  readonly parts: readonly ApprovalPredicate[];
}

export interface ApprovalAny {
  readonly op: "any";
  readonly parts: readonly ApprovalPredicate[];
}

export interface ApprovalNot {
  readonly op: "not";
  readonly operand: ApprovalPredicate;
}

export type ApprovalPredicate = ApprovalComparison | ApprovalAll | ApprovalAny | ApprovalNot;

export interface ApprovalDefinition {
  readonly role: string;
  readonly selfApproval: boolean;
  readonly when: ApprovalPredicate;
}

export interface FunctionDefinition {
  readonly kind: "Function";
  readonly identity: string;
  readonly version: string;
  readonly owner: StructuralKey;
  readonly params: readonly BehaviorParameter[];
  readonly result: BehaviorTypeDescriptor;
  readonly reads: readonly StructuralReference[];
  readonly calls: readonly BehaviorReference[];
  readonly permission: string;
  readonly dependency: StructuralReference | null;
}

export interface ActionDefinition {
  readonly kind: "Action";
  readonly identity: string;
  readonly version: string;
  readonly owner: StructuralKey;
  readonly params: readonly BehaviorParameter[];
  readonly reads: readonly StructuralReference[];
  readonly writes: readonly StructuralReference[];
  readonly calls: readonly BehaviorReference[];
  readonly permission: string;
  readonly commitRequirement: "ATOMIC" | null;
  readonly approval: ApprovalDefinition | null;
  readonly effects: readonly BehaviorReference[];
}

export interface EffectDefinition {
  readonly kind: "Effect";
  readonly identity: string;
  readonly version: string;
  readonly owner: StructuralKey;
  readonly payload: StructuralReference;
  readonly dedupKey: readonly string[];
}

export type BehaviorDefinition = FunctionDefinition | ActionDefinition | EffectDefinition;

export interface BehaviorErrorDetails {
  readonly identity?: string;
  readonly version?: string;
  readonly kind?: string;
  readonly owner?: StructuralKey;
  readonly expected?: unknown;
  readonly actual?: unknown;
}

export class BehaviorIrError extends Error {
  readonly code: BehaviorIrErrorCode;
  readonly path: string;
  readonly identity?: string;
  readonly version?: string;
  readonly kind?: string;
  readonly owner?: StructuralKey;
  readonly expected?: unknown;
  readonly actual?: unknown;

  constructor(code: BehaviorIrErrorCode, path: string, message: string, details: BehaviorErrorDetails = {}) {
    super(`${path || "/"}: ${message}`);
    this.name = "BehaviorIrError";
    this.code = code;
    this.path = path;
    if (details.identity !== undefined) this.identity = details.identity;
    if (details.version !== undefined) this.version = details.version;
    if (details.kind !== undefined) this.kind = details.kind;
    if (details.owner !== undefined) this.owner = details.owner;
    if (details.expected !== undefined) this.expected = details.expected;
    if (details.actual !== undefined) this.actual = details.actual;
  }
}

export function behaviorFail(
  code: BehaviorIrErrorCode,
  path: string,
  message: string,
  details: BehaviorErrorDetails = {},
): never {
  throw new BehaviorIrError(code, path, message, details);
}

export function behaviorPointer(path: string, part: string | number): string {
  return `${path}/${String(part).replace(/~/g, "~0").replace(/\//g, "~1")}`;
}

export function isBehaviorRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function behaviorValueType(value: unknown): string {
  if (value === null) return "null";
  if (Array.isArray(value)) return "array";
  return typeof value;
}

export function behaviorCompareText(left: string, right: string): number {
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

export function behaviorReferenceKey(reference: BehaviorReference): string {
  return JSON.stringify([reference.kind, reference.identity, reference.version]);
}
