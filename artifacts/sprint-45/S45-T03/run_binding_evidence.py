"""Host-facing PostgreSQL read binding evidence for the P0 replenishment model.

Reproduction (secret-free): set env REPL_LAB_PG_URL to the lab owner's direct
connection URL (never commit or print it), then run through the SOCKS
forwarder in this directory when the workstation lacks IPv6:

    uv run --locked --extra postgres python \
        artifacts/sprint-45/S45-T03/run_via_socks.py

What this proves, without enabling any write capability:

1. An independent observer connection (role ``repl_observer``, raw SQL, no
   adapter code) snapshots vectors V0/V1/V2 and table counts BEFORE the
   adapter binds, and re-reads them afterwards unchanged.
2. The host declaration below (connection roles, schema ``repl_lab``,
   mapping version, exact per-resource columns, composite tenant-scoped FK
   links, capabilities ``read_ref`` + ``link`` only) binds through the
   product entry point ``bind_postgres`` — never the conformance fixture or
   the observer API. Role passwords are reset by the owner connection at
   start (generated in-process, never printed), because the lab setup that
   created the roles did not persist them.
3. Typed reads and governed Link traversal on a reader session match the
   observer snapshot per vector; rows outside the granted tenant/scope are
   invisible; derived quantities match the comparison contract.
4. Drifted declarations (table, column, tenant/scope columns, composite FK,
   capability selection, preflight role) are refused with the specific
   binding error, and write capabilities stay unselected.
5. The executed SQL shapes are printed with EXPLAIN plans so pushdown is
   classified from observed statements only.

All output is redacted: no host, user password, or URL is printed.
"""

from __future__ import annotations

import os
import secrets
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import cast
from urllib.parse import quote, urlparse, urlunparse

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import psycopg  # noqa: E402
from psycopg import sql  # noqa: E402

from codology.adapters.postgres.adapter import bind_postgres  # noqa: E402
from codology.adapters.postgres.binding import (  # noqa: E402
    CapabilityUnavailable,
    CodecDrift,
    MappingDrift,
    PostgresBindingError,
    PostgresBindingRequest,
    PostgresCapability,
    PostgresHost,
    PostgresLink,
    PostgresResource,
    RelationDrift,
    SessionInvalid,
    TenancyDrift,
)
from codology.adapters.value_codec import (  # noqa: E402
    CODEC_REVISION,
    FieldCodec,
    StorageProfile,
    ValueCodec,
)
from codology.model.snapshot import DefinitionKey  # noqa: E402
from codology.model.value_types import LogicalType  # noqa: E402
from codology.read.link_graph import BoundLinkGraph, bind_link_graph  # noqa: E402
from codology.read.link_plan import plan_link_route  # noqa: E402
from codology.read.link_traversal import (  # noqa: E402
    LinkTraversalLimits,
    execute_link_route,
)
from codology.read.query import (  # noqa: E402
    Comparison,
    OrderBy,
    Principal,
    QueryPolicy,
    ReadGrant,
    query,
)
from examples.replenishment.binding import BINDINGS  # noqa: E402
from examples.replenishment.model import (  # noqa: E402
    PRODUCT,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
    link_model,
)

SCHEMA = "repl_lab"
MAPPING_VERSION = "repl-lab-read-v1"
WRITER_ROLE = "repl_writer"
READER_ROLE = "repl_reader"
OBSERVER_ROLE = "repl_observer"
READ_CAPABILITIES = frozenset({PostgresCapability.READ_REF, PostgresCapability.LINK})
VECTORS = (("lab", "lab"), ("lab-cp1", "lab-cp1"), ("lab-cp2", "lab-cp2"))

RECORDED: list[tuple[str, str, tuple[object, ...]]] = []


def check(cond: bool, label: str) -> None:
    print(f"{'PASS' if cond else 'FAIL'} {label}")
    if not cond:
        raise SystemExit(f"assertion failed: {label}")


def expect_refused(label: str, error: type[PostgresBindingError], fn: Callable[[], object]) -> None:
    try:
        fn()
    except error as exc:
        print(f"PASS {label}: refused with {type(exc).__name__}")
        return
    except Exception as exc:  # wrong refusal is a failure, surfaced honestly
        print(f"FAIL {label}: refused with wrong error {type(exc).__name__}: {exc}")
        raise SystemExit(1) from exc
    print(f"FAIL {label}: was accepted")
    raise SystemExit(1)


