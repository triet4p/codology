"""End-to-end evidence for selecting the PostgreSQL read profile via the P0 CLI.

Reproduction (secret-free): set env REPL_LAB_PG_URL to the lab owner's direct
connection URL (never commit or print it), then run through the SOCKS
forwarder in this directory when the workstation lacks IPv6:

    uv run --locked --extra postgres python \
        artifacts/sprint-45/S45-T04/run_via_socks.py

What this proves, without creating any order:

1. An independent observer connection (role ``repl_observer``, raw SQL, no
   adapter code) snapshots vectors V0/V1/V2 and table counts BEFORE and
   AFTER every run below.
2. The common CLI ``read --profile postgres-lab`` / ``decide --profile
   postgres-lab`` (spawned as real subprocesses under the same interpreter)
   returns exactly the observer's V0 rows and the contract quantities.
3. The same shared read/decide wiring over counterpart scopes V1 (one input
   changed) and V2 (one Link target changed) matches the observer there too.
4. A fresh SQLite fixture through ``read/decide --db`` matches the same
   oracle, and its JSON equals the PostgreSQL JSON field for field.
5. Unknown profile, conflicting selectors and a missing connection env all
   refuse with no stdout JSON and no fallback; the observer confirms zero
   purchase orders and ledger rows after read/decide on both backends.

All output is redacted: no host, password, or URL is printed.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlparse, urlunparse

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import psycopg  # noqa: E402
from psycopg import sql  # noqa: E402

from examples.replenishment.decision import decide_wiring  # noqa: E402
from examples.replenishment.fixture import create_fixture_database  # noqa: E402
from examples.replenishment.read import read_inventory_from_wiring  # noqa: E402
from examples.replenishment.read_profile import bind_read_profile  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA = "repl_lab"
OBSERVER_ROLE = "repl_observer"
READER_ROLE = "repl_reader"
WRITER_ROLE = "repl_writer"
VECTORS = (("lab", "lab"), ("lab-cp1", "lab-cp1"), ("lab-cp2", "lab-cp2"))
JOIN_SQL = (
    f"SELECT p.id, p.name, p.on_hand, p.target_stock, p.warehouse_id, p.supplier_id,"
    f" w.name, s.name FROM {SCHEMA}.products p"
    f" JOIN {SCHEMA}.warehouses w ON w.tenant = p.tenant AND w.scope = p.scope AND w.id = p.warehouse_id"
    f" JOIN {SCHEMA}.suppliers s ON s.tenant = p.tenant AND s.scope = p.scope AND s.id = p.supplier_id"
    " WHERE p.tenant = %s AND p.scope = %s ORDER BY p.id"
)


def check(cond: bool, label: str) -> None:
    print(f"{'PASS' if cond else 'FAIL'} {label}", flush=True)
    if not cond:
        raise SystemExit(f"assertion failed: {label}")


def rel(t0: float) -> str:
    return f"t+{time.monotonic() - t0:.2f}s"


def role_url(owner_url: str, role: str, password: str) -> str:
    p = urlparse(owner_url)
    host = p.hostname or ""
    port = f":{p.port}" if p.port else ""
    netloc = f"{quote(role, safe='')}:{quote(password, safe='')}@{host}{port}"
    return urlunparse(p._replace(netloc=netloc))


def observer_snapshot(obs: psycopg.Connection, tenant: str, scope: str) -> dict[str, tuple]:
    rows = obs.execute(JOIN_SQL, (tenant, scope)).fetchall()
    return {str(r[0]): tuple(r) for r in rows}


def observer_counts(obs: psycopg.Connection) -> tuple[int, int, int]:
    orders = obs.execute(f"SELECT COUNT(*) FROM {SCHEMA}.purchase_orders").fetchone()[0]
    ledger = obs.execute(f"SELECT COUNT(*) FROM {SCHEMA}.request_ledger").fetchone()[0]
    products = obs.execute(f"SELECT COUNT(*) FROM {SCHEMA}.products").fetchone()[0]
    return int(orders), int(ledger), int(products)


def expected_products(snap: dict[str, tuple]) -> list[dict[str, object]]:
    return [
        {
            "id": r[0],
            "name": r[1],
            "on_hand": r[2],
            "target_stock": r[3],
            "warehouse": {"id": r[4], "name": r[6]},
            "supplier": {"id": r[5], "name": r[7]},
        }
        for r in (snap[key] for key in sorted(snap))
    ]


def expected_proposals(snap: dict[str, tuple]) -> list[dict[str, object]]:
    proposals: list[dict[str, object]] = []
    for r in (snap[key] for key in sorted(snap)):
        quantity = max(0, int(r[3]) - int(r[2]))
        proposals.append(
            {
                "product": {"id": r[0], "name": r[1]},
                "warehouse": {"id": r[4], "name": r[6]},
                "supplier": {"id": r[5], "name": r[7]},
                "on_hand": r[2],
                "target_stock": r[3],
                "quantity": quantity,
                "reason": "thiếu hàng" if quantity > 0 else "đã đủ",
            }
        )
    return proposals


def run_cli(*arguments: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "examples.replenishment", *arguments],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )


def sqlite_observer_counts(database: Path) -> tuple[int, int]:
    conn = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        orders = conn.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0]
        ledger = conn.execute("SELECT COUNT(*) FROM request_ledger").fetchone()[0]
        return int(orders), int(ledger)
    finally:
        conn.close()


def main() -> int:
    owner_url = os.environ.get("REPL_LAB_PG_URL")
    if not owner_url:
        print("FAIL env REPL_LAB_PG_URL is not set")
        return 2
    t0 = time.monotonic()

    # Owner resets role passwords in-process (setup does not persist them);
    # values are generated here and never printed or written anywhere.
    passwords = {
        r: secrets.token_urlsafe(24) for r in (READER_ROLE, WRITER_ROLE, OBSERVER_ROLE)
    }
    with psycopg.connect(owner_url) as owner:
        for role, pw in passwords.items():
            owner.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(pw))
            )
        owner.commit()
    print(f"[{rel(t0)}] owner reset lab role passwords in-process (values not printed)")
    observer_dsn = role_url(owner_url, OBSERVER_ROLE, passwords[OBSERVER_ROLE])

    with psycopg.connect(observer_dsn) as obs:
        who = obs.execute("SELECT current_user::text").fetchone()[0]
        check(who == OBSERVER_ROLE, "observer connection principal is repl_observer (separate raw SQL)")

        expected: dict[tuple[str, str], dict[str, tuple]] = {}
        print(f"[{rel(t0)}] observer snapshot BEFORE")
        for tenant, scope in VECTORS:
            snap = observer_snapshot(obs, tenant, scope)
            expected[(tenant, scope)] = snap
            check(len(snap) == 2, f"observer {tenant}/{scope}: exactly 2 products")
        orders, ledger, total = observer_counts(obs)
        check((orders, ledger) == (0, 0), "observer counts before: 0 purchase_orders, 0 request_ledger")
        check(total == 8, "observer counts before: 8 product rows in lab")

        # --- CLI through the common entry, profile selection (V0). ---
        print(f"[{rel(t0)}] CLI read/decide --profile postgres-lab (subprocesses)")
        completed = run_cli("read", "--profile", "postgres-lab")
        check(completed.returncode == 0, f"CLI read --profile postgres-lab exit 0 (got {completed.returncode})")
        check(completed.stderr == "", "CLI read --profile: stderr empty")
        pg_products = json.loads(completed.stdout)["products"]
        check(
            pg_products == expected_products(expected[("lab", "lab")]),
            "CLI read --profile V0: products exactly match observer PG (ids, names, inputs, Links)",
        )
        completed = run_cli("decide", "--profile", "postgres-lab")
        check(completed.returncode == 0, f"CLI decide --profile postgres-lab exit 0 (got {completed.returncode})")
        pg_proposals = json.loads(completed.stdout)["proposals"]
        check(
            pg_proposals == expected_proposals(expected[("lab", "lab")]),
            "CLI decide --profile V0: proposals exactly match observer+contract (7 thiếu hàng / 0 đã đủ)",
        )

        # --- Fail-closed selector behaviour; no fallback, no stdout JSON. ---
        print(f"[{rel(t0)}] CLI selector refusals")
        completed = run_cli("read", "--profile", "no-such-profile")
        check(
            completed.returncode == 2 and completed.stdout == "",
            "CLI read --profile <unknown>: exit 2, stdout empty (no fallback)",
        )
        completed = run_cli("decide", "--db", "some-file.sqlite", "--profile", "postgres-lab")
        check(
            completed.returncode == 2 and completed.stdout == "",
            "CLI decide --db + --profile together: exit 2, stdout empty",
        )
        env_no_url = {k: v for k, v in os.environ.items() if k != "REPL_LAB_PG_URL"}
        completed = run_cli("read", "--profile", "postgres-lab", env=env_no_url)
        check(
            completed.returncode == 1
            and completed.stdout == ""
            and "REPL_LAB_PG_URL" in completed.stderr,
            "CLI read --profile without env: exit 1 naming the missing env, no fallback",
        )
        completed = run_cli(
            "order", "--db", "some-file.sqlite", "--request-key", "profile-evidence",
            "--profile", "postgres-lab",
        )
        check(
            completed.returncode == 2 and completed.stdout == "",
            "CLI order --profile: exit 2 (write path takes no read profile), stdout empty",
        )

        # --- Counterparts through the same shared wiring (V1, V2). ---
        print(f"[{rel(t0)}] counterpart scopes via bind_read_profile + shared read/decide wiring")
        for tenant, scope, label in (
            ("lab-cp1", "lab-cp1", "V1 input change on_hand 3->5"),
            ("lab-cp2", "lab-cp2", "V2 Link retarget supplier->supplier-2"),
        ):
            wiring = bind_read_profile("postgres-lab", tenant=tenant, scope=scope)
            try:
                products = [
                    {
                        "id": p.id,
                        "name": p.name,
                        "on_hand": p.on_hand,
                        "target_stock": p.target_stock,
                        "warehouse": {"id": p.warehouse.id, "name": p.warehouse.name},
                        "supplier": {"id": p.supplier.id, "name": p.supplier.name},
                    }
                    for p in read_inventory_from_wiring(wiring)
                ]
                check(
                    products == expected_products(expected[(tenant, scope)]),
                    f"{label}: shared-wiring read exactly matches observer {tenant}/{scope}",
                )
                proposals = decide_wiring(wiring)
                got = [
                    {
                        "product": {"id": p.product.id, "name": p.product.name},
                        "warehouse": {"id": p.warehouse.id, "name": p.warehouse.name},
                        "supplier": {"id": p.supplier.id, "name": p.supplier.name},
                        "on_hand": p.on_hand,
                        "target_stock": p.target_stock,
                        "quantity": p.quantity,
                        "reason": p.reason,
                    }
                    for p in proposals
                ]
                check(
                    got == expected_proposals(expected[(tenant, scope)]),
                    f"{label}: shared-wiring decide exactly matches observer+contract {tenant}/{scope}",
                )
            finally:
                wiring.close()
            print(f"[{rel(t0)}] counterpart {tenant}/{scope} done")

        # --- SQLite parallel path against the same oracle. ---
        print(f"[{rel(t0)}] SQLite fixture read/decide --db (independent observer)")
        scratch = REPO_ROOT / ".tmp" / "s45t04-evidence"
        scratch.mkdir(parents=True, exist_ok=True)
        database = scratch / "replenishment.sqlite"
        database.unlink(missing_ok=True)
        create_fixture_database(database)
        check(sqlite_observer_counts(database) == (0, 0), "SQLite observer before: 0 orders, 0 ledger")
        completed = run_cli("read", "--db", str(database))
        check(completed.returncode == 0, "CLI SQLite read --db exit 0")
        sqlite_products = json.loads(completed.stdout)["products"]
        check(
            sqlite_products == pg_products,
            "SQLite read JSON equals PostgreSQL read JSON field-for-field (same oracle)",
        )
        completed = run_cli("decide", "--db", str(database))
        check(completed.returncode == 0, "CLI SQLite decide --db exit 0")
        sqlite_proposals = json.loads(completed.stdout)["proposals"]
        check(
            sqlite_proposals == pg_proposals,
            "SQLite decide JSON equals PostgreSQL decide JSON field-for-field (7/0, same reasons)",
        )
        check(
            sqlite_observer_counts(database) == (0, 0),
            "SQLite observer after read/decide: still 0 orders, 0 ledger (no mutation)",
        )

        # --- Observer after: nothing changed on PostgreSQL. ---
        print(f"[{rel(t0)}] observer snapshot AFTER")
        orders, ledger, total = observer_counts(obs)
        check((orders, ledger) == (0, 0), "observer counts after: 0 purchase_orders, 0 request_ledger")
        check(total == 8, "observer counts after: 8 product rows in lab")
        for tenant, scope in VECTORS:
            snap_after = observer_snapshot(obs, tenant, scope)
            check(
                snap_after == expected[(tenant, scope)],
                f"observer {tenant}/{scope} unchanged after all read/decide runs",
            )

    print(f"[{rel(t0)}] ALL CHECKS PASSED (profile read/decide matches two independent observers; no mutation)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
