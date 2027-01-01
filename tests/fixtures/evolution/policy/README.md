# Directional policy fixtures

`c-same-major.ir.json` is a derived policy-test variant of the pinned C contract
at `conformance/evolution/fixtures/pinned/c/ir.json`. It changes only the two
`replenishment.product` version pins from `2.0.0` to `1.0.0`
(`/objectTypes/0` and `/modules/0/exports/2`), keeping C's field set
(`target_stock` removed, `reorder_target` added) intact. This places the C-like
breaking shape under the same major as A (`1.0.0`) without modifying the pinned
C fixture or any historical payload.

Provenance of the original pin and its SHA-256 are recorded in
`conformance/evolution/fixtures/pinned/manifest.json`. The derived variant is
used solely to exercise the same-major wire violation path; it is not a
historical contract, a migration, or a substitute for C.
