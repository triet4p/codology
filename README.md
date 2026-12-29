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

From one checked structural IR `/2` document, the public Python API generates a complete Rust or TypeScript domain package in memory with deterministic file bytes and generation metadata:

```python
from codology import generate_package

package = generate_package(ir_bytes, target="typescript")
for path, content in package.files.items():
    print(path, len(content))
print(package.metadata.source_ir_identity, package.metadata.generator_version)
```

`target` is `"rust"` or `"typescript"`, and optional `options` accepts `GenerateOptions` or a validated option mapping. Invalid IR versions, targets, options or backend generation raise `GenerateError` with a structured `diagnostic` and never return a package.

The same operation is available through the author CLI:

```bash
uv run python -m codology.author.cli generate \
  --ir path/to/checked-ir.json --target typescript --out path/to/consumer
```

`--ir` reads one checked structural IR `/2` document; `--target` is `rust` or `typescript`; `--out` is the consumer package directory; repeatable `--option NAME=VALUE` passes typed `GenerateOptions` entries (JSON literals or plain strings). Add `--json` for machine-readable canonical JSON on stdout (`GeneratedPackage` on success, `GenerateDiagnostic` on failure); without it, human text goes to stdout on success and stderr on failure. Exit codes are `0` for success, `1` for invalid input (target, options, IR or malformed `--option`), and `2` for cannot-complete failures (generation or filesystem) or CLI usage errors. Diagnostics use value-free tokens for untrusted options, keys, targets and usage arguments so paths are never echoed. Files are staged before writing, so any failure leaves the output directory unchanged.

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
