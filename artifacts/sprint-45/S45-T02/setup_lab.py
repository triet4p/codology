"""PostgreSQL lab fixture + observer evidence for the P0 replenishment vector.

Reproduction (secret-free): set env REPL_LAB_PG_URL to the lab owner's
direct connection URL (never commit it), then run:

    uv run --locked --extra postgres python \\
        artifacts/sprint-45/S45-T02/setup_lab.py

The script (re)creates only objects prefixed ``repl_``: schema ``repl_lab``,
tables mirroring ``examples/replenishment/fixtures/inventory.sql``, and login
roles ``repl_reader`` / ``repl_writer`` / ``repl_observer`` with generated
in-process passwords (never printed, never written to disk). Seed runs on the
owner connection, outside any adapter/binding. Evidence is then read through
a separate observer connection before any reader/writer probe. Idempotent:
rerunning drops and recreates the lab schema and roles deterministically.
All printed output is redacted (no host, user, password, or URL).
"""

from __future__ import annotations

import os
import secrets
import sys
import time
from urllib.parse import quote, urlparse, urlunparse

import psycopg
from psycopg import sql

SCHEMA = "repl_lab"
TABLES = ("warehouses", "suppliers", "products", "purchase_orders", "request_ledger")
ROLES = ("repl_reader", "repl_writer", "repl_observer")

DDL = f"""
DROP SCHEMA IF EXISTS {SCHEMA} CASCADE;
CREATE SCHEMA {SCHEMA};

CREATE TABLE {SCHEMA}.warehouses (
    id text NOT NULL,
    tenant text NOT NULL DEFAULT 'lab',
    scope text NOT NULL DEFAULT 'lab',
    name text NOT NULL,
    version bigint NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant, id)
);

CREATE TABLE {SCHEMA}.suppliers (
    id text NOT NULL,
    tenant text NOT NULL DEFAULT 'lab',
    scope text NOT NULL DEFAULT 'lab',
    name text NOT NULL,
    version bigint NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant, id)
);

CREATE TABLE {SCHEMA}.products (
    id text NOT NULL,
    tenant text NOT NULL DEFAULT 'lab',
    scope text NOT NULL DEFAULT 'lab',
    name text NOT NULL,
    warehouse_id text NOT NULL,
    supplier_id text NOT NULL,
    on_hand bigint NOT NULL CHECK (on_hand >= 0),
    target_stock bigint NOT NULL CHECK (target_stock >= 0),
    version bigint NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, warehouse_id) REFERENCES {SCHEMA}.warehouses (tenant, id),
    FOREIGN KEY (tenant, supplier_id) REFERENCES {SCHEMA}.suppliers (tenant, id)
);

CREATE TABLE {SCHEMA}.purchase_orders (
    id text NOT NULL,
    tenant text NOT NULL DEFAULT 'lab',
    scope text NOT NULL DEFAULT 'lab',
    product_id text NOT NULL,
    warehouse_id text NOT NULL,
    supplier_id text NOT NULL,
    quantity bigint NOT NULL CHECK (quantity > 0),
    request_key text NOT NULL UNIQUE,
    version bigint NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, product_id) REFERENCES {SCHEMA}.products (tenant, id),
    FOREIGN KEY (tenant, warehouse_id) REFERENCES {SCHEMA}.warehouses (tenant, id),
    FOREIGN KEY (tenant, supplier_id) REFERENCES {SCHEMA}.suppliers (tenant, id)
);

CREATE TABLE {SCHEMA}.request_ledger (
    tenant text NOT NULL,
    principal text NOT NULL,
    action text NOT NULL,
    request_key text NOT NULL,
    intent_fingerprint text NOT NULL,
    execution_id text NOT NULL,
    action_version text NOT NULL,
    status text NOT NULL,
    payload text NOT NULL,
    PRIMARY KEY (tenant, principal, action, request_key)
);
"""

