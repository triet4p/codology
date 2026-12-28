# Portable profile for numeric, unit and time values

[← Developer docs](README.md) · [Seed wire format](wire-seed-specification.md) · [Type and validation roadmap](../next-roadmap/types-and-validation.md) · [Boundary vectors](../../tests/fixtures/numeric-unit-time-vectors.json)

**Profile identifier:** `codology.numeric-unit-time/1`  
**Scope:** exact cross-language representations for `Int64`, `Decimal`, `Money`, `Date`, `Instant` and `Duration` values.

This profile fixes value grammars, domains and exact-value rules. It does not implement a codec, change the logical type catalogue, add descriptor or IR fields, change typed literals, define field presence/nullability, or change an outer wire-format version. A consumer either accepts an input exactly under these rules or rejects it; it must not coerce, round, truncate, infer a unit, or report a lossy round-trip as successful. The shared cases in the linked fixture are the boundary oracle.

## Common exactness rules

- The wire type is part of the contract. `Int64`, `Decimal`, and the integer components of `Money` and `Duration` are JSON strings, not JSON numbers. A JSON number, boolean, or `null` is not an alternate spelling.
- Decimal text uses ASCII digits and `.` only. No leading/trailing whitespace, leading `+`, exponent notation, locale separator, `NaN`, or infinity is accepted.
- An accepted value is preserved at its declared precision, scale, unit and resolution. Canonical output uses the spelling described below. Reject instead of rounding or silently changing those facts.
- The profile is independent of host locale, timezone, currency registry freshness, and numeric display formatting.

## Int64

The wire value is a JSON string matching `-?(0|[1-9][0-9]*)`, excluding the exact string `-0`. Its numeric value must be in the signed 64-bit domain `[-9223372036854775808, 9223372036854775807]`. `"0"` is the only zero spelling. A leading `+`, leading zero, decimal point, exponent, whitespace, JSON number, boolean, or `null` is rejected. Check both grammar and bounds before constructing or emitting a value.

The accepted endpoints are `"-9223372036854775808"` and `"9223372036854775807"`; the one-past values `"-9223372036854775809"` and `"9223372036854775808"` are rejected. Values such as `"9007199254740993"` remain exact even though they exceed JavaScript's safe-integer range.

## Decimal

The wire value is a JSON string matching `-?(0|[1-9][0-9]*)(\.[0-9]+)?`. Exponent form is not accepted. The precision/scale domain is **precision at most 38 and scale at most 38**, with no rounding:

1. Scale is the count of digits after `.`, or zero when `.` is absent. Trailing fractional zeros count toward scale.
2. Precision is the count of coefficient digits after removing leading zero digits from the concatenation of integer and fractional digits; trailing zeros count. Zero has precision one.
3. Negative zero is rejected at every scale (`-0`, `-0.0`, `-0.00`, …). Positive zero with scale is valid.

Scale is part of the exact representation. `"12.5"` (precision 3, scale 1) and `"12.50"` (precision 4, scale 2) have equal mathematical magnitude but are different exact Decimal values and must round-trip with their respective scales. `"0.00"` is likewise distinct from `"0"`. This is preservation of declared scale, not a claim that numeric comparisons of the magnitudes differ.

`"0.0000123456789"` is in-domain (precision 9, scale 13). A 39-digit coefficient or 39 fractional digits is out of domain and is rejected without rounding. Canonical output retains the accepted scale and spelling; it does not strip trailing zeros.

## Money

A Money wire value is an object with these required value components:

```json
{"minor_units":"1250","currency":"USD","minor_unit_scale":"2"}
```

- `minor_units` is an `Int64` string under the preceding grammar and bounds.
- `currency` is a case-sensitive, exactly three-character uppercase ASCII identifier matching `[A-Z]{3}`. This is a syntax rule only; the profile does not consult a live ISO registry or infer a currency from locale.
- `minor_unit_scale` is a canonical unsigned decimal string matching `0|[1-9][0-9]*` and bounded to `0..38`. It explicitly declares the base-10 smallest-unit quantum: one minor unit is `10^-minor_unit_scale` major currency units. Scale `2` means hundredths; scale `0` means whole units.

The amount is exactly `minor_units × 10^-minor_unit_scale` in the stated currency. For example, 1250 USD at scale 2 is 12.50 USD. Currency and scale are part of exact value identity: `1250 USD / scale 2`, `1250 EUR / scale 2`, and `1250 USD / scale 3` are distinct wire values. Even when two tuples convert to the same major-unit magnitude, a codec must preserve their currency and unit scale instead of collapsing them. Conversion to another scale is an explicit value operation and never part of decoding or encoding.

## Date

A Date is a JSON string in exact `YYYY-MM-DD` form, using the proleptic Gregorian calendar and years `0001..9999`. Month and day must form a real calendar date, including the Gregorian leap-year rule. No timezone or time component is allowed. A Date is a calendar day, not midnight in any timezone and not an Instant.

