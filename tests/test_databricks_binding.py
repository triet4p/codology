"""Focused, backend-free checks for the Databricks read binding boundary."""

from __future__ import annotations

import importlib
import re
import sys
from typing import cast

import pytest

from codology.adapters.databricks.adapter import (
    DatabricksReadProvider,
    bind_databricks,
)
from codology.adapters.databricks.binding import (
    DatabricksBindingRequest,
    DatabricksCapability,
    DatabricksHost,
    DatabricksLink,
    DatabricksResource,
    preflight,
)
from codology.adapters.databricks.declaration import (
    CapabilityUnavailable,
    CodecDrift,
    DatabricksBindingError,
    InvalidDatabricksRequest,
    MappingDrift,
    PermissionRefused,
    RelationDrift,
    SessionInvalid,
    StatementExecutor,
    TenancyDrift,
    WarehouseUnavailable,
)
from codology.adapters.value_codec import (
    CODEC_REVISION,
    FieldCodec,
    StorageProfile,
    ValueCodec,
)
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType
from codology.read.query import (
    Comparison,
    OrderBy,
    Principal,
    QueryRequest,
    ReadGrant,
    UnsupportedSecureQuery,
    query,
)
from codology.read.schema import FieldValueRejected

_WAREHOUSE = DefinitionKey("inventory.warehouse", "1.0.0")
_SUPPLIER = DefinitionKey("inventory.supplier", "1.0.0")
_PRODUCT = DefinitionKey("inventory.product", "1.0.0")
_READER = "reader@example.com"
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


class _Warehouse:
    identity = _WAREHOUSE.identity
    version = _WAREHOUSE.version


class _Supplier:
    identity = _SUPPLIER.identity
    version = _SUPPLIER.version


class _Product:
    identity = _PRODUCT.identity
    version = _PRODUCT.version


def _text_field(name: str, *, nullable: bool = False) -> FieldCodec:
    return FieldCodec(name, LogicalType.TEXT, lambda value: isinstance(value, str), True, nullable)


def _int_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def _codec(
    definition: DefinitionKey,
    table: str,
    fields: dict[str, FieldCodec],
    storage: StorageProfile = StorageProfile.DATABRICKS,
) -> ValueCodec:
    return ValueCodec(
        definition,
        CODEC_REVISION,
        storage,
        table,
        fields,
        {name: name for name in fields},
    )


def _resources(*, fk_nullable: bool = False) -> tuple[DatabricksResource, ...]:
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
                "warehouse_id": _text_field("warehouse_id", nullable=fk_nullable),
                "supplier_id": _text_field("supplier_id", nullable=fk_nullable),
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


def _host(*, principal: str | None = _READER) -> DatabricksHost:
    return DatabricksHost("cat", "sch", "warehouse-1", "map-v1", principal)


def _request(
    *,
    resources: tuple[DatabricksResource, ...] | None = None,
    capabilities: frozenset[DatabricksCapability] | None = None,
    host: DatabricksHost | None = None,
) -> DatabricksBindingRequest:
    return DatabricksBindingRequest(
        _host() if host is None else host,
        _resources() if resources is None else resources,
        frozenset({DatabricksCapability.READ_REF, DatabricksCapability.LINK})
        if capabilities is None
        else capabilities,
    )


