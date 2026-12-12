"""Bind the replenishment read declarations to the lab Databricks warehouse.

The ``databricks-lab`` profile is a host-facing selection the common
``read``/``decide`` commands use instead of a SQLite file: its host
declaration names one three-part Unity Catalog source per definition,
a warehouse and a mapping version, binding proves that declaration
against the live catalog, opens one read-only session and traverses
the two declared Links one at a time. The host transport is the
Databricks CLI profile ``codology-lab``: authentication stays inside
that CLI profile and is never read, printed or stored here. The CLI
profile's physical caller is discovered through the transport and
pinned as the binding's reader principal; the logical reader principal
and grants are the same demo wiring the other read profiles use. No
write capability is selected, nothing is seeded or migrated, and a
refused declaration fails closed with no fallback to another backend.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, cast

from codology.adapters.databricks.declaration import (
    DatabricksBindingError,
    PermissionRefused,
    WarehouseUnavailable,
)
from codology.adapters.value_codec import CODEC_REVISION, FieldCodec, StorageProfile, ValueCodec
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType
from codology.read.query import (
    OrderBy,
    Principal,
    QueryPage,
    QueryRow,
    ReadGrant,
    query,
)
from examples.replenishment.binding import (
    LAB_DEFINITIONS,
    READER_IDENTITY,
    SCOPE,
    TENANT,
    ProfileRefused,
    read_permission,
)
from examples.replenishment.model import (
    PRODUCT,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
)

if TYPE_CHECKING:
    from codology.adapters.databricks.adapter import (
        BoundDatabricks,
        DatabricksReadProvider,
        DatabricksSession,
    )

DATABRICKS_LAB_PROFILE = "databricks-lab"
_CLI_PROFILE = "codology-lab"
_WAREHOUSE_ID = "0ece8c3a3b000035"
_CATALOG = "codology_lab"
_SCHEMA = "repl_lab_fixture"
_MAPPING_VERSION = "lab-read-v1"


def _text_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.TEXT, lambda value: isinstance(value, str), True, False)


def _int_field(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def _param_type(value: object) -> tuple[str, str]:
    if type(value) is bool:
        return "BOOLEAN", "true" if value else "false"
    if type(value) is int:
        return "BIGINT", str(value)
    return "STRING", str(value)


class DatabricksCliExecutor:
    """Host transport: one Statement Execution API call per statement via the CLI.

    Authentication stays inside the named Databricks CLI profile; this
    transport never reads a credential, never prints a statement result,
    and classifies failures the way the Databricks binding declares them:
    a source permission denial is ``PermissionRefused`` and anything else
    about reachability is ``WarehouseUnavailable`` — never the reverse.
    A result spanning more than one response chunk (truncated manifest,
    a next-chunk marker, or a total row count beyond the rows returned)
    is refused whole instead of returning the first chunk as if it were
    the complete result. Each CLI call is its own stateless statement
    process, so closing the executor releases nothing.
    """

    def __init__(self, warehouse_id: str, *, cli_profile: str, cli_path: str | None = None) -> None:
        self._warehouse_id = warehouse_id
        self._cli_profile = cli_profile
        self._cli = cli_path or shutil.which("databricks") or "databricks"

    def execute(self, statement: str, parameters: tuple[object, ...]) -> list[tuple[object, ...]]:
        named = statement
        api_parameters: list[dict[str, str]] = []
        for index, value in enumerate(parameters):
            kind, text = _param_type(value)
            api_parameters.append({"name": f"p{index}", "value": text, "type": kind})
            named = named.replace("?", f":p{index}", 1)
        payload: dict[str, object] = {
            "warehouse_id": self._warehouse_id,
            "catalog": _CATALOG,
            "statement": named,
            "parameters": api_parameters,
            "wait_timeout": "50s",
            "disposition": "INLINE",
            "format": "JSON_ARRAY",
        }
        try:
            proc = subprocess.run(
                [
                    self._cli,
                    "api",
                    "post",
                    "/api/2.0/sql/statements",
                    "--profile",
                    self._cli_profile,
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
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WarehouseUnavailable("the warehouse could not execute this read.") from exc
        try:
            loaded: object = json.loads(proc.stdout)
        except (json.JSONDecodeError, TypeError):
            raise WarehouseUnavailable("the warehouse could not execute this read.") from None
        if not isinstance(loaded, dict):
            raise WarehouseUnavailable("the warehouse could not execute this read.")
        body = cast("dict[str, object]", loaded)

        def mapping(value: object) -> dict[str, object]:
            return cast("dict[str, object]", value) if isinstance(value, dict) else {}

        status = mapping(body.get("status"))
        state = str(status.get("state") or "")
        if proc.returncode != 0 or state != "SUCCEEDED":
            error = mapping(status.get("error"))
            message = str(error.get("message") or proc.stderr or "").lower()
            if any(
                marker in message
                for marker in (
                    "access_denied",
                    "access denied",
                    "permission",
                    "not authorized",
                    "unauthorized",
                )
            ):
                raise PermissionRefused("the source denied this read.")
            raise WarehouseUnavailable("the warehouse could not execute this read.")
        columns_raw = mapping(mapping(body.get("manifest")).get("schema")).get("columns")
        columns: list[object] = (
            cast("list[object]", columns_raw) if isinstance(columns_raw, list) else []
        )
        kinds: list[str] = []
        for column in columns:
            if isinstance(column, dict):
                entry = cast("dict[str, object]", column)
                kinds.append(str(entry.get("type_name") or "").upper())
        result = mapping(body.get("result"))
        manifest = mapping(body.get("manifest"))
        data_raw = result.get("data_array")
        raw_rows: list[object] = (
            cast("list[object]", data_raw) if isinstance(data_raw, list) else []
        )
        total_raw = manifest.get("total_row_count")
        total = (
            int(str(total_raw))
            if isinstance(total_raw, (int, str)) and str(total_raw).isdigit()
            else None
        )
        has_next_chunk = (
            result.get("next_chunk_index") is not None
            or bool(result.get("next_chunk_internal_link"))
            or body.get("next_chunk_index") is not None
            or bool(body.get("next_chunk_internal_link"))
        )
        if (
            manifest.get("truncated") is True
            or result.get("truncated") is True
            or has_next_chunk
            or (total is not None and total != len(raw_rows))
        ):
            raise WarehouseUnavailable(
                "the warehouse result spans more than one response chunk and was refused whole."
            )
        rows: list[tuple[object, ...]] = []
        for raw in raw_rows:
            if not isinstance(raw, list):
                continue
            row_values = cast("list[object]", raw)
            values: list[object] = []
            for index, item in enumerate(row_values):
                kind = kinds[index] if index < len(kinds) else ""
                if item is None:
                    values.append(None)
                elif kind in ("LONG", "BIGINT", "INT", "SMALLINT", "TINYINT", "SHORT"):
                    values.append(int(str(item)))
                elif kind == "BOOLEAN":
                    values.append(item is True or str(item).lower() == "true")
                else:
                    values.append(item)
            rows.append(tuple(values))
        return rows

    def close(self) -> None:
        return None


@dataclass(frozen=True, slots=True)
class DatabricksReadWiring:
    """Assembled lab authority over one bound Databricks read session.

    ``bind_databricks_lab_read`` is the only constructor callers should
    need: it proves the host declaration against the live catalog and
    opens one read-only session. Each product's warehouse and supplier
    are traversed one declared Link at a time through that session, so
    the reported targets come from the warehouse rows the Links reach.
    The session holds no write capability; ``close`` releases it.
    """

    bound: BoundDatabricks
    session: DatabricksSession
    provider: DatabricksReadProvider
    principal: Principal
    grants: Mapping[DefinitionKey, ReadGrant]

    def read_products(self) -> QueryPage[Product]:
        """Read every product row the lab grants expose, ordered by key."""
        return query(
            provider=self.provider,
            principal=self.principal,
            grant=self.grants[PRODUCT],
            from_=PRODUCT,
            target=Product,
            order=OrderBy("id"),
        )

    def warehouse_of(self, source: QueryRow[Product]) -> QueryRow[Warehouse]:
        """Traverse the product ``warehouse`` link to its warehouse row."""
        found = self.provider.traverse(source, "warehouse", self.grants[WAREHOUSE])
        if found is None:
            raise LookupError("link 'warehouse' has no readable target in this fixture.")
        return cast("QueryRow[Warehouse]", found)

    def supplier_of(self, source: QueryRow[Product]) -> QueryRow[Supplier]:
        """Traverse the product ``supplier`` link to its supplier row."""
        found = self.provider.traverse(source, "supplier", self.grants[SUPPLIER])
        if found is None:
            raise LookupError("link 'supplier' has no readable target in this fixture.")
        return cast("QueryRow[Supplier]", found)

    def close(self) -> None:
        """Release the one warehouse reader session."""
        self.session.close()


def bind_databricks_lab_read(
    *,
    tenant: str = TENANT,
    scope: str = SCOPE,
    warehouse_id: str = _WAREHOUSE_ID,
    cli_profile: str = _CLI_PROFILE,
    cli_path: str | None = None,
) -> DatabricksReadWiring:
    """Bind the ``databricks-lab`` read profile over one read-only session.

    The warehouse and CLI profile are host wiring choices of this lab
    binding, never command input; the CLI caller is discovered through
    the transport and pinned as the binding's reader principal, so a
    session reporting any other identity is refused. ``tenant``/``scope``
    select which granted rows the assembled wiring reads.

    Raises:
        ProfileRefused: If the transport cannot reach the warehouse, the
            source denies the read, or the catalog proof refuses the
            declaration. The refusal names the binding error class
            (permission, warehouse or mapping drift) and no other
            backend is tried.
    """
    from codology.adapters.databricks.adapter import bind_databricks
    from codology.adapters.databricks.binding import (
        DatabricksBindingRequest,
        DatabricksCapability,
        DatabricksHost,
        DatabricksLink,
        DatabricksResource,
    )

    warehouse = DatabricksResource(
        ValueCodec(
            WAREHOUSE,
            CODEC_REVISION,
            StorageProfile.DATABRICKS,
            "warehouses",
            {"name": _text_field("name")},
            {"name": "name"},
        ),
        "id",
        "tenant",
        "scope",
        "version",
    )
    supplier = DatabricksResource(
        ValueCodec(
            SUPPLIER,
            CODEC_REVISION,
            StorageProfile.DATABRICKS,
            "suppliers",
            {"name": _text_field("name")},
            {"name": "name"},
        ),
        "id",
        "tenant",
        "scope",
        "version",
    )
    product = DatabricksResource(
        ValueCodec(
            PRODUCT,
            CODEC_REVISION,
            StorageProfile.DATABRICKS,
            "products",
            {
                "name": _text_field("name"),
                "on_hand": _int_field("on_hand"),
                "target_stock": _int_field("target_stock"),
                "warehouse_id": _text_field("warehouse_id"),
                "supplier_id": _text_field("supplier_id"),
            },
            {
                "name": "name",
                "on_hand": "on_hand",
                "target_stock": "target_stock",
                "warehouse_id": "warehouse_id",
                "supplier_id": "supplier_id",
            },
        ),
        "id",
        "tenant",
        "scope",
        "version",
        (
            DatabricksLink(
                "warehouse",
                WAREHOUSE,
                "one",
                False,
                "source",
                ("tenant", "warehouse_id"),
                ("tenant", "id"),
            ),
            DatabricksLink(
                "supplier",
                SUPPLIER,
                "one",
                False,
                "source",
                ("tenant", "supplier_id"),
                ("tenant", "id"),
            ),
        ),
    )
    executor = DatabricksCliExecutor(warehouse_id, cli_profile=cli_profile, cli_path=cli_path)
    try:
        caller_rows = executor.execute("SELECT current_user()", ())
        caller = caller_rows[0][0] if caller_rows and caller_rows[0][0] is not None else None
        if caller is None:
            raise WarehouseUnavailable("the warehouse session could not be identified.")
        request = DatabricksBindingRequest(
            DatabricksHost(
                _CATALOG,
                _SCHEMA,
                warehouse_id,
                _MAPPING_VERSION,
                str(caller),
            ),
            (warehouse, supplier, product),
            frozenset({DatabricksCapability.READ_REF, DatabricksCapability.LINK}),
        )
        bound = bind_databricks(request, connect=lambda: executor)
        session = bound.open_session(writable=False)
    except DatabricksBindingError as exc:
        raise ProfileRefused(
            f"profile {DATABRICKS_LAB_PROFILE!r} binding refused ({type(exc).__name__}): {exc}"
        ) from exc
    except Exception as exc:
        raise ProfileRefused(
            f"profile {DATABRICKS_LAB_PROFILE!r} could not reach the lab warehouse."
        ) from exc
    principal = Principal(
        READER_IDENTITY,
        tenant,
        frozenset(read_permission(definition) for definition in LAB_DEFINITIONS),
    )
    grants = MappingProxyType(
        {
            definition: ReadGrant(
                READER_IDENTITY,
                definition,
                tenant,
                (scope,),
                read_permission(definition),
            )
            for definition in LAB_DEFINITIONS
        }
    )
    return DatabricksReadWiring(
        bound=bound,
        session=session,
        provider=session.reader(),
        principal=principal,
        grants=grants,
    )


__all__ = [
    "DATABRICKS_LAB_PROFILE",
    "DatabricksCliExecutor",
    "DatabricksReadWiring",
    "bind_databricks_lab_read",
]
