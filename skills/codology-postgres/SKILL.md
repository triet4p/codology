---
name: codology-postgres
description: Connect Codology to PostgreSQL end to end — install the postgres extra, pass role-based writer/reader DSNs explicitly through PostgresHost, select the postgres-lab profile fail-closed, and prove a minimal governed read. Use when setting up or checking a --profile postgres-lab workspace, diagnosing profile/binding/session refusals, or distinguishing a connectivity failure from a catalog-proof refusal. Isolated lab environments only; never production credentials. Developer Preview 0.1.0 published on PyPI — `pip install codology==0.1.0`.
---

# Codology PostgreSQL Connection

Standalone skill: everything needed is in this directory plus the installed
`codology` package and the checkout's replenishment example, which carries
the `postgres-lab` read profile. It does not require any sibling skill, and
it never touches a production database.

PostgreSQL here is a server selected by profile, not by file. The host owns
the endpoint, schema, roles, DDL, and data, and passes them explicitly; the
adapter reads no environment variable of its own, supplies no default, and
creates or seeds nothing. The journey is strictly ordered:

```text
install extra -> select profile (fail-closed) -> bind (prove declaration
  against the live catalog, write nothing) -> minimal governed read
  (READ_REF + LINK only, write nothing)
```

Reversing or skipping a step is the usual source of the errors catalogued
under [Misconfiguration symptoms](#misconfiguration-symptoms).

## When to activate

Activate when the task is any of:

- installing the `postgres` extra and checking a `--profile postgres-lab`
  workspace end to end;
- explaining or assembling a role-based `PostgresHost` declaration (writer
  DSN, optional reader DSN, schema, mapping version, role names);
- doing a minimal safe connection/read check and verifying the values;
- recognising a PostgreSQL-route refusal (missing env, missing extra,
  binding refused, session role mismatch, capability unavailable) from its
  exit code and message before touching any code.

Do not use this skill for the SQLite `--db` route (see the `codology-sqlite`
skill), for Databricks profiles, for host IAM/approval operations, or for
writing purchase orders. The lab write route (`order --profile postgres-lab`)
is a separate guarded-create selection; this skill states where it diverges
but does not operate it.

## Inputs

Gather these before writing code; ask for only what is missing:

| Input | Why |
|---|---|
| Python 3.13 and [`uv`](https://docs.astral.sh/uv/) available | Pinned toolchain for the checkout install |
| A Codology source checkout (`import codology` succeeds, prints `0.1.0`) | `0.1.0` is a Developer Preview, **published on PyPI** — install with `pip install codology==0.1.0` |
| The `postgres` extra installed in the environment | The base install has no driver; without the extra the profile refuses before connecting |
| For the lab profile only: env `REPL_LAB_PG_URL` in the current shell | The lab **owner** connection, from the host secret store — set in the shell, never written to a file, log, or this skill's sample config |
| An **isolated** lab server (schema `repl_lab`, roles `repl_writer`/`repl_reader`) | The live check is only ever run against a provisioned isolated environment, never production |

Nothing else: no other environment variable is read on this route, and the
product adapter (`PostgresHost`) itself reads no environment at all.

## Procedure

### 1. Install the extra and check the import boundary

From the repository root:

```bash
git clone https://github.com/triet4p/codology.git
cd codology
uv sync --locked --extra postgres
uv run --locked --extra postgres python -c "import codology, psycopg; print(codology.__version__, psycopg.__version__)"
```

Expected: prints `0.1.0` and the pinned driver version. The `postgres`
extra pins `psycopg[binary]==3.3.9` (`pyproject.toml:17-19`); for an
installed (non-checkout) host the same closure is `codology[host,postgres]`
(`docs/dev/postgres-product-adapter.md` §1.1). Importing base `codology`
must keep working with **no driver pulled in** — the driver is imported
lazily by the adapter, so a base-only install imports cleanly and refuses
the PostgreSQL profile only when it is selected. `--locked` installs
exactly what `uv.lock` pins.

### 2. Understand the two layers before connecting

Profile selection and the host declaration are different layers; see
[references/profile-and-dsn.md](references/profile-and-dsn.md) for the full
map. In short:

- **Selection** is the CLI's `--profile postgres-lab` (exactly one of
  `--db`/`--profile`, exit 2 otherwise; unknown profiles exit 2 at
  selection). Fail-closed: a named profile never falls back to SQLite.
- **Declaration** is one `PostgresHost(schema, dsn, mapping_version,
  writer_role, reader_role=None, read_dsn=None)`
  (`src/codology/adapters/postgres/binding.py:185-205`): the `dsn` signs in
  as the writer role, the optional `read_dsn` as the reader role. Every
  fact is explicit; there is no default endpoint, schema, or role.

A placeholder-only sample declaration is in
[references/host-config.example.py](references/host-config.example.py) —
copy the shape, fill values from the host's secret store at runtime, and
never commit a filled-in copy.

### 3. Bind — preflight proves the declaration, then a read-only session

For the lab profile, `bind_postgres_lab_read`
(`examples/replenishment/read_profile.py:396-443`) is the only constructor
callers need. It reads the owner connection from `REPL_LAB_PG_URL`
(`_lab_owner_url`, `read_profile.py:263-274`), rotates the lab role
passwords owner-side **in-process only** (generated passwords are never
printed, persisted, or written to a file), binds
`PostgresHost("repl_lab", writer_dsn, "repl-lab-read-v1", "repl_writer",
"repl_reader", reader_dsn)` with capabilities `{READ_REF, LINK}` only,
proves it against the live catalog, and opens one read-only reader session
(`bound.open_session(writable=False)`).

What the proof actually checks (`src/codology/adapters/postgres/binding.py`):

- the writer session behind `dsn` reports `current_user == writer_role`
  and is not read-only (`preflight`, `:642`);
- every mapped table/column exists with the pinned storage type and
  nullability, plus tenant/key/revision columns and link proofs
  (`MappingDrift` on mismatch — at bind time, never a runtime fallback);
- each later session is re-verified (`verify_session`, `:723-732`): role
  must equal the host-declared role, and a writable session must match the
  proof's server version;
- `bound.proof` is secret-free: a digest of mapping, capabilities, and
  catalog. It never carries a connection string or credential.

Binding writes nothing, seeds nothing, and migrates nothing. A capability
with missing physical prerequisites is refused at bind time
(`CapabilityUnavailable`); requesting an unselected operation raises the
same. The host owns all DDL — if the schema is wrong, the schema owner
fixes it; the binding never repairs it in place.

### 4. Minimal read/check — governed rows plus Link traversal

Set the lab owner connection in the current shell only (value from the host
secret store; never echo it, log it, or save it to a file):

```powershell
$env:REPL_LAB_PG_URL = "<owner-connection-from-the-host-secret-store>"
uv run --locked --extra postgres python -m examples.replenishment read --profile postgres-lab
uv run --locked --extra postgres python -m examples.replenishment decide --profile postgres-lab
```

Expected on the standard lab data: one JSON object from the same renderer
as the `--db` route — `read` shows `product-1` 3/10 and `product-2` 12/10
with warehouse `warehouse-1` / supplier `supplier-1` traversed via the
governed Link routes; `decide` shows quantities `7`/`0`. Check the values,
not just exit 0: other values mean a different database, schema, or grant
set is being read. The read profile selects no write capability, so this
route cannot write even if asked.

Equivalent in-process form (what the CLI calls):

```python
from examples.replenishment.read_profile import bind_postgres_lab_read

wiring = bind_postgres_lab_read()  # refuses (ProfileRefused) before any fallback
try:
    products = wiring.read_products()
    ...
finally:
    wiring.close()  # releases the one physical reader session
```

### 5. Verify with the bundled procedure

```bash
uv run --locked --no-dev python skills/codology-postgres/scripts/verify_postgres.py
```

Expected: `observed[static-extra]`, `observed[static-base-import]`,
`observed[static-sample-config]`, and `observed[static-selection]` lines
(extra pinned; base import driver-free; sample placeholders only; selection
fail-closed with the exit codes in the table below), then either
`observed[live-read]` (only when `REPL_LAB_PG_URL` was already set, i.e. an
isolated lab server was provisioned for this workspace) or an explicit
`observed[live] BLOCKED:` line. The final line says `PASS (static only; live
check BLOCKED)` in the blocked case — a static pass is **not** live proof
and is labelled as such. For the live leg to have its driver, run:

```bash
uv run --locked --extra postgres python skills/codology-postgres/scripts/verify_postgres.py
```

(with `REPL_LAB_PG_URL` set in that shell; the script never sets it, prints
it, or persists it.)

## Misconfiguration symptoms

Recognise the failure by exit code + message *before* changing code.
Exit 2 is selection refusal (nothing connected); exit 1 is a binding,
session, or read refusal after selection (still no fallback). Full table:
[references/misconfiguration.md](references/misconfiguration.md).

| Symptom | Meaning | Correction |
|---|---|---|
| Exit 2, `<command> needs exactly one of --db or --profile` | Neither or both selectors | Pass exactly one: `--db <path>` or `--profile postgres-lab` |
| Exit 2, `argument --profile: invalid choice` | Unknown profile name | Use a registered profile (`postgres-lab`, `databricks-lab`) |
| Exit 1, `profile 'postgres-lab' needs env REPL_LAB_PG_URL ...` | Lab owner connection absent from this shell (refused before any network attempt) | Set `REPL_LAB_PG_URL` in the current shell from the secret store |
| Exit 1, `profile 'postgres-lab' needs the postgres extra ...` | Driver not importable (base-only install) | Run/install with `--extra postgres` / `codology[host,postgres]` |
| Exit 1, `profile 'postgres-lab' binding refused: ...` | Server answered; catalog proof contradicts the declaration (`MappingDrift`) | Fix declaration or schema owner-side; binding never seeds/migrates to pass |
| Exit 1, `profile 'postgres-lab' could not reach the lab database.` | No usable session (endpoint/auth) — a connectivity fact, not a mapping verdict | Check host-owned endpoint/credentials; do not "fix" mapping for a dead endpoint |
| `CapabilityUnavailable` / session role or read-only refusal | Unselected operation, unproven prerequisite, or a DSN whose login role ≠ declared role | Select capability explicitly; align each role-based DSN with its declared role |

Two errors are *not* connection misconfiguration and must not be "fixed" by
reseeding or credential swaps: a `decide` function-call refusal is the
Function gate, and any `order` refusal/`UNKNOWN` belongs to the separate
write selection. On the read/check route of this skill, neither is expected.

## Boundaries and limits

- Isolated lab only: `repl_lab` schema, `repl_writer`/`repl_reader` roles,
  tenant/scope `lab`, mapping `repl-lab-read-v1` are lab wiring owned by
  `read_profile.py` — demo values, not production values and not command
  input. Never run this skill's live check against production.
- Read route only: the lab read profile selects `{READ_REF, LINK}` and no
  write capability. `order --profile postgres-lab` (guarded create) and
  `preview` (no preview path on profiles) are separate selections outside
  this skill.
- `conformance/` fixtures prove the adapter against real servers but are
  not this boundary and never a runtime dependency; their env probes
  (`PGHOST`, conformance DSNs) are not the product profile's recipe.
- Developer Preview: no API-stability, parity, or SLA commitments.
  `0.1.0` is published on PyPI (`pip install codology==0.1.0`).
  Examples and this skill directory are repository
  content, not wheel content; the library never imports either.
- Keep credentials out of declarations, bindings, sample configs, and logs:
  DSNs live in the host secret store and are passed explicitly; `bound.proof`
  and refusal messages stay secret-free by construction.

## References

- [references/profile-and-dsn.md](references/profile-and-dsn.md) — profile
  selection rules, role-based DSN/`PostgresHost` fields, capability
  selection, session verification, and file/symbol citations.
- [references/host-config.example.py](references/host-config.example.py) —
  placeholder-only sample `PostgresHost` declaration (no real credentials).
- [references/misconfiguration.md](references/misconfiguration.md) — the
  full symptom → meaning → correction table for the PostgreSQL route.
- [scripts/verify_postgres.py](scripts/verify_postgres.py) — runnable proof:
  static legs always; live leg only when an isolated lab env is provisioned,
  otherwise an explicit `BLOCKED` line (never claimed as live proof).
