# Native Rust workspace

**Status:** Experimental development slice; unpublished and not a 1.x SDK.

| Crate | Path | Purpose |
| --- | --- | --- |
| `codology-ir` | `ir/` | Reads minimal-IR `/1` for the wire codec, validates structural `/2`, and exposes fail-closed behavior `/1` metadata queries. |
| `codology-wire` | `wire/` | Encodes and decodes seed payloads against a loaded `/1` IR document. |
| `replenishment-domain` | `generated/replenishment-domain/` | Generated, dependency-free Rust types for replenishment domain objects. |
| `replenishment-consumer` | `consumer/` | Includes a Corpus A seed consumer and a standalone structural `/2` metadata reader. |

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

Run the Corpus A consumer with the pinned `/1` IR and payload:

```sh
cargo run -p replenishment-consumer --bin replenishment-consumer -- --ir ../../conformance/corpus-a/ir/replenishment.ir.json --payload ../../conformance/corpus-a/payloads/valid-product.json
```

The consumer uses the checked-in generated domain types and Rust readers directly; it does not run Python generation at runtime. Pass `--out PATH` to write the validated seed record back through the wire codec after stock calculations succeed.

The standalone structural reader takes an untrusted `/2` document plus an exact definition identity and version:

```sh
cargo run -p replenishment-consumer --bin structural-ir-reader -- --ir ../../tests/fixtures/structural-ir-v2-reader.json --identity inventory.product --version 1.0.0
```

`codology-ir` keeps its `/1` `IrDocument` API separate. `StructuralIrDocument` validates `/2` owners, exports, kinds, exact dependencies, Link visibility, Interface contracts and Composition membership before a caller can query the immutable metadata. `BehaviorIrDocument::load_str()` validates the complete behavior `/1` extension against that graph, then supports exact Function, Action and Effect queries with typed, non-executable Approval predicates. No Python runtime, internal registry, handler execution or nearby-version fallback is used.
