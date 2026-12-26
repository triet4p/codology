# Native Rust workspace

**Status:** Experimental development slice; unpublished and not a 1.x SDK.

| Crate | Path | Purpose |
| --- | --- | --- |
| `codology-ir` | `ir/` | Loads a minimal-IR document. |
| `codology-wire` | `wire/` | Encodes and decodes seed payloads against a loaded IR document. |
| `replenishment-domain` | `generated/replenishment-domain/` | Generated, dependency-free Rust types for replenishment domain objects. |
| `replenishment-consumer` | `consumer/` | Decodes a Corpus A seed payload, computes stock display values, and prints dynamic IR metadata. |

## Regenerating the domain crate

The checked-in crate is generated from `conformance/corpus-a/ir/replenishment.ir.json`. After the source IR changes, run this command from the repository root:

```sh
uv run python -m codology.author.rust_domain_gen conformance/corpus-a/ir/replenishment.ir.json native/rust/generated/replenishment-domain/src/lib.rs
```

Generation is deterministic; review the generated diff alongside the IR change.

From `native/rust/`, run the workspace tests with:

```sh
cargo test --workspace
```

The wire codec's shared conformance fixtures are in [Corpus A](../../conformance/corpus-a/).

Run the native consumer from `native/rust/` with the pinned Corpus A IR and payload:

```sh
cargo run -p replenishment-consumer -- --ir ../../conformance/corpus-a/ir/replenishment.ir.json --payload ../../conformance/corpus-a/payloads/valid-product.json
```

The consumer uses the checked-in generated domain types and Rust readers directly; it does not run Python generation at runtime. Pass `--out PATH` to write the validated seed record back through the wire codec after stock calculations succeed.
