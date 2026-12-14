# SQLite binding map — what is proved, and where

This page expands step 3 of the SKILL.md procedure. All citations are to
the checkout the skill was verified against; re-check a line before
citing it elsewhere.

## The four layers (do not merge them)

| Layer | Owns | Does not do |
|---|---|---|
| Seed | Creating one new file from deterministic SQL | Declare business meaning; touch an existing file |
| Declarations | Typed fields, Link names/kinds, identities/versions | Name tables/columns; open a connection |
| Binding (preflight + wiring) | Proving a `ResourceBinding` mapping against one exact file; assembling provider/principal/grants | Seed, reset, or migrate; supply real host authority |
| Provider/read | Executing governed typed queries and Link traversals over the proved mapping | Re-decide the schema; create a missing file |

## The proved read mapping

`BINDINGS` is `(WAREHOUSE_BINDING, SUPPLIER_BINDING, PRODUCT_BINDING)`
(`examples/replenishment/binding.py:131`):

| Definition (`replenishment.*@1.0.0`) | Table | Columns bound | Links bound |
|---|---|---|---|
| `warehouse` (`binding.py:103`) | `warehouses` | `name` | — |
| `supplier` (`binding.py:111`) | `suppliers` | `name` | — |
| `product` (`binding.py:119`) | `products` | `name`, `warehouse_id`, `supplier_id`, `on_hand`, `target_stock` | `warehouse` → `warehouse` via `warehouse_id`; `supplier` → `supplier` via `supplier_id` (both `one`/`navigable`/`required` in the declaration) |

Every binding carries `tenant_column="tenant"` and
`scope_column="scope"`. The physical link columns are the composite
per-tenant foreign keys declared in
`examples/replenishment/fixtures/inventory.sql` (products reference
`(tenant, warehouse_id)` and `(tenant, supplier_id)`), so traversal and
the FK constraint agree by construction.

The read mapping deliberately omits `reserved_stock`; the order journey
uses `PRODUCT_ORDER_BINDING`/`ORDER_BINDINGS` instead, which add that
column and the `purchase_orders` binding. An unmapped column in the read
binding is a scoping choice, not a binding failure.

## Lab wiring constants (not caller input, not credentials)

Defined at `binding.py:79-83` and assembled only inside `bind()`:

| Constant | Value | Role |
|---|---|---|
| `TENANT` / `SCOPE` | `"lab"` / `"lab"` | Row filter scope for every grant and binding |
| `SESSION` | `"sqlite:replenishment-lab"` | Session name handed to `SQLiteProvider` |
| `PROVIDER_NAME` | `"replenishment-lab"` | `Provider` claim used in preflight (`"sqlite"` kind) |
| `READER_IDENTITY` | `"lab-reader"` | Principal with `<identity>.read` grants per definition (`binding.py:179`) |

Callers receive this wiring assembled; they supply no tenant, scope,
principal, password, or token. Never present these demo grants as host
authority, and never copy them into a real deployment as its IAM.

## Stage citations

| Stage | Symbol | Location |
|---|---|---|
| Seed one new file | `create_fixture_database` | `examples/replenishment/fixture.py:19` |
| Seed SQL (tables, FKs, rows) | — | `examples/replenishment/fixtures/inventory.sql` |
| Preflight scope type | `HostPreflight` | `src/codology/adapters/sqlite/preflight.py:39` |
| Preflight entry | `preflight_binding` | `src/codology/adapters/sqlite/preflight.py:315` |
| Example preflight | `check_binding` | `examples/replenishment/binding.py:184` |
| Assemble wiring (refuses on any diagnostic) | `bind` | `examples/replenishment/binding.py:507` |
| File-backed provider | `SQLiteProvider` | `src/codology/adapters/sqlite/provider.py:731` |
| Typed read + traversal | `read_inventory` | `examples/replenishment/read.py:72` |
| CLI read | `read --db <path>` | `examples/replenishment/__main__.py` |

`bind()` constructs `SQLiteProvider(database, SESSION, BINDINGS)` only
after preflight returns `ok` with a graph and a proof; on refusal it
raises `BindingRefused` carrying the preflight diagnostics and leaves
the file exactly as found.
