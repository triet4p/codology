"""Derive replenishment proposals from typed reads through the declared Function.

Products are read through the governed read path; the quantity each proposal
carries is the result of the declared ``ReplenishmentQuantity`` Function,
invoked through the Codology Function call gate with this demo's own narrow
invoke permission. The handler is never called directly and the stock rule
lives only in its declaration. Nothing here writes: no order is created, and
the database file is only ever read.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

from codology.actions.function_call import (
    FunctionCallDenied,
    FunctionContractError,
    FunctionUnavailable,
    bind_function,
    bind_function_contract,
    call_function,
)
from codology.adapters.value_codec import FieldCodec
from codology.model.snapshot import snapshot
from codology.model.value_types import LogicalType
from codology.read.query import Principal
from examples.replenishment.binding import (
    READER_IDENTITY,
    TENANT,
    BindingRefused,
    FixtureWiring,
    bind,
)
from examples.replenishment.model import (
    REPLENISHMENT_QUANTITY,
    REPLENISHMENT_QUANTITY_PERMISSION,
    link_model,
)
from examples.replenishment.read import (
    ProductReport,
    RelatedReport,
    read_inventory_from_wiring,
)
from examples.replenishment.read_profile import PostgresReadWiring


@dataclass(frozen=True, slots=True)
class ReplenishmentProposal:
    """One typed suggestion: who and where, the quantities read, and why."""

    product: RelatedReport
    warehouse: RelatedReport
    supplier: RelatedReport
    on_hand: int
    target_stock: int
    quantity: int
    reason: str


def _int_codec(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def decide_inventory(products: Sequence[ProductReport]) -> tuple[ReplenishmentProposal, ...]:
    """Call the declared Function once per product over its typed read values.

    The caller owns the demo-local invoke permission; the Function gate
    checks it before the handler runs. Only the returned quantity is used
    here — ``reason`` merely labels a positive quantity as a shortage and
    zero as already sufficient.
    """
    linked = link_model()
    published = snapshot(linked)
    bound = bind_function(published, REPLENISHMENT_QUANTITY)
    contract = bind_function_contract(
        linked,
        bound,
        {"on_hand": _int_codec("on_hand"), "target_stock": _int_codec("target_stock")},
        _int_codec("result"),
    )
    principal = Principal(
        READER_IDENTITY,
        TENANT,
        frozenset({REPLENISHMENT_QUANTITY_PERMISSION}),
    )
    proposals: list[ReplenishmentProposal] = []
    for product in products:
        result = call_function(
            published=published,
            bound=bound,
            linked=linked,
            principal=principal,
            contract=contract,
            parameters={
                "on_hand": product.on_hand,
                "target_stock": product.target_stock,
            },
        )
        quantity = cast(int, result.value)
        proposals.append(
            ReplenishmentProposal(
                product=RelatedReport(id=product.id, name=product.name),
                warehouse=product.warehouse,
                supplier=product.supplier,
                on_hand=product.on_hand,
                target_stock=product.target_stock,
                quantity=quantity,
                reason="thiếu hàng" if quantity > 0 else "đã đủ",
            )
        )
    return tuple(proposals)


def decide_database(database: Path) -> tuple[ReplenishmentProposal, ...]:
    """Read the fixture database and decide every readable product.

    Raises:
        BindingRefused: If ``database`` does not carry the bound schema.
        LookupError: If a product or one of its link targets is not readable.
    """
    return decide_wiring(bind(Path(database)))


def decide_wiring(
    wiring: FixtureWiring | PostgresReadWiring,
) -> tuple[ReplenishmentProposal, ...]:
    """Decide every readable product over assembled wiring.

    The proposals come from the same declared Function call over the same
    typed values whichever binding produced the wiring; nothing here knows
    which backend supplied the rows.
    """
    return decide_inventory(read_inventory_from_wiring(wiring))


def render_proposals(proposals: Sequence[ReplenishmentProposal]) -> str:
    """Render the proposals as one JSON object."""
    return json.dumps(
        {"proposals": [asdict(proposal) for proposal in proposals]},
        indent=2,
        ensure_ascii=False,
    )


def run_decide(database: Path) -> int:
    """Run the ``decide`` command over one existing database file.

    Returns 0 on success, 2 when the file is missing or is not a regular
    file, and 1 when the binding refuses the file, a product link cannot be
    traversed, or the Function gate refuses the call. This command never
    writes to the database.
    """
    target = Path(database)
    if not target.exists():
        print(f"error: database file does not exist: {target}", file=sys.stderr)
        print(
            "hint: create it first with python -m examples.replenishment.fixture --db <path>",
            file=sys.stderr,
        )
        return 2
    if not target.is_file():
        print(f"error: database path is not a file: {target}", file=sys.stderr)
        return 2
    try:
        proposals = decide_database(target)
    except BindingRefused as exc:
        print(f"error: binding refused for {target}: {exc}", file=sys.stderr)
        return 1
    except LookupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (FunctionCallDenied, FunctionUnavailable, FunctionContractError) as exc:
        print(f"error: function call refused: {exc}", file=sys.stderr)
        return 1
    print(render_proposals(proposals))
    return 0


def run_decide_wiring(wiring: FixtureWiring | PostgresReadWiring) -> int:
    """Run the ``decide`` rendering over already-assembled wiring.

    Same JSON renderer and failure exits as ``run_decide``; the caller owns
    the wiring and closes it when it holds a releasable session. This
    command never writes to the source.
    """
    try:
        proposals = decide_wiring(wiring)
    except BindingRefused as exc:
        print(f"error: binding refused: {exc}", file=sys.stderr)
        return 1
    except LookupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (FunctionCallDenied, FunctionUnavailable, FunctionContractError) as exc:
        print(f"error: function call refused: {exc}", file=sys.stderr)
        return 1
    print(render_proposals(proposals))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m examples.replenishment decide",
        description="Propose replenishment quantities without writing any order.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="path of the existing replenishment database file to read",
    )
    args = parser.parse_args(argv)
    return run_decide(args.db)


__all__ = [
    "ReplenishmentProposal",
    "decide_database",
    "decide_inventory",
    "decide_wiring",
    "main",
    "render_proposals",
    "run_decide",
    "run_decide_wiring",
]

if __name__ == "__main__":
    raise SystemExit(main())
