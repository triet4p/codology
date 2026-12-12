"""Live evidence: P0 entry over the Databricks lab read profile.

Reproduction (secret-free; the host Databricks CLI profile ``codology-lab``
holds the only authentication and stays inside the CLI):

    uv run --locked --no-dev python artifacts/sprint-46/S46-T04/run_profile_evidence.py

What this proves, without creating any order:

1. An independent hand-written SQL observer (SELECT only, no adapter code)
   snapshots vectors V0/V1/V2, constrained-row counts and order/ledger
   counts BEFORE and AFTER every run below.
2. The common CLI ``read --profile databricks-lab`` /
   ``decide --profile databricks-lab`` (spawned as real subprocesses)
   returns exactly the observer's V0 rows and contract quantities.
3. The same shared read/decide wiring over counterpart scopes V1 (one
   input changed) and V2 (one Link target changed) matches the observer.
4. The portable Function whole-set/page bounds scenario (the sealed
   ``tests/test_portable_read_bounds.py`` exercise) refuses whole-set,
   ungranted-page, mid-walk-revoked and undeclared reads over the
   Databricks provider while the granted typed read passes.
5. Binding vs warehouse error classes stay distinct live: a bogus
   warehouse is ``WarehouseUnavailable``, a wrong reader pin is
   ``SessionInvalid`` and a missing mapped table is ``MappingDrift``.
   A live UC-denied source is not claimed: no second principal is
   granted on this lab (see the task record).
6. A fresh SQLite fixture through ``read/decide --db`` matches the same
   oracle under the same interpreter, with the Databricks connector
   absent from ``sys.modules``.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sqlite3
import subprocess
import sys
import time
import types
from dataclasses import asdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

from codology.adapters.databricks.adapter import bind_databricks  # noqa: E402
from codology.adapters.databricks.binding import (  # noqa: E402
    DatabricksBindingRequest,
    DatabricksCapability,
    DatabricksHost,
    DatabricksLink,
    DatabricksResource,
)
from codology.adapters.databricks.declaration import (  # noqa: E402
    MappingDrift,
    SessionInvalid,
)
from codology.adapters.value_codec import CODEC_REVISION, FieldCodec, StorageProfile, ValueCodec  # noqa: E402
from codology.model.value_types import LogicalType  # noqa: E402
from codology.read.query import Principal  # noqa: E402
from examples.replenishment.binding import ProfileRefused  # noqa: E402
from examples.replenishment.databricks_profile import bind_databricks_lab_read  # noqa: E402
from examples.replenishment.decision import decide_wiring  # noqa: E402
from examples.replenishment.fixture import create_fixture_database  # noqa: E402
from examples.replenishment.model import PRODUCT, SUPPLIER, WAREHOUSE  # noqa: E402
from examples.replenishment.read import read_inventory_from_wiring  # noqa: E402
from examples.replenishment.read_profile import bind_read_profile  # noqa: E402

PROFILE = "codology-lab"
WAREHOUSE_ID = "0ece8c3a3b000035"
CATALOG = "codology_lab"
SCHEMA = "repl_lab_fixture"
PAIRS = (("lab", "lab"), ("lab-cp1", "lab-cp1"), ("lab-cp2", "lab-cp2"))

PASS_COUNT = 0


def check(condition: bool, label: str) -> None:
    global PASS_COUNT
    print(f"{'PASS' if condition else 'FAIL'} {label}", flush=True)
    if condition:
        PASS_COUNT += 1
    if not condition:
        raise SystemExit(f"assertion failed: {label}")


def _param_type(value: object) -> tuple[str, str]:
    if type(value) is bool:
        return "BOOLEAN", "true" if value else "false"
    if type(value) is int:
        return "BIGINT", str(value)
    return "STRING", str(value)


class ObserverExecutor:
    """Independent transport: hand-written SELECTs over the Statement API."""

    def __init__(self, warehouse_id: str) -> None:
        self.warehouse_id = warehouse_id
        self.cli = shutil.which("databricks") or "databricks"
        self.issued: list[str] = []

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
                self.cli,
                "api",
                "post",
                "/api/2.0/sql/statements",
                "--profile",
                PROFILE,
                "-o",
                "json",
                "--json",
                json.dumps(payload),
            ],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        try:
            body = json.loads(proc.stdout)
        except (json.JSONDecodeError, TypeError):
            raise RuntimeError(
                f"observer transport failed: {(proc.stdout + proc.stderr)[:300]!r}"
            ) from None
        state = str(((body.get("status") or {}).get("state") or ""))
        if proc.returncode != 0 or state != "SUCCEEDED":
            message = str(((body.get("status") or {}).get("error") or {}).get("message") or "")
            raise RuntimeError(f"observer statement failed state={state}: {message[:300]}")
        columns = (body.get("manifest") or {}).get("schema", {}).get("columns", [])
        kinds = [str(column.get("type_name") or "").upper() for column in columns]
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
        self.issued.append(str(body.get("statement_id")))
        return rows

    def close(self) -> None:
        return None


def observer_snapshot(executor: ObserverExecutor) -> dict:
    rows = executor.execute(
        f"""SELECT p.tenant, p.scope, p.id, p.name, p.on_hand, p.target_stock,
               w.id AS warehouse_id, w.name AS warehouse_name,
               s.id AS supplier_id, s.name AS supplier_name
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
    pairs: dict[tuple[str, str], list[tuple]] = {}
    for row in rows:
        pairs.setdefault((str(row[0]), str(row[1])), []).append(row)
    counts_rows = executor.execute(
        f"SELECT (SELECT COUNT(*) FROM {CATALOG}.{SCHEMA}.products),"
        f" (SELECT COUNT(*) FROM {CATALOG}.{SCHEMA}.products"
        f"   WHERE tenant = 'lab' AND scope = 'other'),"
        f" (SELECT COUNT(*) FROM {CATALOG}.{SCHEMA}.products"
        f"   WHERE tenant = 'other' AND scope = 'lab'),"
        f" (SELECT COUNT(*) FROM {CATALOG}.{SCHEMA}.purchase_orders),"
        f" (SELECT COUNT(*) FROM {CATALOG}.{SCHEMA}.request_ledger)",
        (),
    )
    counts = tuple(int(value) for value in counts_rows[0])
    return {"pairs": pairs, "counts": counts}


