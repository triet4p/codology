"""Read typed products and purchase orders through their bound links.

The database must already exist: reading never creates, seeds, resets or
migrates it. Products are read through the governed query path and each
product's ``warehouse`` and ``supplier`` links are traversed through the
bound link graph, so a change to a product's stored link columns changes
the reported warehouse or supplier without any change here. A committed
purchase order is read back by its identity through a fresh binding over
the same file, and its ``product``, ``warehouse`` and ``supplier`` links
are traversed the same way.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from examples.replenishment.binding import BindingRefused, FixtureWiring, bind, bind_purchase_order
from examples.replenishment.read_profile import PostgresReadWiring


@dataclass(frozen=True, slots=True)
class RelatedReport:
    """One linked warehouse or supplier row reached by traversal."""

    id: str
    name: str


@dataclass(frozen=True, slots=True)
class ProductReport:
    """One typed product row together with its traversed links."""

    id: str
    name: str
    on_hand: int
    target_stock: int
    warehouse: RelatedReport
    supplier: RelatedReport


@dataclass(frozen=True, slots=True)
class PurchaseOrderReport:
    """One committed purchase order read back with its traversed links."""

    id: str
    quantity: int
    request_key: str
    product: RelatedReport
    warehouse: RelatedReport
    supplier: RelatedReport


def _required_text(values: Mapping[str, object], field: str, owner: str) -> str:
    value = values.get(field)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{owner} has no readable {field!r} value.")
    return value


def _required_int(values: Mapping[str, object], field: str, owner: str) -> int:
    value = values.get(field)
    if type(value) is not int:
        raise ValueError(f"{owner} has no readable {field!r} value.")
    return value


def read_inventory(database: Path) -> tuple[ProductReport, ...]:
    """Read every granted product and traverse its warehouse and supplier links.

    Raises:
        BindingRefused: If ``database`` does not carry the bound schema.
        LookupError: If a product or one of its link targets is not readable.
        ValueError: If a bound field is missing or has an unexpected type.
    """
    return read_inventory_from_wiring(bind(Path(database)))


def read_inventory_from_wiring(
    wiring: FixtureWiring | PostgresReadWiring,
) -> tuple[ProductReport, ...]:
    """Read every granted product over assembled wiring and traverse its links.

    This is the one inventory assembly both backend wirings feed: the same
    typed rows become the same ``ProductReport`` values, so rendering never
    depends on which binding produced the wiring. The caller owns the
    wiring and closes it when it holds a releasable session.

    Raises:
        LookupError: If a product or one of its link targets is not readable.
        ValueError: If a bound field is missing or has an unexpected type.
    """
    reports: list[ProductReport] = []
    for row in wiring.read_products().rows:
        owner = f"product {row.key!r}"
        warehouse = wiring.warehouse_of(row)
        supplier = wiring.supplier_of(row)
        reports.append(
            ProductReport(
                id=row.key,
                name=_required_text(row.values, "name", owner),
                on_hand=_required_int(row.values, "on_hand", owner),
                target_stock=_required_int(row.values, "target_stock", owner),
                warehouse=RelatedReport(
                    id=warehouse.key,
                    name=_required_text(warehouse.values, "name", "warehouse"),
                ),
                supplier=RelatedReport(
                    id=supplier.key,
                    name=_required_text(supplier.values, "name", "supplier"),
                ),
            )
        )
    return tuple(reports)


def read_purchase_order(database: Path, order_id: str) -> PurchaseOrderReport:
    """Read back the one committed purchase order with ``order_id``.

    A fresh reader is bound over ``database`` for this call; the order is
    fetched by identity through the typed purchase-order binding and its
    product, warehouse and supplier links are traversed through the bound
    link graph, so the report carries the stored business fields with the
    traversed link targets rather than any action result.

    Raises:
        BindingRefused: If ``database`` does not carry the bound schema.
        LookupError: If no readable purchase order has ``order_id``, or one
            of its link targets is not readable.
        ValueError: If a bound field is missing or has an unexpected type.
    """
    wiring = bind_purchase_order(Path(database))
    row = wiring.read_order(order_id)
    owner = f"purchase order {row.key!r}"
    product = wiring.product_of(row)
    warehouse = wiring.warehouse_of(row)
    supplier = wiring.supplier_of(row)
    return PurchaseOrderReport(
        id=row.key,
        quantity=_required_int(row.values, "quantity", owner),
        request_key=_required_text(row.values, "request_key", owner),
        product=RelatedReport(
            id=product.key,
            name=_required_text(product.values, "name", "product"),
        ),
        warehouse=RelatedReport(
            id=warehouse.key,
            name=_required_text(warehouse.values, "name", "warehouse"),
        ),
        supplier=RelatedReport(
            id=supplier.key,
            name=_required_text(supplier.values, "name", "supplier"),
        ),
    )


def render_report(products: Sequence[ProductReport]) -> str:
    """Render the read result as one JSON object."""
    return json.dumps({"products": [asdict(product) for product in products]}, indent=2)


def render_purchase_order(order: PurchaseOrderReport) -> str:
    """Render one read-back purchase order as one JSON object."""
    return json.dumps(asdict(order), indent=2)


def run_read(database: Path) -> int:
    """Run the ``read`` command over one existing database file.

    Returns 0 on success, 2 when the file is missing or is not a regular
    file, and 1 when the binding refuses the file or a product link cannot
    be traversed. Other engine errors are deliberately not caught.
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
        products = read_inventory(target)
    except BindingRefused as exc:
        print(f"error: binding refused for {target}: {exc}", file=sys.stderr)
        return 1
    except LookupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(render_report(products))
    return 0


def run_read_wiring(wiring: FixtureWiring | PostgresReadWiring) -> int:
    """Run the ``read`` rendering over already-assembled wiring.

    Same JSON renderer and failure exits as ``run_read``; the caller owns
    the wiring and closes it when it holds a releasable session.
    """
    try:
        products = read_inventory_from_wiring(wiring)
    except BindingRefused as exc:
        print(f"error: binding refused: {exc}", file=sys.stderr)
        return 1
    except LookupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(render_report(products))
    return 0


def run_read_order(database: Path, order_id: str) -> int:
    """Run the ``read-order`` command over one existing database file.

    Returns 0 on success, 2 when the file is missing or is not a regular
    file, and 1 when the binding refuses the file or the purchase order
    cannot be read back. Other engine errors are deliberately not caught.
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
        order = read_purchase_order(target, order_id)
    except BindingRefused as exc:
        print(f"error: binding refused for {target}: {exc}", file=sys.stderr)
        return 1
    except (LookupError, ValueError) as exc:
        print(
            f"error: purchase order {order_id!r} could not be read from {target}: {exc}",
            file=sys.stderr,
        )
        return 1
    print(render_purchase_order(order))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m examples.replenishment read",
        description="Read typed products and traverse their warehouse and supplier links.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="path of the existing replenishment database file to read",
    )
    args = parser.parse_args(argv)
    return run_read(args.db)


__all__ = [
    "ProductReport",
    "PurchaseOrderReport",
    "RelatedReport",
    "main",
    "read_inventory",
    "read_inventory_from_wiring",
    "read_purchase_order",
    "render_purchase_order",
    "render_report",
    "run_read",
    "run_read_order",
    "run_read_wiring",
]

if __name__ == "__main__":
    raise SystemExit(main())
