# Minimal IR conformance handover fixtures

Durable fixture set for consumers implementing a reader of `codology.ir.minimal/1`.
This directory contains documents and pinned expectations only — no reader
implementation and no public API. `expected.json` is the manifest; each sample
is pinned by SHA-256 and its identity/format version there.

## Layout

| Path | Category | Provenance |
|---|---|---|
| `expected.json` | manifest (`codology.ir-minimal-handover/1`) | hand-written from declarations and oracle spec |
| `samples/valid/replenishment.ir.json` | valid, canonical bytes | `project_ir` + `canonical_ir_bytes` on the linked replenishment slice, `replenishment.product@1.0.0` root |
| `samples/variant/warehouse-v1.1.0.ir.json` | valid variant, canonical bytes | hand-edited from the valid sample |
| `samples/errors/unsupported-format.ir.json` | error | hand-written JSON |
| `samples/errors/duplicate-identity.ir.json` | error | hand-written JSON |
| `samples/errors/missing-target.ir.json` | error | hand-written JSON |
| `samples/errors/wrong-kind.ir.json` | error | hand-written JSON |
| `samples/errors/missing-required-fact.ir.json` | error | hand-written JSON |

`irFormat` (`codology.ir.minimal/1`) identifies the document format, not the
version of `replenishment.product@1.0.0`.

## Oracle independence

No sample is its own oracle. Observations in `expected.json` are transcribed by
hand from `examples/replenishment/model.py`,
`docs/dev/minimal-ir-specification.md` (§5.1) and
`docs/dev/oracle-specification.md` (O1, O2); they are not captured from the
exporter. The five error samples are hand-written JSON documents, never output
of `project_ir` or `canonical_ir_bytes`. Each error entry carries a stable group
id and a location path only — reader diagnostics in Rust and TypeScript are not
required to share wording, so no prose error message is pinned here.

## Pinned facts

- Valid sample: `replenishment.product@1.0.0`, owner
  `replenishment.catalog@1.0.0`, fields `name:str`, `on_hand:int`,
  `reserved_stock:int`, `target_stock:int`, links `supplier` and `warehouse`
  (`one`, `required`, `navigable`, `visibility: exported`) targeting
  `replenishment.supplier@1.0.0` and `replenishment.warehouse@1.0.0`.
- Valid variant changes exactly one discoverable fact: the `Warehouse` revision
  `1.0.0` -> `1.1.0`, applied consistently at all four occurrences (warehouse
  object version, `Product.warehouse` link target version, catalog export
  version, composition member version). No other fact changes; see `diff` in
  `expected.json`.

## Error groups

| Group id | Location | Defect |
|---|---|---|
| `unsupported-format` | `$.irFormat` | `codology.ir.minimal/2` instead of `/1` |
| `duplicate-identity` | `$.objectTypes[3].identity` | second `replenishment.product@1.0.0` entry |
| `missing-target` | `$.objectTypes[0].links[1].target` | `replenishment.warehouse@1.0.0` absent from definitions |
| `wrong-kind` | `$.objectTypes[0].links[1].target.kind` | link declares `Interface`, definition is `ObjectType` |
| `missing-required-fact` | `$.objectTypes[0].fields` | `target_stock` omitted |

## Verification

```sh
uv run pytest tests/test_ir_handover.py tests/test_ir_export.py tests/test_ir_canonical.py -q
```
