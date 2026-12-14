"""Minimal Codology SQLite journey: seed -> bind -> typed read, plus symptoms.

Run from the repository root after ``uv sync``::

    uv run --locked --no-dev python skills/codology-sqlite/scripts/verify_sqlite.py

The script drives the real replenishment fixture/binding/read code and the
real CLI exit codes against one fresh local SQLite file:

1. seed creates exactly one new file (reseeding it is refused, exit 2)
2. binding preflight proves the mapping against that exact file (no write)
3. typed read returns the two seeded products with Links traversed (no write)
4. a missing --db path is refused before reading (exit 2, file not created)
5. a non-SQLite file fails at the binding step (exit 1)
6. a schema-drifted copy is refused as mapping_drift (exit 1)
7. a mistyped stored field passes binding but fails the typed read (exit 1)

No database server, credential, token, or network is used. Without ``--db``
a temporary file under the repository ``.tmp/`` directory is used and
removed; with ``--db <path>`` the seeded database is kept afterwards.
Exits 0 and prints a final ``PASS`` line when every expectation holds.
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))


def fail(message: str) -> None:
    raise SystemExit(f"FAIL: {message}")


def run_cli(args: list[str], module: str = "examples.replenishment") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def expect(
    proc: subprocess.CompletedProcess[str],
    code: int,
    needle: str,
    step: str,
) -> str:
    output = proc.stdout + proc.stderr
    if proc.returncode != code:
        fail(f"{step}: expected exit {code}, got {proc.returncode}:\n{output}")
    if needle not in output:
        fail(f"{step}: expected {needle!r} in output:\n{output}")
    print(f"observed[{step}]: exit {code}, saw {needle!r}")
    return output


def journey(database: Path) -> None:
    from examples.replenishment.binding import bind, check_binding
    from examples.replenishment.read import read_inventory

    # 1. Seed: creates the one new file; a second seed over it is refused.
    proc = run_cli(["--db", str(database)], module="examples.replenishment.fixture")
    expect(proc, 0, "created fixture database", "seed")
    proc = run_cli(["--db", str(database)], module="examples.replenishment.fixture")
    expect(proc, 2, "refusing to overwrite existing database", "reseed-refused")

    # 2. Bind: preflight proves the exact file; assembling wiring reads nothing.
    report = check_binding(database)
    if not report.ok or report.graph is None or report.proof is None:
        fail(f"binding preflight refused:\n{report.diagnostics}")
    wiring = bind(database)
    print("observed[binding]: preflight ok, wiring assembled (no write)")

    # 3. Read: typed products with warehouse/supplier Links traversed.
    products = read_inventory(database)
    got = [
        (
            p.id,
            p.on_hand,
            p.target_stock,
            p.warehouse.id,
            p.warehouse.name,
            p.supplier.id,
            p.supplier.name,
        )
        for p in products
    ]
    want = [
        ("product-1", 3, 10, "warehouse-1", "Central Warehouse", "supplier-1", "Acme Supply Co."),
        ("product-2", 12, 10, "warehouse-1", "Central Warehouse", "supplier-1", "Acme Supply Co."),
    ]
    if got != want:
        fail(f"read: expected {want!r}, got {got!r}")
    print("observed[read]: product-1 3/10 and product-2 12/10 via warehouse-1 + supplier-1")

    # The CLI read over the same file renders the same values and writes nothing.
    proc = run_cli(["read", "--db", str(database)])
    expect(proc, 0, "product-1", "cli-read")

    # 4. Missing file: refused at path selection, and not created by the attempt.
    missing = database.with_name("does-not-exist.sqlite")
    proc = run_cli(["read", "--db", str(missing)])
    expect(proc, 2, "database file does not exist", "missing-file")
    if missing.exists():
        fail("missing-file: the refused read created the file it refused")

    # 5. Non-SQLite file: fails at the binding step, before any read.
    not_sqlite = database.with_name("not-sqlite.txt")
    not_sqlite.write_text("this is not a database\n", encoding="utf-8")
    proc = run_cli(["read", "--db", str(not_sqlite)])
    expect(proc, 1, "could not be checked at the binding step", "non-sqlite")

    # 6. Schema drift: a copy with a bound table dropped is refused as drift.
    drifted = database.with_name("drifted.sqlite")
    shutil.copyfile(database, drifted)
    conn = sqlite3.connect(drifted)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DROP TABLE suppliers")
        conn.commit()
    finally:
        conn.close()
    proc = run_cli(["read", "--db", str(drifted)])
    expect(proc, 1, "mapping_drift", "mapping-drift")

    # 7. Mistyped field: binding passes, the typed read refuses the value.
    bad_field = database.with_name("bad-field.sqlite")
    shutil.copyfile(database, bad_field)
    conn = sqlite3.connect(bad_field)
    try:
        conn.execute("UPDATE products SET on_hand = 'lots' WHERE id = 'product-1'")
        conn.commit()
    finally:
        conn.close()
    proc = run_cli(["read", "--db", str(bad_field)])
    expect(proc, 1, "has no readable 'on_hand' value", "bad-field")

    print("PASS: seed -> bind -> read held; misconfiguration symptoms recognised")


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
        scratch = REPO_ROOT / ".tmp" / "codology-sqlite"
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="verify-", dir=scratch) as tmp:
            journey(Path(tmp) / "replenishment.sqlite")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
