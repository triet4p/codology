import { behaviorReferenceKey, type ActionDefinition, type ApprovalDefinition, type BehaviorDefinition, type BehaviorKind, type BehaviorReference, type EffectDefinition, type FunctionDefinition } from "./behavior-types.js";
import { parseBehaviorCatalog } from "./behavior-parser.js";
import { validateBehaviorCatalog } from "./behavior-validation.js";
import { StructuralIrDocument } from "./structural.js";

export {
  BehaviorIrError,
  type ActionDefinition,
  type ApprovalAll,
  type ApprovalAny,
  type ApprovalComparison,
  type ApprovalDefinition,
  type ApprovalField,
  type ApprovalLiteral,
  type ApprovalNot,
  type ApprovalOperand,
  type ApprovalPredicate,
  type BehaviorDefinition,
  type BehaviorIrErrorCode,
  type BehaviorKind,
  type BehaviorParameter,
  type BehaviorReference,
  type BehaviorReferenceType,
  type BehaviorScalarType,
  type BehaviorTypeDescriptor,
  type EffectDefinition,
  type FunctionDefinition,
} from "./behavior-types.js";

/** A complete, fail-closed behavior `/1` catalog over structural `/2`. */
export class BehaviorIrDocument {
  readonly structural: StructuralIrDocument;
  readonly behaviorExports: readonly BehaviorReference[];
  readonly functions: readonly FunctionDefinition[];
  readonly actions: readonly ActionDefinition[];
  readonly effects: readonly EffectDefinition[];
  readonly #records: ReadonlyMap<string, BehaviorDefinition>;

  private constructor(
    structural: StructuralIrDocument,
    behaviorExports: readonly BehaviorReference[],
    functions: readonly FunctionDefinition[],
    actions: readonly ActionDefinition[],
    effects: readonly EffectDefinition[],
  ) {
    this.structural = structural;
    this.behaviorExports = behaviorExports;
    this.functions = functions;
    this.actions = actions;
    this.effects = effects;
    const records = new Map<string, BehaviorDefinition>();
    for (const definition of [...functions, ...actions, ...effects]) {
      records.set(behaviorReferenceKey({
        kind: definition.kind,
        identity: definition.identity,
        version: definition.version,
      }), definition);
    }
    this.#records = records;
    Object.freeze(this);
  }

  /** Parse and validate the complete extension without importing or executing handlers. */
  static parse(input: string): BehaviorIrDocument {
    const structural = StructuralIrDocument.parse(input);
    const rawRoot: unknown = JSON.parse(input);
    const catalog = parseBehaviorCatalog(rawRoot, input, structural);
    validateBehaviorCatalog(structural, catalog);
    return new BehaviorIrDocument(
      structural,
      catalog.behaviorExports,
      catalog.functions,
      catalog.actions,
      catalog.effects,
    );
  }

  /** Resolve only the exact kind, identity, and version requested. */
  lookup(kind: BehaviorKind, identity: string, version: string): BehaviorDefinition | undefined {
    return this.#records.get(behaviorReferenceKey({ kind, identity, version }));
  }

  /** Look up an exact Function revision without identity or version fallback. */
  function(identity: string, version: string): FunctionDefinition | undefined {
    const result = this.lookup("Function", identity, version);
    return result?.kind === "Function" ? result : undefined;
  }

  /** Look up an exact Action revision without identity or version fallback. */
  action(identity: string, version: string): ActionDefinition | undefined {
    const result = this.lookup("Action", identity, version);
    return result?.kind === "Action" ? result : undefined;
  }

  /** Look up an exact Effect revision without identity or version fallback. */
  effect(identity: string, version: string): EffectDefinition | undefined {
    const result = this.lookup("Effect", identity, version);
    return result?.kind === "Effect" ? result : undefined;
  }

  /** Return the declared permission label for an exact Function or Action. */
  permission(kind: "Function" | "Action", identity: string, version: string): string | undefined {
    const result = this.lookup(kind, identity, version);
    if (result?.kind === "Function" || result?.kind === "Action") return result.permission;
    return undefined;
  }

  /** Return explicit Action approval metadata, null when absent, or undefined for no exact Action. */
  approval(identity: string, version: string): ApprovalDefinition | null | undefined {
    return this.action(identity, version)?.approval;
  }
}

export function parseBehaviorIrDocument(input: string): BehaviorIrDocument {
  return BehaviorIrDocument.parse(input);
}