def role_url(owner_url: str, role: str, password: str) -> str:
    p = urlparse(owner_url)
    host = p.hostname or ""
    port = f":{p.port}" if p.port else ""
    netloc = f"{quote(role, safe='')}:{quote(password, safe='')}@{host}{port}"
    return urlunparse(p._replace(netloc=netloc))


class RecordingConnection:
    """Delegate to a real psycopg connection while recording (label, SQL, params)."""

    def __init__(self, raw: psycopg.Connection, label: str) -> None:
        self._raw = raw
        self._label = label

    def execute(self, statement: str, params: Sequence[object] = ()):
        RECORDED.append((self._label, statement, tuple(params)))
        return self._raw.execute(statement, tuple(params))

    def rollback(self) -> None:
        self._raw.rollback()

    def close(self) -> None:
        self._raw.close()

    def __getattr__(self, name: str):
        return getattr(self._raw, name)


def _text_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.TEXT, lambda v: isinstance(v, str), True, False)


def _int_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda v: type(v) is int, True, False)


def make_codec(
    definition: DefinitionKey,
    table: str,
    fields: Mapping[str, FieldCodec],
    columns: Mapping[str, str],
) -> ValueCodec:
    return ValueCodec(
        definition, CODEC_REVISION, StorageProfile.POSTGRESQL, table, fields, columns
    )


def product_links(*, fk_columns: tuple[str, ...] = ("tenant", "warehouse_id")) -> tuple[PostgresLink, ...]:
    return (
        PostgresLink(
            "warehouse", WAREHOUSE, "one", False, "source",
            fk_columns, ("tenant", "id") if len(fk_columns) == 2 else ("id",), False,
        ),
        PostgresLink(
            "supplier", SUPPLIER, "one", False, "source",
            ("tenant", "supplier_id"), ("tenant", "id"), False,
        ),
    )


def make_request(
    *,
    writer_dsn: str,
    reader_dsn: str,
    capabilities: frozenset[PostgresCapability] = READ_CAPABILITIES,
    product_table: str = "products",
    on_hand_column: str = "on_hand",
    product_tenant_column: str = "tenant",
    product_scope_column: str = "scope",
    links: tuple[PostgresLink, ...] | None = None,
) -> PostgresBindingRequest:
    warehouse = PostgresResource(
        make_codec(WAREHOUSE, "warehouses", {"name": _text_field("name")}, {"name": "name"}),
        "id", "tenant", "scope", "version",
    )
    supplier = PostgresResource(
        make_codec(SUPPLIER, "suppliers", {"name": _text_field("name")}, {"name": "name"}),
        "id", "tenant", "scope", "version",
    )
    product = PostgresResource(
        make_codec(
            PRODUCT,
            product_table,
            {
                "name": _text_field("name"),
                "on_hand": _int_field("on_hand"),
                "target_stock": _int_field("target_stock"),
                "warehouse_id": _text_field("warehouse_id"),
                "supplier_id": _text_field("supplier_id"),
            },
            {
                "name": "name",
                "on_hand": on_hand_column,
                "target_stock": "target_stock",
                "warehouse_id": "warehouse_id",
                "supplier_id": "supplier_id",
            },
        ),
        "id", product_tenant_column, product_scope_column, "version",
        links if links is not None else product_links(),
    )
    host = PostgresHost(
        SCHEMA, writer_dsn, MAPPING_VERSION, WRITER_ROLE, READER_ROLE, reader_dsn
    )
    return PostgresBindingRequest(host, (warehouse, supplier, product), capabilities)


JOIN_SQL = (
    f"SELECT p.id, p.name, p.on_hand, p.target_stock, p.warehouse_id, p.supplier_id,"
    f" w.name, s.name FROM {SCHEMA}.products p"
    f" JOIN {SCHEMA}.warehouses w ON w.tenant = p.tenant AND w.scope = p.scope AND w.id = p.warehouse_id"
    f" JOIN {SCHEMA}.suppliers s ON s.tenant = p.tenant AND s.scope = p.scope AND s.id = p.supplier_id"
    " WHERE p.tenant = %s AND p.scope = %s ORDER BY p.id"
)


