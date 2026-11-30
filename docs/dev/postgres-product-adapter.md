# PostgreSQL product binding (candidate)

This guide describes the **installable product entry boundary** for PostgreSQL. It is a candidate for the Sprint 10 adapter track, not a release or support claim. PostgreSQL inside `conformance/` is a fixture; it is not this boundary. For status labels and owner decisions, see [profile and compatibility](profile-compatibility.md) and the [sprint plan](../sprint-plans/sprint-10.md#owner-decisions).

[← Developer documents](README.md) · [Evidence and limits](evidence-and-limits.md) · [Host operations](host-operations.md)

## 1. Entry point

The host owns the endpoint, schema, roles, DDL and data. It passes all of them explicitly:

```python
from codology.postgres_adapter import bind_postgres
from codology.postgres_binding import PostgresBindingRequest, PostgresCapability, PostgresHost

host = PostgresHost(
    schema="orders_tenant",
    dsn=host_owned_writer_conninfo,
    mapping_version="map-v1",
    writer_role="orders_writer",
    reader_role="orders_reader",
    read_dsn=host_owned_reader_conninfo,
)
request = PostgresBindingRequest(host, resources, capabilities, auxiliaries)
bound = bind_postgres(request)
```

`PostgresHost` requires an explicit schema, connection strings, a mapping version and role names. The adapter does not read environment variables or test configuration, does not create or seed schema objects, and exposes no observer or state-inspection surface. `dsn` and `reader_role` are host facts, not framework defaults. The driver is imported lazily, so `codology` and the SQLite path work without psycopg; host packaging of the optional driver is a separate decision.

A binding is immutable. `bound.proof` is a secret-free description of the mapping, capabilities and catalog digest; it never carries a connection string or credential.

## 2. Host-declared mapping

Each `PostgresResource` pins one exact `(identity, version)` definition to one physical table through a `ValueCodec` with `StorageProfile.POSTGRESQL`, plus explicit tenant, scope, key and revision columns. Codec fields, concrete Python types, scale/unit/currency/epoch pins and physical column names are all host-bound; nothing is inferred from annotations, names or row data. A link declares its exact target version, cardinality, optionality, foreign-key side, the paired physical key columns and whether a unique target is claimed. Ledger, decision and outbox tables are declared separately as capability prerequisites.

Preflight runs against the live catalog before any row is exposed and checks:

- tables and mapped columns exist with the pinned storage type and nullability;

- canonical `(tenant, key)` uniqueness is enforced and no stored tenant/key is null or duplicated;

- declared foreign keys exist, carry the tenant column on both endpoints, and match declared optionality. A source-side `one` may have a nullable non-tenant foreign-key column for an absent target; a target-side `many` FK is required because zero targets is a row-count fact, not a nullable column;

- `one` cardinality is source-side, and a unique target has a matching constraint; `many` is target-side; a target-side `one` without a unique-target proof is refused;

- ledger, decision and outbox uniqueness prerequisites exist for the selected capabilities;

- the session uses the declared role and server and is writable when the binding includes writes.

A later session rechecks role, server and catalog digest. A session label includes the physical backend PID, so a plan naming a different connection is refused as a split session instead of sharing a transaction that does not exist.

## 3. Capability selection

Capabilities are selected explicitly per binding. Selecting fewer capabilities is allowed; requesting an unselected operation raises `CapabilityUnavailable`. A capability with missing physical prerequisites is refused at bind time, not deferred to a runtime fallback.

| Capability | Preflight prerequisite | Product surface in this task |
| --- | --- | --- |
| `READ_REF` | Mapped resources with typed codec, tenant, key and revision | Public `query()`/`aggregate()` through the bound provider: typed predicate codec, current field policy, filtered count, keyset pages/cursors and issued refs that resolve only under a live grant |
| `LINK` | At least one declared link with RI, cardinality and optionality proof | `BoundPostgres.link_routes(graph)` returns the same public route-executor contract as the file-backed adapter; explicit `links=` and discovered source→target routes run through that one executor with per-hop authority, bounded SELECT, distinct targets and redacted refusals |
| `FUNCTION` | Mapped read resources plus a pinned Function contract | `HostFunctionToolset` calls a version-pinned exported Function through the same provider and route executor; live invoke and dependency grants are re-read per operation |
| `ATOMIC` | Ledger table and a writable physical session | One guarded write unit on one session with commit/rollback |
| `APPROVAL` | Ledger and decision tables | Persistence, callback authority and resume remain later tasks |
| `RELAY` | Outbox table with dedup uniqueness | Delivery and effect status remain later tasks |

Only the declared source-side `one` and target-side `many` profile executes. A unique-target one-to-one claim needs the catalog uniqueness proof; an unproven or target-side unique-target edge is refused before a route runs, never inferred from the FK. Discovery uses only exported, navigable, declared directions, so a reverse edge, a second route or a no-path request is refused instead of choosing silently.

A selected capability is not a compatibility or support commitment. Work not listed as a product surface in this task is deliberately unproven and must be demonstrated on the installed adapter before it is claimed.

## 4. Rename and logical identity

The host owns physical renames. A new mapping version binds the renamed columns: catalog and proof digests change, while the logical `(definition, key, tenant, instance revision)` and the decoded `Value` stay the same. An issued ref from the old mapping resolves through the new mapping because it carries logical identity, not a column name. A binding with the stale mapping is refused before a read; there is no silent remap, latest mapping, or fallback to SQLite or a fixture. Representation, codec, identity or tenant changes are not renames and need their own migration evidence.

## 5. Evidence and limits

The live rehearsal creates a synthetic schema and writer/reader/observer roles on an isolated local PostgreSQL cluster. The observer uses its own role and connection and compares durable state across positive and refusal cases. See [the binding worker record](../../artifacts/sprint-10/workers/S10-T14-A1.md) and [evidence JSON](../../artifacts/sprint-10/artifacts/t14/evidence.json) for binding, rename and guarded-write checks, and [the read worker record](../../artifacts/sprint-10/workers/S10-T15-A1.md) with [read evidence](../../artifacts/sprint-10/artifacts/t15/evidence.json) for typed reads, both traversal modes, Function, drift/refusal cases and SQLite parity.

This boundary does **not** establish a support matrix, published adapter package, PostgreSQL migration across revisions, multi-worker behaviour, wire refs, cross-process isolation, approval persistence, relay, ATOMIC workflow or host-installed-wheel claims. The executor imports no `conformance/` module and carries no observer or fixture configuration.
