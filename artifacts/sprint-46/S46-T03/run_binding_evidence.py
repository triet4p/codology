"""Live evidence: Databricks read binding against the seeded lab tables.

Runs the product binding's typed read and declared-link traversal over a
real SQL warehouse through host-supplied statement executors backed by the
Databricks CLI Statement Execution API, then compares every row against an
independent hand-written observer (SELECT only, no adapter code) run before
and after. No statement in this script writes; authentication stays inside
the CLI profile and is never read or printed.

    uv run python artifacts/sprint-46/S46-T03/run_binding_evidence.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from codology.adapters.databricks.adapter import bind_databricks  # noqa: E402
from codology.adapters.databricks.binding import (  # noqa: E402
    DatabricksBindingRequest,
    DatabricksCapability,
    DatabricksHost,
    DatabricksLink,
    DatabricksResource,
)
from codology.adapters.databricks.declaration import (  # noqa: E402
    DatabricksBindingError,
    MappingDrift,
    PermissionRefused,
    SessionInvalid,
    WarehouseUnavailable,
)
from codology.adapters.value_codec import (  # noqa: E402
    CODEC_REVISION,
    FieldCodec,
    StorageProfile,
    ValueCodec,
)
from codology.model.value_types import LogicalType  # noqa: E402
from codology.read.query import OrderBy, Principal, QueryRequest, ReadGrant, query  # noqa: E402
from examples.replenishment.model import PRODUCT, SUPPLIER, WAREHOUSE, Product, Supplier, Warehouse  # noqa: E402

PROFILE = "codology-lab"
WAREHOUSE_ID = "0ece8c3a3b000035"
CATALOG = "codology_lab"
SCHEMA = "repl_lab_fixture"
PAIRS = (("lab", "lab"), ("lab-cp1", "lab-cp1"), ("lab-cp2", "lab-cp2"))
READER = "lab-reader"


def check(cond: bool, label: str) -> None:
    print(f"{'PASS' if cond else 'FAIL'} {label}", flush=True)
    if not cond:
        raise SystemExit(f"assertion failed: {label}")


def _param_type(value: object) -> tuple[str, str]:
    if type(value) is bool:
        return "BOOLEAN", "true" if value else "false"
    if type(value) is int:
        return "BIGINT", str(value)
    return "STRING", str(value)


class CliExecutor:
    """Host transport: one Statement API call per statement via the CLI."""

    def __init__(self, warehouse_id: str) -> None:
        self.warehouse_id = warehouse_id
        self.cli = shutil.which("databricks") or "databricks"
        self.issued: list[tuple[str, tuple[object, ...], str]] = []

    def execute(self, statement: str, parameters: tuple[object, ...]) -> list[tuple[object, ...]]:
        named = statement
        api_parameters = []
        for index, value in enumerate(parameters):
            kind, text = _param_type(value)
            api_parameters.append({"name": f"p{index}", "value": text, "type": kind})
            named = named.replace("?", f":p{index}", 1)
        payload = {
            "warehouse_id": self.warehouse_id,
            "catalog": CATALOG,
            "statement": named,
            "parameters": api_parameters,
            "wait_timeout": "50s",
            "disposition": "INLINE",
            "format": "JSON_ARRAY",
        }
        proc = subprocess.run(
            [
                self.cli, "api", "post", "/api/2.0/sql/statements",
                "--profile", PROFILE, "-o", "json", "--json", json.dumps(payload),
            ],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        text = (proc.stdout or "") + (proc.stderr or "")
        try:
            body = json.loads(proc.stdout)
        except (json.JSONDecodeError, TypeError):
            raise WarehouseUnavailable(
                f"statement transport failed without a parsable response: {text[:300]}"
            ) from None
        state = ((body.get("status") or {}).get("state") or "")
        if proc.returncode != 0 or state != "SUCCEEDED":
            message = str(((body.get("status") or {}).get("error") or {}).get("message") or text)
            lowered = message.lower()
            print(f"  SQL-FAILED state={state} message={message[:300]!r}", flush=True)
            if any(
                marker in lowered
                for marker in ("access_denied", "permission", "not authorized", "unauthorized")
            ):
                raise PermissionRefused("the source denied this read.")
            raise WarehouseUnavailable("the warehouse could not execute this read.")
        columns = (body.get("manifest") or {}).get("schema", {}).get("columns", [])
        kinds = [str(column.get("type_name") or "") for column in columns]
        raw_rows = (body.get("result") or {}).get("data_array") or []
        rows: list[tuple[object, ...]] = []
        for raw in raw_rows:
            values: list[object] = []
            for index, value in enumerate(raw):
                kind = kinds[index].upper() if index < len(kinds) else ""
                if value is None:
                    values.append(None)
                elif kind in ("LONG", "BIGINT", "INT", "SMALLINT", "TINYINT", "SHORT"):
                    values.append(int(value))
                elif kind == "BOOLEAN":
                    values.append(value is True or str(value).lower() == "true")
                else:
                    values.append(value)
            rows.append(tuple(values))
        statement_id = str(body.get("statement_id"))
        self.issued.append((statement, parameters, statement_id))
        print(
            f"  SQL[{statement_id}] rows={len(rows)} params={list(parameters)} :: {statement[:200]}",
            flush=True,
        )
        return rows

    def close(self) -> None:
        return None


def _text_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.TEXT, lambda value: isinstance(value, str), True, False)


def _int_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def _resources(product_table: str = "products") -> tuple[DatabricksResource, ...]:
    warehouse = DatabricksResource(
        ValueCodec(
            WAREHOUSE, CODEC_REVISION, StorageProfile.DATABRICKS, "warehouses",
            {"name": _text_field("name")}, {"name": "name"},
        ),
        "id", "tenant", "scope", "version",
    )
    supplier = DatabricksResource(
        ValueCodec(
            SUPPLIER, CODEC_REVISION, StorageProfile.DATABRICKS, "suppliers",
            {"name": _text_field("name")}, {"name": "name"},
        ),
        "id", "tenant", "scope", "version",
    )
    product = DatabricksResource(
        ValueCodec(
            PRODUCT, CODEC_REVISION, StorageProfile.DATABRICKS, product_table,
            {
                "name": _text_field("name"),
                "on_hand": _int_field("on_hand"),
                "target_stock": _int_field("target_stock"),
                "warehouse_id": _text_field("warehouse_id"),
                "supplier_id": _text_field("supplier_id"),
            },
            {
                "name": "name", "on_hand": "on_hand", "target_stock": "target_stock",
                "warehouse_id": "warehouse_id", "supplier_id": "supplier_id",
            },
        ),
        "id", "tenant", "scope", "version",
        (
            DatabricksLink(
                "warehouse", WAREHOUSE, "one", False, "source",
                ("tenant", "warehouse_id"), ("tenant", "id"),
            ),
            DatabricksLink(
                "supplier", SUPPLIER, "one", False, "source",
                ("tenant", "supplier_id"), ("tenant", "id"),
            ),
        ),
    )
    return (warehouse, supplier, product)


def _request(caller: str, *, product_table: str = "products", warehouse_id: str = WAREHOUSE_ID,
             principal: str | None = None) -> DatabricksBindingRequest:
    return DatabricksBindingRequest(
        DatabricksHost(CATALOG, SCHEMA, warehouse_id, "lab-read-v1", principal or caller),
        _resources(product_table),
        frozenset({DatabricksCapability.READ_REF, DatabricksCapability.LINK}),
    )


def _observer(executor: CliExecutor) -> dict[tuple[str, str], dict]:
    """Independent hand-written SELECT oracle; no adapter code involved."""
    rows = executor.execute(
        f"""SELECT p.tenant, p.scope, p.id, p.name, p.on_hand, p.target_stock,
               w.id AS warehouse_id, w.name AS warehouse_name,
               s.id AS supplier_id, s.name AS supplier_name,
               GREATEST(0, p.target_stock - p.on_hand) AS expected_quantity
            FROM {CATALOG}.{SCHEMA}.products p
            JOIN {CATALOG}.{SCHEMA}.warehouses w
              ON w.tenant = p.tenant AND w.scope = p.scope AND w.id = p.warehouse_id
            JOIN {CATALOG}.{SCHEMA}.suppliers s
              ON s.tenant = p.tenant AND s.scope = p.scope AND s.id = p.supplier_id
            WHERE (p.tenant = 'lab' AND p.scope = 'lab')
               OR (p.tenant = 'lab-cp1' AND p.scope = 'lab-cp1')
               OR (p.tenant = 'lab-cp2' AND p.scope = 'lab-cp2')
            ORDER BY p.tenant, p.id""",
        (),
    )
    expected: dict[tuple[str, str], dict] = {}
    for row in rows:
        expected[(str(row[0]), str(row[2]))] = {
            "scope": row[1], "name": row[3], "on_hand": row[4], "target_stock": row[5],
            "warehouse_id": row[6], "warehouse_name": row[7],
            "supplier_id": row[8], "supplier_name": row[9], "quantity": row[10],
        }
    counts = executor.execute(
        f"SELECT (SELECT COUNT(*) FROM {CATALOG}.{SCHEMA}.purchase_orders),"
        f" (SELECT COUNT(*) FROM {CATALOG}.{SCHEMA}.request_ledger)",
        (),
    )
    orders, ledger = int(counts[0][0]), int(counts[0][1])
    print(f"observer rows={len(expected)} purchase_orders={orders} request_ledger={ledger}", flush=True)
    check(len(expected) == 6, "observer sees exactly the six in-scope products")
    check(orders == 0 and ledger == 0, "observer sees zero orders and zero ledger rows")
    return expected


def _literal(statement: str, parameters: tuple[object, ...]) -> str:
    rendered = statement
    for value in parameters:
        literal = f"'{value}'" if isinstance(value, str) else str(value)
        rendered = rendered.replace("?", literal, 1)
    return rendered


def main() -> int:
    t0 = time.monotonic()
    print(f"profile={PROFILE} warehouse={WAREHOUSE_ID} source={CATALOG}.{SCHEMA}", flush=True)
    executor = CliExecutor(WAREHOUSE_ID)
    caller_rows = executor.execute("SELECT current_user()", ())
    caller = str(caller_rows[0][0])
    print(f"observer caller={caller!r}", flush=True)

    print("[observer-before] independent SELECT oracle", flush=True)
    expected = _observer(executor)

    print("[binding] preflight against the live Unity Catalog", flush=True)
    bound = bind_databricks(_request(caller), connect=lambda: executor)
    print(f"proof={dict(bound.proof.describe())}", flush=True)
    check(
        bound.proof.resources.get("replenishment.product@1.0.0")
        == f"{CATALOG}.{SCHEMA}.products",
        "proof pins product source as catalog.schema.table",
    )

    session = bound.open_session()
    provider = session.reader()
    try:
        for tenant, scope in PAIRS:
            print(f"[read:{tenant}/{scope}] governed typed read + link traversal", flush=True)
            definitions = (WAREHOUSE, SUPPLIER, PRODUCT)
            principal = Principal(
                READER, tenant,
                frozenset(f"{d.identity}.read" for d in definitions),
            )
            grants = {
                d: ReadGrant(READER, d, tenant, (scope,), f"{d.identity}.read")
                for d in definitions
            }
            page = query(
                provider=provider, principal=principal, grant=grants[PRODUCT],
                from_=PRODUCT, target=Product, order=OrderBy("id"), count_requested=True,
            )
            check(page.count == 2, f"{tenant}: governed count is 2")
            check(len(page.rows) == 2, f"{tenant}: exactly two products visible in scope")
            for row in page.rows:
                warehouse = provider.traverse(row, "warehouse", grants[WAREHOUSE])
                supplier = provider.traverse(row, "supplier", grants[SUPPLIER])
                assert warehouse is not None and supplier is not None
                quantity = max(0, int(row.values["target_stock"]) - int(row.values["on_hand"]))
                got = {
                    "scope": scope,
                    "name": row.values["name"],
                    "on_hand": row.values["on_hand"],
                    "target_stock": row.values["target_stock"],
                    "warehouse_id": warehouse.key,
                    "warehouse_name": warehouse.values["name"],
                    "supplier_id": supplier.key,
                    "supplier_name": supplier.values["name"],
                    "quantity": quantity,
                }
                want = expected[(tenant, row.key)]
                print(f"  adapter row={row.key} {got}", flush=True)
                check(got == want, f"{tenant}/{row.key}: adapter row matches independent observer")

        print("[pushdown] EXPLAIN of one adapter-issued product read with literal parameters", flush=True)
        fetch = next(
            (stmt, params) for stmt, params, _sid in reversed(executor.issued)
            if "ORDER BY" in stmt and "`products`" in stmt and "tenant" in stmt
        )
        plan_rows = executor.execute(f"EXPLAIN {_literal(*fetch)}", ())
        for plan_row in plan_rows[:40]:
            print(f"  plan: {plan_row[0]}", flush=True)
        check(bool(plan_rows), "warehouse returned an execution plan for the adapter read")

        print("[fail-closed] wrong physical mapping", flush=True)
        try:
            bind_databricks(_request(caller, product_table="products_missing"), connect=lambda: executor)
            check(False, "missing mapped table refuses the binding")
        except MappingDrift as error:
            print(f"  refused MappingDrift: {error}", flush=True)
            check(True, "missing mapped table refuses the binding (MappingDrift)")

        print("[fail-closed] wrong reader identity pin", flush=True)
        try:
            bind_databricks(
                _request(caller, principal="nobody@example.invalid"), connect=lambda: executor
            )
            check(False, "reader principal mismatch refuses the binding")
        except SessionInvalid as error:
            print(f"  refused SessionInvalid: {error}", flush=True)
            check(True, "reader principal mismatch refuses the binding (SessionInvalid)")

        print("[fail-closed] undeclared traversal link", flush=True)
        page = provider.fetch(
            QueryRequest(
                definition=PRODUCT,
                grant=ReadGrant(READER, PRODUCT, "lab", ("lab",), f"{PRODUCT.identity}.read"),
                predicate=None, order=OrderBy("id"), after=None, limit=1,
                count_requested=False, traverse=None, cursor_scope="",
            )
        )
        try:
            provider.traverse(
                page.rows[0], "product",
                ReadGrant(READER, PRODUCT, "lab", ("lab",), f"{PRODUCT.identity}.read"),
            )
            check(False, "undeclared link traversal refuses")
        except DatabricksBindingError as error:
            print(f"  refused {type(error).__name__}: {error}", flush=True)
            check(True, "undeclared link traversal refuses")

        print("[fail-closed] bogus warehouse id (warehouse failure class)", flush=True)
        bogus = CliExecutor("0bogus0000000000")
        try:
            bind_databricks(_request(caller, warehouse_id="0bogus0000000000"), connect=lambda: bogus)
            check(False, "unknown warehouse refuses the binding")
        except WarehouseUnavailable as error:
            print(f"  refused WarehouseUnavailable: {error}", flush=True)
            check(True, "unknown warehouse refuses the binding (WarehouseUnavailable)")
        except PermissionRefused as error:  # pragma: no cover - classification guard
            print(f"  refused PermissionRefused: {error}", flush=True)
            check(False, "warehouse failure must not be misclassified as permission")

        print("[permission] live UC-denied source: not evaluated (see attempt record)", flush=True)
    finally:
        session.close()

    print("[observer-after] independent SELECT oracle, unchanged sources", flush=True)
    after = _observer(executor)
    check(after == expected, "observer rows are unchanged after adapter reads (no mutation)")

    statements = executor.issued
    print(f"adapter+observer statements issued={len(statements)} "
          f"in {time.monotonic() - t0:.1f}s (statement_ids in SQL[...] lines above)", flush=True)
    print("RESULT: PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
