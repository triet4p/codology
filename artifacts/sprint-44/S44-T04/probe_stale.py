"""Probe: mutate stock/links between decide-read and order guard-read.

The wrapper around ``runtime.decide_database`` applies the mutation after
the real decision read returns and before ``place_order`` reads its guarded
references -- the exact inter-task window. Expectations are the fixed
behavior: the committed order must reflect guard-time values, or the
attempt must be refused with no purchase-order row.
"""

from __future__ import annotations

import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from examples.replenishment import runtime  # noqa: E402
from examples.replenishment.fixture import create_fixture_database  # noqa: E402
from examples.replenishment.read import read_purchase_order  # noqa: E402

ROOT = Path(__file__).resolve().parent / "logs" / "probe-db"
_real_decide = runtime.decide_database
_mutation: str | None = None


def _patched_decide(database: Path):  # type: ignore[no-untyped-def]
    proposals = _real_decide(database)
    if _mutation is not None:
        with closing(sqlite3.connect(database)) as connection:
            connection.executescript(_mutation)
            connection.commit()
    return proposals


def _fresh(name: str) -> Path:
    ROOT.mkdir(parents=True, exist_ok=True)
    target = ROOT / f"{name}.sqlite"
    target.unlink(missing_ok=True)
    return create_fixture_database(target)


def _po_rows(database: Path) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as connection:
        return connection.execute(
            "SELECT id, product_id, warehouse_id, supplier_id, quantity, request_key "
            "FROM purchase_orders ORDER BY id"
        ).fetchall()


def _ledger_rows(database: Path) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as connection:
        return connection.execute(
            "SELECT tenant, principal, action, request_key, status "
            "FROM request_ledger ORDER BY request_key"
        ).fetchall()


def _run(name: str, mutation: str | None, *, expect_qty: int | None, expect_warehouse: str) -> bool:
    global _mutation
    database = _fresh(name)
    _mutation = mutation
    runtime.decide_database = _patched_decide  # type: ignore[misc]
    ok = False
    try:
        report = runtime.place_order(database, f"key-{name}")
    except runtime.OrderRefused as exc:
        rows = _po_rows(database)
        ok = expect_qty is None and rows == []
        print(
            f"{name}: REFUSED code={exc.code} detail={exc} po_rows={rows} "
            f"ledger={_ledger_rows(database)} expect_qty={expect_qty} -> {'OK' if ok else 'FAIL'}"
        )
        return ok
    except Exception as exc:  # noqa: BLE001 - probe reports any outcome
        print(f"{name}: ERROR {type(exc).__name__}: {exc} -> FAIL")
        return False
    finally:
        _mutation = None
        runtime.decide_database = _real_decide  # type: ignore[misc]
    rows = _po_rows(database)
    order = read_purchase_order(database, report.order_id)
    ok = (
        expect_qty is not None
        and report.quantity == expect_qty
        and order.quantity == expect_qty
        and order.warehouse.id == expect_warehouse
        and len(rows) == 1
    )
    print(
        f"{name}: COMMITTED order={report.order_id} report_qty={report.quantity} "
        f"stored_qty={order.quantity} warehouse={order.warehouse.id} "
        f"expect_qty={expect_qty} expect_warehouse={expect_warehouse} "
        f"ledger={_ledger_rows(database)} -> {'OK' if ok else 'FAIL'}"
    )
    return ok


def _replay() -> bool:
    database = _fresh("replay")
    first = runtime.place_order(database, "key-replay")
    second = runtime.place_order(database, "key-replay")
    rows = _po_rows(database)
    ledger = _ledger_rows(database)
    ok = first.order_id == second.order_id and len(rows) == 1 and len(ledger) == 1
    print(
        f"replay: first={first.order_id} second={second.order_id} po_rows={rows} "
        f"ledger={ledger} -> {'OK' if ok else 'FAIL'}"
    )
    return ok


def _run_post_guard_bumped() -> bool:
    """Version-bumped change after the guarded read: engine must refuse."""
    database = _fresh("post-guard-bumped")
    real_read_row = runtime.OrderContext.read_row
    fired = False

    def patched(self, definition, target_type, key):  # type: ignore[no-untyped-def]
        nonlocal fired
        row = real_read_row(self, definition, target_type, key)
        if not fired and definition == runtime.PRODUCT:
            fired = True
            with closing(sqlite3.connect(database)) as connection:
                connection.execute(
                    "UPDATE products SET on_hand = 9, version = version + 1 "
                    "WHERE id = 'product-1'"
                )
                connection.commit()
        return row

    runtime.OrderContext.read_row = patched  # type: ignore[method-assign]
    try:
        report = runtime.place_order(database, "key-post-guard-bumped")
    except runtime.OrderRefused as exc:
        rows = _po_rows(database)
        ok = fired and rows == []
        print(
            f"post-guard-bumped: REFUSED code={exc.code} detail={exc} po_rows={rows} "
            f"ledger={_ledger_rows(database)} -> {'OK' if ok else 'FAIL'}"
        )
        return ok
    except Exception as exc:  # noqa: BLE001 - probe reports any outcome
        print(f"post-guard-bumped: ERROR {type(exc).__name__}: {exc} -> FAIL")
        return False
    finally:
        runtime.OrderContext.read_row = real_read_row  # type: ignore[method-assign]
    print(
        f"post-guard-bumped: COMMITTED qty={report.quantity} po_rows={_po_rows(database)} -> FAIL"
    )
    return False


def main() -> int:
    results = [
        # on_hand 3 -> 8 (version bumped): stale 7, guard-time 2.
        _run(
            "qty-down-bumped",
            "UPDATE products SET on_hand = 8, version = version + 1 WHERE id = 'product-1';",
            expect_qty=2,
            expect_warehouse="warehouse-1",
        ),
        # on_hand 3 -> 10 (version bumped): stale 7, guard-time 0 -> refuse.
        _run(
            "qty-zero-bumped",
            "UPDATE products SET on_hand = 10, version = version + 1 WHERE id = 'product-1';",
            expect_qty=None,
            expect_warehouse="warehouse-1",
        ),
        # on_hand 3 -> 0 WITHOUT version bump: stale 7, guard-time 10.
        _run(
            "qty-up-unbumped",
            "UPDATE products SET on_hand = 0 WHERE id = 'product-1';",
            expect_qty=10,
            expect_warehouse="warehouse-1",
        ),
        # warehouse link moved (version bumped): stale warehouse-1, guard-time warehouse-2.
        _run(
            "warehouse-moved",
            "INSERT INTO warehouses (id, tenant, scope, name, version) "
            "VALUES ('warehouse-2', 'lab', 'lab', 'East Warehouse', 1);"
            "UPDATE products SET warehouse_id = 'warehouse-2', version = version + 1 "
            "WHERE id = 'product-1';",
            expect_qty=7,
            expect_warehouse="warehouse-2",
        ),
        _run_post_guard_bumped(),
        _replay(),
    ]
    print("ALL OK" if all(results) else "SOME FAILED")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
