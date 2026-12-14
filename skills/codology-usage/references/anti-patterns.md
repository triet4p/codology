# Anti-patterns — mistakes and their fixes

Each entry: the mistake, why it fails, and the correction. The first
three are the confusions this skill exists to prevent.

## 1. Importing internal APIs

- **Mistake:** reaching into undocumented submodule internals (private
  helpers, pipeline implementation modules beyond the documented entry
  points), or assuming anything present in `codology.__all__` or in a
  submodule is a stable public contract.
- **Why it fails:** internals restructure freely between releases.
  Presence is not a promise; the profile-compatibility matrix is what
  marks a surface public, per profile.
- **Fix:** import from the root `codology` portable re-exports or the
  canonical documented submodules (`codology.declarations`,
  `codology.host.*`, `codology.adapters.*`, `codology.adapter_sdk`,
  `codology.author.diff`/`testkit`). Check the matrix before depending on
  a borderline symbol. Never resurrect pre-move flat root paths — the
  move was a one-time cutover with no aliases.

## 2. Confusing host authority with declarations

- **Mistake:** treating a permission string declared on a
  `Function`/`Action`, a successful `link`, or a built snapshot as proof
  that a caller is authorised — or implementing tenant/session/grant
  checks inside declarations/handlers instead.
- **Why it fails:** declarations are backend-independent metadata with no
  grants in them. Authority is enforced host-side (`codology.host.*`):
  session validity, current policy, per-operation permission, and a
  separate gate on reading the result. Skipping or duplicating those
  checks in the wrong layer either bypasses enforcement or diverges from
  it.
- **Fix:** keep declarations authority-free. Let the host compose
  session/grants/policy and gate invocation; let the engine validate
  authority and scope at execution. Handle "committed but result not
  readable by this caller" as a designed outcome.

## 3. Executing handlers directly (bypassing the engine)

- **Mistake:** calling a declared handler method yourself, or assuming
  `link` already ran it.
- **Why it fails:** link only inspects signatures/contracts. Direct calls
  skip authority/scope validation, the scoped unit of work, guarded
  commit, the ledger, and request-key replay — the handler also expects
  a context the engine supplies, not a database you open yourself.
- **Fix:** invoke writes through the engine with a binding and a stable
  `request_key`. Keep handlers pure: validate inputs, register
  creates/effects on the supplied context, return the declared result.

## 4. Inferring identity or version

- **Mistake:** deriving `identity`/`version` from class names, file
  names, table/column names, or "latest" lookups.
- **Why it fails:** identity is an explicit string contract; lookup is by
  exact `(identity, version)`. Renaming a class then silently changes the
  ontology, and "latest" makes resolution ambiguous and non-reproducible.
- **Fix:** set `identity`/`version` explicitly on every declaration and
  look up exact pairs (e.g. `snapshot.lookup("inventory.product", "1.0.0")`).

## 5. Putting storage or secrets in declarations

- **Mistake:** SQL, table/column mapping, DSN, credentials, or provider
  SDK imports inside declaration modules.
- **Why it fails:** it breaks backend independence, leaks secrets into
  versioned metadata, and can make `import codology` require a database
  or driver — which the portable boundary forbids.
- **Fix:** declarations stay pure metadata. Storage mapping lives in the
  binding/adapter; secrets come from host-supplied environment/config.

## 6. Misusing request keys

- **Mistake:** reusing a `request_key` with a changed intent (e.g.
  regenerated quantities after data changed), minting a new key to force
  a duplicate write, or blindly resending after an `UNKNOWN` outcome.
- **Why it fails:** same key + different intent is refused by design
  (the stored result no longer matches); a new key is a genuinely new
  write; `UNKNOWN` means no authoritative result yet — resending can
  duplicate, and asserting either outcome can lose or fabricate work.
- **Fix:** same key only for the identical intent in the identical scope;
  new key only for a genuinely new attempt; reconcile first on
  `UNKNOWN`, then follow the recorded outcome.

## 7. Treating examples and lab wiring as production auth

- **Mistake:** copying an example's fixed tenant/principals/grants, or
  assuming the seeded demo database proves a production profile.
- **Why it fails:** examples are governed-lab slices with deliberately
  fixed identities on a scratch file; they demonstrate the contract, not
  a deployable authority setup.
- **Fix:** use examples to verify behaviour and values; wire real
  tenants, sessions, and grants through the host layer for anything real.

## 8. Over-claiming backend parity

- **Mistake:** stating or assuming PostgreSQL parity with SQLite, or
  Databricks write capability, from a profile-local check.
- **Why it fails:** PostgreSQL is optional/experimental and evaluated
  within a bounded profile; Databricks is an experimental **read-only**
  binding. Neither parity nor writes are supported claims.
- **Fix:** name the exact profile verified and its limits in code
  comments, docs, and reports. Keep fail-closed profile selection —
  never silently fall back to a different backend.

## 9. Pulling host/adapter imports into portable code

- **Mistake:** importing `codology.host.*` or adapter modules just to use
  declarations or read contracts.
- **Why it fails:** it drags optional dependencies (host verification,
  DB drivers) into code paths that must stay DB-free, breaking the
  import boundary and clean installs of the base package.
- **Fix:** portable code imports only the root/`codology.declarations`/
  read/action contracts. Host composition imports its own modules at the
  composition root, where extras are explicitly installed.
