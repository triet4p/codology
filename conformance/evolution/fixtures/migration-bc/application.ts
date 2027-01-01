// Application-owned B -> C mapping for replenishment.product:
// replenishment.product@1.0.0 -> replenishment.product@2.0.0.
//
// Domain decisions:
// - reorder_target is a pure rename of target_stock: exact value, no adjustment.
// - safety_stock has no C field: absent stays absent; present values (including 0)
//   are explicitly discarded and recorded as an application-owned loss.
// - supplier/warehouse references are copied exactly by the generated skeleton.
//
// This file is checked in under conformance/evolution/fixtures/migration-bc/ and
// copied into a generated skeleton's src/application.ts; regeneration never
// overwrites it.

import type {
  MappingResult,
  ProductMapping,
  SafetyStockDisposition,
  SafetyStockPresence,
  SourceProduct,
} from "./index.js";

/** Explicit loss record for the removed B `safety_stock` field. */
export type SafetyStockLoss =
  | { readonly kind: "absent" }
  | { readonly kind: "discarded_value"; readonly value: bigint };

/** Record what the B -> C mapping loses for one source presence state. */
export function safetyStockLoss(presence: SafetyStockPresence): SafetyStockLoss {
  switch (presence.kind) {
    case "absent":
      return { kind: "absent" };
    case "present_zero":
      return { kind: "discarded_value", value: 0n };
    case "present_positive":
    case "present_negative":
      return { kind: "discarded_value", value: presence.value };
  }
}

export class ApplicationMapping implements ProductMapping {
  mapReorderTarget(source: SourceProduct): MappingResult<bigint> {
    return { ok: true, value: source.target_stock };
  }

  disposeSafetyStock(presence: SafetyStockPresence): MappingResult<SafetyStockDisposition> {
    const loss = safetyStockLoss(presence);
    if (loss.kind === "absent") {
      return { ok: true, value: "discarded" };
    }
    return { ok: true, value: "discarded" };
  }
}