def expected_products(snapshot: dict, tenant: str, scope: str) -> list[dict]:
    return [
        {
            "id": str(r[2]),
            "name": r[3],
            "on_hand": int(r[4]),
            "target_stock": int(r[5]),
            "warehouse": {"id": str(r[6]), "name": r[7]},
            "supplier": {"id": str(r[8]), "name": r[9]},
        }
        for r in sorted(snapshot["pairs"][(tenant, scope)], key=lambda row: str(row[2]))
    ]


def expected_proposals(snapshot: dict, tenant: str, scope: str) -> list[dict]:
    proposals: list[dict] = []
    for product in expected_products(snapshot, tenant, scope):
        quantity = max(0, product["target_stock"] - product["on_hand"])
        proposals.append(
            {
                "product": {"id": product["id"], "name": product["name"]},
                "warehouse": product["warehouse"],
                "supplier": product["supplier"],
                "on_hand": product["on_hand"],
                "target_stock": product["target_stock"],
                "quantity": quantity,
                "reason": "thiếu hàng" if quantity > 0 else "đã đủ",
            }
        )
    return proposals


def run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "examples.replenishment", *arguments],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )


def _text_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.TEXT, lambda value: isinstance(value, str), True, False)


def _int_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def _probe_resources(product_table: str = "products") -> tuple[DatabricksResource, ...]:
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


def _probe_request(
    caller: str, *, product_table: str = "products", principal: str | None = None
) -> DatabricksBindingRequest:
    return DatabricksBindingRequest(
        DatabricksHost(CATALOG, SCHEMA, WAREHOUSE_ID, "lab-read-v1", principal or caller),
        _probe_resources(product_table),
        frozenset({DatabricksCapability.READ_REF, DatabricksCapability.LINK}),
    )


class _PytestRaises:
    """Minimal stand-in so the sealed bounds module loads without pytest."""

    def __init__(self, expected: type[BaseException]) -> None:
        self._expected = expected
        self.value: BaseException | None = None

    def __enter__(self) -> _PytestRaises:
        return self

    def __exit__(self, exc_type: object, exc: BaseException | None, tb: object) -> bool:
        if exc_type is not None and isinstance(exc_type, type) and issubclass(exc_type, self._expected):
            self.value = exc
            return True
        return False


