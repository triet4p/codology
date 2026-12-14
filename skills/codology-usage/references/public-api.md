# Public API map — Codology

Which surface to import from, and what each owning module is for. A symbol
being importable is not proof it is public: the repository's
profile-compatibility matrix decides public vs internal vs experimental
per profile. When in doubt, import from the root `codology` (portable
re-exports) or from the canonical submodule listed here, and check the
matrix before depending on anything else.

## Import boundary in one picture

| You need | Import from | Notes |
|---|---|---|
| Static pipeline: `load`, `link`, `snapshot`, `ModuleDeclarations`, `DefinitionKey`, `LoadedDeclarations`, `LinkedDeclarations`, `Snapshot` | `codology` (root) | Portable core; importing `codology` must never require a database, credential, or backend SDK |
| Author validation/inspection: `validate_modules`, `describe_authored_model`, `AuthorValidation` | `codology` (root) | DB-free; `require_snapshot()` raises on diagnostics instead of returning a snapshot |
| Declaration primitives: `ObjectType`, `Value`, `Interface`, `Composition`, `Link`, `Field`, `Module`, `Declaration`, `Function`, `Action`, `Effect`, `ObjectRef` | `codology.declarations` | Pure metadata defined here; not re-exported from the root |
| Logical value types, money, shared errors | `codology` (root) / owning submodule | `LogicalType`, `MinorMoney`, package errors |
| Portable read contracts (query, link traversal, typed objects, schema) | `codology` (root) and `codology.read` helpers | Contracts and ports; a binding supplies the actual store access |
| Action ports/runtime (binding, engine entry points, ledger, waiting, outbox) | `codology` (root) for portable contracts; engine implementation details only via documented contracts | Writes execute through the engine inside a scoped unit of work |
| Host authority and composition (tenant, session, grants, policy, governed host read, invoke/preview) | `codology.host.*` | Outside the portable boundary; only import when the caller really is host-side |
| Built-in adapters (SQLite, PostgreSQL, Databricks) | `codology.adapters.*` | Provider integrations; PostgreSQL/Databricks are experimental (see limits) |
| External adapter contract | `codology.adapter_sdk` | For adapters installed outside the core wheel |
| Author diff/testkit tooling | `codology.author.diff`, `codology.author.testkit` | No backend access required |

## Canonical paths (cut over once, no aliases)

Several modules lived at the package root before `0.1.0` and moved exactly
once to canonical submodule paths, with **no compatibility aliases** for
the old paths:

- host composition: `codology.host.*` (canonical governed read:
  `codology.host.read.*`);
- adapters: `codology.adapters.sqlite.*`,
  `codology.adapters.postgres.*`, `codology.adapters.databricks.*`;
- author tooling: `codology.author.diff`, `codology.author.testkit`
  (`describe_authored_model()` stays reachable from the root);
- artifacts build/channel: `codology.artifacts.build`,
  `codology.artifacts.channel`, `codology.artifacts.revision_resolution`.

Root re-exports for the portable group (model, read, actions, author
inspection) kept their names. Code written against a pre-move flat path
must be updated to the canonical path; do not add shim modules.

## What "public" does and does not promise

- **Public** = documented contract with evidence *in the named profile*.
  It does not imply a published wheel, a support matrix, or availability
  on every Python/OS/database.
- **Experimental** (e.g. the PostgreSQL profile, the Databricks read-only
  binding) may change without parity claims. Do not build a correctness
  argument that assumes PostgreSQL ≡ SQLite behaviour or Databricks writes.
- **Internal** implementation modules (private helpers, pipeline internals
  beyond the documented entry points) may be restructured at any time.
  Importing them couples you to internals the project never promised to
  keep; see [anti-patterns.md](anti-patterns.md).
- `codology.__version__` is the release marker (`0.1.0` for the Developer
  Preview). The package has no `python -m codology` entry point; runnable
  entry points are the examples and conformance harness in the checkout.

## The four layers — keep them separate

1. **Declarations** (`codology.declarations`) — backend-independent
   metadata. No I/O, no DSN, no grants.
2. **Static pipeline** (`load` → `link` → `snapshot`) — collects,
   resolves references/exports/kinds/handler contracts, publishes an
   immutable snapshot. Link *inspects* handlers; it never executes them.
3. **Runtime** (read contracts, action engine) — executes handlers later,
   inside a scoped unit of work, with guarded commits and request-key
   replay.
4. **Host/adapter authority** (`codology.host.*`, `codology.adapters.*`) —
   sessions, grants, policy, credentials, and provider wiring. Host-side
   checks run before invocation, and result access is gated separately.

Most usage bugs are layer confusions between these four; the
anti-patterns reference maps the common ones to fixes.