class _Hub:
    """Shared fake-warehouse state behind one executor factory."""

    def __init__(self) -> None:
        self.log: list[tuple[str, tuple[object, ...]]] = []
        self.principal = _READER
        self.missing_tables: set[str] = set()
        self.type_overrides: dict[tuple[str, str], str] = {}
        self.nullable_overrides: dict[tuple[str, str], str] = {}
        self.duplicate_keys = False
        self.fetch_duplicate = False
        self.link_violations = 0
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
        self.failure: DatabricksBindingError | None = None
        self.fail_on_select = False

    def factory(self) -> StatementExecutor:
        return _FakeExecutor(self)

    def execute(self, statement: str, parameters: tuple[object, ...]) -> list[tuple[object, ...]]:
        self.log.append((statement, parameters))
        if self.failure is not None and (
            not self.fail_on_select or "SELECT *" in statement or "FROM `" in statement
        ):
            raise self.failure
        if "current_user()" in statement:
            return [(self.principal,)]
        if "information_schema.columns" in statement:
            rows: list[tuple[object, ...]] = []
            for table, columns in _COLUMNS.items():
                if table in self.missing_tables:
                    continue
                for name, kind, nullable in columns:
                    rows.append(
                        (
                            table,
                            name,
                            self.type_overrides.get((table, name), kind),
                            self.nullable_overrides.get((table, name), nullable),
                        )
                    )
            return rows
        if "information_schema.tables" in statement:
            return [
                (table, "MANAGED", "DELTA")
                for table in _COLUMNS
                if table not in self.missing_tables
            ]
        if "LEFT JOIN" in statement:
            return [(self.link_violations,)]
        if "HAVING COUNT(*) > 1" in statement:
            bad = self.fetch_duplicate if "WHERE" in statement else self.duplicate_keys
            return [(1,)] if bad else []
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


def _bound(hub: _Hub | None = None, request: DatabricksBindingRequest | None = None):
    hub = hub or _Hub()
    return bind_databricks(request or _request(), connect=hub.factory), hub


def _grants() -> dict[DefinitionKey, ReadGrant]:
    return {
        definition: ReadGrant(_READER, definition, "lab", ("lab",), f"{definition.identity}.read")
        for definition in (_WAREHOUSE, _SUPPLIER, _PRODUCT)
    }


def test_host_rejects_non_identifier_catalog_and_blank_warehouse() -> None:
    with pytest.raises(InvalidDatabricksRequest):
        DatabricksHost('cat"; DROP TABLE products', "sch", "warehouse-1", "map-v1")
    with pytest.raises(InvalidDatabricksRequest):
        DatabricksHost("cat", "sch", "  ", "map-v1")


def test_resource_rejects_other_storage_profiles() -> None:
    with pytest.raises(InvalidDatabricksRequest):
        DatabricksResource(
            _codec(_PRODUCT, "products", {"name": _text_field("name")}, StorageProfile.POSTGRESQL),
            "id",
            "tenant",
            "scope",
            "version",
        )


def test_resource_source_name_is_explicit_three_part() -> None:
    product = _resources()[2]
    assert product.source_name("cat", "sch") == "cat.sch.products"


def test_request_rejects_duplicate_definition_and_unknown_capability() -> None:
    resources = _resources()
    with pytest.raises(InvalidDatabricksRequest):
        _request(resources=(resources[0], *resources))
    with pytest.raises(InvalidDatabricksRequest):
        _request(capabilities=frozenset({cast(DatabricksCapability, "write")}))
    with pytest.raises(InvalidDatabricksRequest):
        _request(capabilities=frozenset())


def test_link_requires_paired_nonempty_columns() -> None:
    with pytest.raises(InvalidDatabricksRequest):
        DatabricksLink("broken", _SUPPLIER, "one", False, "source", ("tenant_id",), ())
    with pytest.raises(InvalidDatabricksRequest):
        DatabricksLink(
            "broken",
            _SUPPLIER,
            "either",  # pyright: ignore[reportArgumentType]
            True,
            "source",
            ("tenant_id",),
            ("tenant_id",),
        )


def test_proof_description_is_secret_free_three_part_mapping() -> None:
    bound, _hub = _bound()
    described = bound.proof.describe()
    assert described["resources"] == {
        "inventory.warehouse@1.0.0": "cat.sch.warehouses",
        "inventory.supplier@1.0.0": "cat.sch.suppliers",
        "inventory.product@1.0.0": "cat.sch.products",
    }
    assert described["principal"] == _READER
    assert len(str(described["catalog_digest"])) == 64
    assert "connect" not in described and "token" not in described


