# Rust consumer bundle A

This bundle demonstrates a Rust binary consuming the checked-in Corpus A IR and seed payloads through `codology-ir` and `codology-wire`, then mapping the decoded record into the generated `replenishment-domain` types. It prints the Product's dynamic IR metadata and checked available/shortage values. Python is not part of the consumer's build or runtime path; the generated domain source is already checked in.

## Corpus linkage

The bundle is pinned to `codology.corpus-a/1` through `conformance/corpus-a/manifest.json`, SHA-256 `a75be1a6dcaa31cc5bd469664ff5faaf1727b02ac1bf3016d43e0cce9e54595c`. Later consumers link to this exact corpus digest; they do not regenerate or rewrite Corpus A.

The original consumer bundle is retained as tracked workspace files pinned by digest in this manifest, including the IR, Corpus A and variant test fixtures, consumer, native IR/wire SDK sources, generated domain source, generator, toolchain, manifests and dependencies. The selected generator accepts no options; its recorded options are `none (generator defaults)`. Re-run uses the checked-in inputs directly and does not invoke Python generation.

## Reproduce

From the repository root:

```sh
cd native/rust
cargo test --workspace
cargo run -p replenishment-consumer -- --ir ../../conformance/corpus-a/ir/replenishment.ir.json --payload ../../conformance/corpus-a/payloads/valid-product.json
```

The consumer also accepts `--out PATH` to encode the validated seed record after the checked stock calculation.
