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
