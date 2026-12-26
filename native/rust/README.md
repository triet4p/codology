# Native Rust workspace

**Status:** Experimental development slice; unpublished and not a 1.x SDK.

| Crate | Path | Purpose |
| --- | --- | --- |
| `codology-ir` | `ir/` | Loads a minimal-IR document. |
| `codology-wire` | `wire/` | Encodes and decodes seed payloads against a loaded IR document. |
| Future generated / consumer crates | — | Not present in this workspace yet. |

From `native/rust/`, run the workspace tests with:

```sh
cargo test --workspace
```

The wire codec's shared conformance fixtures are in [Corpus A](../../conformance/corpus-a/).
