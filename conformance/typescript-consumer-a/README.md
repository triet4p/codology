# TypeScript consumer A bundle

This pin-only bundle consumes the frozen Corpus A IR and wire payloads through
`@codology/minimal-ir` and the generated `@codology/replenishment-domain` API.
The generated API delegates payload validation and canonical encoding to
`@codology/wire-seed`. The CLI is compiled to Node ESM; Python is not part of
its build or runtime path. The Python wire-seed encoder is used only by the
cross-language conformance test to prepare an input before launching Node.

## Corpus linkage

The bundle links to `codology.corpus-a/1` through
`conformance/corpus-a/manifest.json`, SHA-256
`a75be1a6dcaa31cc5bd469664ff5faaf1727b02ac1bf3016d43e0cce9e54595c`.
It consumes the listed IR and payload bytes without regenerating Corpus A.

## Inventory and pins

`manifest.json` pins every file required by the TypeScript workspace build and
consumer run, plus the Python test-side encoder oracle:

- Consumer: `native/typescript/consumer/package.json`, `tsconfig.json`, and
  `src/main.ts`.
- Generated domain: package config, compiler config, and generated
  `src/index.ts`.
- TypeScript IR and wire workspaces: package configs, compiler configs, and
  sources. The wire test source and its declaration input are included because
  the workspace's strict build compiles them.
- Workspace root: `package.json`, `package-lock.json`, and `tsconfig.base.json`.
- Corpus A: its manifest, replenishment IR, valid product, valid Int64-boundary
  product, and missing-link error payload.
- Python conformance oracle: `src/codology/model/wire_seed.py`; it runs in the
  pytest process only and is not copied into the clean TypeScript workspace.

Each path is repository-relative and has a SHA-256 entry. The recorded toolchain
is Node `22.23.4`, npm `12.2.1`, and TypeScript `5.9.3`. Generated sources are
pinned as checked-in build inputs; reproduction does not invoke the Python
TypeScript domain generator.

## Reproduce from a clean copy

Copy each `files[].path` from the repository into a clean directory while
preserving its relative path. Then, from that copy's `native/typescript`
directory, install from the pinned lockfile and build in dependency order:

```sh
npm ci --offline --no-audit --no-fund
npm run build --workspace @codology/minimal-ir
npm run build --workspace @codology/wire-seed
npm run build --workspace @codology/replenishment-domain
npm run build --workspace @codology/replenishment-consumer
node consumer/dist/main.js \
  --ir ../../conformance/corpus-a/ir/replenishment.ir.json \
  --payload ../../conformance/corpus-a/payloads/valid-product.json \
  --out /path/to/output.json
```

If npm reports that a dependency is not cached for offline use, rerun
`npm ci --no-audit --no-fund` with the pinned lockfile and the configured npm
registry/cache available. The conformance test makes the same offline-first
attempt and only falls back when the failure indicates an unavailable cache.

The CLI reports Product metadata, typed warehouse/supplier links, exact decimal
stock values, available stock, and `max(0, target_stock - (on_hand -
reserved_stock))`. `--out` writes the generated domain encoder's canonical JSON
through a create-new temporary file in the output directory and renames it into
place. Invalid IR/payload and write errors are nonzero exits with stable error
codes on stderr; data failures do not create a partial output file.
