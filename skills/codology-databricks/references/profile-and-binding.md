# Credential forms, binding declaration, and preflight proof

The Databricks route has three separately-owned layers. Confusing them
is the usual source of "it had credentials but refused" and "the fixture
passed but the workspace failed" mistakes — neither is a mystery once
the layers are named: selection chooses a profile, the declaration
describes catalog facts, and the transport (host-owned) owns auth.

## Layer 1: pick the profile (CLI selection, example route only)

```text
python -m examples.replenishment read --db <path>              # SQLite route
python -m examples.replenishment read --profile databricks-lab
```

| Selection | Outcome |
|---|---|
| Neither `--db` nor `--profile` | Exit 2, `read needs exactly one of --db or --profile` |
| Both `--db` and `--profile` | Exit 2, same message; no backend is tried |
| `--profile <unknown>` | Exit 2 at selection (`invalid choice`, from `postgres-lab, databricks-lab`) |
| `--profile databricks-lab` | Binds the lab read profile or refuses exit 1; **never falls back** to SQLite/PostgreSQL |

`databricks-lab` (Codology selection) and `codology-lab` (Databricks
CLI profile holding the login) are different names for different
layers. Tenant/scope (`lab`) are wiring choices inside
`bind_databricks_lab_read`, never command input
(`examples/replenishment/read_profile.py:bind_read_profile`).

## Layer 2: choose a credential/transport form (host-owned)

The binding never reads a credential, and no credential field exists on
any declaration type. Exactly one host transport must own auth:

| Form | Construction | Failure when missing |
|---|---|---|
| A. CLI profile (lab example) | `DatabricksCliExecutor(warehouse_id, cli_profile="codology-lab")` — one `databricks api post /api/2.0/sql/statements --profile <cli_profile> -o json` per statement, `wait_timeout=50s`, INLINE `JSON_ARRAY` results (`examples/replenishment/databricks_profile.py`) | CLI absent/unreachable/non-JSON → `WarehouseUnavailable`; permission markers in the API error → `PermissionRefused`. A result spanning more than one chunk (truncated manifest, next-chunk marker, row-count mismatch) is refused whole as `WarehouseUnavailable` |
| B1. SQL connector factory | `connect_databricks_sql(server_hostname=…, http_path=…, access_token=…)` returns a `ConnectFactory`; `databricks.sql.connect` is imported lazily at session open (`src/codology/adapters/databricks/adapter.py`) | Connector not installed → `WarehouseUnavailable: the Databricks SQL connector is not installed in this environment.` The token stays in the closure; error detail text is classified (`permission`/`access denied`/`not authorized`/`unauthorized` → `PermissionRefused`, else `WarehouseUnavailable`) and never echoed into the refusal message |
| B2. Own `StatementExecutor` | Any object with `execute(statement, parameters) -> list[tuple]` and idempotent `close()` (`declaration.py:StatementExecutor`) | Host-defined; the binding never converts one failure class into the other |
| (none) | `bind_databricks(request)` with `connect=None` | `WarehouseUnavailable: no statement transport was configured for this Databricks binding.` — before any statement runs |

Notes that follow from the code, not from taste:

- There is **no Codology `databricks` extra** (`pyproject.toml`
  optional-dependencies: `host`, `postgres` only). Form A needs no
  Python extra; form B1 needs the host to install
  `databricks-sql-connector` in its own environment.
- The lab executor never prints statement results and classifies
  failures by API error markers (`access_denied`, `permission`,
  `not authorized`, `unauthorized` → `PermissionRefused`; anything else
  → `WarehouseUnavailable`).
- In form A, `bind_databricks_lab_read` discovers the CLI caller via
  `SELECT current_user()` through the transport and pins it as
  `reader_principal`, so a warehouse session reporting any other
  identity is refused.

## Layer 3: declare and bind (product surface)

`bind_databricks(request, connect=factory)` runs `preflight` over one
factory executor, closes it, and returns `BoundDatabricks` only on a
proven match. Without a factory it fails closed before any statement.

### `DatabricksHost(catalog, schema, warehouse_id, mapping_version, reader_principal=None)`

(`src/codology/adapters/databricks/binding.py`)

- `catalog`, `schema`: plain SQL identifiers (`^[A-Za-z_][A-Za-z0-9_]*$`),
  else `InvalidDatabricksRequest`.
