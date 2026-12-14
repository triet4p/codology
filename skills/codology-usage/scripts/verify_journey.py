"""Minimal Codology usage journey: install check, declare, load/link/snapshot.

Run from the repository root:

    uv run --locked --no-dev python skills/codology-usage/scripts/verify_journey.py

Uses only the public portable surface (root ``codology`` plus
``codology.declarations``). No database, credential, or backend SDK is
required, and no host/adapter module is imported. Exits 0 and prints a
final ``PASS`` line when every stage behaves as documented; any failed
expectation raises and exits non-zero.
"""

from __future__ import annotations

import sys

import codology
from codology import DefinitionKey, ModuleDeclarations, link, load, snapshot, validate_modules
from codology.declarations import Link, Module, ObjectType

WAREHOUSE = DefinitionKey("inventory.warehouse", "1.0.0")
PRODUCT = DefinitionKey("inventory.product", "1.0.0")


class Warehouse(ObjectType):
    """A place where products are stocked."""

    identity = WAREHOUSE.identity
    version = WAREHOUSE.version
    name: str


class Product(ObjectType):
    """An item stocked at a warehouse, with the quantities a decision needs."""

    identity = PRODUCT.identity
    version = PRODUCT.version
    name: str
    on_hand: int
    target_stock: int
    warehouse = Link[Warehouse, "one", "navigable", "required"]


class Inventory(Module):
    """Ownership boundary for the inventory definitions."""

    identity = "inventory.catalog"
    version = "1.0.0"
    exports = (Warehouse, Product)


GROUP = ModuleDeclarations(Inventory, (Warehouse, Product))


def main() -> int:
    # 1. Install / import boundary: the portable root must not pull in
    # host authority, provider adapters, or DB drivers at import time.
    # (The DB-free shared ``codology.adapters.value_codec`` helper may be
    # loaded by portable modules; it opens no connection.)
    print(f"codology version: {codology.__version__}")
    forbidden_prefixes = (
        "codology.host",
        "codology.adapters.sqlite",
        "codology.adapters.postgres",
        "codology.adapters.databricks",
        "psycopg",
    )
    leaked = [
        module
        for module in sys.modules
        if any(module == p or module.startswith(p + ".") for p in forbidden_prefixes)
    ]
    assert not leaked, f"importing codology pulled in {leaked!r}; portable boundary broken"
    print("import boundary: portable root only (no host/provider/driver modules loaded)")

    # 2. Declare + static pipeline: load collects, link resolves,
    # snapshot publishes. Link inspects; nothing here executes a handler.
    loaded = load(GROUP)
    linked = link(loaded)
    snap = snapshot(linked)
    print(f"loaded modules: {len(loaded.modules)}")
    print(f"snapshot entries: {len(snap.entries)}")
    assert len(snap.entries) == 2, "expected Warehouse and Product entries"

    # 3. Exact (identity, version) lookup — no 'latest' resolution.
    entry = snap.lookup("inventory.product", "1.0.0")
    assert entry.identity == "inventory.product" and entry.version == "1.0.0"
    link_targets = {dep.target_identity for dep in entry.dependencies}
    assert "inventory.warehouse" in link_targets, entry.dependencies
    print(f"lookup inventory.product@1.0.0: kind={entry.kind} owner={entry.owner}")
    print(f"product link targets: {sorted(link_targets)}")

    # 4. Author validation over the same declarations (DB-free).
    validation = validate_modules(GROUP)
    assert validation.ok, validation.diagnostics
    validation.require_snapshot()
    print(f"validate_modules: ok={validation.ok} diagnostics={len(validation.diagnostics)}")

    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
