# Best practices — using Codology correctly

## Install and environment

- Install the published release with `pip install codology==0.1.0`, or
  from a source checkout with `uv sync --locked --no-dev` (Python 3.13).
  `0.1.0` is a Developer Preview published on PyPI.
- Keep extras opt-in: `--extra host` / `--extra postgres` only when the
  task actually uses host verification or the experimental PostgreSQL
  profile. The base install has no runtime dependencies.
- Verify with an import + version print before debugging anything else.
  If `import codology` fails, the environment is wrong — fix that first
  instead of working around it in code.

## Declaring

- Give every declaration an explicit `identity` and `version` string.
  Never derive identity from the Python class name, file name, table, or
  column — renaming any of those must be a no-op for the contract.
- Look up by the exact `(identity, version)` pair. There is no `latest`;
  ambiguous resolution is an error to surface, not a choice to guess.
- Treat `Module.exports` as the real visibility contract: cross-module
  references are valid only to exported identities, matched by identity
  string, not by importing the same Python class object.
- Use `Interface` only to pin a shared field shape. It has no key type,
  links, handler, permission, or grant, and it is never a link target.
- Use `Composition` when a contract must pin an exact member set; never
  infer membership from field shape alone.
- Keep declarations free of storage concerns: no table/column names as
  identity, no SQL, no DSN, no credentials, no provider SDK imports.
  Mapping onto a stored schema is a binding concern.
- Declare `Field(...)` explicitly where exact logical type, requiredness,
  nullability, or unit matters; there is no defaulting or coercion from
  Python bases or mixins.

## Pipeline discipline

- Run the stages in order and keep their meanings distinct:
  `load` collects and checks identity/fields without resolving references;
  `link` resolves references, exports, kinds, and handler contracts
  without executing handlers; `snapshot` publishes the immutable model.
- Use `validate_modules(...)` for author feedback and
  `describe_authored_model(...)` for DB-free inspection rather than
  hand-rolling checks against pipeline internals.
- Pin what you publish: a manifest pins the exact revision (digest over
  canonicalised source bytes) and contains no binding, DDL, data, driver,
  or grant. Changing declaration bytes means a new artifact/revision,
  not an in-place edit under the same pin.
- Treat link/inspection diagnostics as build errors. A model that links
  with warnings you then ignore at runtime will fail later, further from
  the cause.

## Binding, reading, and writing

- Connect snapshot to store through an explicit binding; declarations
  themselves open no connection and read no data.
- Read through the portable read contracts so policy/scope live in one
  place; do not query tables directly and then dress rows up as typed
  objects by hand.
- Execute writes through the engine. The handler does no I/O and opens no
  database — it registers guarded creates/effects through the context the
  engine supplies, and the engine commits them atomically with the
  scoped ledger entry.
- Give every write attempt a stable `request_key` and reuse it exactly
  for retries of the *same* intent in the *same* scope: replay returns
  the stored result. A changed intent under the same key is refused —
  that refusal is the safety mechanism working, not a bug.
- Distinguish the three retry situations before retrying: replay (stored
  result returned — stop), key/intent mismatch (refused — fix the intent
  or mint a new key), and unknown outcome (reconcile first; do not blindly
  resend and do not assert either outcome).
- Keep handler logic pure and deterministic where the contract requires
  it (e.g. read-only `Function` handlers): inputs are the declared
  fields, output is the declared result, side effects belong to Actions.

## Authority separation

- A permission name in a declaration (e.g. `"<identity>.invoke"`) is a
  contract identifier. Whether a caller *holds* that permission is a
  host-side grant/session/policy decision in `codology.host.*`.
- Never implement tenant/session/grant checks inside declarations or
  handlers as a substitute for host authority, and never treat a
  successful declaration/link as proof that a call is authorised.
- Result access after a write is gated separately from invocation;
  design callers to handle "committed but not readable by this caller"
  as a normal outcome, not an exception to hack around.

## Portability and hygiene

- Import only the root portable surface or documented canonical
  submodules. Importing `codology` alone must stay DB-free — do not pull
  `codology.host.*` or adapter modules into portable code paths.
- Keep secrets in environment/config supplied by the host, never in
  declarations, examples committed to the repo, or log output.
- State the profile you verified (SQLite initial profile vs experimental
  PostgreSQL/Databricks) in your report; never generalise a profile-local
  result into a parity claim.
- Prefer runnable verification (bundled script, documented quickstart
  values) over reasoning from source text alone.
