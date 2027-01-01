# Codology

> **Developer Preview** · `0.1.0` on PyPI — install from the package index (see below).

Codology is a code-first Python framework for defining entities, relations, and business behaviour as a typed, versioned contract (Ontology-as-Code), with an embedded engine that executes that contract on the host's existing infrastructure. The Python package is `codology`; Ontology-as-Code is the concept name, not the package name. It is for developers and business authors who want one checked definition to serve applications, automation, and AI consumers, and for hosts that need tenant/scope policy, approval, and durable transactions at the execution boundary.

## Install

**Package-index install.** Codology `0.1.0` is published on PyPI, so install it with `uv add codology==0.1.0` (or `pip install codology==0.1.0`). To work from source instead — for development or the examples in this checkout — clone the repository and sync the locked environment.

Requirements: Python 3.13 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/triet4p/codology.git
cd codology
uv sync --locked --no-dev
```

`--locked` installs exactly what `uv.lock` pins, and `--no-dev` installs only the runtime environment (no test/type-check tools). Details in [Setup](docs/dev/setup.md).

## Quickstart: SQLite replenishment

The examples live in this checkout only; they are **not included in the wheel**. From the repository root, seed a fresh sample database and print replenishment proposals (the seed refuses to overwrite an existing file, so use a new path when repeating the quickstart):

```bash
uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev python -m examples.replenishment decide --db .tmp/quickstart/replenishment.sqlite
```

Success: `decide` prints proposals with quantities **7** (`product-1`: 3 on hand against a target of 10) and **0** (`product-2`: 12 on hand, already at target). `decide` only prints proposals — **no order is written**. The full journey (typed `read` with Link traversal, `preview`, `order`, and safe replay by request key) is in the [replenishment quickstart](docs/dev/replenishment-quickstart.md).

## Generating domain packages

From one checked structural IR `/2` document, the public Python API generates a complete Rust, TypeScript or JSON Schema package in memory with deterministic file bytes and generation metadata:

```python
from codology import generate_package

package = generate_package(ir_bytes, target="typescript")
for path, content in package.files.items():
    print(path, len(content))
print(package.metadata.source_ir_identity, package.metadata.generator_version)
```

`target` is `"rust"`, `"typescript"` or `"json-schema"`, and optional `options` accepts `GenerateOptions` or a validated option mapping. For `json-schema`, `definition` (`identity@version`) selects the exact definition revision; when the IR contains more than one instance definition, selection is mandatory and a missing or unresolved definition fails closed. Invalid IR versions, targets, options or backend generation raise `GenerateError` with a structured `diagnostic` and never return a package.

The JSON Schema target emits `schema.json` (Draft 2020-12, `codology.json-schema.payload/1`) and `scope.json` (machine-readable scope manifest) for one exact definition revision. It asserts the declared structural subset (`type`, `const`, `enum`, `required`, `properties`, `$defs`/local `$ref`, `unevaluatedProperties`, `items`, `uniqueItems`, `not`, `anyOf`, `pattern`) with deterministic ordering and no `format` assertion. `scope.json` lists all 56 ledger constraints with their layer, asserted keywords and explicit unproven reasons (for example Int64 range, Gregorian calendar day validity, Instant semantics and duplicate raw JSON members): **schema PASS is not complete portable validation and never proves host authority or live state**.

The same operation is available through the author CLI:

```bash
uv run python -m codology.author.cli generate \
  --ir path/to/checked-ir.json --target typescript --out path/to/consumer
