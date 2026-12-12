"""Host-supplied Databricks read binding and fail-closed catalog preflight.

This is the read-only entry boundary for a Databricks SQL warehouse
deployment. The host owns the workspace, warehouse, catalog, schema, data
and mapping; it passes them explicitly as one three-part Unity Catalog
source per mapped definition. The module never reads an environment or a
credential store, never creates or seeds schema objects, offers no write
capability at all, and exposes no observation surface. A proof is a digest
of the exact logical mapping and observed catalog facts; a renamed physical
column changes the digest but not the logical key, definition or codec pin.

Unity Catalog sources do not enforce primary keys, foreign keys or checks,
so uniqueness and one-cardinality are never inferred from a declared
constraint. Preflight proves them with counting statements over the live
rows instead, and refuses the binding when the proof queries disagree.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Literal, cast

from codology.adapters.databricks.declaration import (
    CapabilityUnavailable,
    CodecDrift,
    DatabricksBindingError,
    InvalidDatabricksRequest,
    MappingDrift,
    RelationDrift,
    SessionInvalid,
    StatementExecutor,
    TenancyDrift,
)
from codology.adapters.databricks.declaration import identifier as _identifier
from codology.adapters.databricks.declaration import identifier_tuple as _tuple
from codology.adapters.databricks.declaration import nonempty_text as _text
from codology.adapters.value_codec import StorageProfile, ValueCodec
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType

_I64_TYPES = frozenset({"LONG", "BIGINT"})
_TEXT_TYPES = frozenset({"STRING"})
_BOOL_TYPES = frozenset({"BOOLEAN"})

# Values stored as signed i64 coefficients by the pinned codec need a
# full-width integer column. The warehouse information schema reports
# BIGINT columns under their Spark type name LONG, so both spellings of the
# same storage are accepted and the observed spelling enters the proof.
_LOGICAL_TYPES: dict[LogicalType, frozenset[str]] = {
    LogicalType.TEXT: _TEXT_TYPES,
    LogicalType.INTEGER: _I64_TYPES,
    LogicalType.BOOLEAN: _BOOL_TYPES,
    LogicalType.DECIMAL: _I64_TYPES,
    LogicalType.MONEY: _I64_TYPES,
    LogicalType.DATE: _I64_TYPES,
    LogicalType.INSTANT: _I64_TYPES,
    LogicalType.DURATION: _I64_TYPES,
}


class DatabricksCapability(StrEnum):
    """Capabilities a host may explicitly select for one Databricks binding.

    Only read capabilities exist. There is deliberately no write, atomic or
    relay member: selecting a read binding can never open a write path.
    """

    READ_REF = "read_ref"
    LINK = "link"


_ALL_CAPABILITIES = frozenset(DatabricksCapability)


def _quoted(value: str) -> str:
    return "`" + _identifier(value, "identifier") + "`"


def _qualified(catalog: str, schema: str, table: str) -> str:
    return f"{_quoted(catalog)}.{_quoted(schema)}.{_quoted(table)}"


@dataclass(frozen=True, slots=True)
class DatabricksLink:
    """One directed edge whose physical proof the host declares explicitly.

    ``foreign_key_columns`` live in the source resource table;
    ``referenced_columns`` live in the target endpoint. Cardinality and
    optionality are declared, never inferred from column names. Only the
    source-side one-to-one profile is proven by this read binding;
    target-side and many profiles are refused at preflight.
    """

    name: str
    target: DefinitionKey
    cardinality: Literal["one", "many"]
    optional: bool
    foreign_key_side: Literal["source", "target"]
    foreign_key_columns: tuple[str, ...]
    referenced_columns: tuple[str, ...]

    def __post_init__(self) -> None:
        _text(self.name, "DatabricksLink.name")
        if type(self.target) is not DefinitionKey:
            raise InvalidDatabricksRequest("a link needs a version-explicit target.")
        if self.cardinality not in ("one", "many"):
            raise InvalidDatabricksRequest("a link needs explicit 'one' or 'many' cardinality.")
        if type(self.optional) is not bool:
            raise InvalidDatabricksRequest("link optionality must be a boolean.")
        if self.foreign_key_side not in ("source", "target"):
            raise InvalidDatabricksRequest("a link needs an explicit foreign-key side.")
        keys = _tuple(self.foreign_key_columns, "DatabricksLink.foreign_key_columns")
        refs = _tuple(self.referenced_columns, "DatabricksLink.referenced_columns")
        if len(keys) != len(refs) or not keys:
            raise InvalidDatabricksRequest("a link needs paired, non-empty key columns.")
        object.__setattr__(self, "foreign_key_columns", keys)
        object.__setattr__(self, "referenced_columns", refs)


@dataclass(frozen=True, slots=True)
class DatabricksResource:
    """One exact definition mapped onto one physical table by the host."""

    codec: ValueCodec
    key_column: str
    tenant_column: str
    scope_column: str
    revision_column: str
    links: tuple[DatabricksLink, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.codec), ValueCodec):
            raise InvalidDatabricksRequest("a resource needs a host-pinned ValueCodec.")
        if self.codec.storage is not StorageProfile.DATABRICKS:
            raise InvalidDatabricksRequest("a Databricks resource must pin Databricks storage.")
        names = (
            _identifier(self.key_column, "key_column"),
            _identifier(self.tenant_column, "tenant_column"),
            _identifier(self.scope_column, "scope_column"),
            _identifier(self.revision_column, "revision_column"),
        )
        if len(set(names)) != len(names):
            raise InvalidDatabricksRequest("a resource's system columns must be distinct.")
        object.__setattr__(self, "key_column", names[0])
        object.__setattr__(self, "tenant_column", names[1])
        object.__setattr__(self, "scope_column", names[2])
        object.__setattr__(self, "revision_column", names[3])
        links = tuple(self.links)
        for link in links:
            if not isinstance(cast(object, link), DatabricksLink):
                raise InvalidDatabricksRequest("resource links must be DatabricksLink instances.")
        object.__setattr__(self, "links", links)

    @property
    def definition(self) -> DefinitionKey:
        return self.codec.definition

    @property
    def table(self) -> str:
        return self.codec.table

    def source_name(self, catalog: str, schema: str) -> str:
        """The explicit three-part Unity Catalog source for this resource."""
        return f"{catalog}.{schema}.{self.table}"


@dataclass(frozen=True, slots=True)
class DatabricksHost:
    """Explicit, host-owned warehouse and Unity Catalog scope.

    No credential is declared here: the host-supplied statement executor
    owns authentication, and the binding never reads it. ``reader_principal``
    optionally pins the identity the live session must report; when the
    warehouse reports a different principal the binding refuses rather than
    reading under an unexpected identity.
    """

    catalog: str
    schema: str
    warehouse_id: str
    mapping_version: str
    reader_principal: str | None = None

    def __post_init__(self) -> None:
        _identifier(self.catalog, "DatabricksHost.catalog")
        _identifier(self.schema, "DatabricksHost.schema")
        _text(self.warehouse_id, "DatabricksHost.warehouse_id")
        _text(self.mapping_version, "DatabricksHost.mapping_version")
        if self.reader_principal is not None:
            _text(self.reader_principal, "DatabricksHost.reader_principal")


@dataclass(frozen=True, slots=True)
class DatabricksBindingRequest:
    """The complete host declaration accepted by the product entry point."""

    host: DatabricksHost
    resources: tuple[DatabricksResource, ...]
    capabilities: frozenset[DatabricksCapability]

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.host), DatabricksHost):
            raise InvalidDatabricksRequest("a binding needs a host declaration.")
        resources = tuple(self.resources)
        if not resources:
            raise InvalidDatabricksRequest("a binding needs at least one mapped resource.")
        seen: set[DefinitionKey] = set()
        tables: set[str] = set()
        names: set[str] = set()
        for resource in resources:
            if not isinstance(cast(object, resource), DatabricksResource):
                raise InvalidDatabricksRequest("resources must be DatabricksResource instances.")
            source = resource.source_name(self.host.catalog, self.host.schema)
            if resource.definition in seen or resource.table in tables or source in names:
                raise InvalidDatabricksRequest("a definition or physical source is mapped twice.")
            seen.add(resource.definition)
            tables.add(resource.table)
            names.add(source)
        object.__setattr__(self, "resources", resources)
        capabilities = frozenset(self.capabilities)
        for capability in capabilities:
            if capability not in _ALL_CAPABILITIES:
                raise InvalidDatabricksRequest("an unknown capability was selected.")
        if not capabilities:
            raise InvalidDatabricksRequest("at least one capability must be selected.")
        object.__setattr__(self, "capabilities", capabilities)


@dataclass(frozen=True, slots=True)
class DatabricksProof:
    """Secret-free evidence that one exact mapping matched the live catalog."""

    catalog: str
    schema: str
    warehouse_id: str
    mapping_version: str
    principal: str | None
    capabilities: frozenset[DatabricksCapability]
    resources: Mapping[str, str]
    catalog_digest: str

    def describe(self) -> Mapping[str, object]:
        """A redacted description safe for evidence records and operator logs."""
        return MappingProxyType(
            {
                "catalog": self.catalog,
                "schema": self.schema,
                "warehouse_id": self.warehouse_id,
                "mapping_version": self.mapping_version,
                "principal": self.principal,
                "capabilities": tuple(sorted(item.value for item in self.capabilities)),
                "resources": dict(self.resources),
                "catalog_digest": self.catalog_digest,
            }
        )


def _rows(
    executor: StatementExecutor, statement: str, parameters: Sequence[object] = ()
) -> list[tuple[object, ...]]:
    return [tuple(row) for row in executor.execute(statement, tuple(parameters))]


def _one(
    executor: StatementExecutor, statement: str, parameters: Sequence[object] = ()
) -> tuple[object, ...] | None:
    found = _rows(executor, statement, parameters)
    return None if not found else found[0]


def _identity(executor: StatementExecutor, request: DatabricksBindingRequest) -> str | None:
    expected = request.host.reader_principal
    if expected is None:
        return None
    found = _one(executor, "SELECT current_user()")
    if found is None or found[0] is None:
        raise SessionInvalid("the warehouse session could not be identified.")
    principal = str(found[0])
    if principal != expected:
        raise SessionInvalid("the warehouse session is not the declared reader principal.")
    return principal


def _catalog(
    executor: StatementExecutor, request: DatabricksBindingRequest
) -> dict[str, dict[str, object]]:
    host = request.host
    tables = tuple(dict.fromkeys(resource.table for resource in request.resources))
    placeholders = ", ".join("?" for _ in tables)
    parameters: tuple[object, ...] = (host.catalog, host.schema, *tables)
    column_rows = _rows(
        executor,
        f"SELECT table_name, column_name, data_type, is_nullable "
        f"FROM {_quoted(host.catalog)}.information_schema.columns "
        f"WHERE table_catalog = ? AND table_schema = ? AND table_name IN ({placeholders})",
        parameters,
    )
    table_rows = _rows(
        executor,
        f"SELECT table_name, table_type, data_source_format "
        f"FROM {_quoted(host.catalog)}.information_schema.tables "
        f"WHERE table_catalog = ? AND table_schema = ? AND table_name IN ({placeholders})",
        parameters,
    )
    snapshot: dict[str, dict[str, object]] = {
        table: {"columns": {}, "table_type": None, "format": None} for table in tables
    }
    for row in column_rows:
        entry = snapshot.get(str(row[0]))
        if entry is None:
            continue
        columns = cast(dict[str, dict[str, object]], entry["columns"])
        columns[str(row[1])] = {
            "type": str(row[2]).upper(),
            "nullable": str(row[3]).upper() == "YES",
        }
    for row in table_rows:
        entry = snapshot.get(str(row[0]))
        if entry is None:
            continue
        entry["table_type"] = None if row[1] is None else str(row[1])
        entry["format"] = None if row[2] is None else str(row[2])
    return snapshot


def _check_column(
    table: str,
    columns: Mapping[str, Mapping[str, object]],
    name: str,
    types: frozenset[str],
    *,
    nullable: bool,
    error: type[DatabricksBindingError],
) -> None:
    found = columns.get(name)
    if found is None:
        raise error(f"a mapped column of {table!r} is absent from the catalog.")
    if found["type"] not in types or found["nullable"] is not nullable:
        raise error(f"a mapped column of {table!r} has drifted storage or nullability.")


def _check_resource_catalog(
    request: DatabricksBindingRequest,
    resource: DatabricksResource,
    snapshot: Mapping[str, Mapping[str, object]],
) -> None:
    entry = snapshot.get(resource.table)
    if entry is None or entry["table_type"] is None:
        raise MappingDrift("a mapped source is absent from the Unity Catalog.")
    columns = cast(Mapping[str, Mapping[str, object]], entry["columns"])
    if not columns:
        raise MappingDrift("a mapped source is absent from the Unity Catalog.")
    for logical, physical in resource.codec.columns.items():
        codec = resource.codec.fields[logical]
        _check_column(
            resource.table,
            columns,
            physical,
            _LOGICAL_TYPES[codec.logical_type],
            nullable=codec.nullable,
            error=CodecDrift,
        )
    for name, types in (
        (resource.key_column, _TEXT_TYPES),
        (resource.tenant_column, _TEXT_TYPES),
        (resource.scope_column, _TEXT_TYPES),
        (resource.revision_column, _I64_TYPES),
    ):
        error: type[DatabricksBindingError] = (
            TenancyDrift
            if name in (resource.key_column, resource.tenant_column, resource.scope_column)
            else MappingDrift
        )
        _check_column(resource.table, columns, name, types, nullable=False, error=error)


def _check_present(
    table: str,
    columns: Mapping[str, Mapping[str, object]],
    name: str,
    types: frozenset[str],
) -> None:
    found = columns.get(name)
    if found is None:
        raise MappingDrift(f"a linked column of {table!r} is absent from the catalog.")
    if found["type"] not in types:
        raise MappingDrift(f"a linked column of {table!r} has drifted storage.")


def _source_table(request: DatabricksBindingRequest, resource: DatabricksResource) -> str:
    return _qualified(request.host.catalog, request.host.schema, resource.table)


def _check_rows(
    executor: StatementExecutor, request: DatabricksBindingRequest, resource: DatabricksResource
) -> None:
    table = _source_table(request, resource)
    tenant = _quoted(resource.tenant_column)
    scope = _quoted(resource.scope_column)
    key = _quoted(resource.key_column)
    bad = _one(
        executor,
        f"SELECT 1 FROM {table} WHERE {tenant} IS NULL OR {scope} IS NULL OR {key} IS NULL LIMIT 1",
    )
    if bad is not None:
        raise TenancyDrift("stored tenant, scope or canonical key values are null.")
    duplicate = _one(
        executor,
        f"SELECT 1 FROM {table} GROUP BY {tenant}, {key} HAVING COUNT(*) > 1 LIMIT 1",
    )
    if duplicate is not None:
        raise TenancyDrift("stored rows violate canonical tenant/key uniqueness.")


def _check_link_rows(
    executor: StatementExecutor,
    request: DatabricksBindingRequest,
    source: DatabricksResource,
    link: DatabricksLink,
    target: DatabricksResource,
) -> None:
    if link.foreign_key_side != "source":
        raise RelationDrift("a target-side link is not proven by this read binding.")
    if link.cardinality != "one":
        raise RelationDrift("a source-side many-cardinality edge is not proven by this binding.")
    pairs = tuple(zip(link.foreign_key_columns, link.referenced_columns, strict=True))
    join = " AND ".join(f"t.{_quoted(ref)} = s.{_quoted(fk)}" for fk, ref in pairs)
    group_columns = [
        source.tenant_column,
        source.scope_column,
        source.key_column,
        *link.foreign_key_columns,
    ]
    if target.scope_column not in link.referenced_columns:
        join = f"{join} AND t.{_quoted(target.scope_column)} = s.{_quoted(source.scope_column)}"
    group = ", ".join(f"s.{_quoted(name)}" for name in dict.fromkeys(group_columns))
    matched = f"COUNT(t.{_quoted(target.key_column)})"
    if link.optional:
        present = " AND ".join(
            f"s.{_quoted(name)} IS NOT NULL" for name in link.foreign_key_columns
        )
        condition = f"({present}) AND {matched} <> 1"
    else:
        condition = f"{matched} <> 1"
    bad = _one(
        executor,
        f"SELECT COUNT(*) FROM (SELECT 1 FROM {_source_table(request, source)} s "
        f"LEFT JOIN {_source_table(request, target)} t ON {join} "
        f"GROUP BY {group} HAVING {condition})",
    )
    if bad is None or int(cast(int, bad[0])) != 0:
        raise RelationDrift("stored rows violate the declared link target cardinality.")


def _check_link(
    executor: StatementExecutor,
    request: DatabricksBindingRequest,
    source: DatabricksResource,
    link: DatabricksLink,
    snapshot: Mapping[str, Mapping[str, object]],
) -> None:
    by_definition = {resource.definition: resource for resource in request.resources}
    target = by_definition.get(link.target)
    if target is None:
        raise RelationDrift("a declared link target has no exact versioned resource mapping.")
    if link.foreign_key_side != "source":
        raise RelationDrift("a target-side link is not proven by this read binding.")
    source_columns = cast(Mapping[str, Mapping[str, object]], snapshot[source.table]["columns"])
    target_columns = cast(Mapping[str, Mapping[str, object]], snapshot[target.table]["columns"])
    for name in link.foreign_key_columns:
        _check_present(source.table, source_columns, name, frozenset({"STRING", "LONG", "BIGINT"}))
    for name in link.referenced_columns:
        _check_present(target.table, target_columns, name, frozenset({"STRING", "LONG", "BIGINT"}))
    _check_link_rows(executor, request, source, link, target)


def _check_capabilities(request: DatabricksBindingRequest) -> None:
    if DatabricksCapability.LINK in request.capabilities and (
        DatabricksCapability.READ_REF not in request.capabilities
    ):
        raise CapabilityUnavailable("a link traversal binding must also select read_ref.")


def _digest(request: DatabricksBindingRequest, snapshot: Mapping[str, object]) -> str:
    host = request.host
    resources: list[dict[str, object]] = []
    for resource in request.resources:
        resources.append(
            {
                "definition": f"{resource.definition.identity}@{resource.definition.version}",
                "source": resource.source_name(host.catalog, host.schema),
                "key_column": resource.key_column,
                "tenant_column": resource.tenant_column,
                "scope_column": resource.scope_column,
                "revision_column": resource.revision_column,
                "columns": dict(resource.codec.columns),
                "fields": {
                    name: [codec.logical_type.value, codec.nullable, codec.required]
                    for name, codec in resource.codec.fields.items()
                },
                "links": [
                    [
                        link.name,
                        f"{link.target.identity}@{link.target.version}",
                        link.cardinality,
                        link.optional,
                        link.foreign_key_side,
                        list(link.foreign_key_columns),
                        list(link.referenced_columns),
                    ]
                    for link in resource.links
                ],
            }
        )
    payload = {
        "catalog": host.catalog,
        "schema": host.schema,
        "warehouse_id": host.warehouse_id,
        "mapping_version": host.mapping_version,
        "capabilities": sorted(item.value for item in request.capabilities),
        "resources": resources,
        "observed": snapshot,
    }
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def preflight(executor: StatementExecutor, request: DatabricksBindingRequest) -> DatabricksProof:
    """Check every selected capability against the live Unity Catalog and rows."""
    if not isinstance(cast(object, request), DatabricksBindingRequest):
        raise InvalidDatabricksRequest("preflight needs a complete host request.")
    if not callable(getattr(cast(object, executor), "execute", None)):
        raise InvalidDatabricksRequest("preflight needs a statement executor.")
    _check_capabilities(request)
    principal = _identity(executor, request)
    snapshot = _catalog(executor, request)
    for resource in request.resources:
        _check_resource_catalog(request, resource, snapshot)
    for resource in request.resources:
        _check_rows(executor, request, resource)
    for resource in request.resources:
        for link in resource.links:
            _check_link(executor, request, resource, link, snapshot)
    host = request.host
    return DatabricksProof(
        catalog=host.catalog,
        schema=host.schema,
        warehouse_id=host.warehouse_id,
        mapping_version=host.mapping_version,
        principal=principal,
        capabilities=request.capabilities,
        resources=MappingProxyType(
            {
                f"{resource.definition.identity}@{resource.definition.version}": (
                    resource.source_name(host.catalog, host.schema)
                )
                for resource in request.resources
            }
        ),
        catalog_digest=_digest(request, snapshot),
    )


def recheck(
    executor: StatementExecutor, request: DatabricksBindingRequest, proof: DatabricksProof
) -> DatabricksBindingError | None:
    """Check that a later warehouse session still matches the bound proof."""
    try:
        _identity(executor, request)
        snapshot = _catalog(executor, request)
    except DatabricksBindingError as error:
        if isinstance(error, SessionInvalid):
            return error
        raise
    if _digest(request, snapshot) != proof.catalog_digest:
        return SessionInvalid("the live catalog no longer matches the binding proof.")
    return None


__all__ = [
    "DatabricksBindingError",
    "DatabricksBindingRequest",
    "DatabricksCapability",
    "DatabricksHost",
    "DatabricksLink",
    "DatabricksProof",
    "DatabricksResource",
    "preflight",
    "recheck",
]
