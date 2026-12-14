"""Run the replenishment read -> decide -> preview -> invoke journey.

The script drives the real examples.replenishment commands as subprocesses
against one fresh SQLite fixture file, asserting the observable outcome and
the side-effect boundary at each step:

1. fixture creation (the only setup write; an existing file is refused)
2. binding preflight (no write)
3. typed read with Link traversal (no write)
4. Function decision proposals 7 / 0 (no write)
5. preview of the planned order (no write, request key not consumed)
6. invoke with that key (exactly one order row + one ledger row)
7. readback of the committed order (no write)
8. replay with the same key and intent (stored result, no second write)

Run from the repository root after ``uv sync``::

    uv run --locked --no-dev python skills/codology-workflows/scripts/run_replenishment_journey.py

Pass ``--db <path>`` to keep the database afterwards; the path must not
already exist. Without it, a temporary file is used and removed.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
REQUEST_KEY = "workflow-skill-order-1"


def fail(message: str) -> None:
    raise SystemExit(f"FAIL: {message}")


def run_module(args: list[str], module: str = "examples.replenishment") -> str:
    """Run one examples.replenishment command; return its stdout."""
    proc = subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        fail(f"command {args} exited {proc.returncode}:\n{proc.stdout}{proc.stderr}")
    return proc.stdout


def counts(database: Path) -> tuple[int, int]:
    """Read (purchase_orders, request_ledger) counts without writing."""
    conn = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        orders = conn.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0]
        ledger = conn.execute("SELECT COUNT(*) FROM request_ledger").fetchone()[0]
    finally:
        conn.close()
    return int(orders), int(ledger)


def expect_counts(database: Path, want_orders: int, want_ledger: int, step: str) -> None:
    got = counts(database)
    if got != (want_orders, want_ledger):
        fail(f"{step}: expected orders/ledger {want_orders}/{want_ledger}, got {got}")
    print(f"observed[{step}]: purchase_orders={got[0]} request_ledger={got[1]}")


def need(text: str, needle: str, step: str) -> None:
    # The example renders JSON or YAML-ish text depending on capture; compare
    # quote-insensitively so either rendering proves the same values.
    if needle not in text and needle not in text.replace('"', ""):
        fail(f"{step}: expected {needle!r} in output:\n{text}")


def journey(database: Path) -> None:
    print(f"observed[setup]: fresh database at {database}")

    # 1. Fixture: creates the one new file; refuses to seed over existing files.
    out = run_module(["--db", str(database)], module="examples.replenishment.fixture")
    need(out, "created fixture database", "fixture")

    # 2. Binding preflight: proves the schema claim, writes nothing.
    sys.path.insert(0, str(REPO_ROOT))
    from examples.replenishment.binding import check_binding  # noqa: E402

    report = check_binding(database)
    if not report.ok:
        fail(f"binding preflight refused:\n{report}")
    print("observed[binding]: preflight ok (no write)")

    # 3. Read: typed products with warehouse/supplier Links traversed.
    out = run_module(["read", "--db", str(database)])
    for needle in (
        "product-1",
        "on_hand: 3",
        "target_stock: 10",
        "warehouse-1",
        "supplier-1",
        "product-2",
        "on_hand: 12",
    ):
        need(out, needle, "read")
    print("observed[read]: product-1/product-2 with warehouse-1 + supplier-1 links")

    # 4. Decide: Function proposals only; nothing is written.
    out = run_module(["decide", "--db", str(database)])
    need(out, "quantity: 7", "decide")
    need(out, "quantity: 0", "decide")
    expect_counts(database, 0, 0, "decide")

    # 5. Preview: planned create, committed false, key not consumed.
    out = run_module(["preview", "--db", str(database), "--request-key", REQUEST_KEY])
    for needle in ("would_create", "committed: false", "quantity: 7", REQUEST_KEY):
        need(out, needle, "preview")
    expect_counts(database, 0, 0, "preview")

    # 6. Invoke: exactly the previewed order, once.
    out = run_module(["order", "--db", str(database), "--request-key", REQUEST_KEY])
    match = re.search(r'"?id"?\s*:\s*"?([0-9a-f]{16,})"?', out)
    order_id = match.group(1) if match else ""
    if not order_id:
        fail(f"order: no id in output:\n{out}")
    need(out, "quantity: 7", "order")
    expect_counts(database, 1, 1, "order")
    print(f"observed[order]: committed order id={order_id} quantity=7")

    # 7. Readback: a fresh read shows the committed order.
    out = run_module(["read-order", "--db", str(database), "--order-id", order_id])
    need(out, order_id, "read-order")
    need(out, "quantity: 7", "read-order")
    print("observed[read-order]: committed order read back by id")

    # 8. Replay: same key + same intent returns the stored result, writes nothing.
    out = run_module(["order", "--db", str(database), "--request-key", REQUEST_KEY])
    need(out, "replay", "replay")
    need(out, order_id, "replay")
    expect_counts(database, 1, 1, "replay")

    print("PASS: read -> decide -> preview -> invoke -> readback -> replay, boundaries held")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="path for the fresh fixture database (must not already exist)",
    )
    args = parser.parse_args()

    if args.db is not None:
        database = args.db if args.db.is_absolute() else REPO_ROOT / args.db
        if database.exists():
            fail(f"{database} already exists; refusing to seed over an existing file")
        database.parent.mkdir(parents=True, exist_ok=True)
        journey(database)
    else:
        with tempfile.TemporaryDirectory(prefix="codology-workflows-") as tmp:
            journey(Path(tmp) / "replenishment.sqlite")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
