"""Static + fixture checks for the Codology Databricks skill, plus a gated live leg.

Run from the repository root::

    uv run --locked --no-dev python skills/codology-databricks/scripts/verify_databricks.py

Static legs (no server, no credential, no network):

1. no ``databricks`` extra is declared in ``pyproject.toml``
2. importing ``codology`` needs no connector (``databricks.sql`` not pulled in)
3. the sample host config carries placeholders only, no real token/endpoint
4. profile selection is fail-closed: both/neither selector -> exit 2,
   unknown profile -> exit 2 (all refused before any backend is tried)

Fixture leg (in-memory only): the real ``bind_databricks`` preflight, a
governed read, and one declared-link traversal run against a fake
``StatementExecutor`` warehouse defined below — the same pattern as
``tests/test_databricks_binding.py``. This proves binding/read/traverse
*mechanics*. It is **not** a workspace connection and is labelled
``fixture`` in every line it prints. The leg also exercises the refusal
classes (writable session, LINK without READ_REF, no transport, catalog
drift, undeclared link).

Live leg: attempted **only** when ``CODOLOGY_DATABRICKS_LIVE=1`` is set in
the environment — the operator's explicit statement that a real workspace
was granted for this environment (host Databricks CLI logged in as
``codology-lab``, or a host connector setup). It then runs the read-only
``databricks-lab`` profile check; no write capability exists on that
route. When the variable is unset the live leg prints ``BLOCKED`` and the
script still exits 0 on the static + fixture legs; the final line
distinguishes that PASS from live proof, so a fixture pass is never
mistaken for a workspace proof. The script never sets the variable,
never reads a credential, and never prints a statement result beyond the
lab product keys it checks.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import cast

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
    CapabilityUnavailable,
    CodecDrift,
    MappingDrift,
    WarehouseUnavailable,
)
from codology.adapters.value_codec import CODEC_REVISION, FieldCodec, StorageProfile, ValueCodec  # noqa: E402
from codology.model.snapshot import DefinitionKey  # noqa: E402
from codology.model.value_types import LogicalType  # noqa: E402
from codology.read.query import (  # noqa: E402
    Comparison,
    OrderBy,
    Principal,
    QueryRequest,
    ReadGrant,
    query,
)

LIVE_ENV = "CODOLOGY_DATABRICKS_LIVE"


def fail(message: str) -> None:
    raise SystemExit(f"FAIL: {message}")


def run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "examples.replenishment", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def expect(proc: subprocess.CompletedProcess[str], code: int, needle: str, step: str) -> None:
    output = proc.stdout + proc.stderr
    if proc.returncode != code:
        fail(f"{step}: expected exit {code}, got {proc.returncode}:\n{output}")
    if needle not in output:
        fail(f"{step}: expected {needle!r} in output:\n{output}")
    print(f"observed[{step}]: exit {code}, saw {needle!r}")


def static_no_extra() -> None:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = data["project"]["optional-dependencies"]
    declared = [dep for deps in extras.values() for dep in deps]
    if "databricks" in extras or any("databricks" in dep for dep in declared):
        fail(f"static-no-extra: unexpected databricks extra in {sorted(extras)!r}")
    print(
        "observed[static-no-extra]: no databricks extra declared "
        f"(extras: {', '.join(sorted(extras))}); lab route needs none, "
        "connector route is host-installed"
    )


def static_base_import() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, codology; "
            "print(codology.__version__); "
            "print('connector-imported' if 'databricks.sql' in sys.modules else 'no-connector')",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or "no-connector" not in proc.stdout:
        fail(
            "static-base-import: expected clean codology import without the connector:\n"
            f"{proc.stdout}{proc.stderr}"
        )
    version = proc.stdout.strip().splitlines()[0]
    print(f"observed[static-base-import]: codology {version} imported, no SQL connector pulled in")


def static_sample_config() -> None:
    path = REPO_ROOT / "skills" / "codology-databricks" / "references" / "host-config.example.py"
    text = path.read_text(encoding="utf-8")
    for token in (
        "<catalog-name>",
        "<schema-name>",
        "<warehouse-id>",
        "<mapping-version>",
        "<server-hostname>",
        "<http-path>",
        "<access-token>",
    ):
        if token not in text:
            fail(f"static-sample-config: missing placeholder {token!r}")
    assignment = r'(?:access_token|server_hostname|http_path|warehouse_id)\s*=\s*"([^"]*)"'
    for secret in re.findall(assignment, text):
        if "<" not in secret or ">" not in secret:
            fail(f"static-sample-config: value without placeholders looks real: {secret!r}")
    print("observed[static-sample-config]: placeholders only, no real token/endpoint/warehouse")


def static_selection() -> None:
    expect(
        run_cli(["read", "--db", ".tmp/unused.sqlite", "--profile", "databricks-lab"]),
        2,
        "exactly one of --db or --profile",
        "both-selectors",
    )
    expect(run_cli(["read"]), 2, "exactly one of --db or --profile", "no-selector")
    expect(run_cli(["read", "--profile", "nope-lab"]), 2, "invalid choice", "unknown-profile")
    print("observed[static-selection]: selection is fail-closed, no fallback backend")


# --- Fixture leg: in-memory fake warehouse (no network, no credential) ---
#
# Pattern follows tests/test_databricks_binding.py's _Hub: one shared fake
# state behind an executor factory, answering current_user(), the
# information_schema probes, the counting proofs, and projected selects.
# Fixture values below are synthetic demo data, not a workspace.

_WAREHOUSE = DefinitionKey("inventory.warehouse", "1.0.0")
_SUPPLIER = DefinitionKey("inventory.supplier", "1.0.0")
_PRODUCT = DefinitionKey("inventory.product", "1.0.0")
_READER = "fixture-reader"
_COLUMNS: dict[str, list[tuple[str, str, str]]] = {
    "warehouses": [
        ("id", "STRING", "NO"),
        ("tenant", "STRING", "NO"),
        ("scope", "STRING", "NO"),
        ("name", "STRING", "NO"),
        ("version", "LONG", "NO"),
    ],
    "suppliers": [
        ("id", "STRING", "NO"),
        ("tenant", "STRING", "NO"),
        ("scope", "STRING", "NO"),
        ("name", "STRING", "NO"),
        ("version", "LONG", "NO"),
    ],
    "products": [
        ("id", "STRING", "NO"),
        ("tenant", "STRING", "NO"),
        ("scope", "STRING", "NO"),
        ("name", "STRING", "NO"),
        ("warehouse_id", "STRING", "NO"),
        ("supplier_id", "STRING", "NO"),
        ("on_hand", "LONG", "NO"),
        ("target_stock", "LONG", "NO"),
        ("version", "LONG", "NO"),
    ],
}


class _Product:
    identity = _PRODUCT.identity
    version = _PRODUCT.version


def _text_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.TEXT, lambda value: isinstance(value, str), True, False)


def _int_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def _codec(definition: DefinitionKey, table: str, fields: dict[str, FieldCodec]) -> ValueCodec:
    return ValueCodec(
        definition,
        CODEC_REVISION,
        StorageProfile.DATABRICKS,
        table,
        fields,
        {name: name for name in fields},
    )


def _resources() -> tuple[DatabricksResource, ...]:
    warehouse = DatabricksResource(
        _codec(_WAREHOUSE, "warehouses", {"name": _text_field("name")}),
        "id",
        "tenant",
        "scope",
        "version",
    )
    supplier = DatabricksResource(
        _codec(_SUPPLIER, "suppliers", {"name": _text_field("name")}),
        "id",
        "tenant",
        "scope",
        "version",
    )
    product = DatabricksResource(
        _codec(
            _PRODUCT,
            "products",
            {
                "name": _text_field("name"),
                "on_hand": _int_field("on_hand"),
                "target_stock": _int_field("target_stock"),
                "warehouse_id": _text_field("warehouse_id"),
                "supplier_id": _text_field("supplier_id"),
            },
        ),
        "id",
        "tenant",
        "scope",
        "version",
        (
            DatabricksLink(
                "warehouse",
                _WAREHOUSE,
                "one",
                False,
                "source",
                ("tenant", "warehouse_id"),
                ("tenant", "id"),
            ),
            DatabricksLink(
                "supplier",
                _SUPPLIER,
                "one",
                False,
                "source",
                ("tenant", "supplier_id"),
                ("tenant", "id"),
            ),
        ),
    )
    return (warehouse, supplier, product)


def _request(
    capabilities: frozenset[DatabricksCapability] | None = None,
) -> DatabricksBindingRequest:
    return DatabricksBindingRequest(
        DatabricksHost(
            "fixture_catalog", "fixture_schema", "fixture-warehouse", "fixture-v1", _READER
        ),
        _resources(),
        frozenset({DatabricksCapability.READ_REF, DatabricksCapability.LINK})
        if capabilities is None
        else capabilities,
    )


class _Hub:
    """Shared fake-warehouse state behind one executor factory (fixture only)."""

    def __init__(self) -> None:
        self.principal = _READER
        self.type_overrides: dict[tuple[str, str], str] = {}
        self.count = 2
        self.rows: dict[str, list[dict[str, object]]] = {
            "products": [
                {
                    "id": "product-1",
                    "tenant": "lab",
                    "scope": "lab",
                    "version": 1,
                    "name": "Widget",
                    "warehouse_id": "warehouse-1",
                    "supplier_id": "supplier-1",
                    "on_hand": 3,
                    "target_stock": 10,
                },
                {
                    "id": "product-2",
                    "tenant": "lab",
                    "scope": "lab",
                    "version": 1,
                    "name": "Gadget",
                    "warehouse_id": "warehouse-1",
                    "supplier_id": "supplier-1",
                    "on_hand": 12,
                    "target_stock": 10,
                },
            ],
            "warehouses": [
                {
                    "id": "warehouse-1",
                    "tenant": "lab",
                    "scope": "lab",
                    "version": 1,
                    "name": "Main Warehouse",
                }
            ],
            "suppliers": [
                {
                    "id": "supplier-1",
                    "tenant": "lab",
                    "scope": "lab",
                    "version": 1,
                    "name": "Supply Co",
                }
            ],
        }
        self.traverse_rows: list[dict[str, object]] | None = None

    def factory(self) -> _FakeExecutor:
        return _FakeExecutor(self)

    def execute(self, statement: str, parameters: tuple[object, ...]) -> list[tuple[object, ...]]:
        if "current_user()" in statement:
            return [(self.principal,)]
        if "information_schema.columns" in statement:
            rows: list[tuple[object, ...]] = []
            for table, columns in _COLUMNS.items():
                for name, kind, nullable in columns:
                    rows.append(
                        (table, name, self.type_overrides.get((table, name), kind), nullable)
                    )
            return rows
        if "information_schema.tables" in statement:
            return [(table, "MANAGED", "DELTA") for table in _COLUMNS]
        if "LEFT JOIN" in statement:
            return [(0,)]
        if "HAVING COUNT(*) > 1" in statement:
            return []
        if statement.startswith("SELECT COUNT(*)"):
            if "AND `id` = ?" in statement:
                return [(1,)]
            return [(self.count,)]
        if statement.rstrip().endswith("LIMIT 2"):
            source = self.traverse_rows if self.traverse_rows is not None else []
            return [self._project(statement, row) for row in source]
        if "ORDER BY" in statement or " AND `id` = ?" in statement:
            table = next(name for name in self.rows if f"`{name}`" in statement)
            if "AND `id` = ?" in statement:
                wanted = parameters[-1]
                source_rows = [row for row in self.rows[table] if row["id"] == wanted]
            else:
                source_rows = self.rows[table]
            return [self._project(statement, row) for row in source_rows]
        return []

    @staticmethod
    def _project(statement: str, row: dict[str, object]) -> tuple[object, ...]:
        select = statement.split(" FROM ", maxsplit=1)[0]
        names = re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", select)
        return tuple(row[name] for name in names)


class _FakeExecutor:
    def __init__(self, hub: _Hub) -> None:
        self._hub = hub
        self.closed = False

    def execute(self, statement: str, parameters: tuple[object, ...]) -> list[tuple[object, ...]]:
        return self._hub.execute(statement, parameters)

    def close(self) -> None:
        self.closed = True


def _grants() -> dict[DefinitionKey, ReadGrant]:
    return {
        definition: ReadGrant(_READER, definition, "lab", ("lab",), f"{definition.identity}.read")
        for definition in (_WAREHOUSE, _SUPPLIER, _PRODUCT)
    }


def _expect_refusal(step: str, error_type: type[Exception], fn: Callable[[], object]) -> None:
    try:
        fn()
    except error_type as exc:
        print(f"observed[{step}]: refused with {type(exc).__name__} as expected")
        return
    except Exception as exc:  # noqa: BLE001 - report the actual class in the failure
        fail(f"{step}: expected {error_type.__name__}, got {type(exc).__name__}: {exc}")
    fail(f"{step}: expected {error_type.__name__}, but the call succeeded")


def fixture_leg() -> None:
    hub = _Hub()
    bound = bind_databricks(_request(), connect=hub.factory)
    described = bound.proof.describe()
    if set(bound.proof.capabilities) != {DatabricksCapability.READ_REF, DatabricksCapability.LINK}:
        fail(f"fixture-bind: unexpected capabilities {bound.proof.capabilities!r}")
    resources = cast("dict[str, str]", described["resources"])
    if resources.get("inventory.product@1.0.0") != "fixture_catalog.fixture_schema.products":
        fail(f"fixture-bind: unexpected three-part resources {resources!r}")
    for leaked in ("token", "connect", "access_token", "server_hostname"):
        if leaked in described:
            fail(f"fixture-bind: proof.describe() leaked {leaked!r}")
    print(
        "observed[fixture-bind]: preflight proved the declaration against the fake "
        f"catalog; proof is secret-free, resources={sorted(resources)}"
    )

    session = bound.open_session(writable=False)
    try:
        provider = session.reader()
        principal = Principal(
            _READER,
            "lab",
            frozenset(f"{d.identity}.read" for d in (_WAREHOUSE, _SUPPLIER, _PRODUCT)),
        )
        page = query(
            provider=provider,
            principal=principal,
            grant=_grants()[_PRODUCT],
            from_=_PRODUCT,
            target=_Product,
            order=OrderBy("id"),
            predicate=Comparison("on_hand", ">", 2),
            count_requested=True,
        )
        keys = [row.key for row in page.rows]
        if keys != ["product-1", "product-2"] or page.rows[0].values["on_hand"] != 3:
            fail(f"fixture-read: unexpected governed read keys/values: {keys!r}")
        print("observed[fixture-read]: governed read returned product-1 (on_hand 3), product-2")

        fetched = provider.fetch(
            QueryRequest(
                definition=_PRODUCT,
                grant=_grants()[_PRODUCT],
                predicate=None,
                order=OrderBy("id"),
                after=None,
                limit=5,
                count_requested=False,
                traverse=None,
                cursor_scope="",
            )
        )
        hub.traverse_rows = [dict(hub.rows["warehouses"][0])]
        target = provider.traverse(fetched.rows[0], "warehouse", _grants()[_WAREHOUSE])
        if target is None or target.key != "warehouse-1":
            fail(f"fixture-traverse: unexpected traversal target {target!r}")
        print("observed[fixture-traverse]: one declared LINK hop reached warehouse-1")
    finally:
        session.close()

    _expect_refusal(
        "fixture-refuse-writable",
        CapabilityUnavailable,
        lambda: bound.open_session(writable=True),
    )
    _expect_refusal(
        "fixture-refuse-link-only",
        CapabilityUnavailable,
        lambda: bind_databricks(
            _request(capabilities=frozenset({DatabricksCapability.LINK})),
            connect=_Hub().factory,
        ),
    )
    _expect_refusal(
        "fixture-refuse-no-transport",
        WarehouseUnavailable,
        lambda: bind_databricks(_request()),
    )
    drifted = _Hub()
    drifted.type_overrides[("products", "on_hand")] = "INT"
    _expect_refusal(
        "fixture-refuse-drift",
        CodecDrift,
        lambda: bind_databricks(_request(), connect=drifted.factory),
    )

    session = bound.open_session(writable=False)
    try:
        provider = session.reader()
        fetched = provider.fetch(
            QueryRequest(
                definition=_PRODUCT,
                grant=_grants()[_PRODUCT],
                predicate=None,
                order=OrderBy("id"),
                after=None,
                limit=5,
                count_requested=False,
                traverse=None,
                cursor_scope="",
            )
        )
        _expect_refusal(
            "fixture-refuse-undeclared-link",
            MappingDrift,
            lambda: provider.traverse(fetched.rows[0], "undeclared", _grants()[_WAREHOUSE]),
        )
    finally:
        session.close()
    print(
        "observed[fixture-refusals]: writable session, LINK-only, missing transport, "
        "catalog drift, and undeclared link all refused closed (fixture only)"
    )


def live_leg() -> bool:
    if os.environ.get(LIVE_ENV) != "1":
        print(
            "observed[live] BLOCKED: "
            f"{LIVE_ENV} is not '1' in this environment, so no granted Databricks "
            "workspace was available to check; static + fixture legs above are not "
            "live/workspace proof"
        )
        return False
    proc = run_cli(["read", "--profile", "databricks-lab"])
    expect(proc, 0, "product-1", "live-read")
    if "product-2" not in proc.stdout:
        fail(f"live-read: expected product-2 in output:\n{proc.stdout}{proc.stderr}")
    print("observed[live-read]: databricks-lab read returned the lab products (read-only session)")
    return True


def main() -> int:
    static_no_extra()
    static_base_import()
    static_sample_config()
    static_selection()
    fixture_leg()
    live = live_leg()
    if live:
        print("PASS (static + fixture + live): fail-closed selection held; live read observed")
    else:
        print("PASS (static + fixture; live check BLOCKED): no live/workspace proof claimed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
