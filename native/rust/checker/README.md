# `codology-checker` — standalone payload checker

This document ships with the release executable. The checker validates one raw
wire JSON payload against one exact `identity@version` definition resolved from
a checked structural IR `/2` document. It does not need Python, a generated
JSON Schema, a generated domain package, an SDK project, network access, or any
hidden validation service at check time.

## Shipped set

Two files form the distribution handed to a receiving environment:

1. `codology-checker` (`codology-checker.exe` on Windows) — release executable.
2. `README.md` — this usage document.

Checked IR and payload JSON files are **inputs supplied by the caller**, not
part of the executable distribution. The repository's `tests/fixtures/` and
`native/rust/checker/tests/fixtures/` files serve as repeatable test inputs.

## Producing the shipped files (build machine)

From `native/rust/` with the Rust toolchain pinned by `rust-toolchain.toml`:

```sh
cargo build --release -p codology-checker
```

Copy `native/rust/target/release/codology-checker` (or `codology-checker.exe`
on Windows) and `native/rust/checker/README.md` into the same directory on the
receiving environment. No other file from the checkout is required to run it.

The reproducible handoff check that performs this build, assembles an isolated
sandbox, and exercises the copied binary with build tooling removed from `PATH`
is:

```sh
cargo test -p codology-checker --test handoff -- --nocapture
```

## Running on the receiving environment

Run from any working directory; paths are read relative to the current working
directory unless given as absolute paths:

```sh
./codology-checker \
  --ir path/to/checked-ir.json \
  --definition domain.product@1.0.0 \
  --payload path/to/payload.json
```

On Windows, use `codology-checker.exe` with the same arguments. `--ir`,
`--definition` (`identity@version`), and `--payload` are all required;
`--flag=value` is also accepted.

Stdout carries exactly one canonical JSON result with `ok`, `status`,
`exit_code`, `definition` (`identity` and `version`), `diagnostic` (or `null`),
and `canonical` (always `null`, so payload and secret values are never printed).
Stderr is unused. Diagnostics are value-free: payload pointers preserve only
oracle-contractual member names, IR pointers keep only canonical IR grammar
segments, and identity/version labels use a lowercase identifier grammar.

| Exit | Status | Meaning |
| --- | --- | --- |
| `0` | `valid` | Payload decoded, re-encoded, and round-trip checked against the exact definition. |
| `1` | `payload_invalid` | Payload rejected by the portable codec (`diagnostic.path` is the exact payload pointer or empty for malformed JSON). |
| `2` | `invalid_ir` / `invalid_definition` | Unsupported/invalid IR, or exact definition selection/conversion failed. |
| `3` | `cannot_complete` | Missing/unreadable input or invalid CLI arguments (`diagnostic.path` is `/ir`, `/payload`, or `/definition`). |

The Python author CLI `check-payload` exposes the same IR-driven portable check with three exit classes: `0` valid, `1` portable payload rejection, `2` cannot-complete/unsupported IR or definition selection. Its `--json` result uses the same value-free diagnostic fields.

## Layer separation

A generated JSON Schema proves **only its asserted Draft 2020-12 structural subset**; its `scope.json` sidecar lists the constraints left unproven (including Int64 range, Gregorian calendar day validity, Instant semantics and duplicate raw JSON members). Schema PASS is never complete portable validation and never proves host authority or live state: CE-1 (`"9223372036854775808"`) passes the schema and is rejected by the standalone binary, the Python CLI and the SDK codec. Host grants and approval are outside every wire checker; a wire-valid action without a grant is denied by the host with authority code `DENIED`, not with a wire error.

The shared conformance matrix runs these surfaces together over one contract vector set:

```sh
uv run python -m conformance.layer_matrix
uv run python -m conformance --matrix
CODOLOGY_CHECKER_BINARY=path/to/codology-checker uv run python -m conformance.layer_matrix
```

Missing IR, payload, binary or SDK prerequisites are recorded `not_evaluated` (never passed); the lane exits `0` when complete, `1` on a contract mismatch, and `2` when incomplete.

## Observed runtime requirements and verified environment

Verified environment (only): Windows x64 (`Windows 10.0.26300.10251`,
`PROCESSOR_ARCHITECTURE=AMD64`), release binary built with
`rustc 1.100.0` (`x86_64-pc-windows-msvc`) and Microsoft VC++ Build Tools
`14.43.34810`. The handoff check ran the copied release executable from an
isolated scratch directory outside the checkout with `PATH` reduced to OS
system directories; `python`, `python3`, `cargo`, `rustc`, and `uv` were
verified absent on that `PATH`, with no checkout, SDK, domain package, or
generated schema present in the sandbox.

Dynamic imports of the release executable observed with
`dumpbin /DEPENDENTS`:

- `KERNEL32.dll`, `ntdll.dll`, `bcryptprimitives.dll`,
  `api-ms-win-core-synch-l1-2-0.dll`
- `VCRUNTIME140.dll`, `api-ms-win-crt-math-l1-1-0.dll`,
  `api-ms-win-crt-string-l1-1-0.dll`, `api-ms-win-crt-runtime-l1-1-0.dll`,
  `api-ms-win-crt-stdio-l1-1-0.dll`, `api-ms-win-crt-locale-l1-1-0.dll`,
  `api-ms-win-crt-heap-l1-1-0.dll`

All crate dependencies (`codology-ir`, `serde`, `serde_json`, and their
transitive crates) are statically compiled into the executable. The only
external requirements observed are the Windows x64 OS libraries and the MSVC
C runtime (`VCRUNTIME140.dll` / `api-ms-win-crt-*`, present on the tested host;
a bare Windows host without the Visual C++ 2015–2022 x64 runtime may need that
runtime installed). No Python interpreter, Rust toolchain, or non-OS shared
library is loaded at runtime.

**Supported-platform claim:** only the Windows x64 environment above was tried
and verified. No claim is made for other operating systems, CPU architectures,
Windows builds, or packaging/installer channels.