Canonical output is the same zero-padded `YYYY-MM-DD` string. Year `0000`, invalid month/day combinations, alternate separators, and date-time strings are rejected.

## Instant

An Instant input is an offset-qualified timestamp in this form:

```text
YYYY-MM-DDTHH:mm:ss[.fraction](Z|+HH:MM|-HH:MM)
```

The date uses the Date calendar/range above. Hours are `00..23`, minutes and seconds are `00..59` (leap seconds are not supported). The fractional part is optional and, when present, has 1 through 6 ASCII digits. Offsets are `Z` or signed `HH:MM`; the absolute offset is at most `14:00`, and `14` hours requires `00` minutes. `-00:00` is rejected because it denotes an unknown offset rather than a known instant. A missing offset, more than six fractional digits, or any sub-microsecond precision is rejected rather than rounded.

Every accepted Instant is normalized exactly to UTC. Canonical output is `YYYY-MM-DDTHH:mm:ss.ffffffZ` with exactly six fractional digits, including `.000000` for whole seconds. Thus `2026-01-01T00:30:00+07:00` and `2025-12-31T17:30:00Z` both produce `2025-12-31T17:30:00.000000Z`. Reject a normalization that would leave the supported year range `0001..9999`.

## Duration

A Duration is a signed count of microseconds, represented as an object:

```json
{"value":"1000000","unit":"microsecond"}
```

`value` uses the Int64 grammar and bounds. `unit` must be the exact string `"microsecond"`; this gives a resolution of one microsecond. Other units (including `"millisecond"` and `"second"`) are rejected rather than converted. Zero and negative durations are valid when the enclosing type permits them; this profile does not add positivity constraints.

Duration is an elapsed interval, not a point on a calendar or clock. It has no timezone, offset, date, or calendar-month component. It must not be decoded as an Instant, and an Instant must not be treated as a Duration.

## Exact target-language representations

These are representation decisions for the full profile domain, not a mandate to implement a particular codec or library API.

| Target | Exact representation decision | Boundary to preserve |
|---|---|---|
| Python | `int` with explicit Int64 checks; `Decimal` constructed from the accepted text; `date`; aware UTC `datetime` with microsecond precision; signed integer microseconds or `timedelta` for Duration. | Python integers are unbounded, so they still need the wire range check. Constructing `Decimal` from text preserves coefficient/scale; arithmetic context is not a license to round. Avoid float-based duration conversion. A Money tuple retains integer, currency and scale; an amount/currency-only `MinorMoney` cannot by itself retain scale. |
| Rust | `i64` for Int64 and Duration ticks; `String` for Decimal and canonical Date/Instant text; Money as `i64` plus exact currency and scale fields. | The current wire crate has no decimal or date/time dependency. Choose `String` rather than making `rust_decimal` the storage contract: a library's narrower precision/scale must not narrow this 38/38 profile. Any later arithmetic must remain exact and is separate from wire representation. |
| TypeScript | `bigint` for Int64/Duration values after validating string input; Decimal as its exact string or a `bigint` coefficient plus integer scale; Money as exact string/integer components; Date/Instant as validated strings. | Parse untrusted values as `unknown`, require the string forms, and never route these values through `number`. Do not use `Date` for this microsecond Instant contract. `bigint` must be explicitly written as a decimal JSON string; JSON serialization of a raw `bigint` is not the wire form. |

Python `date`, `datetime`, and `timedelta` cover the calendar/microsecond representations within this profile's bounded domains. Rust and TypeScript can preserve all accepted text/count values without depending on a narrower decimal or millisecond-only time type. Implementations may wrap these representations only if every accepted vector remains exact.

## Conformance boundary

The machine-readable [boundary vector fixture](../../tests/fixtures/numeric-unit-time-vectors.json) supplies accept/reject decisions and exact expected values for grammar, signed endpoints and one-past values, precision/scale, currency/unit identity, calendar validation, offset normalization, resolution, and the Instant/Duration distinction. Later codec work must use the same fixture rather than derive expected values from one language's output.

This profile refines value representation only. It does not change the existing logical type catalogue, descriptor metadata, typed-literal representation, presence/nullability semantics, ref rules, or the outer wire version. Any future descriptor that declares a unit/constraint must agree with this profile; a descriptor change is not implied here.

**Descriptor-boundary supersession:** the statement above records the scope of this value profile; it is superseded only for structural descriptor metadata by the independent `descriptorFormat: "codology.ir.descriptor/2"` axis documented in the [structural IR profile](structural-ir-profile.md). The descriptor version carries facts already defined here (for example Decimal precision/scale and Money currency/scale); it does not change this profile's value grammar, typed literals, or any instance-payload wire version.
