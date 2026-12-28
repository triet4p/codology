# Portable structural wire profile

[← Developer docs](README.md) · [Seed wire format](wire-seed-specification.md) · [Numeric, unit and time profile](numeric-unit-time-profile.md) · [Shared vectors](../../tests/fixtures/structural-wire-vectors.json)

**Profile identifier:** `codology.wire.structural/1`  
**Status:** normative design for an instance-payload profile; it is not a codec implementation or a JSON Schema. This profile pins `codology.wire.structural/1`; descriptor metadata is versioned independently in the [structural IR profile](structural-ir-profile.md).

This profile fixes how a supported, exact structural definition is represented as instance data. The linked model/IR supplies field types, constraints, presence, enum policy, target identity/version, key shape and collection semantics. A reader or writer must fail closed when those facts are missing or unsupported; it must not guess from a Python class, a JSON shape, or a newer definition. The shared fixture is the decision oracle.

A complete object-instance payload has this envelope:

```json
{
  "wireFormat": "codology.wire.structural/1",
  "identity": "replenishment.product",
  "version": "1.0.0",
  "fields": {}
}
```

`identity` and `version` identify the exact object definition; `fields` contains only that definition's instance fields. The resolved structural definition, not an extra per-value type tag, determines each field's wire type. The field-value grammars for Int64, Decimal, Money, Date, Instant and Duration are exactly those in the [numeric value profile](numeric-unit-time-profile.md); this profile does not loosen them. String and Boolean use JSON string and JSON boolean, respectively. No coercion, defaulting, truncation or loss of scale is allowed. JSON object member order and whitespace are not semantic and original input bytes are not preserved; exact value identity and the specified collection semantics are.

## 1. Independent version axes and legacy policy

| Axis | Where it appears | Meaning |
|---|---|---|
| Wire profile | Payload `wireFormat` | Exact payload grammar and semantics. Structural payloads in this document require `codology.wire.structural/1`. |
| Object definition | Payload `identity` + `version` | Exact definition whose fields are encoded. The pair must match the requested model/IR definition. Version strings are opaque tokens, not ordered versions. |
| Structural IR | In the separate IR document as `irFormat` | Describes definitions; it is not embedded in an instance payload and is not a substitute for `wireFormat`. |
| Instance revision | Runtime/provider state | This profile does not encode it or assert that an instance exists, is fresh, is authorized, or belongs to a tenant. |

A change to a wire profile, structural IR format, object-definition version or instance revision is independent. Do not infer one from another. There is no `latest`, nearest-version fallback, implicit alias, or default definition version. Missing `wireFormat`, `identity` or `version`, a mismatching definition pair, and unknown profile IDs are errors.

**Descriptor-boundary supersession:** the former status wording that this design did not change the IR descriptor schema is superseded only at that separate boundary: `descriptorFormat/2` now carries the field metadata required by this wire profile. The payload profile remains `codology.wire.structural/1`; no wire version or payload grammar changes here.

The historical `codology.wire.seed/1` profile remains a separate legacy contract. A `codology.wire.structural/1` reader **rejects** a seed payload as `unsupported_wire_format`; it does not reinterpret the seed body. A product may retain a version-specific seed reader that accepts only the original seed contract, but that is a separate dispatch branch and its acceptance is not implied by this profile. Migration must read the seed under its exact profile and construct/validate a new structural payload before assigning the new profile ID. Never relabel a payload or reference to pass a version check.

## 2. Field presence, nullability and exact round-trip

`required` governs whether the property exists; `nullable` governs the value of an existing property. These are independent descriptor facts. For a field named `cost`, `{}` means no `cost` property, `{"cost":null}` means an explicit JSON null, and `{"cost":"12.50"}` means a present Decimal value whose scale is two under the numeric profile.

| `required` | `nullable` | Missing property | Present `null` | Present valid value |
|---|---|---|---|---|
| `true` | `false` | Reject | Reject | Accept |
| `true` | `true` | Reject | Accept as null | Accept |
| `false` | `false` | Accept as missing | Reject | Accept |
| `false` | `true` | Accept as missing | Accept as null | Accept |