def observer_snapshot(obs: psycopg.Connection, tenant: str, scope: str) -> dict[str, tuple]:
    rows = obs.execute(JOIN_SQL, (tenant, scope)).fetchall()
    return {str(r[0]): tuple(r) for r in rows}


def observer_counts(obs: psycopg.Connection) -> tuple[int, int, int]:
    orders = obs.execute(f"SELECT COUNT(*) FROM {SCHEMA}.purchase_orders").fetchone()[0]
    ledger = obs.execute(f"SELECT COUNT(*) FROM {SCHEMA}.request_ledger").fetchone()[0]
    products = obs.execute(f"SELECT COUNT(*) FROM {SCHEMA}.products").fetchone()[0]
    return int(orders), int(ledger), int(products)


class _Authority:
    def permits_definition(self, definition: DefinitionKey) -> bool:
        return definition in (WAREHOUSE, SUPPLIER, PRODUCT)

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return (source, name, target) in (
            (PRODUCT, "warehouse", WAREHOUSE),
            (PRODUCT, "supplier", SUPPLIER),
        )


def grants_for(principal_id: str, tenant: str, scope: str) -> dict[DefinitionKey, ReadGrant]:
    return {
        d: ReadGrant(principal_id, d, tenant, (scope,), f"{d.identity}.read")
        for d in (WAREHOUSE, SUPPLIER, PRODUCT)
    }


