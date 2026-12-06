# Value — Value Contract and Codec Matrix (C08)

This document distinguishes the implementation and test evidence cited below from target behavior and owner choices that remain open. It describes the current typed codec baseline; it does not approve a product support matrix, add a wire format, or turn static declarations into runtime values.

## 1. Contract boundary

[`Value`](../../../src/codology/declarations/primitives.py#L192-L205) is a frozen structural declaration with optional, explicit `identity` and `version`. It has no entity lifecycle, canonical key, instance revision, grant, or resolver. Its annotations name a shape; they do not construct or validate a runtime value. `MinorMoney`, `Decimal`, `date`, `datetime`, and `timedelta` are concrete Python values, not instances of a nominal `Value` declaration.

`ValueCodec` is a host-bound codec, not an inferred annotation mapper: it binds one exact `DefinitionKey`, codec revision, storage profile, logical field set, physical column map, validators, and explicit numeric specs. It does not infer types from annotations, SQL types, names, or stored values. `TypedProvider` applies it to authorized reads and guarded writes. Codec revision is currently `1` (`CODEC_REVISION`); it is an internal binding revision, not a public value-wire version.

Evidence labels in this document:

| Label | Meaning |
| --- | --- |
| **Source** | Behavior visible in the cited implementation; not by itself an executed result. |
| **Test** | An assertion in a cited test or conformance case. The tests were not run as part of this documentation change. |
| **Target / not selected** | A case or capability that is not established by the cited source and tests, or a decision left to its owner. |

## 2. Pinned logical and physical matrix

`ValueCodec` accepts exact logical Python types: `str`, `int`, `bool`, `Decimal`, `MinorMoney`, `date`, `datetime`, and `timedelta`. `None` is accepted only for nullable fields. Other types—including `float`, `bytes`, arbitrary objects, and nominal `Value` instances—are not in this codec's type set. `bool` is distinct from `int`; exact type checks prevent Python's `bool` subclassing `int` from widening the contract.

| Logical type | Required pin and exactness | SQLite physical representation | PostgreSQL matrix representation | Unit, precision, and range |
| --- | --- | --- | --- | --- |
| `str` | Exact `str`; valid Unicode scalar text (no NUL or lone surrogate) | `TEXT` | `TEXT` | No coercion |
| `int` | Exact `int`, not `bool` | `INTEGER` | Integer | Signed 64-bit |
| `bool` | Exact `bool`; stored SQLite values only `0`/`1` | `INTEGER` | `BOOLEAN` | No numeric coercion |
| `Decimal` | `DecimalSpec(scale, unit)`; finite and exact at the pinned scale | `INTEGER` coefficient | Integer coefficient | `scale` 0–18; `unit` is `unitless` or `percent_point`; signed 64-bit coefficient |
| `MinorMoney` | `MoneySpec(currency, exponent)`; exact type and matching currency | `INTEGER` minor units | Integer minor units | Currency is three uppercase ASCII letters; exponent 0–18; signed 64-bit minor |
| `date` | Exact Gregorian `date` | `INTEGER` days from 1970-01-01 | Integer days from epoch | Calendar bounds; not an instant |
| `datetime` | Exact aware `datetime` with UTC or fixed-offset `datetime.timezone` | `INTEGER` microseconds from UTC epoch | Integer microseconds from UTC epoch | UTC-normalized; Python datetime bounds and signed 64-bit storage |
| `timedelta` | Exact `timedelta` | `INTEGER` signed microseconds | Integer signed microseconds | Signed 64-bit microseconds |

**Source:** [`value_codec.py`](../../../src/codology/adapters/value_codec.py#L79-L108) declares types and SQLite affinities; [`DecimalSpec`/`MoneySpec`](../../../src/codology/adapters/value_codec.py#L131-L177) pin numeric semantics; conversion helpers enforce exact coefficients, temporal epochs, and bounds ([lines 180–277](../../../src/codology/adapters/value_codec.py#L180-L277)). PostgreSQL's typed value matrix binds these logical values to a different schema and checks parity in [`postgres_value_matrix.py`](../../../conformance/postgres_value_matrix.py) and [`test_value_matrix_portability.py`](../../../tests/test_value_matrix_portability.py).

Decimal encoding accepts trailing zeroes beyond the displayed scale only when the represented value remains exact (for example `12.5000` at scale 2); it reconstructs a canonical `Decimal` at that scale on decode. It rejects fractional loss, non-finite values, floats, and coefficient overflow; it never rounds. Money is encoded as integer minor units with the pinned currency supplied by the host binding, not as a separately stored currency column. `Decimal` and `MinorMoney` are isolated: neither is coerced into the other's codec.

Temporal values use integer arithmetic, not floating-point timestamps. A fixed-offset instant is normalized to UTC on read; named-zone and naive datetimes are refused. Date is a calendar day; duration is elapsed time. All storage decoders validate exact physical types and ranges rather than trusting database affinity.

The codec's `required` and `nullable` flags are independent: an absent required field fails a whole-row decode; SQL `NULL` fails when non-nullable and becomes `None` when nullable. Absence, `NULL`, and `False` are distinct.

## 3. Per-operation contract matrix

| Operation surface | Current value path | Observed boundary and limitation |
| --- | --- | --- |
| Property query / resolve | `TypedProvider.fetch()` and `.resolve()` decode every bound field before issuing the returned row. A corrupt bound value refuses the whole read; physical column names are not exposed as logical fields. | **Source:** `TypedProvider._row()` and `ValueCodec.decode_values()` ([codec lines 530–546](../../../src/codology/adapters/value_codec.py#L530-L546), [724–747](../../../src/codology/adapters/value_codec.py#L724-L747)). **Test:** public typed rows, projection, corrupt-row refusal, and remapped columns are covered in [`test_value_codec.py`](../../../tests/test_value_codec.py) and [`test_temporal_value_codec.py`](../../../tests/test_temporal_value_codec.py). Field authorization remains the query/projection gate's responsibility; codec binding grants no read permission. |
| Property predicate | Comparison values for bound fields pass through the field codec before provider pushdown; `None` supports equality/inequality only. | **Source:** `encode_predicate()` ([codec lines 548–568](../../../src/codology/adapters/value_codec.py#L548-L568)). Wrong type, scale, unit, or currency fails closed; there is no client-side coercion or post-filter. This table does not pin a general property-ordering contract. |
| Function parameters and result | Host binds each non-ref parameter and result to a `FieldCodec`; arguments and handler result each pass through exact encode-then-decode validation using the contract's storage profile. The Function context exposes governed reads, not a write port. | **Source:** `FunctionContract` and `_validate_value()` ([`function_call.py`](../../../src/codology/host/read/function_call.py#L173-L281), [lines 361–498](../../../src/codology/host/read/function_call.py#L361-L498)). **Test:** same value matrix and a summary Function are exercised for SQLite and PostgreSQL in [`test_value_matrix_portability.py`](../../../tests/test_value_matrix_portability.py#L87-L129). A Function result declared as nominal `Value` still needs an explicit host codec; declaration alone does not bind one. |
| Action parameters | Action parameters are checked against resolved declaration hints; object refs are checked and resolved under live authority, scalar hints use Python type checks, and `bool` is rejected for `int`. | **Source:** [`engine._arguments()`](../../../src/codology/engine.py#L639-L674). There is no general `FieldCodec` binding for scalar Action arguments; a nominal `Value` declaration does not create a runtime value class or money/decimal conversion. |
| Action writes / storage | Action mutations pass through its unit of work; when wrapped by `TypedProvider`, `TypedUnit.apply()` encodes every assignment and condition before the guarded write. | **Source:** [`TypedProvider.begin()` / `TypedUnit.apply()`](../../../src/codology/adapters/value_codec.py#L748-L779). **Test:** typed guarded writes, exact persisted coefficients, mismatch refusal before SQL, and unchanged state are asserted in [`test_value_codec.py`](../../../tests/test_value_codec.py#L382-L401) and [lines 595–626](../../../tests/test_value_codec.py#L595-L626). |
| Effect payload / ledger | Effect payload snapshots and ledger intent use their own internal canonicalization, not `ValueCodec` and not a public value wire format. | These separate codecs do not imply that a value can cross a process boundary or that a nominal `Value` is materialized. |

## 4. Exact round-trip and mismatch cases

The following are existing test oracles, not claims that this document change ran them. “Whole operation refuses” means no partial page/result is returned; write refusal is checked before a SQL statement and leaves stored state unchanged.

| Case / setup | Expected outcome | Evidence |
| --- | --- | --- |
| Encode then decode `Decimal("12.50")` with scale 2 and `percent_point` | Store coefficient `1250`; read exact `Decimal("12.50")`, not ratio `0.125` | **Test:** [`test_value_codec.py`](../../../tests/test_value_codec.py#L573-L592); both backend matrix asserts same logical `Decimal` and coefficient ([`test_value_matrix_portability.py`](../../../tests/test_value_matrix_portability.py#L62-L84), [lines 118–125](../../../tests/test_value_matrix_portability.py#L118-L125)) |
| Encode then decode `MinorMoney("USD", 1250)` with USD/exponent-2 pin | Store minor `1250`; read equal `MinorMoney("USD", 1250)` | **Test:** [`test_value_codec.py`](../../../tests/test_value_codec.py#L573-L592); SQLite/PostgreSQL value and physical coefficient parity ([`test_value_matrix_portability.py`](../../../tests/test_value_matrix_portability.py#L87-L125)) |
| Money predicate with matching USD pin | Correct row and count; no cross-tenant row | **Test:** [`test_value_codec.py`](../../../tests/test_value_codec.py#L595-L626); query predicate and paging coverage in [`test_value_matrix_portability.py`](../../../tests/test_value_matrix_portability.py#L131-L175) |
| EUR `MinorMoney` at a USD-bound field; `Decimal` supplied to money or integer supplied to Decimal | Refuse; do not compare/store a bare coefficient instead | **Test:** [`test_value_codec.py`](../../../tests/test_value_codec.py#L713-L775) |
| `Decimal("12.345")`, `Decimal("0.125")` at scale 2, non-finite Decimal, float, or a nonzero value outside signed-64 coefficient bounds | Refuse without rounding; zero with any exponent remains exact zero | **Test:** [`test_value_codec.py`](../../../tests/test_value_codec.py#L629-L662), [lines 665–710](../../../tests/test_value_codec.py#L665-L710) |
| Money minor at either signed-64 endpoint versus one outside | Endpoints round-trip; outside values refuse | **Test:** [`test_value_codec.py`](../../../tests/test_value_codec.py#L665-L710) |
| Date before epoch, leap day, UTC instant before/after epoch, fixed-offset equivalent instant, negative/zero/positive duration | Round-trip exact calendar date, UTC instant at microsecond precision, and signed duration | **Test:** [`test_temporal_value_codec.py`](../../../tests/test_temporal_value_codec.py#L258-L365); SQLite/PostgreSQL parity includes negative epochs ([`test_value_matrix_portability.py`](../../../tests/test_value_matrix_portability.py#L87-L125)) |
| Naive or named-zone instant, wrong exact Python type, invalid physical boolean, out-of-range temporal data, or corrupt raw numeric value | Refuse before write or refuse whole read; no coercion or partial page | **Test:** [`test_temporal_value_codec.py`](../../../tests/test_temporal_value_codec.py#L368-L433); [`test_value_codec.py`](../../../tests/test_value_codec.py#L778-L795); both-backend corruption in [`test_value_matrix_portability.py`](../../../tests/test_value_matrix_portability.py#L177-L197) |
| Same logical values through SQLite and PostgreSQL, despite different columns/storage declarations | Same decoded values, references, pages, Function result, and aggregate `count`; aggregate `sum` remains unsupported | **Test:** [`test_value_matrix_portability.py`](../../../tests/test_value_matrix_portability.py#L87-L175). This is evidence for the tested matrix, not a general support claim for every PostgreSQL deployment. |

`DecimalSpec` distinguishes `unitless` from `percent_point`; the fixture's `rate` is explicitly percent points. `MoneySpec` pins ISO-shaped uppercase currency text and exponent. These pins prohibit accidental equality/compare/write across mismatched spec or unit; no FX, quote source, conversion, or implicit rescaling is provided.
### 4.1 Owner-approved comparison boundary

When a workload uses comparison, filtering or ordering over unit-bearing or money values, the comparator must respect the exact pinned unit/currency (and applicable scale/exponent); mismatched values refuse before provider work. No implicit FX, unit conversion or rescaling is allowed. A conversion requires a separately versioned, trusted source and explicit compatibility/audit rules.

This selects comparison semantics only when such an operation is used. It does not select a universal set of business units, an aggregate API, or a new codec/API version, and does not claim runtime support beyond the existing exact codec evidence. See the [owner decision](../../../.agents/memory/decisions.md#2026-12-03-adopt-owner-approved-durable-workflow-contracts).

## 5. Declaration reuse, ownership, and version boundary

`Value` declarations may be structurally referenced; when a declaration is exported, its module/export ownership and explicit definition identity/version remain declaration concerns. A declaration with no identity cannot be looked up as a cross-module nominal definition. The codec does not resolve that identity to a runtime class or automatically derive a field codec from its annotations.

| Reuse scenario | Current status |
| --- | --- |
| Reuse one `FieldCodec` validator/spec across fields or consumers | Supported as explicit host binding; `DecimalSpec`/`MoneySpec` must still match each logical field and storage boundary. |
| Bind a Function parameter/result to an explicit `FieldCodec` | Supported by `FunctionContract`; host selects the codec. |
| Map one named/exported/versioned nominal `Value` to a reusable runtime codec | **Not established.** There is no nominal Value registry/codec mapping or `Value`-specific codec version in the cited source. A Function result typed as `Value` can be paired with an explicitly supplied `FieldCodec`, but the nominal declaration does not prove that pairing is semantically correct. |
| Pass a nominal `Value` instance through Action as a typed runtime object | **Not established.** Action parameter checking uses resolved Python hints; no conversion from `Value` declaration to a concrete instance is supplied. |
| Encode nominal Values as public wire payloads | **Not selected / not established.** Internal ledger, cursor, or reference encodings are not a public value schema. |

Do not infer type support from an exported name alone. If nominal reuse is later selected, its contract needs an explicit owner, exported identity/version, field-to-runtime codec mapping, codec/schema version, equality/unit rules, and compatibility tests; this document does not choose those.

## 6. Migration and compatibility boundary

Keep the axes separate: definition identity/version, internal codec revision, physical storage/data version, and artifact version are not interchangeable. A `ValueCodec` binds one exact definition version and revision 1; schema evolution requires a deliberate binding and data migration, not decoding by guessing.

| Change | Current migration boundary |
| --- | --- |
| Physical table/column remap with same logical fields, exact definition version, codec, and currency | Schema migration path allows an explicit lossless mapping/additive nullable-field migration; it does not change value meaning. See [schema migration](../../dev/schema-migration.md) and the tested v1→v2 remap in [consumer compatibility](../../dev/consumer-compatibility.md#1-trục-version-được-đọc-riêng). |
| Decimal scale representation change for the same unit | Explicit representation migration may rescale exactly; scale reduction that would lose precision refuses. It does not implicitly switch the active codec. See [representation migration](../../dev/representation-migration.md). |
| Decimal unit change, money currency/exponent change, logical type change, or reinterpretation of stored coefficients | Not a remap. Requires an explicitly selected new contract and audited conversion/data migration; no implicit conversion or FX. The representation migrator itself refuses currency/exponent changes. |
| Codec revision mismatch, wrong definition version, wrong storage type/nullability, corrupt raw value | Fail closed before work or refuse the whole decoded operation; no fallback to raw values or another revision. |
| Existing consumer across value contract change | A type/unit/scale change can change the meaning or acceptance of existing values and is potentially breaking; classification and release/compatibility policy belong to the evolution owners, not this codec document. See [schema evolution](schema-evolution.md#43-ma-trận-thay-đổi-compat-và-migrate) and the still-limited [consumer compatibility evidence](../../dev/consumer-compatibility.md). |

**Source/test evidence:** binding pins revision, definition, mapping, storage and schema in [`ValueCodec`](../../../src/codology/adapters/value_codec.py#L421-L516); representation migration documents its same-unit exactness and refusal boundary ([`representation-migration.md`](../../dev/representation-migration.md#when-to-use)); consumer compatibility tests remap data while retaining codec revision 1 ([`test_consumer_compatibility.py`](../../../tests/test_consumer_compatibility.py)). These are scoped local cases, not a general data-migration or product compatibility guarantee.

## 7. Decisions still unselected

| Topic | Current boundary; what remains open |
| --- | --- |
| Product profile and public API/version support | The typed codec source is not by itself a release support matrix; profile and package/API decisions remain with the product/host owner. |
| Workload unit and aggregation | The owner-selected rule is comparison against the same exact pinned unit/currency when that operation is used; mismatches refuse. Actual field units are workload-specific, not universal. No general aggregate arithmetic is inferred; `sum` is refused in the tested query contract. |
| Nominal Value runtime reuse | No automatic owner/export/codec registry or runtime nominal value object. Choose only with an explicit owner and versioned mapping as above. |
| FX or general unit conversion | Not supported or implied. A future choice needs source/target units, trusted conversion data/version, audit and exact observable rules. |
| Public wire encoding / cross-process compatibility | Not provided by `ValueCodec` revision 1; requires a separately versioned and governed wire contract. |
| Error envelope/redaction and backend-wide support | This document records current local refusal behavior; it does not approve universal error codes/redaction guarantees or untested providers. |

## 8. Evidence and related contracts

- Implementation: [`value_codec.py`](../../../src/codology/adapters/value_codec.py), [`function_call.py`](../../../src/codology/host/read/function_call.py), [`engine.py`](../../../src/codology/engine.py#L639-L674), [`Value` declaration](../../../src/codology/declarations/primitives.py#L192-L205).
- Focused tests and conformance: [`test_value_codec.py`](../../../tests/test_value_codec.py), [`test_temporal_value_codec.py`](../../../tests/test_temporal_value_codec.py), [`test_value_matrix_portability.py`](../../../tests/test_value_matrix_portability.py), [`value_matrix.py`](../../../conformance/value_matrix.py), [`postgres_value_matrix.py`](../../../conformance/postgres_value_matrix.py).
- Related design: [Property metadata](property-metadata-model.md), [Object model](object-model.md), [Logical-to-physical mapping](logical-physical-mapping.md), [Schema evolution](schema-evolution.md), [C08 meta-model](../05-ontology-meta-model.md#sec-21).
