# Native Rust workspace

**Status:** Experimental development slice; unpublished and not a 1.x SDK.

| Crate | Path | Purpose |
| --- | --- | --- |
| `codology-ir` | `ir/` | Reads minimal-IR `/1` for the wire codec, validates structural `/2`, and exposes fail-closed behavior `/1` metadata queries. |
| `codology-wire` | `wire/` | Encodes and decodes seed payloads against a loaded `/1` IR document. |
| `replenishment-domain` | `generated/replenishment-domain/` | Generated, dependency-free Rust types for replenishment domain objects. |
| `replenishment-consumer` | `consumer/` | Includes a Corpus A seed consumer and a standalone structural `/2` metadata reader. |
| `codology-checker` | `checker/` | Standalone native payload checker driven by checked structural IR `/2` and one exact `identity@version` definition. |

## Standalone payload checker

Build and run the standalone binary (no Python runtime, generated JSON Schema, or domain package needed at check time):

```sh
cargo build -p codology-checker
./target/debug/codology-checker \
  --ir ../../tests/fixtures/structural-ir-v2-codec.json \
  --definition domain.product@1.0.0 \
  --payload path/to/payload.json
```

The `--ir`, `--definition` (`identity@version`), and `--payload` flags are required; `--flag=value` is also accepted. Stdout emits exactly one canonical JSON result with `ok`, `status`, `exit_code`, `definition` (`identity` and `version`), `diagnostic` (or `null`), and `canonical` (always `null`, so payload and secret values are never printed). Stderr is unused. Exit codes distinguish four classes: `0` valid, `1` payload rejected (`payload_invalid`), `2` invalid/unsupported IR or definition selection (`invalid_ir`, `invalid_definition`), and `3` cannot-complete (`cannot_complete`: missing/unreadable input or invalid arguments). Missing or unreadable input never yields a valid verdict.

The binary reuses `codology-ir`'s strict structural `/2` reader, optional behavior `/1` extension validation, and the S69 portable codec (`codec_definition_from_structural`, `decode_payload_str`, `encode_payload`, `canonical_wire_bytes`). Diagnostics are value-free: payload pointers preserve only oracle-contractual member names, IR/definition pointers keep only canonical IR grammar segments, and identity/version labels use a lowercase identifier grammar. Unsupported IR versions and descriptors fail closed.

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