```

`--ir` reads one checked structural IR `/2` document; `--target` is `rust`, `typescript` or `json-schema`; `--out` is the consumer package directory; repeatable `--option NAME=VALUE` passes typed `GenerateOptions` entries (JSON literals or plain strings), for example `--option definition=domain.product@1.0.0` for the JSON Schema target. Add `--json` for machine-readable canonical JSON on stdout (`GeneratedPackage` on success, `GenerateDiagnostic` on failure); without it, human text goes to stdout on success and stderr on failure. Exit codes are `0` for success, `1` for invalid input (target, options, IR or malformed `--option`), and `2` for cannot-complete failures (generation, protected generated files, manifests or filesystem) or CLI usage errors. Diagnostics use value-free tokens for untrusted options, keys, targets and usage arguments so paths are never echoed. Files are staged before writing, so any failure leaves the output directory unchanged.

### Generation time vs consumption time

| Phase | Needs Python | Inputs | Output |
| --- | --- | --- | --- |
| Generation (author/build machine) | **Yes** — `codology` Python API or `python -m codology.author.cli generate` | One checked structural IR `/2` document, target, typed options | Deterministic Rust, TypeScript or JSON Schema package files plus generation metadata |
| Consumption (Rust/TypeScript consumer) | **No** — Cargo/`tsc`/Node only | The generated package and its local declared dependencies (`codology-ir`, `@codology/minimal-ir`) | Typed domain values decoded from untrusted wire JSON and encoded back |

Consumers build from local path/folder dependencies; they do not import author-checkout Python modules, run Python hooks, or install Python. The statically typed domain path uses generated types and a codec that embeds the checked IR as a static constant parsed by the local SDK — it does not dynamically load an external IR file at runtime. Dynamic discovery readers (for example `structural-ir-reader`) still read a checked IR document explicitly.

### Staleness and hand-written regions

Pass `--manifest .codology-package.json` to `generate` to record the canonical metadata, package digest and per-file digests alongside the package. A manifest path that matches any generated output file after POSIX normalization, per-segment `rstrip(" .")` and `casefold` (for example `Cargo.toml`, `cargo.toml`, `Cargo.toml.`, `Cargo.toml `, `package.json` or `source-ir.json` when included) is refused as invalid input with a value-free `invalid_arguments` diagnostic (`details.reason=output_path_collision`) before anything is written; existing paths are additionally checked with `os.path.samefile` to catch filesystem-level aliases such as short names or links. Both manifest reads and writes resolve the full existing parent chain across symlinks and Windows junctions and require the final path to stay inside the resolved `--out` root; escapes refuse with `invalid_arguments` (`details.reason=manifest_outside_output`) and leave both the workspace and the outside target byte-identical. A junction pointing back inside the output tree is allowed (resolve-equal); workspace directory scans traverse deterministically in ascending name order (depth-first pre-order) and mark a resolved directory identity visited only when actually descending into it, so cyclic junctions/symlinks terminate, duplicate subtrees are counted once, and files reached through those links are classified as generated (or deduplicated as the same hand-written file at its first lexical path in that traversal) by resolved identity rather than lexical name. Windows alias normalization is deliberately applied on every platform so a workspace copied between Windows and POSIX cannot silently corrupt a generated file; on POSIX this also refuses case-only or trailing-dot/space variants of canonical generated names, a safe restriction because generated names have fixed canonical spelling and any genuinely distinct sidecar name remains available. On later regeneration with that prior manifest (explicit or auto-discovered at the default path), recorded generated files edited locally — and any pre-existing file at an output path the manifest did not record as generated, even when a new option introduces that path — cause a `generated_file_modified` refusal with a structured diagnostic and leave the workspace byte-identical. Manifest loading requires canonical 64-character lowercase SHA-256 package and per-file digests plus canonical metadata keys; malformed recorded values and unknown metadata keys fail closed as `invalid_manifest` (or `malformed_recorded_digest` in direct protection checks) without echoing the recorded text, and verification records tokenize malformed digests or unknown metadata keys even when constructed directly. A successful regeneration refreshes an auto-discovered default manifest. Without a prior manifest, the generated file set is claimed by the writer; files outside that set are hand-written, reported as `handwritten_paths`, and preserved across regeneration.

Use `verify` to compare a workspace against the current IR, target and options without writing:

```bash
uv run python -m codology.author.cli verify \
  --ir path/to/checked-ir.json --target typescript --out path/to/consumer --json
```

With `--json`, stdout carries only canonical JSON (`PackageVerification` on comparison, `GenerateDiagnostic` on failure). Status is `fresh` (exit `0`) or `stale`, `modified`, `missing`, `unverified` (exit `1`); unreadable inputs, invalid manifests and CLI usage exit `2`. `stale` reports which metadata fields changed (`source_ir_sha256`, options, tool versions) while leaving the old generated files untouched; `modified` names edited generated paths; `handwritten_paths` lists protected local files.

## Checking portable payloads

The portable payload checker validates a raw wire JSON document against **one exact definition revision** resolved from checked structural IR `/2`; a generated JSON Schema is never required as input. The Python API is `check_portable_payload(ir_bytes, payload_bytes, definition="identity@version")` (also exported from `codology.author`), returning a `PortableCheckResult` with `ok`, `status`, `exit_code`, exact `definition`, value-free `PortableDiagnostic` (`code`, JSON Pointer `path`, `expected` domain, safe `actual` type, `stage`), and the canonical wire JSON text on success. `definition` is required when the IR has more than one instance definition; a missing, ambiguous or unsupported definition fails closed.

```bash
uv run python -m codology.author.cli check-payload \
  --ir path/to/checked-ir.json --payload path/to/payload.json \
  --definition domain.product@1.0.0 --json
