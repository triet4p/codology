"""Verify the replenishment Function trace in references/trace-replenishment-function.md.

Checks, from the repository root:
1. Every cited path:line still contains the expected symbol text.
2. Load/link/snapshot/bind leave the handler rule unexecuted (counter 0).
3. Calling through the Function gate executes the handler (counter rises)
   and yields the traced quantities.

Run: uv run --locked --no-dev python skills/codology-code/scripts/verify_trace.py
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# (repo-relative path, 1-based line, expected substring) — mirrors the trace.
LINE_CHECKS: tuple[tuple[str, int, str], ...] = (
    ("examples/replenishment/model.py", 45, "REPLENISHMENT_QUANTITY = DefinitionKey("),
    ("examples/replenishment/model.py", 46, "REPLENISHMENT_QUANTITY_PERMISSION"),
    ("examples/replenishment/model.py", 113, "def shortage_quantity("),
    ("examples/replenishment/model.py", 120, "return max(0, target_stock - stock)"),
    ("examples/replenishment/model.py", 123, "class ReplenishmentQuantity(Function):"),
    ("examples/replenishment/model.py", 128, "REPLENISHMENT_QUANTITY_PERMISSION"),
    ("examples/replenishment/model.py", 133, "def handler(self, ctx: FunctionContext"),
    ("examples/replenishment/model.py", 134, "return shortage_quantity(on_hand, target_stock)"),
    ("examples/replenishment/model.py", 151, "class Replenishment(Module):"),
    ("examples/replenishment/model.py", 190, "def load_model()"),
    ("examples/replenishment/model.py", 195, "def link_model()"),
    ("examples/replenishment/model.py", 200, "def build_snapshot()"),
    ("src/codology/model/loading.py", 140, "def load(*groups: ModuleDeclarations)"),
    ("src/codology/model/linking.py", 10, "are inspected, never called"),
    ("src/codology/model/linking.py", 125, "def link(loaded: LoadedDeclarations)"),
    ("src/codology/model/linking.py", 309, "def _check_handler("),
    ("src/codology/model/linking.py", 320, "signature = handler_signature(declaration)"),
    ("src/codology/model/linking.py", 332, "actual = tuple(parameter.name"),
    ("src/codology/declarations/handler.py", 21, "def handler_signature("),
    ("src/codology/declarations/handler.py", 43, "signature = inspect.signature(raw)"),
    ("src/codology/model/snapshot.py", 188, "def snapshot(linked: LinkedDeclarations)"),
    ("src/codology/actions/function_call.py", 145, "def bind_function(published: Snapshot"),
    ("src/codology/actions/function_call.py", 391, "def _call_function_core("),
    ("src/codology/actions/function_call.py", 435, "bound.permission not in principal.permissions"),
    ("src/codology/actions/function_call.py", 467, "handler(declaration(), ctx, **arguments)"),
    ("src/codology/actions/function_call.py", 489, "def call_function("),
    ("examples/replenishment/decision.py", 78, "linked = link_model()"),
    ("examples/replenishment/decision.py", 79, "published = snapshot(linked)"),
    ("examples/replenishment/decision.py", 80, "bound = bind_function(published,"),
    ("examples/replenishment/decision.py", 87, "principal = Principal("),
    ("examples/replenishment/decision.py", 94, "result = call_function("),
    ("examples/replenishment/decision.py", 139, "read_inventory_from_wiring(wiring)"),
    ("examples/replenishment/read.py", 83, "def read_inventory_from_wiring("),
    ("examples/replenishment/read.py", 98, "for row in wiring.read_products().rows:"),
    ("examples/replenishment/binding.py", 507, "def bind(database: Path) -> FixtureWiring:"),
    ("examples/replenishment/binding.py", 536, "provider=SQLiteProvider(database,"),
)


def check_lines() -> None:
    cache: dict[str, list[str]] = {}
    for relative, lineno, expected in LINE_CHECKS:
        if relative not in cache:
            text = (REPO_ROOT / relative).read_text(encoding="utf-8")
            cache[relative] = text.splitlines()
        lines = cache[relative]
        assert lineno <= len(lines), f"{relative}:{lineno} is past end of file"
        actual = lines[lineno - 1]
        assert expected in actual, (
            f"{relative}:{lineno}: expected {expected!r} in {actual.strip()!r}"
        )
        print(f"PASS line {relative}:{lineno} contains {expected!r}")


def check_execution_split() -> None:
    import examples.replenishment.model as model
    from examples.replenishment.decision import decide_inventory
    from examples.replenishment.read import ProductReport, RelatedReport

    calls = 0
    original = model.shortage_quantity

    def counting(stock: int, target_stock: int) -> int:
        nonlocal calls
        calls += 1
        return original(stock, target_stock)

    model.shortage_quantity = counting
    try:
        linked = model.link_model()
        published = model.snapshot(linked)
        from codology.actions.function_call import bind_function

        bind_function(published, model.REPLENISHMENT_QUANTITY)
        assert calls == 0, f"handler rule ran during static stages ({calls} calls)"
        print("PASS static load/link/snapshot/bind executed the handler 0 times")

        products = (
            ProductReport(
                id="product-1",
                name="Widget",
                on_hand=3,
                target_stock=10,
                warehouse=RelatedReport(id="warehouse-1", name="Main"),
                supplier=RelatedReport(id="supplier-1", name="Acme"),
            ),
            ProductReport(
                id="product-2",
                name="Gadget",
                on_hand=12,
                target_stock=10,
                warehouse=RelatedReport(id="warehouse-1", name="Main"),
                supplier=RelatedReport(id="supplier-1", name="Acme"),
            ),
        )
        proposals = decide_inventory(products)
        quantities = tuple(proposal.quantity for proposal in proposals)
        assert quantities == (7, 0), f"expected quantities (7, 0), got {quantities}"
        assert calls == 2, (
            f"expected handler to run once per product via the gate, ran {calls} times"
        )
        print("PASS call_function gate executed the handler per product; quantities (7, 0)")
    finally:
        model.shortage_quantity = original


def main() -> int:
    check_lines()
    check_execution_split()
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
