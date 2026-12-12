"""Lab fixture seed and independent observer for the replenishment vector.

Seeds one Unity Catalog lab schema through a SQL warehouse using the
Databricks CLI Statement Execution API, outside any binding/adapter, then
verifies the seeded rows with hand-written read-only observer SQL.

Reproduction (secret-free; authentication stays in the CLI profile's
secure storage and is never read or printed here):

    python artifacts/sprint-46/fixture/seed_lab.py
    python artifacts/sprint-46/fixture/seed_lab.py --observe-only

``--observe-only`` runs only SELECT statements in a fresh process, so the
same lab can be re-read without any write path.

Physical schema notes (the candidate this lab pins for a future binding):

- Three-part Unity Catalog names: ``<catalog>.<schema>.<table>``.
- Managed Delta tables (``USING DELTA``).
- Logical TEXT is stored as STRING, logical INTEGER as BIGINT.
- No PRIMARY KEY, FOREIGN KEY, UNIQUE or CHECK constraint is declared:
  the warehouse does not enforce them, so uniqueness and one-to-one Link
  cardinality are proven by observer counting queries instead of being
  assumed from a schema declaration.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time

CLI_PROFILE = "codology-lab"
WAREHOUSE_ID = "0ece8c3a3b000035"
CATALOG = "codology_lab"
SCHEMA = "repl_lab_fixture"
FULL_SCHEMA = f"{CATALOG}.{SCHEMA}"
TABLES = ("warehouses", "suppliers", "products", "purchase_orders", "request_ledger")

DDL_STATEMENTS = [
    f"DROP SCHEMA IF EXISTS {FULL_SCHEMA} CASCADE",
    f"CREATE SCHEMA {FULL_SCHEMA} COMMENT 'Replenishment lab fixture, seeded outside any binding'",
    f"""CREATE TABLE {FULL_SCHEMA}.warehouses (
        id STRING NOT NULL,
        tenant STRING NOT NULL,
        scope STRING NOT NULL,
        name STRING NOT NULL,
        version BIGINT NOT NULL
    ) USING DELTA""",
    f"""CREATE TABLE {FULL_SCHEMA}.suppliers (
        id STRING NOT NULL,
        tenant STRING NOT NULL,
        scope STRING NOT NULL,
        name STRING NOT NULL,
        version BIGINT NOT NULL
    ) USING DELTA""",
    f"""CREATE TABLE {FULL_SCHEMA}.products (
        id STRING NOT NULL,
        tenant STRING NOT NULL,
        scope STRING NOT NULL,
        name STRING NOT NULL,
        warehouse_id STRING NOT NULL,
        supplier_id STRING NOT NULL,
        on_hand BIGINT NOT NULL,
        target_stock BIGINT NOT NULL,
        version BIGINT NOT NULL
    ) USING DELTA""",
    f"""CREATE TABLE {FULL_SCHEMA}.purchase_orders (
        id STRING NOT NULL,
        tenant STRING NOT NULL,
        scope STRING NOT NULL,
        product_id STRING NOT NULL,
        warehouse_id STRING NOT NULL,
        supplier_id STRING NOT NULL,
        quantity BIGINT NOT NULL,
        request_key STRING NOT NULL,
        version BIGINT NOT NULL
    ) USING DELTA""",
    f"""CREATE TABLE {FULL_SCHEMA}.request_ledger (
        tenant STRING NOT NULL,
        principal STRING NOT NULL,
        action STRING NOT NULL,
        request_key STRING NOT NULL,
        intent_fingerprint STRING NOT NULL,
        execution_id STRING NOT NULL,
        action_version STRING NOT NULL,
        status STRING NOT NULL,
        payload STRING NOT NULL
    ) USING DELTA""",
]

# One fixture, three tenant/scope pairs:
# - lab/lab:      the base vector (product-1 3/10, product-2 12/10)
# - lab-cp1:      only product-1.on_hand changed 3 -> 5
# - lab-cp2:      only product-1.supplier_id retargeted to supplier-2
# Plus two out-of-scope rows (other tenant, other scope) that a scoped
# reader of any pair above must never see as part of its vector.
SEED_STATEMENTS = [
    f"""INSERT INTO {FULL_SCHEMA}.warehouses (id, tenant, scope, name, version) VALUES
        ('warehouse-1', 'lab', 'lab', 'Central Warehouse', 1),
        ('warehouse-1', 'lab-cp1', 'lab-cp1', 'Central Warehouse', 1),
        ('warehouse-1', 'lab-cp2', 'lab-cp2', 'Central Warehouse', 1),
        ('warehouse-1', 'other', 'lab', 'Other Tenant Warehouse', 1),
        ('warehouse-scope-other', 'lab', 'other', 'Other Scope Warehouse', 1)""",
    f"""INSERT INTO {FULL_SCHEMA}.suppliers (id, tenant, scope, name, version) VALUES
        ('supplier-1', 'lab', 'lab', 'Acme Supply Co.', 1),
        ('supplier-1', 'lab-cp1', 'lab-cp1', 'Acme Supply Co.', 1),
        ('supplier-1', 'lab-cp2', 'lab-cp2', 'Acme Supply Co.', 1),
        ('supplier-2', 'lab-cp2', 'lab-cp2', 'Second Supply Co.', 1),
        ('supplier-1', 'other', 'lab', 'Other Tenant Supplier', 1),
        ('supplier-scope-other', 'lab', 'other', 'Other Scope Supplier', 1)""",
    f"""INSERT INTO {FULL_SCHEMA}.products
        (id, tenant, scope, name, warehouse_id, supplier_id, on_hand, target_stock, version)
        VALUES
        ('product-1', 'lab', 'lab', 'Sample Widget', 'warehouse-1', 'supplier-1', 3, 10, 1),
        ('product-2', 'lab', 'lab', 'Sample Gadget', 'warehouse-1', 'supplier-1', 12, 10, 1),
        ('product-1', 'lab-cp1', 'lab-cp1', 'Sample Widget', 'warehouse-1', 'supplier-1', 5, 10, 1),
        ('product-2', 'lab-cp1', 'lab-cp1', 'Sample Gadget', 'warehouse-1', 'supplier-1', 12, 10, 1),
        ('product-1', 'lab-cp2', 'lab-cp2', 'Sample Widget', 'warehouse-1', 'supplier-2', 3, 10, 1),
        ('product-2', 'lab-cp2', 'lab-cp2', 'Sample Gadget', 'warehouse-1', 'supplier-1', 12, 10, 1),
        ('product-1', 'other', 'lab', 'Out Of Scope Widget', 'warehouse-1', 'supplier-1', 99, 10, 1),
        ('product-scope-other', 'lab', 'other', 'Out Of Scope Widget',
         'warehouse-scope-other', 'supplier-scope-other', 88, 10, 1)""",
]

# Expected joined rows per in-scope tenant:
# (tenant, scope, id, name, on_hand, target_stock, warehouse_id, warehouse_name,
#  supplier_id, supplier_name, expected_quantity)
EXPECTED_JOINED = [
    ("lab", "lab", "product-1", "Sample Widget", 3, 10,
     "warehouse-1", "Central Warehouse", "supplier-1", "Acme Supply Co.", 7),
    ("lab", "lab", "product-2", "Sample Gadget", 12, 10,
     "warehouse-1", "Central Warehouse", "supplier-1", "Acme Supply Co.", 0),
    ("lab-cp1", "lab-cp1", "product-1", "Sample Widget", 5, 10,
     "warehouse-1", "Central Warehouse", "supplier-1", "Acme Supply Co.", 5),
    ("lab-cp1", "lab-cp1", "product-2", "Sample Gadget", 12, 10,
     "warehouse-1", "Central Warehouse", "supplier-1", "Acme Supply Co.", 0),
    ("lab-cp2", "lab-cp2", "product-1", "Sample Widget", 3, 10,
     "warehouse-1", "Central Warehouse", "supplier-2", "Second Supply Co.", 7),
    ("lab-cp2", "lab-cp2", "product-2", "Sample Gadget", 12, 10,
     "warehouse-1", "Central Warehouse", "supplier-1", "Acme Supply Co.", 0),
]

EXPECTED_COLUMNS = {
    "warehouses": ["id", "tenant", "scope", "name", "version"],
    "suppliers": ["id", "tenant", "scope", "name", "version"],
    "products": ["id", "tenant", "scope", "name", "warehouse_id", "supplier_id",
                 "on_hand", "target_stock", "version"],
    "purchase_orders": ["id", "tenant", "scope", "product_id", "warehouse_id",
                        "supplier_id", "quantity", "request_key", "version"],
    "request_ledger": ["tenant", "principal", "action", "request_key",
                       "intent_fingerprint", "execution_id", "action_version",
                       "status", "payload"],
}
EXPECTED_TYPES = {
    "id": "string", "tenant": "string", "scope": "string", "name": "string",
    "warehouse_id": "string", "supplier_id": "string", "product_id": "string",
    "request_key": "string", "principal": "string", "action": "string",
    "intent_fingerprint": "string", "execution_id": "string",
    "action_version": "string", "status": "string", "payload": "string",
    # Declared as BIGINT in DDL; information_schema reports the Spark type
    # name LONG for the same type.
    "version": "long", "on_hand": "long", "target_stock": "long",
    "quantity": "long",
}


def check(cond: bool, label: str) -> None:
    print(f"{'PASS' if cond else 'FAIL'} {label}", flush=True)
    if not cond:
        raise SystemExit(f"assertion failed: {label}")


def run_statement(cli: str, statement: str, *, catalog: str | None = None) -> list[dict]:
    """Execute one statement through a fresh CLI process; return result rows."""
    payload: dict = {
        "warehouse_id": WAREHOUSE_ID,
        "statement": statement,
        "wait_timeout": "50s",
        "disposition": "INLINE",
        "format": "JSON_ARRAY",
    }
    if catalog:
        payload["catalog"] = catalog
    proc = subprocess.run(
        [cli, "api", "post", "/api/2.0/sql/statements",
         "--profile", CLI_PROFILE, "-o", "json", "--json", json.dumps(payload)],
        capture_output=True, text=True, timeout=300, check=False,
    )
    if proc.returncode != 0:
        raise SystemExit(
            f"statement failed (exit {proc.returncode}): {statement[:120]}\n{proc.stderr[:2000]}"
        )
    try:
        body = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"unparsable CLI output for statement: {statement[:120]}") from exc
    state = (body.get("status") or {}).get("state")
    if state != "SUCCEEDED":
        raise SystemExit(f"statement {state}: {statement[:120]}\n{json.dumps(body)[:2000]}")
    columns = [c["name"] for c in (body.get("manifest") or {}).get("schema", {}).get("columns", [])]
    raw_rows = (body.get("result") or {}).get("data_array") or []
    rows = []
    for raw in raw_rows:
        if isinstance(raw, dict):
            rows.append(raw)
        else:
            rows.append(dict(zip(columns, raw)))
    print(f"  statement_id={body.get('statement_id')} rows={len(rows)}", flush=True)
    return rows


def observe(cli: str, t0: float) -> None:
    """Independent read-only observer: hand-written SELECT SQL only."""
    def rel() -> str:
        return f"t+{time.monotonic() - t0:.1f}s"

    print(f"[{rel()}] observer pass (SELECT only, no adapter code)", flush=True)

    rows = run_statement(cli, "SELECT current_user() AS caller")
    print(f"[{rel()}] observer caller={rows[0]['caller'] if rows else None!r}")
    check(len(rows) == 1 and bool(rows[0]["caller"]), "observer identity readable")

    rows = run_statement(
        cli,
        f"""SELECT table_name, table_type, data_source_format
            FROM {CATALOG}.information_schema.tables
            WHERE table_catalog = '{CATALOG}' AND table_schema = '{SCHEMA}'
            ORDER BY table_name""",
    )
    print(f"[{rel()}] observer tables={rows}")
    check([r["table_name"] for r in rows] == sorted(TABLES), "exactly the five lab tables exist")
    check(all(r["table_type"] == "MANAGED" for r in rows), "all tables are MANAGED")
    check(all((r["data_source_format"] or "").upper() == "DELTA" for r in rows),
          "all tables are DELTA")

    rows = run_statement(
        cli,
        f"""SELECT table_name, column_name, data_type, is_nullable
            FROM {CATALOG}.information_schema.columns
            WHERE table_catalog = '{CATALOG}' AND table_schema = '{SCHEMA}'
            ORDER BY table_name, ordinal_position""",
    )
    by_table: dict[str, list[dict]] = {}
    for r in rows:
        by_table.setdefault(r["table_name"], []).append(r)
    for table in TABLES:
        cols = by_table.get(table, [])
        names = [c["column_name"] for c in cols]
        print(f"[{rel()}] observer columns {table}={[(c['column_name'], c['data_type'], c['is_nullable']) for c in cols]}")
        check(names == EXPECTED_COLUMNS[table], f"{table} column order matches candidate mapping")
        check(all(c["data_type"].lower() == EXPECTED_TYPES[c["column_name"]] for c in cols),
              f"{table} column types are STRING/LONG (declared STRING/BIGINT) per candidate pin")
        check(all(c["is_nullable"] == "NO" for c in cols), f"{table} columns are NOT NULL")

    rows = run_statement(
        cli,
        f"""SELECT p.tenant, p.scope, p.id, p.name,
               CAST(p.on_hand AS BIGINT) AS on_hand,
               CAST(p.target_stock AS BIGINT) AS target_stock,
               w.id AS warehouse_id, w.name AS warehouse_name,
               s.id AS supplier_id, s.name AS supplier_name,
               GREATEST(0, CAST(p.target_stock AS BIGINT) - CAST(p.on_hand AS BIGINT))
                   AS expected_quantity
            FROM {FULL_SCHEMA}.products p
            JOIN {FULL_SCHEMA}.warehouses w
              ON w.tenant = p.tenant AND w.id = p.warehouse_id
            JOIN {FULL_SCHEMA}.suppliers s
              ON s.tenant = p.tenant AND s.id = p.supplier_id
            WHERE (p.tenant = 'lab' AND p.scope = 'lab')
               OR (p.tenant = 'lab-cp1' AND p.scope = 'lab-cp1')
               OR (p.tenant = 'lab-cp2' AND p.scope = 'lab-cp2')
            ORDER BY p.tenant, p.id""",
    )
    for r in rows:
        print(f"[{rel()}] observer joined row={r}")
    got = [
        (r["tenant"], r["scope"], r["id"], r["name"], int(r["on_hand"]), int(r["target_stock"]),
         r["warehouse_id"], r["warehouse_name"], r["supplier_id"], r["supplier_name"],
         int(r["expected_quantity"]))
        for r in rows
    ]
    check(got == EXPECTED_JOINED,
          "joined source fields + SQL-computed quantity match the base and counterpart vectors")

    rows = run_statement(
        cli,
        f"""SELECT p.tenant, p.scope, p.id,
               COUNT(DISTINCT w.id) AS warehouse_matches,
               COUNT(DISTINCT s.id) AS supplier_matches
            FROM {FULL_SCHEMA}.products p
            LEFT JOIN {FULL_SCHEMA}.warehouses w
              ON w.tenant = p.tenant AND w.id = p.warehouse_id
            LEFT JOIN {FULL_SCHEMA}.suppliers s
              ON s.tenant = p.tenant AND s.id = p.supplier_id
            GROUP BY p.tenant, p.scope, p.id
            ORDER BY p.tenant, p.id""",
    )
    print(f"[{rel()}] observer link cardinality={rows}")
    check(len(rows) == 8, "all eight seeded products present for cardinality check")
    check(all(int(r["warehouse_matches"]) == 1 and int(r["supplier_matches"]) == 1 for r in rows),
          "every product has exactly one warehouse and one supplier in its tenant")

    rows = run_statement(
        cli,
        f"""SELECT
            (SELECT COUNT(*) FROM (
                SELECT tenant, id FROM {FULL_SCHEMA}.warehouses
                GROUP BY tenant, id HAVING COUNT(*) > 1)) AS warehouse_dup_groups,
            (SELECT COUNT(*) FROM (
                SELECT tenant, id FROM {FULL_SCHEMA}.suppliers
                GROUP BY tenant, id HAVING COUNT(*) > 1)) AS supplier_dup_groups,
            (SELECT COUNT(*) FROM (
                SELECT tenant, id FROM {FULL_SCHEMA}.products
                GROUP BY tenant, id HAVING COUNT(*) > 1)) AS product_dup_groups,
            (SELECT COUNT(*) FROM (
                SELECT tenant, id FROM {FULL_SCHEMA}.purchase_orders
                GROUP BY tenant, id HAVING COUNT(*) > 1)) AS order_dup_groups,
            (SELECT COUNT(*) FROM (
                SELECT tenant, principal, action, request_key FROM {FULL_SCHEMA}.request_ledger
                GROUP BY tenant, principal, action, request_key
                HAVING COUNT(*) > 1)) AS ledger_dup_groups""",
    )
    print(f"[{rel()}] observer duplicate-key groups={rows}")
    check(len(rows) == 1 and all(int(v) == 0 for v in rows[0].values()),
          "no duplicate logical keys in any table")

    rows = run_statement(
        cli,
        f"""SELECT tenant, scope, COUNT(*) AS product_count
            FROM {FULL_SCHEMA}.products
            GROUP BY tenant, scope
            ORDER BY tenant, scope""",
    )
    print(f"[{rel()}] observer products by tenant/scope={rows}")
    got_counts = {(r["tenant"], r["scope"]): int(r["product_count"]) for r in rows}
    check(got_counts == {("lab", "lab"): 2, ("lab-cp1", "lab-cp1"): 2, ("lab-cp2", "lab-cp2"): 2,
                         ("lab", "other"): 1, ("other", "lab"): 1},
          "tenant/scope distribution matches fixtures incl. out-of-scope rows")

    rows = run_statement(
        cli,
        f"""SELECT
            (SELECT COUNT(*) FROM {FULL_SCHEMA}.purchase_orders) AS purchase_orders_total,
            (SELECT COUNT(*) FROM {FULL_SCHEMA}.request_ledger) AS request_ledger_total,
            (SELECT COUNT(*) FROM {FULL_SCHEMA}.purchase_orders
              WHERE tenant = 'lab' AND scope = 'lab') AS purchase_orders_lab,
            (SELECT COUNT(*) FROM {FULL_SCHEMA}.request_ledger
              WHERE tenant = 'lab') AS request_ledger_lab""",
    )
    print(f"[{rel()}] observer initial order counts={rows}")
    check(len(rows) == 1 and all(int(v) == 0 for v in rows[0].values()),
          "initial purchase_orders and request_ledger counts are zero")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observe-only", action="store_true",
                        help="run only the read-only observer pass (no DDL/DML)")
    args = parser.parse_args()

    cli = shutil.which("databricks") or "databricks"
    t0 = time.monotonic()

    def rel() -> str:
        return f"t+{time.monotonic() - t0:.1f}s"

    print(f"[{rel()}] start python={sys.version.split()[0]} profile={CLI_PROFILE} "
          f"warehouse={WAREHOUSE_ID} target={FULL_SCHEMA}", flush=True)

    if not args.observe_only:
        for statement in DDL_STATEMENTS + SEED_STATEMENTS:
            label = " ".join(statement.split())[:100]
            print(f"[{rel()}] seed statement: {label}", flush=True)
            run_statement(cli, statement, catalog=CATALOG)
        print(f"[{rel()}] seed complete (outside any binding)", flush=True)

    observe(cli, t0)

    if not args.observe_only:
        # A second, separate observer pass proves the seeded state is
        # re-readable unchanged after the first pass.
        print(f"[{rel()}] second observer pass (re-read check)", flush=True)
        observe(cli, t0)

    print(f"[{rel()}] ALL CHECKS PASSED (lab left in seeded state)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