# Seed = V0 (lab/lab) + V1 counterpart (lab-cp1) + V2 counterpart (lab-cp2)
# + out-of-scope rows. V1/V2 are separate fixtures per the comparison
# contract: V1 changes only product-1.on_hand (3->5); V2 retargets only
# product-1.supplier_id to a second valid supplier.
SEED = f"""
INSERT INTO {SCHEMA}.warehouses (id, tenant, scope, name, version) VALUES
 ('warehouse-1','lab','lab','Central Warehouse',1),
 ('warehouse-1','lab-cp1','lab-cp1','Central Warehouse (V1 counterpart)',1),
 ('warehouse-1','lab-cp2','lab-cp2','Central Warehouse (V2 counterpart)',1),
 ('warehouse-1','other','lab','Other Tenant Warehouse',1),
 ('warehouse-scope-other','lab','other','Other Scope Warehouse',1);
INSERT INTO {SCHEMA}.suppliers (id, tenant, scope, name, version) VALUES
 ('supplier-1','lab','lab','Acme Supply Co.',1),
 ('supplier-1','lab-cp1','lab-cp1','Acme Supply Co. (V1 counterpart)',1),
 ('supplier-1','lab-cp2','lab-cp2','Acme Supply Co. (V2 counterpart)',1),
 ('supplier-2','lab-cp2','lab-cp2','Second Supply Co. (V2 counterpart)',1),
 ('supplier-1','other','lab','Other Tenant Supplier',1),
 ('supplier-scope-other','lab','other','Other Scope Supplier',1);
INSERT INTO {SCHEMA}.products
 (id, tenant, scope, name, warehouse_id, supplier_id, on_hand, target_stock, version) VALUES
 ('product-1','lab','lab','Sample Widget','warehouse-1','supplier-1',3,10,1),
 ('product-2','lab','lab','Sample Gadget','warehouse-1','supplier-1',12,10,1),
 ('product-1','lab-cp1','lab-cp1','Sample Widget','warehouse-1','supplier-1',5,10,1),
 ('product-2','lab-cp1','lab-cp1','Sample Gadget','warehouse-1','supplier-1',12,10,1),
 ('product-1','lab-cp2','lab-cp2','Sample Widget','warehouse-1','supplier-2',3,10,1),
 ('product-2','lab-cp2','lab-cp2','Sample Gadget','warehouse-1','supplier-1',12,10,1),
 ('product-1','other','lab','Out Of Scope Widget','warehouse-1','supplier-1',99,10,1),
 ('product-scope-other','lab','other','Out Of Scope Widget','warehouse-scope-other','supplier-scope-other',88,10,1);
"""

GRANTS = [
    f"GRANT USAGE ON SCHEMA {SCHEMA} TO repl_reader, repl_writer, repl_observer",
    f"GRANT SELECT ON {SCHEMA}.warehouses, {SCHEMA}.suppliers, {SCHEMA}.products"
    " TO repl_reader",
    f"GRANT SELECT ON {SCHEMA}.warehouses, {SCHEMA}.suppliers, {SCHEMA}.products,"
    f" {SCHEMA}.purchase_orders, {SCHEMA}.request_ledger TO repl_writer, repl_observer",
    f"GRANT INSERT, UPDATE ON {SCHEMA}.purchase_orders, {SCHEMA}.request_ledger"
    " TO repl_writer",
    f"REVOKE ALL ON ALL TABLES IN SCHEMA {SCHEMA} FROM PUBLIC",
]


def role_url(owner_url: str, role: str, password: str) -> str:
    p = urlparse(owner_url)
    host = p.hostname or ""
    port = f":{p.port}" if p.port else ""
    netloc = f"{quote(role, safe='')}:{quote(password, safe='')}@{host}{port}"
    return urlunparse(p._replace(netloc=netloc))


def check(cond: bool, label: str) -> None:
    print(f"{'PASS' if cond else 'FAIL'} {label}")
    if not cond:
        raise SystemExit(f"assertion failed: {label}")


def expect_error(conn: psycopg.Connection, query: str, label: str) -> None:
    try:
        with conn.cursor() as cur:
            cur.execute(query)
    except psycopg.Error as exc:
        conn.rollback()
        print(f"PASS {label} -> denied sqlstate={exc.sqlstate} "
              f"({exc.diag.message_primary if exc.diag else exc})")
        return
    conn.rollback()
    raise SystemExit(f"assertion failed (write unexpectedly allowed): {label}")


