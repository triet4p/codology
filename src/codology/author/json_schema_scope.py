"""Scope manifest for generated JSON Schema payloads.

The manifest separates what Draft 2020-12 assertions prove from the constraints
owned by the portable compiler/codec or by the host. It follows the layered
constraint ledger: schema PASS is never reported as a complete portable PASS.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

JSON_SCHEMA_DIALECT: Final = "https://json-schema.org/draft/2020-12/schema"
JSON_SCHEMA_PROFILE: Final = "codology.json-schema.payload/1"
SCHEMA_SUBSET: Final = (
    "asserted keywords: type, const, enum, required, properties, $defs, $ref, "
    "unevaluatedProperties, items, uniqueItems, not, anyOf, pattern; "
    "no format assertion; scope sidecar is authoritative for unproven constraints"
)

# Layer of every public S67-S69 constraint in the constraint ledger.
_CONSTRAINT_LAYERS: Final[dict[int, str]] = {
    1: "S3 portable_non_schema",
    2: "S3 portable_non_schema",
    3: "S3 portable_non_schema",
    4: "S3 portable_non_schema",
    5: "S3 portable_non_schema",
    6: "S3 portable_non_schema",
    7: "S3 portable_non_schema",
    8: "S3 portable_non_schema",
    9: "S3 portable_non_schema",
    10: "S3 portable_non_schema",
    11: "S3 portable_non_schema",
    12: "S3 portable_non_schema",
    13: "S3 portable_non_schema",
    14: "S3 portable_non_schema",
    15: "S3 portable_non_schema",
    16: "S3 portable_non_schema",
    17: "S3 portable_non_schema",
    18: "S4 host_only",
    19: "S1 schema_full",
    20: "S2 schema_partial",
    21: "S1 schema_full",
    22: "S1 schema_full",
    23: "S1 schema_full",
    24: "S1 schema_full",
    25: "S3 portable_non_schema",
    26: "S1 schema_full",
    27: "S1 schema_full",
    28: "S1 schema_full",
    29: "S2 schema_partial",
    30: "S1 schema_full",
    31: "S3 portable_non_schema",
    32: "S1 schema_full",
    33: "S1 schema_full",
    34: "S2 schema_partial",
    35: "S1 schema_full",
    36: "S1 schema_full",
    37: "S2 schema_partial",
    38: "S1 schema_full",
    39: "S3 portable_non_schema",
    40: "S2 schema_partial",
    41: "S3 portable_non_schema",
    42: "S1 schema_full",
    43: "S1 schema_full",
    44: "S2 schema_partial",
    45: "S3 portable_non_schema",
    46: "S2 schema_partial",
    47: "S3 portable_non_schema",
    48: "S2 schema_partial",
    49: "S1 schema_full",
    50: "S1 schema_full",
    51: "S3 portable_non_schema",
    52: "S2 schema_partial",
    53: "S1 schema_full",
    54: "S3 portable_non_schema",
    55: "S3 portable_non_schema",
    56: "S3 portable_non_schema",
}

# What the generated schema cannot prove for each applicable row.
_UNPROVEN_REASONS: Final[dict[int, str]] = {
    1: "IR format /2 is checked by the compiler before schema use.",
    2: "Descriptor format and presence facts are checked by the IR reader.",
    3: "Structural IR root shape and extensions are outside the payload schema.",
    4: "Module owner and exact revision graph are resolved by the IR reader.",
    5: "Export closure and visibility are IR graph facts.",
    6: "Unique definition identity and target kind are IR graph facts.",
    7: "Exact edge resolution is an IR graph fact.",
    8: "Closed core field record and duration unit are descriptor facts.",
    9: "Interface implements edges are IR graph facts.",
    10: "Composition pinned contract and members are IR graph facts.",
    11: "Value identity and anonymous inline ownership are IR facts.",
    12: "Canonical JCS bytes and duplicate IR member rejection are reader facts.",
    13: "Behavior /1 extension is not an instance payload.",
    14: "Behavior structural reference edges are not instance payload fields.",
    15: "Behavior parameter and type descriptors are IR metadata.",
    16: "Approval predicate AST type-checking is behavior-reader owned.",
    17: "Behavior set/sequence distinction is behavior-reader owned.",
    18: "Live existence, tenant/scope, grants, approval, freshness and effects are host-only.",
    20: (
        "Schema pins this exact revision by const; binding to the caller's "
        "requested definition is CLI-owned."
    ),
    25: "Host undefined is not a JSON value.",
    29: "Non-finite host float serialization is only visible to the codec.",
    31: (
        "Int64 signed 64-bit range is outside the asserted pattern subset "
        "(CE-1: schema accepts one past INT64_MAX)."
    ),
    34: "Decimal coefficient precision <= 38 and scale preservation on re-encode are codec-owned.",
    37: (
        "Money minor_unit_scale <= 38 bound and exact descriptor binding "
        "beyond pinned const are codec-owned."
    ),
    39: "Gregorian calendar day validity is outside the asserted pattern subset (CE-2).",
    40: (
        "Instant semantic offset, calendar and leap-second rules are outside "
        "the asserted pattern subset (CE-3)."
    ),
    41: "Instant semantic validity and UTC normalization are codec-owned.",
    44: "Open enum verbatim retention on re-encode is codec-owned.",
    45: (
        "Enum policy (open boolean, unique members) is mandatory descriptor "
        "metadata, not a payload assertion."
    ),
    46: (
        "Nested Value error paths and inner domain checks beyond "
        "shape/required/null/closed-enum are codec-owned."
    ),
    47: "valueRef exact IR edge and inlineValue anonymous ownership are IR graph facts.",
    48: (
        "Binding the wire ref to the caller's validated IR Link is CLI-owned; "
        "composite key shapes are not in IR /2."
    ),
    51: "Canonical ascending byte order of many links and set collections is encode-side.",
    52: "Collection element diagnostics and sequence/set choice are IR/codec-owned.",
    54: (
        "Duplicate JSON object members are invisible after JSON parse (CE-4); "
        "raw-text scanner is codec-owned."
    ),
    55: (
        "Unsupported or missing facts fail closed in the IR reader and generator; "
        "schema must never be treated as default."
    ),
    56: "Diagnostic code, pointer, expected domain and safe actual type are codec/CLI-owned.",
}

# Why a row is not applicable when the selected definition has no matching fact.
_NOT_APPLICABLE_REASONS: Final[dict[int, str]] = {
    22: "No declared fields in the selected definition.",
    23: "No declared fields in the selected definition.",
    24: "No declared fields in the selected definition.",
    26: "No bool scalar in the selected definition.",
    27: "No str scalar in the selected definition.",
    28: "No legacy int scalar in the selected definition.",
    29: "No legacy float scalar in the selected definition.",
    30: "No int64 scalar in the selected definition.",
    31: "No int64 scalar in the selected definition.",
    32: "No decimal scalar in the selected definition.",
    33: "No decimal scalar in the selected definition.",
    34: "No decimal scalar in the selected definition.",
    35: "No money scalar in the selected definition.",
    36: "No money scalar in the selected definition.",
    37: "No money scalar in the selected definition.",
    38: "No date scalar in the selected definition.",
    39: "No date scalar in the selected definition.",
    40: "No instant scalar in the selected definition.",
    41: "No instant scalar in the selected definition.",
    42: "No duration scalar in the selected definition.",
    43: "No closed enum in the selected definition.",
    44: "No open enum in the selected definition.",
    45: "No enum in the selected definition.",
    46: "No nested Value in the selected definition.",
    47: "No valueRef/inlineValue in the selected definition.",
    48: "No Link in the selected definition.",
    49: "No Link in the selected definition.",
    50: "No many-cardinality Link in the selected definition.",
    51: "No many-cardinality Link and no collection field type in the selected definition.",
    52: "Structural IR /2 declares no payload collection field type.",
}

_ALWAYS_APPLICABLE: Final[frozenset[int]] = frozenset(range(1, 19)) | frozenset(
    {19, 20, 21, 25, 53, 54, 55, 56}
)
_ALL_IDS: Final[tuple[int, ...]] = tuple(range(1, 57))

_STATUS_FULL: Final = "schema_full"
_STATUS_PARTIAL: Final = "schema_partial"
_STATUS_OUTSIDE: Final = "outside_schema"
_STATUS_HOST: Final = "host_only"
_STATUS_NA: Final = "not_applicable"


def _empty_assertions() -> dict[int, list[str]]:
    return {}


@dataclass(slots=True)
class ScopeTracker:
    """Collect applicable constraint facts and the assertions that cover them."""

    applicable: set[int] = field(default_factory=lambda: set(_ALWAYS_APPLICABLE))
    assertions: dict[int, list[str]] = field(default_factory=_empty_assertions)

    def activate(self, number: int | str, assertion: str | None = None) -> None:
        index = int(number[1:]) if isinstance(number, str) else number
        self.applicable.add(index)
        if assertion is not None:
            bucket = self.assertions.setdefault(index, [])
            if assertion not in bucket:
                bucket.append(assertion)

    def build(self, *, asserted_keywords: frozenset[str]) -> dict[str, object]:
        rows: list[dict[str, object]] = []
        asserted_ids: list[str] = []
        unproven: list[dict[str, object]] = []
        inapplicable: list[dict[str, object]] = []
        for number in _ALL_IDS:
            identifier = f"C{number:02d}"
            layer = _CONSTRAINT_LAYERS[number]
            applicable = number in self.applicable
            keywords = sorted(self.assertions.get(number, ()))
            if not applicable:
                status = _STATUS_NA
                reason = _NOT_APPLICABLE_REASONS.get(
                    number, "no matching descriptor in the selected definition"
                )
                inapplicable.append({"id": identifier, "layer": layer, "reason": reason})
            elif layer == "S1 schema_full":
                status = _STATUS_FULL
                reason = (
                    "; ".join(keywords) if keywords else "asserted by the 2020-12 schema subset"
                )
            elif layer == "S2 schema_partial":
                status = _STATUS_PARTIAL
                reason = _UNPROVEN_REASONS[number]
                unproven.append({"id": identifier, "layer": layer, "reason": reason})
            elif layer == "S4 host_only":
                status = _STATUS_HOST
                reason = _UNPROVEN_REASONS[number]
                unproven.append({"id": identifier, "layer": layer, "reason": reason})
            else:
                status = _STATUS_OUTSIDE
                reason = _UNPROVEN_REASONS[number]
                unproven.append({"id": identifier, "layer": layer, "reason": reason})
            if status in (_STATUS_FULL, _STATUS_PARTIAL):
                asserted_ids.append(identifier)
            row: dict[str, object] = {
                "id": identifier,
                "layer": layer,
                "status": status,
                "applicable": applicable,
                "reason": reason,
            }
            if keywords:
                row["assertedBy"] = keywords
            rows.append(row)
        return {
            "schemaProfile": JSON_SCHEMA_PROFILE,
            "dialect": JSON_SCHEMA_DIALECT,
            "schemaSubset": SCHEMA_SUBSET,
            "assertedKeywords": sorted(asserted_keywords),
            "completePortableValidation": False,
            "assertedConstraintIds": sorted(set(asserted_ids), key=lambda item: int(item[1:])),
            "unprovenConstraintIds": unproven,
            "notApplicableConstraintIds": inapplicable,
            "constraints": rows,
        }


__all__ = [
    "JSON_SCHEMA_DIALECT",
    "JSON_SCHEMA_PROFILE",
    "SCHEMA_SUBSET",
    "ScopeTracker",
]