def test_preflight_refuses_missing_table_and_codec_drift() -> None:
    hub = _Hub()
    hub.missing_tables = {"products"}
    with pytest.raises(MappingDrift):
        preflight(hub.factory(), _request())
    drifted = _Hub()
    drifted.type_overrides[("products", "on_hand")] = "INT"
    with pytest.raises(CodecDrift):
        preflight(drifted.factory(), _request())


def test_preflight_refuses_duplicate_keys_and_bad_link_cardinality() -> None:
    hub = _Hub()
    hub.duplicate_keys = True
    with pytest.raises(TenancyDrift):
        preflight(hub.factory(), _request())
    bad_link = _Hub()
    bad_link.link_violations = 1
    with pytest.raises(RelationDrift):
        preflight(bad_link.factory(), _request())


def test_preflight_refuses_wrong_principal_and_target_side_link() -> None:
    hub = _Hub()
    hub.principal = "someone-else@example.com"
    with pytest.raises(SessionInvalid):
        preflight(hub.factory(), _request())
    warehouse, supplier, product = _resources()
    extra = DatabricksResource(
        product.codec,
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
                "target",
                ("tenant", "id"),
                ("tenant", "warehouse_id"),
            ),
        ),
    )
    with pytest.raises(RelationDrift):
        preflight(_Hub().factory(), _request(resources=(warehouse, supplier, extra)))


def test_preflight_link_capability_requires_read_ref() -> None:
    with pytest.raises(CapabilityUnavailable):
        preflight(_Hub().factory(), _request(capabilities=frozenset({DatabricksCapability.LINK})))