- `warehouse_id`, `mapping_version`: non-empty text.
- `reader_principal`: optional non-empty text; when set, the live
  session's `current_user()` must equal it exactly.

### `DatabricksResource(codec, key_column, tenant_column, scope_column, revision_column, links=())`

- `codec.storage` must be `StorageProfile.DATABRICKS` (else
  `InvalidDatabricksRequest`); the codec pins definition, table, and
  per-field storage. Physical source is always
  `catalog.schema.table` (`resource.source_name(...)`).
- The four system columns must be distinct plain identifiers.
- A request needs ≥1 resource; duplicate definition/table/source or an
  unknown/empty capability set is refused at declaration time.

### `DatabricksLink(name, target, cardinality, optional, foreign_key_side, foreign_key_columns, referenced_columns)`

- `target` is a version-explicit `DefinitionKey`; cardinality is
  `"one"` or `"many"`; FK/reference column tuples must be paired and
  non-empty. Cardinality/optionality are declared, never inferred.
- **Only the source-side profile is proven** by this read binding:
  target-side and `many` profiles are refused at preflight. Traversal
  follows one declared source-side link at a time
  (`provider.traverse`); multi-hop planning is not provided, and a
  fetch carrying a traverse request is refused rather than
  approximated.

### Capabilities

`DatabricksCapability` has exactly two members — `READ_REF = "read_ref"`
and `LINK = "link"` — with the module stating there is deliberately no
write/atomic/relay member. Rules:

- at least one capability must be selected;
- `LINK` without `READ_REF` → `CapabilityUnavailable` at preflight;
- `open_session(writable=True)` → `CapabilityUnavailable` always;
- `session.reader()` requires `READ_REF` in the proof.

### What preflight proves (and what it refuses)

Against the live warehouse, in order: session identity vs pinned
principal; mapped tables/columns exist (`information_schema`) with the
pinned storage type/nullability (i64 codecs accept `LONG`/`BIGINT`
spellings; the observed spelling enters the proof); tenant/scope/key/
revision columns present and non-nullable; row-level uniqueness and
link cardinality by counting statements (Unity Catalog enforces no
PK/FK/checks, so these are proven, never inferred). Refusals:
`MappingDrift`, `CodecDrift`, `TenancyDrift`, `RelationDrift`,
`SessionInvalid` — all subclasses of `DatabricksBindingError`;
transport-owned `PermissionRefused` / `WarehouseUnavailable` pass
through unconverted.

`bound.proof.describe()` is the secret-free evidence surface:
`catalog`, `schema`, `warehouse_id`, `mapping_version`, `principal`,
sorted `capabilities`, three-part `resources` map, `catalog_digest`.
No endpoint, token, or executor appears in it. Every later session is
rechecked against the proof (`recheck`: identity + catalog digest)
before rows are mapped, so catalog drift after bind refuses the
session instead of reading under a stale mapping.

### The order route (stated only to bound this skill)

`bind_databricks_lab_order` binds the read profile first, then derives
the four guarded-create prerequisites from the proven proof + logical
authority (create/atomic capability selected; a `purchase_orders`
resource mapped; a scoped request-ledger auxiliary declared beside it;
a logical orderer principal with the create permission and grant) and
runs the pure `bind_action` plan check. While any prerequisite is
unproven it refuses at bind, before any handler. Physical Unity
Catalog data rights of the caller are deliberately **not** an input:
they supply none of the four prerequisites. This skill does not operate
that route; `order --profile databricks-lab` is never a smoke path for
reads.

## Where the fixtures fit

`tests/test_databricks_binding.py` drives the real `bind_databricks` /
`preflight` / governed `query` / `traverse` code against an in-memory
`_Hub` fake `StatementExecutor` (synthetic `products`/`warehouses`/
`suppliers` rows, scriptable drift and failures), and
`tests/test_replenishment_read_profile.py` exercises the CLI executor's
failure classification with a monkeypatched `subprocess.run`. Both are
**fixtures**: backend-free proofs of mechanics, never a runtime
dependency and never evidence of a real workspace. This skill's
`scripts/verify_databricks.py` fixture leg follows the same pattern so
the smoke path runs anywhere; treat its output as fixture proof only.