For every accepted state, decode then encode preserves that state: a missing optional field stays omitted; explicit `null` stays `null`; a present value stays present and exact. In particular, `0`, `false` and `""` are values when allowed by their underlying type; truthiness is never presence. An encoder must not turn missing into null or a default, and must not turn null into missing. `undefined` is not a JSON value or a fourth wire state: a host-side `undefined` for a field is an encode error, not an alias for null or a silently omitted value. If the required/nullability facts are absent from the supported descriptor, reject the definition instead of defaulting them.

## 3. Enum wire values

The supported enum wire form is a JSON string containing the exact member token. Member spelling is case-sensitive; no numeric ordinal, case folding, whitespace trimming, aliasing or fallback is permitted. Enum member tokens and open/closed policy come from the exact definition/descriptor; this wire profile does not rename a descriptor field. The independent descriptor `/2` shape is documented in the [structural IR profile](structural-ir-profile.md).

- A **closed** enum accepts only a listed member token. A string not in the exact member set is rejected as `closed_enum_unknown_member` at that field path. Non-string values are rejected as `invalid_value`.
- An **open** enum accepts a listed member or any other JSON string. An unknown token is retained verbatim alongside the same exact enum definition/version and open-enum rule; decode/re-encode emits the same token. It must never be replaced by the first listed member, a default, null, or a guessed alias. A value that is unknown under a closed rule cannot be accepted merely because another enum has the same token.
- A missing member list or missing open/closed fact is an unsupported descriptor, not an implicit open or closed enum. Duplicate declared member tokens are an invalid definition. Member-list order does not change membership semantics.

An unknown enum member is distinct from an unknown object field: it is a valid value only for an explicitly open enum. The fixture covers both closed rejection and open retention.

## 4. Nested Value wire

A nested Value is a JSON object whose properties are that Value definition's fields. Its own identity/version is supplied by the enclosing field's exact resolved type, not copied into every instance value. An inline Value uses the inline type descriptor at that location. In either case, apply every inner field's own type, required, nullable, unit and other supported constraint recursively; the outer field's rules do not replace the inner rules.

An optional inner property remains absent; an allowed inner null remains null; and a present value retains its exact wire representation, including Decimal scale. A missing required inner field, null for an inner non-null field, invalid inner value or unknown inner property rejects the whole payload. The diagnostic path is rooted at the outer payload and descends through every Value boundary as a JSON Pointer, for example `/fields/price/amount`; escape `~` as `~0` and `/` as `~1`. No inner default is synthesized because the enclosing Value object is present. A Value descriptor whose inner constraints cannot be read is unsupported rather than treated as an unconstrained object.

## 5. Typed references and Link rules

The wire ref is data, not the in-process `VersionedRef`. Its exact form is:

```json
{
  "kind": "ObjectType",
  "identity": "replenishment.warehouse",
  "version": "1.0.0",
  "key": {"name": "WH-01"}
}
```

`kind`, `identity` and `version` must all match the Link's exact resolved target. The `key` must use the target definition's declared key type and shape exactly: for an object/composite key, all and only the declared key members are present, each in its own exact wire type; a scalar key uses its exact scalar wire form. No generic object, class name, display label, or equal-looking key substitutes for the key descriptor. If the target key type/shape is not expressible by the supported definition, reject it as unsupported; do not serialize an opaque in-process key.

The Replenishment Warehouse example uses `key: {"name":"WH-01"}`. A Supplier ref with the same string key remains a Supplier and cannot satisfy a Warehouse Link. A correct kind with wrong identity, wrong key shape/type, wrong target version or missing key member is rejected at the corresponding `/fields/<link>/...` path. No Link may be silently retargeted to a newer definition. This exact definition-version check is separate from the instance's mutable revision.

`VersionedRef` remains an in-process runtime capability/value with its own definition, key and `instance_version`; this wire form does not serialize that Python object or its instance revision. The ref describes a typed target key only. It does not establish record existence, current instance revision, freshness, tenant membership, visibility, authority or permission; those remain host/provider checks. A caller that needs concurrency control must use its separately specified runtime operation contract, not smuggle an instance revision into this ref shape.

Link cardinality and presence are independent facts:

| Link contract | Wire shape | Missing property | `null` | Empty collection |
|---|---|---|---|---|
| `one`, required | One ref object | Reject | Reject | Not applicable |
| `one`, optional | One ref object when present | Accept as missing | Reject | Not applicable |
| `many`, required | JSON array of refs | Reject | Reject | Accept as an empty set |
| `many`, optional | JSON array of refs when present | Accept as missing | Reject | Accept as an empty set |

`one` rejects an array; `many` rejects a single ref object. `many` is an unordered set of distinct typed refs: order is not semantic, duplicate refs are rejected (never silently deduplicated), and output is sorted by each ref's RFC 8785 canonical JSON bytes in ascending bytewise order. Cardinality does not imply that a ref exists or is authorized. Link optionality is not nullability.

## 6. Collections

A collection is a JSON array. The exact element type and collection kind (`sequence` or `set`) must be declared by the supported structural definition; a bare array shape is not enough to guess either. Each element is validated recursively at its index, with diagnostics such as `/fields/lines/2/amount`.

| Collection kind | Order | Duplicates | Encode/decode identity |
|---|---|---|---|
| `sequence` | Significant; preserve exactly | Allowed and preserved | Same element type, count, values, duplicates and order |
| `set` | Not semantic; accept any input order | Reject exact duplicate wire values | Same typed membership; encoder writes the set in ascending RFC 8785 canonical-JSON byte order |

For a set, equality and duplicate detection use exact typed wire identity, not host-language coercion; for example `"12.5"` and `"12.50"` remain distinct Decimal representations under the numeric profile. No reader or writer may silently drop, add, coerce, sort a sequence, or collapse duplicates. If the descriptor does not state the element type and sequence/set rule, reject it as unsupported instead of assuming an ordered list or a set.

## 7. Unknown fields and JSON object shape

This profile uses **strict rejection**, not preservation, for unknown object fields. On read, reject an undeclared top-level property, field, nested Value member, ref member, or key member. On write, reject a host-side property that is not declared by the exact definition; do not omit it and claim a successful round-trip. The profile has no catch-all property bag or opaque extension member. Future extensibility requires an explicitly versioned profile/descriptor contract, not silent dropping.

Known properties are validated even if their value is falsy. Duplicate JSON object member names are rejected before semantic decoding because their meaning is parser-dependent. Any accepted wire object can be re-encoded without losing declared fields; original whitespace and object-property ordering are not part of value identity.

## 8. Diagnostics and conformance boundary

A rejection identifies a stable error category and the exact JSON Pointer path. Message prose may differ by language, but no diagnostic should claim acceptance after coercion or expose an entire sensitive payload. The fixture records one violation per negative case so that its expected code/path is unambiguous.

| Code | Path target |
|---|---|
| `unsupported_wire_format` | `/wireFormat` |
| `wrong_definition` | `/identity` or `/version` |
| `missing_required` / `null_not_allowed` | The missing or null property path |
| `invalid_value` / `unsupported_descriptor` | The field or element whose type/descriptor cannot be accepted |
| `closed_enum_unknown_member` | The enum field |
| `wrong_ref_kind` / `wrong_ref_identity` / `wrong_ref_version` | The corresponding ref member |
| `invalid_key_shape` | The target `key` object or offending key member |
| `invalid_cardinality` | The Link/collection field |
| `invalid_collection_item` / `duplicate_collection_item` | The offending array element index |
| `unknown_field` | The undeclared property |
| `duplicate_json_member` | The repeated JSON object member name |
| `undefined_not_json` | The host field supplied as `undefined` |

The [shared structural wire vectors](../../tests/fixtures/structural-wire-vectors.json) cover the complete 2×2 presence matrix (missing/null/value and re-encode state), falsy values, closed/open enums, nested Value constraints and paths, typed refs/key shape/version, Link cardinality/presence, collection type/order/duplicates, unknown fields on read/write, duplicate JSON member rejection, and wire/model version separation including the legacy seed rejection. These are design vectors for subsequent readers and writers; this document does not implement a codec, alter existing descriptor and behavior-reader contracts, or define a new IR descriptor schema. Any consumer unable to prove a required descriptor fact must reject as unsupported.