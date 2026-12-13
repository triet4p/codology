# Replenishment reference adapter (read-only)

A separate distribution that implements the published read adapter SDK
(`codology.adapter_sdk`, Developer Preview) for the replenishment model
over its own physical SQLite layout. It is a reference for adapter
authors, not a core backend: install it as its own wheel, in its own
environment, next to `codology`.

## Select it explicitly

The host owns the declarations, the snapshot, the grants and the source
path. Direct binding always goes through the SDK with this package's
factory — that surface has no registry and no environment lookup. The
same package also publishes a plugin descriptor under the
`codology.plugins.v1` entry-point group
(`replenishment.reference-read`@`0.1.0`, plugin API `1`), so a host can
instead pin this distribution by exact metadata selection through
`codology.plugins` and activate it explicitly with its own binding
request and source path (see [Host cài policy plugin](../../docs/dev/host-plugins.md)):

```python
from codology.adapter_sdk import (
    AdapterBindingRequest,
    ReadCapability,
    bind_external_adapter,
)
from replenishment_reference_adapter import (
    REFERENCE_MAPPING_VERSION,
    reference_resources,
    sqlite_readonly_factory,
)

request = AdapterBindingRequest(
    published_snapshot,  # host-built, carrying the pinned definition versions
    reference_resources(),
    frozenset({ReadCapability.QUERY, ReadCapability.LINK}),
    REFERENCE_MAPPING_VERSION,
)
bound = bind_external_adapter(request, sqlite_readonly_factory(source_path))
```

## Physical layout

| Logical definition | Table | Key / tenant / scope / revision | Fields (logical → physical) | Links (name → FK column) |
|---|---|---|---|---|
| `replenishment.warehouse@1.0.0` | `dim_warehouse_v3` | `wh_pk` / `tenant_ref` / `scope_ref` / `rev` | `name → wh_label` | — |
| `replenishment.supplier@1.0.0` | `dim_supplier_v3` | `sup_pk` / `tenant_ref` / `scope_ref` / `rev` | `name → sup_label` | — |
| `replenishment.product@1.0.0` | `fact_product_v3` | `prod_pk` / `tenant_ref` / `scope_ref` / `rev` | `name → prod_label`, `on_hand → qty_available`, `reserved_stock → qty_reserved`, `target_stock → qty_target` | `warehouse → wh_ref`, `supplier → sup_ref` |

The source is opened through a read-only SQLite URI. Reads enforce the
request grant's tenant and scopes in the physical query and decode rows
through the host-pinned codec; link routes execute only the declared
one-hop edges above.

## Refusals

- A snapshot without the pinned definition versions, or a mapping that
  drifts from it, refuses at bind before the factory runs.
- Selecting `LINK` without `QUERY`, or without the provider's link port,
  refuses at bind.
- An active-set claim refuses fail-closed: this layout carries no
  lifecycle state that could prove one. Cursor paging is supported —
  `after` continues in the request's sort order and a truncated page
  issues `next_cursor` instead of silently truncating.
- There is no write capability to select. Binding the order Action
  through a deployment this adapter can serve refuses for the missing
  atomic capability — before any handler, unit of work, ledger entry or
  outbox intent — and no in-tree backend is tried as a fallback.
