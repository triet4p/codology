# Profile selection and role-based DSNs

The PostgreSQL route has two layers. Confusing them is the usual source of
"it connected but refused" and "it fell back to SQLite" mistakes — neither
happens: selection is fail-closed and the proof is sealed to the live catalog.

## Layer 1: pick the profile (CLI selection)

The replenishment commands take exactly one backend selector:

```text
python -m examples.replenishment read --db <path>          # SQLite skill's route
python -m examples.replenishment read --profile postgres-lab
```

| Selection | Outcome |
|---|---|
| Neither `--db` nor `--profile` | Exit 2, `read needs exactly one of --db or --profile` (argparse) |
| Both `--db` and `--profile` | Exit 2, same message; no backend is tried |
| `--profile <unknown>` | Exit 2 at selection (`invalid choice`, from `postgres-lab, databricks-lab`) |
| `--profile postgres-lab`, `REPL_LAB_PG_URL` unset | Exit 1, `profile 'postgres-lab' needs env REPL_LAB_PG_URL with the lab owner connection; no fallback backend is configured.` — checked before any connection is attempted |
| `--profile postgres-lab`, postgres extra missing | Exit 1, `profile 'postgres-lab' needs the postgres extra; no fallback backend is configured.` |
| `--profile postgres-lab`, catalog proof refuses | Exit 1, `profile 'postgres-lab' binding refused: ...` |

There is no silent fallback in either direction: a named profile never
falls back to SQLite and `--db` never falls back to a profile
(`examples/replenishment/read_profile.py:1-37`, `docs/dev/replenishment-quickstart.md`
"Đọc qua profile PostgreSQL lab").

## Layer 2: the host declaration (role-based DSNs)

Below the profile, the product adapter takes one explicit host declaration
(`PostgresHost`, `src/codology/adapters/postgres/binding.py:185-205`;
`docs/dev/postgres-product-adapter.md` §1):

```python
PostgresHost(
    schema=...,            # exact schema the mapping binds
    dsn=...,               # WRITER connection: signs in as writer_role
    mapping_version=...,   # host-owned mapping version string
    writer_role=...,       # role the writer DSN must prove to be
    reader_role=...,       # optional: role the reader DSN must prove to be
    read_dsn=...,          # optional: READER connection (read-only sessions)
)
```

Rules that follow from the code, not from convention:

- **Explicit or refused.** `schema`, `dsn`, `mapping_version`, and
  `writer_role` are required; empty values raise at construction. The adapter
  reads **no environment variable** and supplies **no default** endpoint,
  schema, or role. The lab profile is the one place an environment variable
  appears — `REPL_LAB_PG_URL` is read inside `read_profile.py` only (see
  below), never by the adapter.
- **Preflight proves the writer session.** Before any row is exposed,
  `preflight` (`binding.py:642`) requires the physical session behind the
  writer DSN to report `current_user == writer_role` and
  `transaction_read_only == off`; then it checks every mapped table/column,
  storage type, nullability, tenant/key/revision column, and link proof
  against the live catalog. A mismatch is `MappingDrift`/`SessionInvalid`
  at bind time — not a deferred runtime fallback.
- **Reader sessions are verified separately.** `verify_session`
  (`binding.py:723-732`) re-checks that a later session's role equals the
  host-declared role, and (for writable sessions) that it is not read-only
  and runs the proof's server version. The read profile opens its session
  with `writable=False` (`bound.open_session(writable=False)`).
- **The proof carries no secret.** `bound.proof` is a secret-free digest of
  mapping, capabilities, and catalog (`docs/dev/postgres-product-adapter.md`
  §1). Connection strings and credentials never appear in it, in refusal
  messages, or in logs — keep it that way in your own wiring.
- **Capabilities are selected, never inferred.** `PostgresBindingRequest`
  (`binding.py:207-223`) takes an explicit `frozenset[PostgresCapability]`
  (`READ_REF`, `LINK`, `FUNCTION`, `ATOMIC`, `CREATE`, `OUTBOX`, `APPROVAL`,
  `RELAY`). Selecting fewer is allowed; requesting an unselected operation
  raises `CapabilityUnavailable`, and a selected capability with missing
  physical prerequisites is refused at bind time. The lab **read** profile
  selects exactly `{READ_REF, LINK}` — no write capability is selected, so
  the read route cannot write even if asked.

## The lab profile's owner connection (why there is an env var at all)

`bind_postgres_lab_read` (`examples/replenishment/read_profile.py:396-443`)
is the only constructor callers need for the `postgres-lab` profile:

1. It reads the lab **owner** connection from env `REPL_LAB_PG_URL`
   (`_lab_owner_url`, `read_profile.py:263-274`) — or refuses, exit 1, before
   touching the network.
2. Owner-side, in-process only, it rotates the lab role passwords and derives
   the writer/reader DSNs (`_prepare_lab_role_dsns`). The generated passwords
   live only in that process: never printed, persisted, or written to a file.
3. It binds `PostgresHost(schema="repl_lab", writer_role="repl_writer",
   reader_role="repl_reader", mapping_version="repl-lab-read-v1", ...)` with
   read capabilities only, proves it against the live catalog, and opens one
   read-only reader session (`read_profile.py:107-115`, `:423-443`).

Constants `repl_lab` / `repl_writer` / `repl_reader` / `repl-lab-read-v1` and
tenant/scope `lab` are lab wiring owned by that module — they are not command
input and not production values. Do not copy them into a real host binding;
supply your own schema, roles, and mapping version through `PostgresHost`.

Set the owner connection in the shell only, never in a file or log:

```powershell
$env:REPL_LAB_PG_URL = "<owner-connection-from-the-host-secret-store>"
uv run --locked --extra postgres python -m examples.replenishment read --profile postgres-lab
```

## Where the conformance fixtures fit

`conformance/` (e.g. `conformance/governed_read_postgres.py`,
`conformance/postgres.py`, `conformance/backends.py`) is a **fixture**, not
this boundary: its runner probes env such as `PGHOST`/`PGDATABASE`/`PGUSER`
or a conformance DSN and provisions isolated synthetic schemas with
writer/reader/observer roles. It proves the adapter against a real server;
it is never a runtime dependency of the wheel and its env names are not the
product profile's. Use it to understand expected behaviour, not as a
connection recipe for a host database.
