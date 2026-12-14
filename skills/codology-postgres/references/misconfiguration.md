# PostgreSQL route symptoms: meaning before code changes

Exit 2 is selection/argument refusal (nothing was connected to). Exit 1 is a
binding, session, or read refusal after the profile was selected (the
refusal names its step; no fallback backend is tried in either case).

| Symptom | Meaning | Correction |
|---|---|---|
| Exit 2, `<command> needs exactly one of --db or --profile` | Neither selector, or both. Selection is exclusive by design | Pass exactly one: `--db <path>` (SQLite route) or `--profile postgres-lab` |
| Exit 2, `argument --profile: invalid choice` | Profile name is not one the CLI registers (`postgres-lab`, `databricks-lab`) | Use a registered profile name; an unknown profile is refused at selection, never guessed or fallen back |
| Exit 1, `profile 'postgres-lab' needs env REPL_LAB_PG_URL with the lab owner connection; no fallback backend is configured.` | The lab owner connection is absent from this shell's environment. Refusal happens before any network attempt | Set `REPL_LAB_PG_URL` in the current shell from the host secret store (never in a file/log), then rerun |
| Exit 1, `profile 'postgres-lab' needs the postgres extra; no fallback backend is configured.` | `psycopg` is not importable in this environment (base install only) | Install/run with the extra: `uv run --locked --extra postgres ...` (checkout) or `codology[host,postgres]` (installed) |
| Exit 1, `profile 'postgres-lab' binding refused: ...` | The live catalog contradicts the host declaration (missing table/column, wrong storage type/nullability, unproven link) — `MappingDrift` from preflight | Fix the declaration or the schema owner-side; the binding never seeds, resets, or migrates to make the proof pass |
| Exit 1, `profile 'postgres-lab' could not reach the lab database.` | The server/endpoint named by the connection is unreachable or the session could not be established | Check the host-owned endpoint/credentials in the secret store; this is a connectivity fact, not a mapping verdict |
| `CapabilityUnavailable` (unselected operation, or missing physical prerequisite at bind) | The operation needs a capability this binding did not select, or a selected capability's prerequisite (ledger/outbox/audit table, grant) is unproven | Select the capability explicitly in `PostgresBindingRequest` and prove its prerequisites host-side; do not degrade to direct SQL around the engine |
| Session refusal naming role / read-only state (`the session role is not the host-declared role`, `preflight needs the host-declared writable session`) | The DSN's login role differs from `writer_role`/`reader_role`, or a session that must be writable is read-only (`transaction_read_only`) | Align each DSN with its declared role; writer and reader DSNs are different logins by design — do not reuse the owner connection as a silent substitute |
| Read returns no/wrong rows while binding passed | The reader role's grants or the tenant/scope wiring (`lab` in the example) expose a different set — a data/authority fact, not a connectivity failure | Check the reader role's `SELECT` grants and the granted tenant/scope in the wiring before touching connection settings |

Two distinctions worth keeping:

- **Binding refusal ≠ unreachable.** `binding refused: ...` means the server
  answered and the catalog proof failed; `could not reach` means no usable
  session was established. Fixing credentials will not fix drift, and fixing
  the mapping will not fix a dead endpoint.
- **A read-profile refusal is not a write-route verdict.** `postgres-lab`
  carries separate selections for read (`READ_REF`+`LINK`) and guarded-create
  order; a refusal on one says nothing about the other's prerequisites. This
  skill covers the read/check route only.
