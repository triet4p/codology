---
name: codology-usage
description: Use Codology correctly end to end — install it, declare a typed ontology-as-code model, run load/link/snapshot, and use the public read/action APIs without internal-API or host-authority confusion. Use when setting up Codology, writing declarations (ObjectType, Link, Module, Function, Action), choosing import paths, or diagnosing import-boundary and declaration-vs-authority errors. Developer Preview 0.1.0 published on PyPI — `pip install codology==0.1.0`.
---

# Codology Usage

Standalone skill: everything needed is in this directory plus the installed
`codology` package. It does not require any sibling skill.

Codology is a code-first Python framework for defining entities, relations,
and business behaviour as typed, versioned declarations, executed by an
embedded engine on the host's existing infrastructure. This skill covers
the *usage* journey only: install → declare → load/link/snapshot → use the
public API → verify.

## When to activate

Activate when the task is any of:

- installing or verifying a Codology environment;
- writing or reviewing declarations (`ObjectType`, `Value`, `Link`,
  `Interface`, `Composition`, `Module`, `Function`, `Action`, `Effect`);
- choosing between `codology`, `codology.declarations`, `codology.host.*`,
  or `codology.adapters.*` import paths;
- running the static pipeline (`load` → `link` → `snapshot`,
  `validate_modules`) or pinning a manifest;
- using portable read/action contracts, or explaining why a call was
  refused when declaration, binding, and host authority are confused.

Do not use this skill as a substitute for backend-specific connection
runbooks, host IAM/approval operations, or tracing library internals.
Those are separate concerns; this skill states their boundaries but does
not operate them.

## Inputs

Gather these before writing code; ask for only what is missing:

