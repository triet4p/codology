---
name: codology-databricks
description: Connect Codology to a Databricks SQL warehouse end to end — pass a host-owned Unity Catalog declaration plus a host transport (Databricks CLI profile for the lab example, or a SQL-connector/`StatementExecutor` factory for a product host) through the experimental read-only binding, and prove a minimal governed read. Use when setting up or checking a `--profile databricks-lab` workspace, assembling a `DatabricksHost` binding, diagnosing permission/warehouse/mapping refusals, or distinguishing a fixture proof from a real workspace connection. Read-only only; never a write route.
---

# Codology Databricks Connection

Standalone skill: everything needed is in this directory plus the installed
`codology` package and the checkout's replenishment example, which carries
the `databricks-lab` read profile. It does not require any sibling skill.

Databricks here is **experimental and read-only by construction**
(`src/codology/adapters/databricks/__init__.py`: "Experimental Databricks
read candidate binding over one SQL warehouse"). The host owns the
workspace, warehouse, catalog, schema, data, mapping **and the transport
credential**; the binding reads no environment variable and no credential
store of its own, supplies no default, and creates or seeds nothing. The
journey is strictly ordered:

```text
pick a credential form (host-owned, see Inputs)
  -> declare DatabricksHost + resources (explicit, three-part sources)
  -> bind (preflight proves the declaration against the live catalog;
     no transport configured fails closed before any statement runs)
  -> minimal governed read (READ_REF, plus one declared LINK hop at a
     time; no write capability exists to select)
```

Reversing or skipping a step is the usual source of the errors catalogued
under [Misconfiguration symptoms](#misconfiguration-symptoms). Full maps:
[references/profile-and-binding.md](references/profile-and-binding.md),
[references/misconfiguration.md](references/misconfiguration.md).

## When to activate

Activate when the task is any of:

- installing/checking the `databricks-lab` read profile end to end, or
  explaining why it refuses in an environment without a granted workspace;
- assembling a host Databricks declaration (`DatabricksHost`,
  `DatabricksResource`, `DatabricksLink`, capabilities) or choosing
  between the CLI-profile transport and a product `StatementExecutor`
  factory;
- doing a minimal safe connection/read check and verifying the values;
- recognising a Databricks-route refusal (`PermissionRefused`,
  `WarehouseUnavailable`, binding drift, `CapabilityUnavailable`) from
  its exit code and message before touching any code;
- telling a **fixture** proof (in-memory fake warehouse) apart from a
  **live** workspace connection — this skill's verifier exercises both
  shapes and never lets one stand in for the other.

Do not use this skill for the SQLite `--db` route, the PostgreSQL
profiles, for writing/publishing anything (`order` on this adapter is
refused at bind — see [Boundaries and limits](#boundaries-and-limits)),
for multi-hop route planning, or for provisioning Unity Catalog objects.

## Inputs

Gather these before writing code; ask for only what is missing:

| Input | Why |
|---|---|
| Python 3.13 and [`uv`](https://docs.astral.sh/uv/) available | Pinned toolchain for the checkout install |
| A Codology source checkout (`import codology` prints `0.1.0`) | `0.1.0` is a Developer Preview, **published on PyPI** — install with `pip install codology==0.1.0` |
| **No Codology `databricks` extra exists** | `pyproject.toml` declares only `host` and `postgres` extras. Do not invent `--extra databricks`; the lab route needs no Python extra at all, and the product connector route needs a host-installed `databricks-sql-connector` (below) |
| One valid credential/binding form (next table) | The binding itself never holds a credential; exactly one host transport owns authentication |
| Unity Catalog grants for the session identity | `USE CATALOG` / `USE SCHEMA` / `SELECT` on every mapped table, granted host-side; a denial surfaces as `PermissionRefused`, never silently degraded |

Valid credential/binding forms — there are exactly these shapes in the
current code:

| Form | Who uses it | Transport | Where the credential lives |
|---|---|---|---|
| **A. CLI profile (lab example)** | `read`/`decide --profile databricks-lab` | `DatabricksCliExecutor(warehouse_id, cli_profile=...)` shells `databricks api post /api/2.0/sql/statements --profile <cli_profile>` (`examples/replenishment/databricks_profile.py`) | Inside the host's Databricks CLI profile — here `codology-lab`. Codology never reads, prints, or stores it; the CLI must be installed and already logged in |
| **B1. SQL connector factory (product host)** | `bind_databricks(request, connect=connect_databricks_sql(server_hostname=..., http_path=..., access_token=...))` | Lazily imports `databricks.sql.connect` per session (`src/codology/adapters/databricks/adapter.py`) | The token stays in the factory closure at runtime; it is never stored on the binding or its proof. The host installs `databricks-sql-connector` itself — it is not a Codology extra |
| **B2. Host's own executor** | `bind_databricks(request, connect=...)` with any object implementing `StatementExecutor.execute(statement, parameters) -> rows` + `close()` | Host-defined (CLI, connector, HTTP, or in-process fake for tests) | Wholly host-side; the protocol carries no credential field (`declaration.py`) |

Anything else is invalid: `connect=None` (or omitting `connect`) refuses
with `WarehouseUnavailable: no statement transport was configured...`
before any statement runs, and a missing `databricks-sql-connector`
refuses the same way at session-open time. Two names that must not be
conflated: **`databricks-lab`** is Codology's CLI profile-selection name;
**`codology-lab`** is the Databricks CLI profile holding the login.

## Procedure

### 1. Install/checkout and check the import boundary

From the repository root:

```bash
git clone https://github.com/triet4p/codology.git
cd codology
uv sync --locked --no-dev
uv run --locked --no-dev python -c "import codology; print(codology.__version__)"
```

Expected: prints `0.1.0`. Importing base `codology` must work with **no
Databricks connector and no Databricks CLI present** — the connector is
imported lazily only when a `connect_databricks_sql` session is opened,
and the CLI executor only when the lab profile is selected. For form A
additionally check the host CLI (read-only probe of the executable, no
credential is touched):

```powershell
databricks --version
```

### 2. Understand the binding declaration before connecting

Three explicit value types; see
[references/profile-and-binding.md](references/profile-and-binding.md)
for fields, and
[references/host-config.example.py](references/host-config.example.py)
for a placeholder-only sample (copy the shape, fill values from the
host's secret store at runtime, never commit a filled-in copy):

- `DatabricksHost(catalog, schema, warehouse_id, mapping_version,
  reader_principal=None)` — plain SQL identifiers and non-empty text,
  validated at construction (`binding.py`). `reader_principal`
  optionally pins the identity the live session must report
  (`SELECT current_user()`); a different principal refuses the binding.
  **No credential field exists on the host declaration.**
- `DatabricksResource(codec, key_column, tenant_column, scope_column,
  revision_column, links=())` — the codec must pin
  `StorageProfile.DATABRICKS`; the physical source is always the
  explicit three-part `catalog.schema.table`.
- `DatabricksLink(name, target, cardinality, optional,
  foreign_key_side, foreign_key_columns, referenced_columns)` — links
  are declared, never inferred from column names.
- Capabilities: `DatabricksCapability` has **only** `READ_REF` and
  `LINK`. There is deliberately no write/atomic/create member, and
  `LINK` requires `READ_REF` in the same selection.

### 3. Bind — preflight proves the declaration, then a read-only session

The product entry point is `bind_databricks(request, connect=factory)`
(`adapter.py`). Preflight runs over one executor from the factory and
proves, against the live Unity Catalog (`binding.py:preflight`):

- every mapped column exists with the pinned storage type and
  nullability (Spark spellings accepted: `LONG`/`BIGINT` for i64
  codecs, `STRING`, `BOOLEAN`) — drift raises `CodecDrift` /
  `MappingDrift`;
- tenant/scope/key uniqueness, nullable-key absence, and link
  cardinality with counting statements over live rows — Unity Catalog
  enforces no PK/FK/checks, so uniqueness is **proven by query, never
  inferred from a declared constraint** (`TenancyDrift`,
  `RelationDrift` on disagreement);
- only the source-side link profile is proven: target-side and `many`
  profiles are refused at preflight;
- the session identity: `current_user()` must equal a pinned
  `reader_principal` when one is set (`SessionInvalid` otherwise).

`bound.proof` is secret-free by construction: `proof.describe()`
exposes catalog/schema/warehouse/mapping version, principal,
capabilities, the three-part resource map, and a catalog digest — never
an endpoint, token, or executor. Each later session is rechecked
against the proof (`recheck`) before any row is mapped, and
`open_session(writable=True)` always raises `CapabilityUnavailable`.
Binding creates, seeds, and migrates nothing; if the catalog is wrong,
the schema owner fixes it — the binding never repairs it in place.

### 4. Minimal read/check — governed rows plus one declared link hop

**Lab form A** (requires a granted workspace: host-installed Databricks
CLI logged in as `codology-lab`, warehouse/catalog/schema provisioned
by the host; the lab values `codology_lab` / `repl_lab_fixture` in
`databricks_profile.py` are demo wiring, not command input):

```powershell
uv run --locked --no-dev python -m examples.replenishment read --profile databricks-lab
uv run --locked --no-dev python -m examples.replenishment decide --profile databricks-lab
```

Expected on the standard lab data: one JSON object from the same
renderer as the other routes — `read` shows `product-1` 3/10 and
`product-2` 12/10 with warehouse `warehouse-1` / supplier `supplier-1`
traversed via the declared Links; `decide` shows quantities `7`/`0`.
Check the values, not just exit 0. The profile selects
`{READ_REF, LINK}` only, so this route cannot write even if asked. The
physical caller identity is discovered through the transport and pinned
as `reader_principal` before reading; the logical `lab-reader` grant
(tenant/scope `lab`) only decides which rows the demo wiring sees —
real source rights remain Unity Catalog's decision on the CLI identity.

**Product form B** (in-process equivalent):

```python
from codology.adapters.databricks.adapter import bind_databricks

bound = bind_databricks(request, connect=connect)  # refuses closed without a transport
session = bound.open_session(writable=False)  # writable=True -> CapabilityUnavailable
try:
    provider = session.reader()
    ...
finally:
    session.close()
```

Traversal is **one declared link at a time** (`provider.traverse(row,
"warehouse", grant)`); multi-hop governed route planning is not
provided, and a fetch that asks for traversal is refused instead of
being approximated.

### 5. Verify with the bundled procedure

```bash
uv run --locked --no-dev python skills/codology-databricks/scripts/verify_databricks.py
```

Expected: `observed[static-...]` lines (no Databricks extra declared;
base import needs no connector; sample placeholders only; CLI selection
fail-closed), then `observed[fixture-...]` lines (the binding, a
governed read, one link traversal, and the refusal classes exercised
against an **in-memory fake warehouse** — no network, no credential),
then either `observed[live-read]` or an explicit
`observed[live] BLOCKED:` line. The final line says
`PASS (static + fixture; live check BLOCKED)` in the blocked case — a
fixture pass is **not** workspace proof and is labelled as such.

The live leg runs **only** when the operator has granted a real
workspace for this environment *and* set the opt-in in that shell:

```powershell
$env:CODOLOGY_DATABRICKS_LIVE = "1"   # only on a granted workspace; never to "test" blindly
uv run --locked --no-dev python skills/codology-databricks/scripts/verify_databricks.py
```

The script never sets that variable, never reads a credential, and
never prints a statement result beyond the lab product keys it checks.

## Misconfiguration symptoms

Recognise the failure by exit code + message *before* changing code.
Exit 2 is selection refusal (nothing connected); exit 1 is a binding,
session, or read refusal after selection (still no fallback). Full
table: [references/misconfiguration.md](references/misconfiguration.md).

| Symptom | Meaning | Correction |
|---|---|---|
| Exit 2, `<command> needs exactly one of --db or --profile` | Neither or both selectors | Pass exactly one: `--db <path>` or `--profile databricks-lab` |
| Exit 2, `argument --profile: invalid choice` | Unknown profile name | Use a registered profile (`postgres-lab`, `databricks-lab`) |
| Exit 1, `binding refused (PermissionRefused): the source denied this read.` | Unity Catalog denied the source to the session identity | Fix host-side UC grants for the CLI/connector identity; do not swap identities in code |
| Exit 1, `binding refused (WarehouseUnavailable): ...` | Warehouse/transport could not execute (incl. missing Databricks CLI, unconfigured transport, multi-chunk result refused whole) | Check CLI on PATH + logged-in profile (form A), warehouse id/state, or supply a `connect` factory (form B) |
| Exit 1, `binding refused (MappingDrift/CodecDrift/TenancyDrift/RelationDrift/SessionInvalid): ...` | Server answered; catalog proof contradicts the declaration (or pinned principal mismatch) | Fix declaration or schema owner-side; binding never seeds/migrates to pass |
| `WarehouseUnavailable: the Databricks SQL connector is not installed...` | Form B1 without `databricks-sql-connector` in the host environment | Install the connector host-side, or use form A/B2; it is not a Codology extra |
| `CapabilityUnavailable` | Writable session requested, `LINK` without `READ_REF`, or unselected operation | This adapter has no write capability to select; use the read route as declared |

`PermissionRefused` and `WarehouseUnavailable` are never converted into
each other — transports classify their own failures, and the binding
never substitutes another identity or backend after either.

## Boundaries and limits

- **Experimental, read-only, Developer Preview.** No API-stability,
  parity, or SLA commitments; `0.1.0` is published on PyPI
  (`pip install codology==0.1.0`). Examples and this
  skill directory are repository content, not wheel content; the library
  never imports either.
- **No write path exists.** `DatabricksCapability` offers only
  `READ_REF`/`LINK`; `open_session(writable=True)` refuses.
  `order --profile databricks-lab` refuses at bind: the read proof
  derives the four guarded-create prerequisites (create+atomic
  capability, `purchase_orders` mapping, scoped ledger, logical
  orderer authority) and all are unproven — a physical caller holding
  Unity Catalog data rights supplies none of them. Even a proven order
  binding would publish nothing: this adapter has no governed publish
  path, so the CLI refuses closed rather than report a phantom order.
- **One hop at a time.** Links are traversed singly through declared
  source-side edges; there is no multi-hop planning, no link inference,
  and target-side/`many` profiles are refused at preflight.
- **Fixture ≠ workspace.** `tests/test_databricks_binding.py` (fake
  `_Hub` executor) and this skill's fixture leg prove binding/read/
  traversal mechanics in memory. They are backend-free checks, never a
  runtime dependency, and never evidence that any real workspace,
  warehouse, or grant set exists. Live proof requires a granted
  workspace reached through form A or B — never assumed from a fixture
  pass, a CLI being installed, or a profile file merely existing.
- **Credentials stay host-side.** No token, CLI profile secret, or
  endpoint belongs in a declaration, proof, sample config, log, or this
  skill. The CLI form's refusals and `proof.describe()` are secret-free
  by construction; the connector token lives only in the runtime
  closure the host passes to `connect_databricks_sql`.
- **Fail-closed, no fallback.** A refused Databricks selection tries no
  other backend (never SQLite/PostgreSQL), and a truncated/multi-chunk
  warehouse result is refused whole instead of returning a first chunk
  as if complete.

## References

- [references/profile-and-binding.md](references/profile-and-binding.md) —
  the two credential forms, `DatabricksHost`/`DatabricksResource`/
  `DatabricksLink` fields, capability rules, preflight proof, session
  recheck, and file/symbol citations.
- [references/host-config.example.py](references/host-config.example.py) —
  placeholder-only sample declaration + connector factory (no real
  credential, warehouse, or endpoint).
- [references/misconfiguration.md](references/misconfiguration.md) — the
  full symptom → meaning → correction table for the Databricks route.
- [scripts/verify_databricks.py](scripts/verify_databricks.py) — runnable
  proof: static legs always; fixture leg against an in-memory fake
  warehouse; live leg only behind the explicit granted-workspace opt-in,
  otherwise an explicit `BLOCKED` line (never claimed as live proof).
