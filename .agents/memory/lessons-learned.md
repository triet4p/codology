# Lessons learned

## [2026-11-29] Keep Link declaration validation orthogonal to FK direction

**Symptom:** Legacy `Link` declarations without explicit optionality passed `bind_link_graph` after adding target-side `many` mappings.
**Root cause:** The direction-specific mapping checks replaced the independent declaration-optionalness invariant.
**Fix / workaround:** Validate `spec.optionality` before branching on `foreign_key_side`; keep source-side nullability checks in SQLite preflight.
**Watch out for:** When adding storage orientations to `LinkBinding`, keep declaration-intrinsic checks independent of direction-specific mapping checks.

## [2026-12-01] Approval barrier can be re-entered after callback conflict

**Symptom:** A two-process callback race timed out after one callback completed and the competing process stopped at an authority IPC gate.
**Root cause:** The losing callback re-enters the host authority check when replaying the decision that won the unique-key race; the test authority reused its one-shot release gate on this second call.
**Fix / workaround:** Consume the gate flag before the first wait so only the initial authority check synchronizes the competing processes.
**Watch out for:** Concurrent callback replay may call live authority more than once; do not leave a deterministic start barrier armed for later policy checks.

## [2026-12-01] Persistent observer SELECT plans break after schema drift

**Symptom:** The independent PostgreSQL observer raised `cached plan must not change result type` after a schema-drift fixture renamed a column.
**Root cause:** Psycopg auto-prepared the observer's repeated `SELECT *` query and reused its old row descriptor after DDL changed the table shape.
**Fix / workaround:** Disable automatic statement preparation on the schema-drift observer connection with `prepare_threshold=None`.
**Watch out for:** A long-lived observer that repeats `SELECT *` across DDL can retain an incompatible prepared result type; avoid auto preparation or reconnect after schema changes.

## [2026-12-08] Resolver test sessions must reuse enrolled trust store

**Symptom:** A resolver reopened in a new process failed with `ValueError: host is already enrolled`; per-session trust databases had also hidden whether enrollment persisted.
**Root cause:** The host fixture unconditionally enrolled issuer/resolver identities on every open, while session-specific suffixes created separate trust databases.
**Fix / workaround:** Keep a stable per-case `ResolverTrustStore` path and seed issuer/resolver enrollment only when the file is first created; reopen it across sessions and enroll a second resolver with its own credential and target audience in that same store.
**Watch out for:** Restart tests must reuse the same host-owned trust database. For a second resolver audience, issue to that host's audience rather than copying or reseeding trust into a new per-process store.

## [2026-12-08] Stale approval bundles resume against the wrong outbox table

**Symptom:** S20 approval resume returned `UNKNOWN` after the intent table was renamed; `record_effect` raised `no such table`.
**Root cause:** Previously provisioned retained graph/provider bytes still targeted `outbox`, while the new worker created `approval_outbox`.
**Fix / workaround:** Reprovision the graph and trust inputs from the same final sources as the worker; keep the migration fixture `outbox` separate from the engine intent table.
**Watch out for:** A graph or provider change invalidates earlier staged closure inputs; do not mix retained bundles with a different deployment configuration.

## [2026-12-09] Author testkit fixtures can miss newly linked dependencies

**Symptom:** `tests/test_author_testkit.py` failed with `UnresolvedReference: BudgetLimit` after Finance gained an independent limit source.
**Root cause:** Its standalone declaration group and bindings were not migrated with the runtime graph and new required Action reference.
**Fix / workaround:** Include `BudgetLimit` and `SetBudgetLimit`, bind the limit resource, and resolve and pass the limit reference in the author fixture.
**Watch out for:** When adding cross-module dependencies or required Action parameters, update independent author-kit graphs and invocation fixtures as well as the main example wiring.

## [2026-12-26] Windows snapshot mode can disagree with the Git index

**Symptom:** A reviewed snapshot recorded regular files as `100755`, preventing an exact checkpoint although their content hashes matched.
**Root cause:** Filesystem executable-bit observations on Windows did not represent the Git modes in a repository with `core.fileMode=false`.
**Fix / workaround:** Independently recapture and review the snapshot using Git's effective modes, cross-checking the index, base tree and worktree; checkpoint only the corrected manifest.
**Watch out for:** On Windows, do not infer committable Git modes from executable-bit probes alone, especially with `core.fileMode=false`.