| Input | Why |
|---|---|
| Python 3.13 and [`uv`](https://docs.astral.sh/uv/) available | Pinned toolchain for the checkout install |
| A Codology checkout (or an environment where `import codology` succeeds) | `0.1.0` is a Developer Preview, **published on PyPI** — install with `pip install codology==0.1.0` |
| Domain identities and versions to declare | Identity/version are explicit strings, never inferred from class or file names |
| Intended surface: declare-only, bind+read, or action write | Determines whether a binding/store and host authority are in scope at all |
| Backend/profile actually claimed | SQLite is the initial profile; PostgreSQL is optional/experimental; Databricks is an experimental read-only binding. Never claim parity beyond the stated profile |

## Procedure

### 1. Install from a source checkout

From the repository root:

```bash
git clone https://github.com/triet4p/codology.git
cd codology
uv sync --locked --no-dev
uv run --locked --no-dev python -c "import codology; print(codology.__version__)"
```

Expected: prints `0.1.0`. `--locked` installs exactly what `uv.lock` pins;
`--no-dev` installs only the runtime environment. Add extras only when the
task needs them (`--extra host` for Argon2id host verification,
`--extra postgres` for the experimental PostgreSQL profile); the base
install has **no runtime dependencies** and importing `codology` must not
require a database, credentials, or a backend SDK.

### 2. Declare — pure, backend-independent metadata

Declarations describe structure and behaviour contracts; they contain no
SQL, no connection strings, no credentials, and no host grants.

```python
from codology import DefinitionKey, ModuleDeclarations, link, load, snapshot
from codology.declarations import Link, Module, ObjectType

WAREHOUSE = DefinitionKey("inventory.warehouse", "1.0.0")
PRODUCT = DefinitionKey("inventory.product", "1.0.0")


class Warehouse(ObjectType):
    identity = WAREHOUSE.identity
    version = WAREHOUSE.version
    name: str


class Product(ObjectType):
    identity = PRODUCT.identity
    version = PRODUCT.version
    name: str
    on_hand: int
    target_stock: int
    warehouse = Link[Warehouse, "one", "navigable", "required"]


class Inventory(Module):
    identity = "inventory.catalog"
    version = "1.0.0"
    exports = (Warehouse, Product)


GROUP = ModuleDeclarations(Inventory, (Warehouse, Product))
```

Rules that matter:

- `identity` and `version` are explicit, non-empty strings on every
  declaration. Lookup is by the exact `(identity, version)` pair — there
  is no "latest".
- A `Module` is the ownership boundary; its `exports` gate cross-module
  references (matched by identity, not by Python class).
- Link targets must be valid targets in the owner module's exports.
  An `Interface` pins only a field shape: it is never a `Link`/`ObjectRef`
  target and carries no key type, links, handler, or permission.
- Declared collections are copied and frozen at declaration time; mutating
  the source afterwards does not change the declaration.
- A `Function`/`Action` handler is only *inspected* during link (signature
  and contract). It is not executed by `load`/`link`/`snapshot`.

See [references/public-api.md](references/public-api.md) for which module
owns which symbol, and [references/best-practices.md](references/best-practices.md)
for declaration discipline.

### 3. Load → link → snapshot (static pipeline)

```python
loaded = load(GROUP)  # collect + identity/field checks; no refs resolved
linked = link(loaded)  # resolve references, exports, kinds, handler contracts
snap = snapshot(linked)  # immutable, publishable model
entry = snap.lookup("inventory.product", "1.0.0")
```

`validate_modules(GROUP)` runs the author-facing check and returns an
`AuthorValidation` (`ok`, `diagnostics`, `require_snapshot()` raises on
diagnostics); `describe_authored_model(...)` inspects declarations without
a backend. Prefer these for author feedback over calling the pipeline
pieces by hand.

### 4. Use the public API — through bindings, not around them

- Root `codology` re-exports only the portable core (declarations pipeline,
  model, read contracts, action ports/runtime, author inspection). Import
  from the root or from the canonical submodule documented in
  [references/public-api.md](references/public-api.md).
- Reading and writing happen through a *binding* that connects a snapshot
  to a store, plus the read/action contracts. The declaration itself opens
  no connection.
- Action writes go through the engine: it validates authority and scope,
  executes the handler inside a scoped unit of work, and commits a guarded
  transaction. Replaying the same `request_key` with the same intent in
  the same scope returns the stored result instead of writing again.
- Host authority (tenant, session, grants, policy) is enforced host-side
  in `codology.host.*`, separately from declarations and separately again
  for result access. A permission string named in a declaration is a
  contract name, not a grant the caller holds.

### 5. Verify

Run the bundled minimal journey from the repository root:

```bash
uv run --locked --no-dev python skills/codology-usage/scripts/verify_journey.py
```

Expected: version line, load/link/snapshot counts, a `lookup` hit for the
declared product identity, validation `ok`, and a final `PASS` line
(exit 0).

For the end-to-end example journey (seed → typed read → propose → order →
safe replay), run the documented replenishment quickstart from the
checkout root and check the stated values rather than eyeballing output:

```bash
uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev python -m examples.replenishment read --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev python -m examples.replenishment decide --db .tmp/quickstart/replenishment.sqlite
```

Expected: `decide` prints quantities **7** (`product-1`: 3 on hand against
a target of 10) and **0** (`product-2`: 12 on hand, already at target);
`decide` only prints proposals and writes no order. The seed refuses to
overwrite an existing file — use a fresh `--db` path when repeating.

## Boundaries and limits

- Developer Preview: no API-stability, parity, or SLA commitments; APIs
  may change before a stable release. `0.1.0` is published on PyPI
  (`pip install codology==0.1.0`).
- Determine whether a symbol is public, internal, or experimental from the
  profile-compatibility matrix in the repository docs — not from its mere
  presence in `codology.__all__` or in a submodule.
- PostgreSQL support is optional and experimental; Databricks is an
  experimental read-only binding with no write capability. Neither fact
  may be upgraded into a parity claim.
- Examples live in the checkout only and are not included in the wheel;
  this skill directory is likewise repository content, not wheel content,
  and the library never imports it.
- Keep credentials and provider dependencies out of declarations and out
  of the portable package boundary.

## References

- [references/public-api.md](references/public-api.md) — public surface by
  owning module, canonical import paths, and the portable boundary.
- [references/best-practices.md](references/best-practices.md) —
  declaration, pipeline, binding, and idempotency practices.
- [references/anti-patterns.md](references/anti-patterns.md) — frequent
  mistakes, why they fail, and the correction for each.
- [scripts/verify_journey.py](scripts/verify_journey.py) — runnable
  minimal journey: install check, declare, load/link/snapshot, validate,
  lookup.