def load_portable_bounds() -> types.ModuleType:
    if importlib.util.find_spec("pytest") is None:
        stub = types.ModuleType("pytest")
        stub.raises = _PytestRaises  # type: ignore[attr-defined]
        stub.skip = lambda reason="": (_ for _ in ()).throw(RuntimeError(reason))  # type: ignore[attr-defined]
        sys.modules["pytest"] = stub
    path = REPO_ROOT / "tests" / "test_portable_read_bounds.py"
    spec = importlib.util.spec_from_file_location("portable_read_bounds", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def sqlite_observer(database: Path) -> tuple[int, int]:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        orders = int(connection.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0])
        ledger = int(connection.execute("SELECT COUNT(*) FROM request_ledger").fetchone()[0])
    finally:
        connection.close()
    return orders, ledger


def main() -> int:
    started = time.monotonic()
    print(f"profile={PROFILE} warehouse={WAREHOUSE_ID} source={CATALOG}.{SCHEMA}", flush=True)
    observer = ObserverExecutor(WAREHOUSE_ID)
    caller_rows = observer.execute("SELECT current_user()", ())
    caller = str(caller_rows[0][0])
    print(f"observer caller={caller!r}", flush=True)

    print("[observer-before] independent SELECT oracle", flush=True)
    before = observer_snapshot(observer)
    total, other_scope, other_tenant, orders, ledger = before["counts"]
    print(
        f"observer counts products_total={total} lab/other={other_scope} "
        f"other/lab={other_tenant} purchase_orders={orders} request_ledger={ledger}",
        flush=True,
    )
    check(
        all(len(before["pairs"][pair]) == 2 for pair in PAIRS),
        "observer sees exactly two products in each of V0/V1/V2",
    )
    check(
        other_scope >= 1 and other_tenant >= 1,
        "observer proves constrained rows exist outside the granted pair",
    )
    check(orders == 0 and ledger == 0, "observer sees zero orders and zero ledger rows")

    print("[cli] read/decide --profile databricks-lab (real subprocesses)", flush=True)
    read_completed = run_cli("read", "--profile", "databricks-lab")
    check(read_completed.returncode == 0, f"CLI read exits 0 (stderr={read_completed.stderr[:200]!r})")
    check(read_completed.stderr == "", "CLI read stderr is empty")
    read_json = json.loads(read_completed.stdout)
    check(
        read_json == {"products": expected_products(before, "lab", "lab")},
        "CLI read JSON matches observer V0 field-for-field",
    )
    decide_completed = run_cli("decide", "--profile", "databricks-lab")
    check(decide_completed.returncode == 0, "CLI decide exits 0")
    check(decide_completed.stderr == "", "CLI decide stderr is empty")
    decide_json = json.loads(decide_completed.stdout)
    check(
        decide_json == {"proposals": expected_proposals(before, "lab", "lab")},
        "CLI decide JSON matches observer V0 + contract quantities (7/0)",
    )
    quantities = [p["quantity"] for p in decide_json["proposals"]]
    check(quantities == [7, 0], f"CLI decide quantities are 7/0 (got {quantities})")

    print("[wiring] counterpart scopes V1/V2 over the shared wiring", flush=True)
    for tenant, scope in (("lab-cp1", "lab-cp1"), ("lab-cp2", "lab-cp2")):
        wiring = bind_read_profile("databricks-lab", tenant=tenant, scope=scope)
        try:
            products = [asdict(p) for p in read_inventory_from_wiring(wiring)]
            proposals = [asdict(p) for p in decide_wiring(wiring)]
        finally:
            wiring.close()
        label = f"{tenant}/{scope}"
        check(products == expected_products(before, tenant, scope), f"{label}: wiring read matches observer")
        check(
            proposals == expected_proposals(before, tenant, scope),
            f"{label}: wiring decide matches observer",
        )

    print("[bounds] portable whole-set/page exercise over the Databricks provider", flush=True)
    bounds = load_portable_bounds()
    wiring = bind_read_profile("databricks-lab")
    try:
        principal = Principal(
            wiring.principal.identity,
            wiring.principal.tenant,
            frozenset({*wiring.principal.permissions, bounds._INVOKE}),
        )
        backend = bounds._Backend(
            principal=principal,
            grants=wiring.grants,
            provider=wiring.provider,
            expected_shortage=7,
            expected_granted_rows=2,
        )
        bounds._exercise(backend)
    finally:
        wiring.close()
    check(True, "whole-set/page/undeclared/revoked/missing-invoke all refused, typed read passed")

    print("[errors] warehouse vs binding failure classes (live)", flush=True)
    try:
        bind_databricks_lab_read(warehouse_id="0bogus0000000000")
        check(False, "bogus warehouse refuses the profile binding")
    except ProfileRefused as exc:
        check("WarehouseUnavailable" in str(exc), f"bogus warehouse is WarehouseUnavailable: {exc}")
    try:
        bind_databricks(_probe_request(caller, principal="nobody@example.invalid"), connect=lambda: observer)
        check(False, "wrong reader pin refuses the binding")
    except SessionInvalid as exc:
        check(True, f"wrong reader pin is SessionInvalid (binding class): {exc}")
    try:
        bind_databricks(_probe_request(caller, product_table="products_missing"), connect=lambda: observer)
        check(False, "missing mapped table refuses the binding")
    except MappingDrift as exc:
        check(True, f"missing mapped table is MappingDrift (binding class): {exc}")
    print(
        "note: a live UC-denied source is not evaluated here; no second "
        "principal is granted on this lab (task record states why)",
        flush=True,
    )

    print("[selector] fail-closed CLI selection cases", flush=True)
    selector_cases = [
        (("read", "--profile", "no-such-profile"), 2, "invalid choice"),
        (("decide", "--db", "some-file.sqlite", "--profile", "databricks-lab"), 2, "exactly one of"),
        (("read",), 2, "exactly one of"),
        (("order", "--db", "some-file.sqlite", "--request-key", "k", "--profile", "databricks-lab"), 2, "unrecognized arguments"),
    ]
    for arguments, expected_exit, needle in selector_cases:
        completed = run_cli(*arguments)
        label = " ".join(arguments)
        check(completed.returncode == expected_exit, f"{label}: exit {expected_exit}")
        check(needle in completed.stderr, f"{label}: stderr names {needle!r}")
        check(completed.stdout == "", f"{label}: stdout empty (no leaked data)")

    print("[sqlite] fresh fixture through --db under the same interpreter", flush=True)
    scratch = REPO_ROOT / ".tmp"
    scratch.mkdir(exist_ok=True)
    database = scratch / f"s46-t04-evidence-{int(time.time())}.sqlite"
    create_fixture_database(database)
    sqlite_before = sqlite_observer(database)
    sqlite_read = run_cli("read", "--db", str(database))
    check(sqlite_read.returncode == 0, "SQLite read exits 0")
    check(
        json.loads(sqlite_read.stdout) == read_json,
        "SQLite read JSON equals Databricks V0 JSON field-for-field",
    )
    sqlite_decide = run_cli("decide", "--db", str(database))
    check(sqlite_decide.returncode == 0, "SQLite decide exits 0")
    check(
        json.loads(sqlite_decide.stdout) == decide_json,
        "SQLite decide JSON equals Databricks V0 JSON field-for-field",
    )
    check(sqlite_observer(database) == sqlite_before == (0, 0), "SQLite observer unchanged (0 orders/ledger)")

    print("[boundary] entry imports need no Databricks SDK", flush=True)
    probe_code = (
        "import importlib.util, json, sys;"
        "import examples.replenishment.__main__, examples.replenishment.read_profile,"
        " examples.replenishment.databricks_profile;"
        "spec = None\n"
        "try:\n spec = importlib.util.find_spec('databricks.sql')\n"
        "except ModuleNotFoundError:\n spec = None\n"
        "print(json.dumps({'in_modules': 'databricks.sql' in sys.modules, "
        "'spec_present': spec is not None}))"
    )
    probe = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    check(probe.returncode == 0, f"import probe exits 0 (stderr={probe.stderr[:200]!r})")
    probe_json = json.loads(probe.stdout.strip().splitlines()[-1])
    check(
        probe_json == {"in_modules": False, "spec_present": False},
        "databricks.sql neither imported nor installed in this interpreter",
    )
    check("databricks.sql" not in sys.modules, "evidence process itself never imported the SDK")

    print("[observer-after] independent SELECT oracle, unchanged sources", flush=True)
    after = observer_snapshot(observer)
    check(after == before, "observer snapshot identical after all runs (no mutation)")

    elapsed = time.monotonic() - started
    print(
        f"observer statements issued={len(observer.issued)} in {elapsed:.1f}s",
        flush=True,
    )
    print(f"RESULT: PASS ({PASS_COUNT} checks)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