def main() -> int:
    owner_url = os.environ.get("REPL_LAB_PG_URL")
    if not owner_url:
        print("FAIL env REPL_LAB_PG_URL is not set")
        return 2
    t0 = time.monotonic()

    def rel() -> str:
        return f"t+{time.monotonic() - t0:.2f}s"

    print(f"[{rel()}] start driver psycopg={psycopg.__version__} python={sys.version.split()[0]}")

    # Owner resets role passwords in-process (setup_lab.py does not persist them);
    # passwords are never printed or written anywhere.
    passwords = {
        r: secrets.token_urlsafe(24) for r in (READER_ROLE, WRITER_ROLE, OBSERVER_ROLE)
    }
    with psycopg.connect(owner_url) as owner:
        for role, pw in passwords.items():
            owner.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(pw))
            )
        owner.commit()
    print(f"[{rel()}] owner reset passwords for repl_reader/repl_writer/repl_observer (values not printed)")

    reader_dsn = role_url(owner_url, READER_ROLE, passwords[READER_ROLE])
    writer_dsn = role_url(owner_url, WRITER_ROLE, passwords[WRITER_ROLE])
    observer_dsn = role_url(owner_url, OBSERVER_ROLE, passwords[OBSERVER_ROLE])

    def factory(dsn: str):
        label = "writer" if dsn == writer_dsn else "reader" if dsn == reader_dsn else "other"
        return RecordingConnection(psycopg.connect(dsn), label)

    # --- Observer snapshot BEFORE the adapter binds (independent raw SQL). ---
    print(f"[{rel()}] observer snapshot (separate repl_observer connection, before adapter)")
    print(f"query: {JOIN_SQL} params=(<tenant>, <scope>) per vector")
    with psycopg.connect(observer_dsn) as obs:
        who = obs.execute("SELECT current_user::text").fetchone()[0]
        check(who == OBSERVER_ROLE, "observer connection principal is repl_observer")
        expected: dict[tuple[str, str], dict[str, tuple]] = {}
        for tenant, scope in VECTORS:
            snap = observer_snapshot(obs, tenant, scope)
            expected[(tenant, scope)] = snap
            check(len(snap) == 2, f"observer {tenant}/{scope}: exactly 2 products")
        orders, ledger, total_products = observer_counts(obs)
        check((orders, ledger) == (0, 0), "observer counts: 0 purchase_orders, 0 request_ledger")
        check(total_products == 8, "observer counts: 8 product rows in lab (incl. out-of-scope)")
        v0 = expected[("lab", "lab")]
        check(v0["product-1"][2:4] == (3, 10) and v0["product-2"][2:4] == (12, 10),
              "observer V0 exact inputs product-1 3/10, product-2 12/10")
        check(expected[("lab-cp1", "lab-cp1")]["product-1"][2] == 5,
              "observer V1 exact input product-1 on_hand=5")
        check(expected[("lab-cp2", "lab-cp2")]["product-1"][5] == "supplier-2",
              "observer V2 exact retarget product-1.supplier_id=supplier-2")

    # --- Host-facing binding through the product entry point. ---
    print(f"[{rel()}] bind_postgres with explicit host declaration")
    print("host: schema=repl_lab mapping_version=repl-lab-read-v1 writer_role=repl_writer "
          "reader_role=repl_reader capabilities=[link, read_ref] (no write capability)")
    print("resources: warehouse->warehouses(id,tenant,scope,version,name:text); "
          "supplier->suppliers(same); product->products(id,tenant,scope,version,"
          "name:text,on_hand:bigint,target_stock:bigint,warehouse_id:text,supplier_id:text)")
    print("links: product.warehouse FK(tenant,warehouse_id)->warehouses(tenant,id) one/required;"
          " product.supplier FK(tenant,supplier_id)->suppliers(tenant,id) one/required")
    request = make_request(writer_dsn=writer_dsn, reader_dsn=reader_dsn)
    bound = bind_postgres(request, connect=factory)
    proof = dict(bound.proof.describe())
    print(f"proof: {proof}")

    session = bound.open_session(writable=False)
    provider = session.reader()
    print(f"[{rel()}] reader session opened role={session.role} writable={session.writable}")

    graph: BoundLinkGraph = bind_link_graph(link_model(), BINDINGS)
    routes = bound.link_routes(graph)
    authority = _Authority()

    # --- Typed reads + traversal per vector, compared to the observer. ---
    derived_expected = {
        ("lab", "lab"): {"product-1": 7, "product-2": 0},
        ("lab-cp1", "lab-cp1"): {"product-1": 5, "product-2": 0},
        ("lab-cp2", "lab-cp2"): {"product-1": 7, "product-2": 0},
    }
    sql_marks: dict[str, int] = {}
    try:
        for tenant, scope in VECTORS:
            principal = Principal(
                "binding-evidence", tenant,
                frozenset(f"{d.identity}.read" for d in (WAREHOUSE, SUPPLIER, PRODUCT)),
            )
            grants = grants_for(principal.identity, tenant, scope)
            snap = expected[(tenant, scope)]

            if (tenant, scope) == ("lab", "lab"):
                sql_marks["products"] = len(RECORDED)
            page = query(
                provider=provider, principal=principal, grant=grants[PRODUCT],
                from_=PRODUCT, target=Product, order=OrderBy("id"),
                count_requested=True, limit=20,
            )
            check(page.count == 2 and len(page.rows) == 2,
                  f"adapter {tenant}/{scope}: product count=2 rows=2 (out-of-scope invisible)")
            for row in page.rows:
                obs_row = snap[row.key]
                check(row.values["name"] == obs_row[1]
                      and type(row.values["on_hand"]) is int and row.values["on_hand"] == obs_row[2]
                      and type(row.values["target_stock"]) is int
                      and row.values["target_stock"] == obs_row[3]
                      and row.values["warehouse_id"] == obs_row[4]
                      and row.values["supplier_id"] == obs_row[5],
                      f"adapter {tenant}/{scope} {row.key}: typed fields exact vs observer")
                derived = max(0, int(row.values["target_stock"]) - int(row.values["on_hand"]))
                check(derived == derived_expected[(tenant, scope)][row.key],
                      f"adapter {tenant}/{scope} {row.key}: derived quantity {derived} matches contract")

            wh_page = query(
                provider=provider, principal=principal, grant=grants[WAREHOUSE],
                from_=WAREHOUSE, target=Warehouse, order=OrderBy("id"), limit=20,
            )
            check(len(wh_page.rows) == 1 and wh_page.rows[0].key == "warehouse-1"
                  and wh_page.rows[0].values["name"] == snap["product-1"][6],
                  f"adapter {tenant}/{scope}: warehouse typed read exact vs observer")

            su_page = query(
                provider=provider, principal=principal, grant=grants[SUPPLIER],
                from_=SUPPLIER, target=Supplier, order=OrderBy("id"), limit=20,
            )
            obs_supplier_ids = {r[5] for r in snap.values()}
            check({r.key for r in su_page.rows} == obs_supplier_ids,
                  f"adapter {tenant}/{scope}: supplier keys exact vs observer {sorted(obs_supplier_ids)}")

            # Predicate pushdown probes (V0 only): typed field + system id.
            if (tenant, scope) == ("lab", "lab"):
                sql_marks["predicate"] = len(RECORDED)
                ppage = query(
                    provider=provider, principal=principal, grant=grants[PRODUCT],
                    from_=PRODUCT, target=Product, order=OrderBy("id"),
                    predicate=Comparison("on_hand", ">", 5), limit=20,
                )
                check([r.key for r in ppage.rows] == ["product-2"],
                      "adapter V0 predicate on_hand>5: only product-2")
                ipage = query(
                    provider=provider, principal=principal, grant=grants[PRODUCT],
                    from_=PRODUCT, target=Product, order=OrderBy("id"),
                    predicate=Comparison("id", "==", "product-1"), limit=20,
                )
                check(len(ipage.rows) == 1 and ipage.rows[0].values["on_hand"] == 3,
                      "adapter V0 predicate id==product-1: on_hand=3 (not out-of-scope 99)")

            # Governed Link traversal through the PG route executor.
            for link_name, target_def, target_cls in (
                ("warehouse", WAREHOUSE, Warehouse),
                ("supplier", SUPPLIER, Supplier),
            ):
                edge = next(e for e in graph.outgoing(PRODUCT) if e.name == link_name)
                plan = plan_link_route(
                    graph, PRODUCT, (edge,), authority=authority,
                    capabilities=routes, max_hops=1,
                )
                policies = {
                    PRODUCT: QueryPolicy(
                        definition=PRODUCT, principal=principal.identity, tenant=tenant,
                        operations=frozenset({"projection"}),
                        fields={"projection": frozenset()},
                        revision=f"evidence-{PRODUCT.identity}",
                    ),
                    target_def: QueryPolicy(
                        definition=target_def, principal=principal.identity, tenant=tenant,
                        operations=frozenset({"projection"}),
                        fields={"projection": frozenset({"name"})},
                        revision=f"evidence-{target_def.identity}",
                    ),
                }
                if (tenant, scope) == ("lab", "lab") and link_name == "warehouse":
                    sql_marks["route"] = len(RECORDED)
                result = execute_link_route(
                    adapter=routes, plan=plan, principal=principal,
                    grants={PRODUCT: grants[PRODUCT], target_def: grants[target_def]},
                    policies=policies, target_type=target_cls, authority=authority,
                    # Generous wall-clock budget only: the lab tunnel makes each
                    # catalog recheck (new session + catalog queries) take seconds;
                    # expansion/row/work limits stay tight.
                    limits=LinkTraversalLimits(
                        max_depth=1, max_expansions=64, max_rows=16,
                        max_work_units=100_000, timeout_seconds=120,
                    ),
                )
                got = {(r.key, r.values["name"]) for r in result.rows}
                # Observer tuple: 4=warehouse_id, 5=supplier_id, 6=warehouse name, 7=supplier name.
                id_idx, name_idx = (4, 6) if link_name == "warehouse" else (5, 7)
                want = {(r[id_idx], r[name_idx]) for r in snap.values()}
                check(got == want,
                      f"adapter {tenant}/{scope} traverse {link_name}: {sorted(got)} == observer {sorted(want)}")
    finally:
        session.close()

    # --- Negative declarations must be refused clearly. ---
    print(f"[{rel()}] negative declarations (each must refuse, lab untouched)")
    expect_refused("wrong physical table", MappingDrift, lambda: bind_postgres(
        make_request(writer_dsn=writer_dsn, reader_dsn=reader_dsn, product_table="products_missing"),
        connect=factory))
    expect_refused("wrong on_hand column", CodecDrift, lambda: bind_postgres(
        make_request(writer_dsn=writer_dsn, reader_dsn=reader_dsn, on_hand_column="onhand"),
        connect=factory))
    expect_refused("swapped tenant/scope columns", TenancyDrift, lambda: bind_postgres(
        make_request(writer_dsn=writer_dsn, reader_dsn=reader_dsn,
                     product_tenant_column="scope", product_scope_column="tenant"),
        connect=factory))
    expect_refused("link FK without tenant column", RelationDrift, lambda: bind_postgres(
        make_request(writer_dsn=writer_dsn, reader_dsn=reader_dsn,
                     links=product_links(fk_columns=("warehouse_id",))),
        connect=factory))
    expect_refused("ATOMIC selected without ledger aux", CapabilityUnavailable, lambda: bind_postgres(
        make_request(writer_dsn=writer_dsn, reader_dsn=reader_dsn,
                     capabilities=READ_CAPABILITIES | {PostgresCapability.ATOMIC}),
        connect=factory))
    expect_refused("preflight with reader-role session", SessionInvalid, lambda: bind_postgres(
        make_request(writer_dsn=reader_dsn, reader_dsn=reader_dsn), connect=factory))

    read_only_bound = bind_postgres(
        make_request(writer_dsn=writer_dsn, reader_dsn=reader_dsn,
                     capabilities=frozenset({PostgresCapability.READ_REF})),
        connect=factory,
    )
    expect_refused("link_routes without LINK capability", CapabilityUnavailable,
                   lambda: read_only_bound.link_routes(graph))
    for cap in (PostgresCapability.ATOMIC, PostgresCapability.OUTBOX,
                PostgresCapability.APPROVAL, PostgresCapability.RELAY,
                PostgresCapability.FUNCTION):
        expect_refused(f"write/other capability {cap.value} not selected", CapabilityUnavailable,
                       lambda cap=cap: bound.require(cap))

    # --- Executed SQL + EXPLAIN classification (observed shapes only). ---
    print(f"[{rel()}] executed SQL shapes recorded on reader sessions")
    def dump_mark(
        name: str, nxt: int | None, table: str | None = None
    ) -> tuple[str, tuple[object, ...]]:
        start = sql_marks[name]
        chunk = RECORDED[start:nxt] if nxt is not None else RECORDED[start:]
        candidates: list[tuple[str, tuple[object, ...]]] = []
        for label, stmt, params in chunk:
            if label != "reader":
                continue
            print(f"SQL[{label}] {stmt} params={params!r}")
            if "ORDER BY" in stmt or "LEFT JOIN" in stmt:
                candidates.append((stmt, params))
        for stmt, params in candidates:
            if table is None or f'"{table}"' in stmt:
                return stmt, params
        return "", ()

    prod_stmt, prod_params = dump_mark("products", sql_marks.get("predicate"), table="products")
    dump_mark("predicate", sql_marks.get("route"))
    route_stmt, route_params = "", ()
    for label, stmt, params in RECORDED[sql_marks["route"]:]:
        if label != "reader":
            continue
        print(f"SQL[{label}] {stmt} params={params!r}")
        if "LEFT JOIN" in stmt:
            route_stmt, route_params = stmt, params
            break

    with psycopg.connect(observer_dsn) as obs:
        for label, stmt, params in (("products", prod_stmt, prod_params),
                                    ("link-route", route_stmt, route_params)):
            if not stmt:
                check(False, f"explain {label}: statement captured")
            print(f"EXPLAIN {label}: EXPLAIN {stmt} params={params!r}")
            for line in obs.execute("EXPLAIN " + stmt, params).fetchall():
                print(f"  plan[{label}] {line[0]}")

    # --- Final observer re-read: lab untouched by every probe above. ---
    print(f"[{rel()}] final observer re-read")
    with psycopg.connect(observer_dsn) as obs:
        orders, ledger, total_products = observer_counts(obs)
        check((orders, ledger, total_products) == (0, 0, 8),
              "final counts: 0 orders, 0 ledger, 8 products (no mutation)")
        snap = observer_snapshot(obs, "lab", "lab")
        check(snap == expected[("lab", "lab")], "final V0 snapshot identical to pre-adapter observer snapshot")

    print("ALL CHECKS PASSED (binding binds read-only; no write capability selected)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