def main() -> int:
    owner_url = os.environ.get("REPL_LAB_PG_URL")
    if not owner_url:
        print("FAIL env REPL_LAB_PG_URL is not set")
        return 2
    passwords = {r: secrets.token_urlsafe(24) for r in ROLES}
    t0 = time.monotonic()

    def rel() -> str:
        return f"t+{time.monotonic() - t0:.2f}s"

    print(f"[{rel()}] start driver psycopg={psycopg.__version__} python={sys.version.split()[0]}")

    with psycopg.connect(owner_url) as owner:
        with owner.cursor() as cur:
            cur.execute("SELECT version(), current_setting('server_version')")
            ver, server_version = cur.fetchone()
            print(f"server_version={server_version} version_line={ver.split(' on ')[0]}")
            # (Re)create lab objects; seed on owner connection, outside binding.
            # Idempotent rerun order: drop the schema FIRST (its tables and
            # every grant on them, including schema USAGE, vanish with it),
            # and only then DROP ROLE. (DROP OWNED BY is not used: on this
            # lab the owner is not a member of the repl_* roles and the
            # server rejects DROP OWNED BY with sqlstate 42501; after CASCADE
            # the roles hold no privileges on lab objects, so plain
            # DROP ROLE succeeds.)
            cur.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
            for role in ROLES:
                cur.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,))
                if cur.fetchone():
                    cur.execute(f"DROP ROLE {role}")
            cur.execute(DDL)
            cur.execute(SEED)
            for role in ROLES:
                cur.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(passwords[role])
                    )
                )
            cur.execute("ALTER ROLE repl_observer SET default_transaction_read_only = on")
            for stmt in GRANTS:
                cur.execute(stmt)
        owner.commit()
        print(f"[{rel()}] owner phase done: schema dropped/recreated, seeded, roles+grants created")

        # Catalog evidence (owner): columns, constraints, privilege matrix.
        with owner.cursor() as cur:
            cur.execute(
                "SELECT table_name, column_name, data_type FROM information_schema.columns"
                " WHERE table_schema=%s ORDER BY table_name, ordinal_position",
                (SCHEMA,),
            )
            cols: dict[str, list[str]] = {}
            for t, c, ty in cur.fetchall():
                cols.setdefault(t, []).append(f"{c}:{ty}")
            for t in TABLES:
                print(f"columns {SCHEMA}.{t} = {', '.join(cols.get(t, []))}")
            cur.execute(
                "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid)"
                f" FROM pg_constraint WHERE connamespace = '{SCHEMA}'::regnamespace"
                " ORDER BY 1, 2"
            )
            for tbl, name, definition in cur.fetchall():
                print(f"constraint {tbl}.{name}: {definition}")
            cur.execute(
                "SELECT rolname FROM pg_roles WHERE rolname LIKE 'repl\\_%' ORDER BY 1"
            )
            roles_found = [r[0] for r in cur.fetchall()]
            print(f"roles={roles_found}")
            check(roles_found == sorted(ROLES), "exactly the three repl_* roles exist")
            for role in ROLES:
                matrix = []
                for t in TABLES:
                    cur.execute(
                        "SELECT has_table_privilege(%s,%s,'SELECT'),"
                        " has_table_privilege(%s,%s,'INSERT'),"
                        " has_table_privilege(%s,%s,'UPDATE'),"
                        " has_table_privilege(%s,%s,'DELETE')",
                        (role, f"{SCHEMA}.{t}", role, f"{SCHEMA}.{t}",
                         role, f"{SCHEMA}.{t}", role, f"{SCHEMA}.{t}"),
                    )
                    s, i, u, d = cur.fetchone()
                    matrix.append(f"{t}[S{int(s)} I{int(i)} U{int(u)} D{int(d)}]")
                print(f"privileges {role}: " + " ".join(matrix))

    # --- Observer: separate connection, read-only role, BEFORE adapter probes.
    observer_url = role_url(owner_url, "repl_observer", passwords["repl_observer"])
    with psycopg.connect(observer_url) as obs:
        with obs.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SELECT current_user")
            who = cur.fetchone()[0]
            check(who == "repl_observer", "observer connection principal is repl_observer")
            join_sql = (
                "SELECT p.id,p.name,p.on_hand,p.target_stock,w.id,w.name,s.id,s.name"
                f" FROM {SCHEMA}.products p"
                f" JOIN {SCHEMA}.warehouses w ON w.tenant=p.tenant AND w.scope=p.scope"
                " AND w.id=p.warehouse_id"
                f" JOIN {SCHEMA}.suppliers s ON s.tenant=p.tenant AND s.scope=p.scope"
                " AND s.id=p.supplier_id WHERE p.tenant=%s AND p.scope=%s ORDER BY p.id"
            )
            print(f"[{rel()}] observer query verbatim (executed for V0, V1, V2"
                  " with the tenant/scope params noted at each call):\n" + join_sql)
            print(f"[{rel()}] observer execute params=('lab', 'lab')  # V0")
            cur.execute(join_sql, ("lab", "lab"))
            v0 = cur.fetchall()
            print(f"observer V0(lab/lab) rows={v0}")
            check(v0 == [
                ("product-1", "Sample Widget", 3, 10, "warehouse-1",
                 "Central Warehouse", "supplier-1", "Acme Supply Co."),
                ("product-2", "Sample Gadget", 12, 10, "warehouse-1",
                 "Central Warehouse", "supplier-1", "Acme Supply Co."),
            ], "V0 exact: 3/10 + 12/10 with traversed warehouse/supplier")
            check(all(type(r[2]) is int and type(r[3]) is int for r in v0),
                  "on_hand/target_stock decode as Python int (bigint, no float)")
            print(f"[{rel()}] observer execute params=('lab-cp1', 'lab-cp1')  # V1")
            cur.execute(join_sql, ("lab-cp1", "lab-cp1"))
            v1 = cur.fetchall()
            print(f"observer V1(lab-cp1/lab-cp1) rows={v1}")
            check(v1 == [
                ("product-1", "Sample Widget", 5, 10, "warehouse-1",
                 "Central Warehouse (V1 counterpart)", "supplier-1",
                 "Acme Supply Co. (V1 counterpart)"),
                ("product-2", "Sample Gadget", 12, 10, "warehouse-1",
                 "Central Warehouse (V1 counterpart)", "supplier-1",
                 "Acme Supply Co. (V1 counterpart)"),
            ], "V1 exact: only product-1 input changed 3->5; "
               "product-2 (12/10) and every link unchanged")
            print(f"[{rel()}] observer execute params=('lab-cp2', 'lab-cp2')  # V2")
            cur.execute(join_sql, ("lab-cp2", "lab-cp2"))
            v2 = cur.fetchall()
            print(f"observer V2(lab-cp2/lab-cp2) rows={v2}")
            check(v2 == [
                ("product-1", "Sample Widget", 3, 10, "warehouse-1",
                 "Central Warehouse (V2 counterpart)", "supplier-2",
                 "Second Supply Co. (V2 counterpart)"),
                ("product-2", "Sample Gadget", 12, 10, "warehouse-1",
                 "Central Warehouse (V2 counterpart)", "supplier-1",
                 "Acme Supply Co. (V2 counterpart)"),
            ], "V2 exact: only product-1 supplier link retargeted to supplier-2; "
               "on_hand/target_stock unchanged (oracle quantity still 7)")
            count_lab_sql = (
                f"SELECT count(*) FROM {SCHEMA}.products"
                " WHERE tenant='lab' AND scope='lab'"
            )
            print(f"[{rel()}] observer query verbatim:\n{count_lab_sql}")
            cur.execute(count_lab_sql)
            check(cur.fetchone()[0] == 2,
                  "out-of-scope rows invisible under lab/lab filter (count=2 of 8)")
            counts_sql = (
                f"SELECT (SELECT count(*) FROM {SCHEMA}.purchase_orders),"
                f" (SELECT count(*) FROM {SCHEMA}.request_ledger),"
                f" (SELECT count(*) FROM {SCHEMA}.products)"
            )
            print(f"[{rel()}] observer query verbatim:\n{counts_sql}")
            cur.execute(counts_sql)
            orders, ledger, total_products = cur.fetchone()
            print(f"observer counts purchase_orders={orders} request_ledger={ledger}"
                  f" products_total={total_products}")
            check((orders, ledger, total_products) == (0, 0, 8),
                  "purchase_orders/request_ledger empty; 8 product rows total in lab")
        expect_error(obs, f"INSERT INTO {SCHEMA}.products VALUES"
                    " ('probe','lab','lab','probe','warehouse-1','supplier-1',1,1,1)",
                     "observer INSERT blocked (read-only)")

    # --- Reader probe: SELECT works for V0; writes denied.
    reader_url = role_url(owner_url, "repl_reader", passwords["repl_reader"])
    with psycopg.connect(reader_url) as reader:
        with reader.cursor() as cur:
            cur.execute(f"SELECT on_hand FROM {SCHEMA}.products"
                        " WHERE tenant='lab' AND scope='lab' ORDER BY id")
            check([r[0] for r in cur.fetchall()] == [3, 12],
                  "reader SELECT V0 on_hand = [3, 12]")
        expect_error(reader, f"UPDATE {SCHEMA}.products SET on_hand=5"
                     " WHERE tenant='lab' AND id='product-1'",
                     "reader UPDATE products denied")
        expect_error(reader, f"INSERT INTO {SCHEMA}.purchase_orders"
                     " (id,product_id,warehouse_id,supplier_id,quantity,request_key)"
                     " VALUES ('probe','product-1','warehouse-1','supplier-1',1,'probe-key')",
                     "reader INSERT purchase_orders denied")

    # --- Writer probe: writes to products denied; purchase_orders INSERT
    # privilege proven by an FK violation (no row is created, lab stays empty).
    writer_url = role_url(owner_url, "repl_writer", passwords["repl_writer"])
    with psycopg.connect(writer_url) as writer:
        with writer.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {SCHEMA}.products"
                        " WHERE tenant='lab' AND scope='lab'")
            check(cur.fetchone()[0] == 2, "writer SELECT V0 count=2")
        expect_error(writer, f"UPDATE {SCHEMA}.products SET on_hand=5"
                     " WHERE tenant='lab' AND id='product-1'",
                     "writer UPDATE products denied")
        try:
            with writer.cursor() as cur:
                cur.execute(
                    f"INSERT INTO {SCHEMA}.purchase_orders"
                    " (id,product_id,warehouse_id,supplier_id,quantity,request_key)"
                    " VALUES ('probe','product-absent','warehouse-1','supplier-1',1,'probe-key')"
                )
            writer.rollback()
            raise SystemExit("assertion failed: writer FK probe unexpectedly inserted")
        except psycopg.errors.ForeignKeyViolation as exc:
            writer.rollback()
            print(f"PASS writer INSERT purchase_orders privilege present"
                  f" (FK enforced, sqlstate={exc.sqlstate})")
        expect_error(writer, f"DELETE FROM {SCHEMA}.purchase_orders",
                     "writer DELETE purchase_orders denied")

    # --- Final observer re-read: lab untouched by every probe above.
    print(f"[{rel()}] final observer re-read (separate connection)")
    with psycopg.connect(observer_url) as obs:
        with obs.cursor() as cur:
            cur.execute(
                f"SELECT (SELECT count(*) FROM {SCHEMA}.purchase_orders),"
                f" (SELECT count(*) FROM {SCHEMA}.request_ledger),"
                f" (SELECT on_hand FROM {SCHEMA}.products"
                "  WHERE tenant='lab' AND scope='lab' AND id='product-1')"
            )
            orders, ledger, on_hand = cur.fetchone()
            check((orders, ledger, on_hand) == (0, 0, 3),
                  "final observer re-read: still 0 orders, 0 ledger, product-1 on_hand=3")

    print("ALL CHECKS PASSED (lab left in seeded V0 state)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