```

Exit codes are `0` valid payload, `1` portable payload rejection (including envelope identity/version mismatch, domain/range violations, duplicate raw JSON members, bad refs and unknown fields), and `2` cannot-complete (unreadable input, invalid IR or definition selection) or CLI usage. With `--json`, stdout carries only canonical JSON (`PortableCheckResult` on comparison, `GenerateDiagnostic` on read failure); without it, human text goes to stdout on success and stderr on failure. The checker reuses the S69 portable codec for exact Int64/Decimal/Money/Date/Instant/Duration, presence/nullability, enums, nested Values, typed refs, cardinality, canonical ordering and duplicate JSON member detection, so schema PASS never implies portable PASS. Live host state — record existence, tenant/scope, grants, approval, freshness and effect delivery — remains outside portable checking.

A native standalone checker is also available from the Rust workspace; it needs no Python runtime and no generated schema:

```bash
cargo build --manifest-path native/rust/Cargo.toml -p codology-checker
native/rust/target/debug/codology-checker \
  --ir path/to/checked-ir.json --definition domain.product@1.0.0 \
  --payload path/to/payload.json
```

Stdout carries one canonical JSON result with `ok`, `status`, `exit_code`, exact `definition`, and a value-free `diagnostic` (`code`, JSON Pointer `path`, `expected` domain, safe `actual` type, `stage`, `details`); `canonical` is always `null` so payload values are never printed. Exit classes are `0` valid, `1` payload rejected, `2` invalid/unsupported IR or definition selection, and `3` cannot-complete (missing/unreadable input or invalid arguments). See [Native Rust workspace](native/rust/README.md) for details.

For handoff to an environment without a checkout or build toolchain, build with `cargo build --release -p codology-checker` from `native/rust/` and ship the release executable plus [its usage document](native/rust/checker/README.md). The [distribution section](native/rust/README.md#distributing-the-standalone-checker) defines the exact shipped set, observed runtime requirements, and the reproducible isolated-sandbox check; platform support is claimed only for the tried Windows x64 environment.

## Comparing two IR revisions

The semantic diff CLI compares two checked IR files with explicitly declared revisions and prints the same canonical report produced by `codology.evolution.diff_ir`:

```bash
uv run python -m codology.evolution.cli diff \
  --before-ir path/to/before.json --after-ir path/to/after.json \
  --before-revision v1 --after-revision v2 --json
```

`--json` writes only canonical JSON (`status` plus `report`) to stdout; without it, a human summary is printed to stdout on success and stderr when the comparison does not complete. Exit codes are `0` unchanged, `1` observed changes (not a policy verdict), `2` not evaluated (missing or invalid IR, undeclared revision or CLI usage), with `3` reserved for a separate policy verdict. See [semantic diff](docs/dev/semantic-diff.md) for the report contract.

### Layered check matrix

The conformance lane carries a layered matrix over one shared contract vector set, reporting `schema`, `cli`, `binary`, `sdk` and `host` separately:

```bash
uv run python -m conformance.layer_matrix          # matrix only, canonical JSON plus table
uv run python -m conformance --matrix               # baseline lane plus matrix
CODOLOGY_CHECKER_BINARY=path/to/codology-checker uv run python -m conformance.layer_matrix
```

A Draft 2020-12 schema proves only its asserted structural subset; `scope.json` names every unproven constraint, and a schema PASS never proves portable or host acceptance (for example CE-1 passes the schema and is rejected by the CLI, native checker and SDK codec). The native checker binary is optional: when the IR, payload, binary or SDK dist is absent or unrunnable, that cell is reported `not_evaluated`, never passed. A wire-valid payload denied by host authority is recorded on the `host` layer with its authority code (`DENIED`), never as a wire error. Exit codes are `0` complete, `1` contract mismatch, and `2` incomplete (`not_evaluated` present, no mismatch).

## Support and limitations

- **Initial profile:** embedded Python + SQLite, with provider contracts designed so other backends can be added.
- **PostgreSQL:** optional and evaluated experimentally; it is not required for the initial profile, and no parity with the SQLite profile is claimed.
- **Databricks:** an experimental read-only binding (no write capability).

This is a Developer Preview: there are no API-stability, parity, or SLA/support commitments, and APIs may change before a stable release. See [Profile compatibility](docs/dev/profile-compatibility.md) for what is public, internal, or experimental.

## Docs and examples

- [Developer documentation](docs/dev/README.md) — setup, usage, architecture, testing, operations, and limits.
- [Examples](examples/) — runnable checkout scenarios, including the replenishment quickstart above.
- [Source layout](docs/dev/source-layout.md) — repository map, import boundaries, and the current canonical import paths.
- [Product direction for 1.0.0](docs/next-roadmap/index.md) — proposed contracts and acceptance criteria, not features of the current release.
- [Implementation plan](docs/PLAN.md)

## Independent application

**Evidence Graph** is an independent application in a separate repository ([triet4p/evidence-graph](https://github.com/triet4p/evidence-graph)). It consumes Codology from a pinned, locally built wheel installed non-editable — not from PyPI — and it does not ship with Codology.

## Contributing and license

Before contributing, set up the environment and run the checks as documented in [Setup](docs/dev/setup.md) and [Testing](docs/dev/testing.md).

**License:** MIT — see [LICENSE](LICENSE). Evidence Graph is a separate application and is licensed separately in its own repository.
