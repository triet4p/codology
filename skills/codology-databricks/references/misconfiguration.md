# Databricks route symptoms: meaning before code changes

Exit 2 is selection/argument refusal (nothing was connected to). Exit 1
is a binding, session, or read refusal after the profile was selected.
In-process, the same refusals surface as `DatabricksBindingError`
subclasses (or subclasses' names inside the lab profile's
`ProfileRefused` message). No case falls back to another backend.

| Symptom | Meaning | Correction |
|---|---|---|
| Exit 2, `<command> needs exactly one of --db or --profile` | Neither selector, or both. Selection is exclusive by design | Pass exactly one: `--db <path>` (SQLite route) or `--profile databricks-lab` |
| Exit 2, `argument --profile: invalid choice` | Profile name is not registered (`postgres-lab`, `databricks-lab`) | Use a registered name; unknown profiles are refused at selection, never guessed |
| Exit 1, `profile 'databricks-lab' binding refused (PermissionRefused): the source denied this read.` | Unity Catalog denied a mapped source to the session identity (CLI profile login or connector token's principal). Transport-classified; the binding never converts it | Grant host-side (`USE CATALOG`/`USE SCHEMA`/`SELECT` on the mapped tables) to that identity; do not swap identities in code or reuse another user's profile silently |
| Exit 1, `binding refused (WarehouseUnavailable): the warehouse could not execute this read.` | Warehouse unreachable, statement failed, CLI missing/non-JSON/timeout (form A), or connector execution failure (form B1) | Check the host-owned facts: `databricks` CLI on PATH and logged in (A), warehouse id/state, network; for B1 install/fix the host connector — this is a connectivity fact, not a mapping verdict |
| Exit 1, `binding refused (WarehouseUnavailable): ... spans more than one response chunk and was refused whole.` | Form A result was truncated/multi-chunk (truncated manifest, next-chunk marker, row-count mismatch) | Narrow the mapped scope host-side (warehouse size/filters are host facts); never read the first chunk as if complete — the executor refuses whole by design |
| Exit 1, `profile 'databricks-lab' could not reach the lab warehouse.` | Lab binding failed outside the classified binding errors (e.g. caller identity query returned nothing usable) | Check the CLI login/profile and warehouse reachability first; identity discovery is part of transport setup, not mapping |
| `WarehouseUnavailable: no statement transport was configured for this Databricks binding.` | Product `bind_databricks(request)` called with `connect=None` | Supply a host `ConnectFactory` (form A executor, `connect_databricks_sql(...)`, or an own `StatementExecutor`); the binding invents no transport |
| `WarehouseUnavailable: the Databricks SQL connector is not installed in this environment.` | Form B1 factory opened a session without `databricks-sql-connector` installed host-side | Install the connector in the host environment, or switch to form A/B2. It is not a Codology extra — there is no `--extra databricks` |
| Exit 1, `binding refused (MappingDrift): ...` / `(CodecDrift): ...` | Server answered; a mapped table/column is absent or its storage type/nullability drifted from the codec pin (e.g. `INT` where a `LONG`/`BIGINT` i64 column is pinned), or a linked column is missing | Fix the declaration or the schema owner-side; the binding never seeds, resets, or migrates to make the proof pass. A renamed physical column changes the digest, not the logical key |
| Exit 1, `binding refused (TenancyDrift): ...` / `(RelationDrift): ...` | Counting-statement proofs disagree: duplicate tenant/key rows, nullable system columns, or link cardinality violations (incl. target-side/`many` link profiles, refused at preflight) | Repair the stored rows/schema host-side; uniqueness is proven by query because Unity Catalog enforces no PK/FK — never declared into existence |
| Exit 1, `binding refused (SessionInvalid): ...` | Live session principal ≠ pinned `reader_principal`, or a later session no longer matches the bound proof (`recheck`) | Align the transport identity with the declared principal (form A: the `codology-lab` CLI login *is* the pinned caller); if the catalog drifted after bind, rebind deliberately instead of reading under a stale proof |
| `CapabilityUnavailable` (writable session, `LINK` without `READ_REF`, unselected operation) | The operation needs a capability this binding did not/cannot select. There is no write member to add | Select `{READ_REF, LINK}` together for reads; accept that writes do not exist on this adapter — do not degrade to direct SQL around the engine |
| `InvalidDatabricksRequest` at declaration time | Non-identifier catalog/schema/column, blank warehouse/mapping, duplicate resource, empty/unknown capability set, unpaired link columns, wrong storage profile | Fix the host declaration shape (see `references/profile-and-binding.md`); this refusal happens before any warehouse contact |
| `order --profile databricks-lab` exit 1, binding refused for order | Guarded-create prerequisites unproven (no create/atomic capability in proof, no `purchase_orders` mapping, no scoped ledger, no logical orderer authority) — diagnosed per prerequisite at bind | Not a read misconfiguration: reads may still bind. Use the SQLite order path or an eligible profile for orders; a caller with UC data rights does not supply the missing logical prerequisites |

Two distinctions worth keeping:

- **Binding refusal ≠ unreachable ≠ denied.** `PermissionRefused` means
  the source answered "no" to this identity; `WarehouseUnavailable`
  means no usable execution happened; the `*Drift`/`SessionInvalid`
  names mean the server answered and the proof failed. The classes are
  never converted into one another — fixing credentials will not fix
  drift, and fixing the mapping will not fix a dead warehouse or a
  missing grant.
- **A read-profile refusal is not a workspace-existence verdict.**
  `databricks-lab` refusing in an environment with no granted workspace
  (no logged-in `codology-lab` CLI profile / no connector) proves only
  that this environment cannot reach one. A fixture pass proves even
  less about a workspace: it proves the binding mechanics against an
  in-memory fake. Neither is evidence for or against any real
  workspace's existence or grants.
