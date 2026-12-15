---
name: codology-sqlite
description: Connect Codology to a local SQLite file end to end — seed a fresh sample database, preflight and bind the declared mapping to that exact file, and prove a minimal typed read with Link traversal. Use when setting up or checking a --db SQLite workspace, diagnosing binding/mapping_drift or missing-file errors, or distinguishing SQLite misconfiguration from a read failure. Local file only; no external credentials. Developer Preview 0.1.0 published on PyPI — `pip install codology==0.1.0`.
---

# Codology SQLite Connection

Standalone skill: everything needed is in this directory plus the installed
`codology` package and the checkout's replenishment example, which carries
the sample database wiring. It does not require any sibling skill.

SQLite here is one explicit local file, selected by path. There is no
server, no connection string, no credential, and no silent fallback to
another backend. The journey is strictly ordered:

```text
seed (create one new file) -> preflight/bind (prove schema claim, write nothing)
  -> minimal typed read (products + warehouse/supplier Links, write nothing)
```

Reversing or skipping a step is the usual source of the errors catalogued
under [Misconfiguration symptoms](#misconfiguration-symptoms).

## When to activate

Activate when the task is any of:

- creating or checking a local SQLite sample database for Codology;
- binding declared `ObjectType`s to physical tables/columns and explaining
  what the binding proves and refuses;
- doing a minimal read/check over a sample DB and verifying the values;
- recognising a SQLite misconfiguration (missing file, wrong path, schema
  drift, mistyped stored field, non-SQLite file) from its exit code and
  message before touching any code.

Do not use this skill for the PostgreSQL or Databricks read profiles, for
host IAM/approval operations, or for writing purchase orders. Those are
separate bindings/runbooks; this skill states where they diverge but does
not operate them.

## Inputs

Gather these before writing code; ask for only what is missing:

| Input | Why |
|---|---|
| Python 3.13 and [`uv`](https://docs.astral.sh/uv/) available | Pinned toolchain for the checkout install |
| A Codology source checkout (`import codology` succeeds, prints `0.1.0`) | `0.1.0` is a Developer Preview, **published on PyPI** — install with `pip install codology==0.1.0` |
| A `--db` path that does **not** exist yet for seeding | `fixture` creates exactly one new file and refuses to overwrite, reset, or migrate |
| The declarations already written (or the sample ones in `examples/replenishment/model.py`) | Binding proves a declared mapping against a file; it invents no schema |
| Nothing else | No username, password, token, host, or environment variable is read on the SQLite `--db` route |

## Procedure

### 1. Install and check the import boundary

From the repository root:

```bash
git clone https://github.com/triet4p/codology.git
cd codology
uv sync --locked --no-dev
uv run --locked --no-dev python -c "import codology; print(codology.__version__)"
```

Expected: prints `0.1.0`. `--locked` installs exactly what `uv.lock` pins;
`--no-dev` installs only the runtime environment. The base install has no
runtime dependencies and importing `codology` must not require a database
or credentials; the SQLite adapter is imported explicitly by the binding
code, never pulled in by the portable root.

Keep scratch databases under the ignored `.tmp/` directory, e.g.
`.tmp/quickstart/replenishment.sqlite`, and keep the same terminal (same
`--db` path) for every step of one journey.

### 2. Seed — create one fresh sample file

```bash
uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment.sqlite
```

Expected (exit 0; path separator varies by OS):

```text
created fixture database: .tmp/quickstart/replenishment.sqlite
```

`create_fixture_database` (`examples/replenishment/fixture.py:19`) applies
the deterministic seed SQL in `examples/replenishment/fixtures/inventory.sql`
and nothing else:

- governed-lab tables `warehouses`, `suppliers`, `products`,
  `purchase_orders`, plus `request_ledger` and `outbox`;
- `tenant`/`scope` default to `'lab'`, `version` defaults to `1`, primary
  keys are `(tenant, id)`, and product/order foreign keys are composite
  per tenant;
- seed rows: `warehouse-1` (Central Warehouse), `supplier-1`
  (Acme Supply Co.), `product-1` (Sample Widget, `on_hand` 3,
  `target_stock` 10) and `product-2` (Sample Gadget, `on_hand` 12,
  `target_stock` 10), both in `warehouse-1` from `supplier-1`;
  `purchase_orders` starts empty.

Seeding never overwrites, resets, or migrates an existing file: aiming
`fixture` at a path that already exists exits 2 with
`refusing to overwrite existing database ... (choose a new file)` and
leaves the old file untouched. To redo a journey, choose a new file name.

### 3. Bind — preflight the exact file, then assemble wiring

Binding connects the snapshot declarations to one exact file. It only
*checks and reads*: it never creates, seeds, resets, or migrates the
source (`examples/replenishment/binding.py:1-15`).

First run the opt-in preflight without touching the file:

```python
from pathlib import Path

from examples.replenishment.binding import check_binding

report = check_binding(Path(".tmp/quickstart/replenishment.sqlite"))
assert report.ok, report.diagnostics
```

`check_binding` (`binding.py:184`) calls
`preflight_binding(validate_modules(REPLENISHMENT_GROUP), HostPreflight(StorageProfile.SQLITE, Path(database), BINDINGS, Provider(PROVIDER_NAME, "sqlite")))`
(`src/codology/adapters/sqlite/preflight.py:39`, `:315`). Preflight reads
DDL metadata and seals the validated mapping proof to that exact file; it
says nothing about live authority or data state.

Then assemble the wiring with `bind()` (`binding.py:507`), which refuses
(`BindingRefused`) when preflight reports any diagnostic, leaving the
file exactly as found:

```python
from examples.replenishment.binding import bind

wiring = bind(Path(".tmp/quickstart/replenishment.sqlite"))
# wiring.provider   -> SQLiteProvider(database, SESSION, BINDINGS)
# wiring.principal  -> lab-reader in tenant "lab" with per-definition read grants
# wiring.graph/proof -> the preflight-sealed link graph and mapping proof
```

The mapping that is proved is declared in `binding.py:103-131` (see
[references/binding-map.md](references/binding-map.md)): warehouse and
supplier bind `name`; product binds `name`, `warehouse_id`, `supplier_id`,
`on_hand`, `target_stock` with navigable `warehouse`/`supplier` links
along their FK columns, all under `tenant_column="tenant"` /
`scope_column="scope"`. The constants `TENANT`/`SCOPE` (`"lab"`),
`SESSION` (`"sqlite:replenishment-lab"`), `PROVIDER_NAME`
(`"replenishment-lab"`), and `READER_IDENTITY` (`"lab-reader"`,
`binding.py:79-83`) are trusted lab wiring owned by that module — callers
receive them assembled and supply no tenant, scope, principal, or
credential of their own. Those are demo grants, not host authority.

### 4. Minimal read/check — typed rows plus Link traversal

```bash
uv run --locked --no-dev python -m examples.replenishment read --db .tmp/quickstart/replenishment.sqlite
```

or, in-process over the wiring from step 3:

```python
from examples.replenishment.read import read_inventory

products = read_inventory(Path(".tmp/quickstart/replenishment.sqlite"))
# product-1: on_hand 3, target_stock 10, warehouse-1 / Central Warehouse,
#            supplier-1 / Acme Supply Co.
# product-2: on_hand 12, target_stock 10, same warehouse and supplier
```

`read_inventory` (`examples/replenishment/read.py:72`) binds, queries the
granted products, and traverses each declared Link through the bound
graph. Check the values, not just exit 0: `product-1` is 3/10 and
`product-2` is 12/10, both at `warehouse-1` from `supplier-1`. Any other
value means the command is reading a different file or the file was
hand-edited. Reading creates nothing and writes nothing — a missing file
is an error (see below), never an empty database.

As a file-level cross-check that bypasses Codology but writes nothing:

```bash
uv run --locked --no-dev python -c "import sqlite3; c=sqlite3.connect('file:.tmp/quickstart/replenishment.sqlite?mode=ro', uri=True); print(c.execute('select count(*) from products').fetchone()[0])"
```

Expected: `2`. Use read-only mode for such probes; a plain
`sqlite3.connect(path)` on a missing path would silently create an empty
file and change the very misconfiguration you are diagnosing.

### 5. Verify with the bundled proof

```bash
uv run --locked --no-dev python skills/codology-sqlite/scripts/verify_sqlite.py
```

Expected: `observed[seed]`, `observed[binding]`, and `observed[read]`
lines with the values above, then one line per recognised
misconfiguration (`observed[missing-file]`, `observed[reseed-refused]`,
`observed[non-sqlite]`, `observed[mapping-drift]`,
`observed[bad-field]`), and a final `PASS` (exit 0). The script drives
the real fixture/binding/read code and the real CLI exit codes against a
throwaway file under `.tmp/`; it needs no credentials and no network.
Pass `--db <path>` to keep the seeded database afterwards (the path must
not already exist).

## Misconfiguration symptoms

Recognise the failure by exit code + message *before* changing code.
Exit 2 is argparse/path-selection refusal; exit 1 is a binding, read, or
engine refusal after the file was selected; neither creates the file.
Full table: [references/misconfiguration.md](references/misconfiguration.md).

| Symptom | Meaning | Correction |
|---|---|---|
| Exit 2, `error: database file does not exist: ...` (with a `fixture` hint) on `read`/`decide`/`order`/`read-order` | Not seeded yet, or wrong `--db` path | Seed per step 2 at the exact path, then re-read; these commands never create the file (and the failed call did not create it either) |
| Exit 2, `error: database path is not a file: ...` | `--db` names a directory, not a regular file | Point `--db` at the SQLite file created in step 2 |
| Exit 2, `refusing to overwrite existing database ... (choose a new file)` from `fixture` | Seed target already exists; old file untouched | Pick a fresh file name; never reset or migrate in place |
| Exit 1, `error: database file ... could not be checked at the binding step before <read\|...>: ...` | File is not SQLite (or another process holds it locked); failure is at binding, before any read/write — not a write error and not `UNKNOWN` | Use a `fixture`-created file and ensure no other process holds it; no traceback is printed |
| Exit 1, `error: binding refused for ... before <read\|...>: binding refused: mapping_drift: ...` | Schema drifted from the bound mapping (e.g. a table/column is missing) | Use the `fixture`-created file; `bind`/`read` never seed, reset, or migrate an existing file |
| Exit 1, `error: read failed for ... at the read step: product '...' has no readable 'on_hand' value.` (… `at the decide step` for `decide`) | A stored field has the wrong type; binding passed, the typed read did not | Re-seed a fresh file; do not hand-edit values and expect the read to ignore them |
| Exit 2, `error: <command> needs exactly one of --db or --profile` | Backend selection missing or ambiguous | Pass exactly one: `--db <path>` for this skill, or a named `--profile` for another backend's runbook |

Two errors are *not* SQLite misconfiguration and must not be "fixed" by
reseeding: a `decide` exit 1 `function call refused` is the Function call
gate refusing (permission/contract), and any `order` refusal/`UNKNOWN`
belongs to the write journey. On the read/check route of this skill,
neither is expected.

## Boundaries and limits

- Governed lab only: tenant/scope are fixed to `lab`, row `version` is
  `1`, and identities/versions are fixed by the example
  (`replenishment.*@1.0.0`). Changing declarations or mapping changes the
  example; compatibility with any other schema is not claimed or inferred.
- The read binding deliberately leaves `reserved_stock` unmapped; the
  order binding (`ORDER_BINDINGS`, `binding.py:147-156`) carries it. Do
  not conclude a column is unbindable because the read mapping omits it.
- Profile selection is fail-closed with no silent fallback: a named
  `--profile` never falls back to SQLite, and `--db` never falls back to
  a profile. PostgreSQL (`postgres-lab`) and Databricks
  (`databricks-lab`) profiles are separate, credential-bearing routes
  outside this skill.
- Developer Preview: no API-stability, parity, or SLA commitments.
  `0.1.0` is published on PyPI (`pip install codology==0.1.0`).
  Examples and this skill directory are
  repository content, not wheel content; the library never imports either.
- Keep credentials, connection strings, and absolute paths out of
  declarations, bindings, and logs. On this route there are none to keep.

## References

- [references/binding-map.md](references/binding-map.md) — the proved
  `ResourceBinding` mapping, lab wiring constants, and file/symbol
  citations for each binding stage.
- [references/misconfiguration.md](references/misconfiguration.md) — the
  full symptom → meaning → correction table for the `--db` route, with
  the exit-code rule.
- [scripts/verify_sqlite.py](scripts/verify_sqlite.py) — runnable proof:
  seed → preflight/bind → typed read, plus the missing-file,
  reseed-refused, non-SQLite, mapping-drift, and bad-field symptoms.
