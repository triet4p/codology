# Pinned Replenishment A/B/C fixtures

This directory pins the Replenishment A/B/C contracts, payloads, tool pins and
old call sites used for directional read and source-impact evidence. It extends
the existing early evolution lane without replacing its historical inputs.

**Provenance boundary:** A is the immutable `codology.corpus-a/1` baseline
(`conformance/corpus-a/manifest.json`). Its `/1` IR and valid payload are copied
byte-for-byte into `a/wire.ir.json` and `a/payload-valid.json`. The `/2` IRs
(`a/ir.json`, `b/ir.json`, `b/ir.versioned.json`, `c/ir.json`) are **derived
representation projections** of the pinned declaration sources
`examples/replenishment/model.py` and `examples/replenishment/action.py`, taken
at commit `0ea6f22759f4c766a68170475ec62104e560a689`. They are not historical
exports, not regenerated history, and not substitutes for Corpus A `/1`.

## Why two IR representations

| Representation | Consumers | Source of `/1` bytes |
| --- | --- | --- |
| `codology.ir.minimal/2` | `codology.evolution.diff_ir`, `codology-diff`, dependency impact graph | Derived from pinned declarations, see `manifest.json` `construction` |
| `codology.ir.minimal/1` | `codology.model.wire_seed`, generated Rust/TypeScript consumers | Byte-exact Corpus A and checked-in `conformance/evolution/fixtures/{b,c}` inputs |

Payloads use `codology.wire.seed/1` and are byte-exact copies of the historical
and derived experiment payloads. Exact SHA-256 digests of every file, source
pin, generator pin, old call site and tool version are in `manifest.json`.

## Variants

| Variant | Definition | Contract |
| --- | --- | --- |
| A | `replenishment.product@1.0.0` | `name`, `on_hand`, `reserved_stock`, `target_stock`; warehouse/supplier links |
| B | `replenishment.product@1.0.0` (field-set), `@1.1.0` (versioned control) | A plus optional, non-nullable `int safety_stock`; `target_stock` unchanged |
| C | `replenishment.product@2.0.0` | Required `target_stock` replaced by required, non-nullable `reorder_target`; no rename mapping confirmed |

B has two coordinated pairs: `b/ir.json` with `b/wire.ir.json` isolates the
field addition so B reads A's unchanged payload; `b/ir.versioned.json` with
`b/wire.versioned.ir.json` is the `@1.1.0` version-only control that an old
reader rejects before decoding a payload. C's `/2` IR keeps the Function/Action
behavior extension at A's dependency pins so the impact graph can name the
consumers that still reference the old field/version. Handlers are never
rewritten by diff results.

## Limits

- `/2` IRs add behavior/Function/Action metadata that Corpus A `/1` does not
  carry; the `/2` derivation uses the current exporter at the pinned commit and
  therefore does not claim historical byte provenance for the `/2` shape.
- B/C `/1` IRs and payloads are reproducible derived experiment inputs from the
  early lane, not independently published packages or immutable corpus identities.
- No migration is generated or assumed. Removing `target_stock` and adding
  `reorder_target` are reported as separate deltas until a domain owner confirms
  a rename mapping.
- Dependency impact covers declared IR edges only; Python handler bodies and
  consumers outside the declared graph remain `unknown` rather than
  `verified_empty`.

## Reproduction

```sh
uv run pytest tests/test_semantic_diff_replenishment.py -q
uv run python -m codology.evolution.cli diff \
  --before-ir conformance/evolution/fixtures/pinned/a/ir.json \
  --after-ir conformance/evolution/fixtures/pinned/b/ir.json \
  --before-revision 1.0.0 --after-revision 1.0.0 --json
```