def test_fetch_pushes_tenant_scope_predicate_order_and_limit() -> None:
    bound, hub = _bound()
    session = bound.open_session()
    provider = session.reader()
    principal = Principal(
        _READER, "lab", frozenset(f"{d.identity}.read" for d in (_WAREHOUSE, _SUPPLIER, _PRODUCT))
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
    assert [row.key for row in page.rows] == ["product-1", "product-2"]
    assert page.rows[0].values["on_hand"] == 3
    assert page.count == 2
    selects = [entry for entry in hub.log if "ORDER BY" in entry[0]]
    statement, parameters = selects[-1]
    assert "`tenant` = ?" in statement
    assert "`scope` IN (?)" in statement
    assert "`on_hand` > ?" in statement
    assert "LIMIT 21" in statement
    assert parameters[:2] == ("lab", "lab")
    warehouses = query(
        provider=provider,
        principal=principal,
        grant=_grants()[_WAREHOUSE],
        from_=_WAREHOUSE,
        target=_Warehouse,
        order=OrderBy("id"),
    )
    assert [row.key for row in warehouses.rows] == ["warehouse-1"]
    suppliers = query(
        provider=provider,
        principal=principal,
        grant=_grants()[_SUPPLIER],
        from_=_SUPPLIER,
        target=_Supplier,
        order=OrderBy("id"),
    )
    assert [row.key for row in suppliers.rows] == ["supplier-1"]
    session.close()


def test_fetch_refuses_traverse_request_and_duplicate_keys() -> None:
    bound, hub = _bound()
    session = bound.open_session()
    provider = session.reader()
    request = QueryRequest(
        definition=_PRODUCT,
        grant=_grants()[_PRODUCT],
        predicate=None,
        order=OrderBy("id"),
        after=None,
        limit=5,
        count_requested=False,
        traverse="warehouse",
        cursor_scope="",
    )
    with pytest.raises(UnsupportedSecureQuery):
        provider.fetch(request)
    hub.fetch_duplicate = True
    request = QueryRequest(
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
    with pytest.raises(MappingDrift):
        provider.fetch(request)
    session.close()


def test_recheck_drift_refuses_fetch() -> None:
    bound, hub = _bound()
    session = bound.open_session()
    provider = session.reader()
    hub.type_overrides[("products", "on_hand")] = "INT"
    request = QueryRequest(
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
    with pytest.raises(SessionInvalid):
        provider.fetch(request)
    session.close()


def test_traverse_resolves_declared_link_and_refuses_gaps() -> None:
    bound, hub = _bound()
    session = bound.open_session()
    provider: DatabricksReadProvider = session.reader()
    page = provider.fetch(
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
    source = page.rows[0]
    hub.traverse_rows = [dict(hub.rows["warehouses"][0])]
    target = provider.traverse(source, "warehouse", _grants()[_WAREHOUSE])
    assert target is not None
    assert target.key == "warehouse-1"
    assert target.values["name"] == "Main Warehouse"
    with pytest.raises(MappingDrift):
        provider.traverse(source, "undeclared", _grants()[_WAREHOUSE])
    hub.traverse_rows = []
    with pytest.raises(RelationDrift):
        provider.traverse(source, "warehouse", _grants()[_WAREHOUSE])
    hub.traverse_rows = [dict(hub.rows["warehouses"][0]), dict(hub.rows["warehouses"][0])]
    with pytest.raises(RelationDrift):
        provider.traverse(source, "warehouse", _grants()[_WAREHOUSE])
    session.close()


def test_traverse_required_null_link_refuses() -> None:
    hub = _Hub()
    hub.nullable_overrides[("products", "warehouse_id")] = "YES"
    hub.nullable_overrides[("products", "supplier_id")] = "YES"
    bound, hub = _bound(hub, request=_request(resources=_resources(fk_nullable=True)))
    session = bound.open_session()
    provider = session.reader()
    hub.rows["products"] = [
        {
            "id": "product-9",
            "tenant": "lab",
            "scope": "lab",
            "version": 1,
            "name": "Orphan",
            "warehouse_id": None,
            "supplier_id": "supplier-1",
            "on_hand": 1,
            "target_stock": 2,
        }
    ]
    page = provider.fetch(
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
    with pytest.raises(RelationDrift):
        provider.traverse(page.rows[0], "warehouse", _grants()[_WAREHOUSE])
    session.close()


def test_resolve_returns_issued_row_and_none_for_foreign_grant() -> None:
    bound, _hub = _bound()
    session = bound.open_session()
    provider = session.reader()
    page = provider.fetch(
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
    row = provider.resolve(page.rows[0].as_ref(), _grants()[_PRODUCT])
    assert row is not None and row.key == "product-1"
    foreign = ReadGrant(_READER, _PRODUCT, "other", ("lab",), f"{_PRODUCT.identity}.read")
    assert provider.resolve(page.rows[0].as_ref(), foreign) is None
    session.close()


def test_permission_and_warehouse_failures_stay_distinct_and_closed() -> None:
    denied = _Hub()
    denied.failure = PermissionRefused("the source denied this read.")
    with pytest.raises(PermissionRefused):
        bind_databricks(_request(), connect=denied.factory)
    down = _Hub()
    down.failure = WarehouseUnavailable("the warehouse could not execute this read.")
    with pytest.raises(WarehouseUnavailable):
        bind_databricks(_request(), connect=down.factory)


def test_writable_session_and_unconfigured_bind_refuse() -> None:
    bound, _hub = _bound()
    with pytest.raises(CapabilityUnavailable):
        bound.open_session(writable=True)
    with pytest.raises(WarehouseUnavailable):
        bind_databricks(_request())


def test_boolean_codec_uses_native_storage_for_databricks() -> None:
    field = FieldCodec("flag", LogicalType.BOOLEAN, lambda value: type(value) is bool, True, False)
    assert field.decode(True, StorageProfile.DATABRICKS) is True
    with pytest.raises(FieldValueRejected):
        field.decode(1, StorageProfile.DATABRICKS)


def test_adapter_imports_without_databricks_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    import codology.adapters.databricks.adapter as adapter

    monkeypatch.setitem(sys.modules, "databricks", None)
    monkeypatch.setitem(sys.modules, "databricks.sql", None)
    reloaded = importlib.reload(adapter)
    factory = reloaded.connect_databricks_sql(
        server_hostname="example.invalid", http_path="/sql/1.0/warehouses/x", access_token="unused"
    )
    with pytest.raises(WarehouseUnavailable):
        factory()
    assert callable(reloaded.bind_databricks)
