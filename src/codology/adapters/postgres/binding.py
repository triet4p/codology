"""Host-supplied PostgreSQL binding and fail-closed catalog preflight.

This is the product entry boundary for a PostgreSQL deployment. The host owns
the endpoint, schema, roles, DDL, data and mapping; it passes them explicitly.
The module never reads environment or test configuration, never creates or
seeds schema objects, and offers no observation surface. A proof is a digest of
the exact logical mapping and observed catalog facts; a renamed physical
column changes the digest but not the logical key, definition or codec pin.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Literal, Protocol, cast

from codology.adapters.postgres.declaration import (
    CapabilityUnavailable,
    CodecDrift,
    CreateConflict,
    InvalidPostgresRequest,
    MappingDrift,
    PostgresAuxiliaries,
    PostgresAuxTable,
    PostgresBindingError,
    RelationDrift,
    SessionInvalid,
    TenancyDrift,
)
from codology.adapters.postgres.declaration import identifier as _identifier
from codology.adapters.postgres.declaration import identifier_tuple as _tuple
from codology.adapters.postgres.declaration import nonempty_text as _text
from codology.adapters.value_codec import StorageProfile, ValueCodec
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType


class CursorLike(Protocol):
    """The cursor surface the product adapter uses; psycopg satisfies it."""

    @property
    def rowcount(self) -> int: ...

    def fetchone(self) -> Sequence[object] | None: ...

    def fetchall(self) -> Sequence[Sequence[object]]: ...


class ConnectionLike(Protocol):
    """The connection surface the product adapter uses; psycopg satisfies it."""

    def execute(self, query: str, params: Sequence[object] = ()) -> CursorLike: ...

    def rollback(self) -> None: ...

    def close(self) -> None: ...


_Connection = ConnectionLike
_I64_TYPES = frozenset({"bigint"})
_TEXT_TYPES = frozenset({"text", "character varying"})

# Values stored as signed i64 by the pinned codec need a full-width column;
# text and boolean keep their native PostgreSQL representations.
_LOGICAL_TYPES: dict[LogicalType, frozenset[str]] = {
    LogicalType.TEXT: _TEXT_TYPES,
    LogicalType.INTEGER: _I64_TYPES,
    LogicalType.BOOLEAN: frozenset({"boolean"}),
    LogicalType.DECIMAL: _I64_TYPES,
    LogicalType.MONEY: _I64_TYPES,
    LogicalType.DATE: _I64_TYPES,
    LogicalType.INSTANT: _I64_TYPES,
    LogicalType.DURATION: _I64_TYPES,
}


class PostgresCapability(StrEnum):
    """Capabilities a host may explicitly select for one PostgreSQL binding."""

    READ_REF = "read_ref"
    LINK = "link"
    FUNCTION = "function"
    ATOMIC = "atomic"
    CREATE = "create"
    OUTBOX = "outbox"
    APPROVAL = "approval"
    RELAY = "relay"


_ALL_CAPABILITIES = frozenset(PostgresCapability)


def _quoted(value: str) -> str:
    return '"' + _identifier(value, "identifier") + '"'


def _qualified(schema: str, table: str) -> str:
    return f"{_quoted(schema)}.{_quoted(table)}"


@dataclass(frozen=True, slots=True)
class PostgresLink:
    """One directed edge whose physical proof the host declares explicitly.

    ``foreign_key_columns`` live in the table named by ``foreign_key_side``;
    ``referenced_columns`` live in the other endpoint. Cardinality, optionality
    and a unique target are declared, never inferred from a bare FK.
    """

    name: str
    target: DefinitionKey
    cardinality: Literal["one", "many"]
    optional: bool
    foreign_key_side: Literal["source", "target"]
    foreign_key_columns: tuple[str, ...]
    referenced_columns: tuple[str, ...]
    unique_target: bool = False

    def __post_init__(self) -> None:
        _text(self.name, "PostgresLink.name")
        if type(self.target) is not DefinitionKey:
            raise InvalidPostgresRequest("a link needs a version-explicit target.")
        if self.cardinality not in ("one", "many"):
            raise InvalidPostgresRequest("a link needs explicit 'one' or 'many' cardinality.")
        if type(self.optional) is not bool or type(self.unique_target) is not bool:
            raise InvalidPostgresRequest("link optionality and unique_target must be booleans.")
        if self.foreign_key_side not in ("source", "target"):
            raise InvalidPostgresRequest("a link needs an explicit foreign-key side.")
        keys = _tuple(self.foreign_key_columns, "PostgresLink.foreign_key_columns")
        refs = _tuple(self.referenced_columns, "PostgresLink.referenced_columns")
        if len(keys) != len(refs) or not keys:
            raise InvalidPostgresRequest("a link needs paired, non-empty key columns.")
        object.__setattr__(self, "foreign_key_columns", keys)
        object.__setattr__(self, "referenced_columns", refs)


@dataclass(frozen=True, slots=True)
class PostgresResource:
    """One exact definition mapped onto one physical table by the host."""

    codec: ValueCodec
    key_column: str
    tenant_column: str
    scope_column: str
    revision_column: str
    links: tuple[PostgresLink, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.codec), ValueCodec):
            raise InvalidPostgresRequest("a resource needs a host-pinned ValueCodec.")
        if self.codec.storage is not StorageProfile.POSTGRESQL:
            raise InvalidPostgresRequest("a product resource must pin PostgreSQL storage.")
        names = (
            _identifier(self.key_column, "key_column"),
            _identifier(self.tenant_column, "tenant_column"),
            _identifier(self.scope_column, "scope_column"),
            _identifier(self.revision_column, "revision_column"),
        )
        if len(set(names)) != len(names):
            raise InvalidPostgresRequest("a resource's system columns must be distinct.")
        object.__setattr__(self, "key_column", names[0])
        object.__setattr__(self, "tenant_column", names[1])
        object.__setattr__(self, "scope_column", names[2])
        object.__setattr__(self, "revision_column", names[3])
        links = tuple(self.links)
        for link in links:
            if not isinstance(cast(object, link), PostgresLink):
                raise InvalidPostgresRequest("resource links must be PostgresLink instances.")
        object.__setattr__(self, "links", links)

    @property
    def definition(self) -> DefinitionKey:
        return self.codec.definition

    @property
    def table(self) -> str:
        return self.codec.table


@dataclass(frozen=True, slots=True)
class PostgresHost:
    """Explicit, host-owned endpoints and scope; no environment is consulted."""

    schema: str
    dsn: str
    mapping_version: str
    writer_role: str
    reader_role: str | None = None
    read_dsn: str | None = None

    def __post_init__(self) -> None:
        _identifier(self.schema, "PostgresHost.schema")
        _text(self.dsn, "PostgresHost.dsn")
        _text(self.mapping_version, "PostgresHost.mapping_version")
        _identifier(self.writer_role, "PostgresHost.writer_role")
        if self.reader_role is not None:
            _identifier(self.reader_role, "PostgresHost.reader_role")
        if self.read_dsn is not None:
            _text(self.read_dsn, "PostgresHost.read_dsn")


@dataclass(frozen=True, slots=True)
class PostgresBindingRequest:
    """The complete host declaration accepted by the product entry point."""

    host: PostgresHost
    resources: tuple[PostgresResource, ...]
    capabilities: frozenset[PostgresCapability]
    auxiliaries: PostgresAuxiliaries = field(default_factory=PostgresAuxiliaries)

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.host), PostgresHost):
            raise InvalidPostgresRequest("a binding needs a host declaration.")
        resources = tuple(self.resources)
        if not resources:
            raise InvalidPostgresRequest("a binding needs at least one mapped resource.")
        seen: set[DefinitionKey] = set()
        tables: set[str] = set()
        for resource in resources:
            if not isinstance(cast(object, resource), PostgresResource):
                raise InvalidPostgresRequest("resources must be PostgresResource instances.")
            if resource.definition in seen or resource.table in tables:
                raise InvalidPostgresRequest("a definition or physical table is mapped twice.")
            seen.add(resource.definition)
            tables.add(resource.table)
        object.__setattr__(self, "resources", resources)
        capabilities = frozenset(self.capabilities)
        for capability in capabilities:
            if capability not in _ALL_CAPABILITIES:
                raise InvalidPostgresRequest("an unknown capability was selected.")
        if not capabilities:
            raise InvalidPostgresRequest("at least one capability must be selected.")
        object.__setattr__(self, "capabilities", capabilities)
        if not isinstance(cast(object, self.auxiliaries), PostgresAuxiliaries):
            raise InvalidPostgresRequest("auxiliaries must be a PostgresAuxiliaries instance.")


@dataclass(frozen=True, slots=True)
class PostgresProof:
    """Secret-free evidence that one exact mapping matched the live catalog."""

    schema: str
    mapping_version: str
    server_version: str
    writer_role: str
    reader_role: str | None
    capabilities: frozenset[PostgresCapability]
    resources: Mapping[str, str]
    catalog_digest: str

    def describe(self) -> Mapping[str, object]:
        """A redacted description safe for evidence records and operator logs."""
        return MappingProxyType(
            {
                "schema": self.schema,
                "mapping_version": self.mapping_version,
                "server_version": self.server_version,
                "writer_role": self.writer_role,
                "reader_role": self.reader_role,
                "capabilities": tuple(sorted(item.value for item in self.capabilities)),
                "resources": dict(self.resources),
                "catalog_digest": self.catalog_digest,
            }
        )


def _cursor(
    connection: ConnectionLike, statement: str, params: Sequence[object] = ()
) -> CursorLike:
    return connection.execute(statement, tuple(params))


def _rows(cursor: CursorLike) -> list[tuple[object, ...]]:
    return [tuple(row) for row in cursor.fetchall()]


def _one(cursor: CursorLike) -> tuple[object, ...] | None:
    row = cursor.fetchone()
    return None if row is None else tuple(row)


def session_facts(connection: _Connection) -> dict[str, object]:
    """Observe the live physical session without changing it."""
    found = _one(
        _cursor(
            connection,
            "SELECT current_user::text, current_setting('transaction_read_only'), "
            "current_setting('server_version'), pg_backend_pid()",
        )
    )
    if found is None:
        raise SessionInvalid("the physical session could not be identified.")
    read_only = str(found[1])
    if read_only not in ("on", "off"):
        raise SessionInvalid("the session reported an unknown read-only state.")
    return {
        "role": str(found[0]),
        "read_only": read_only == "on",
        "server_version": str(found[2]),
        "backend_pid": int(cast(int, found[3])),
    }


def _columns(connection: _Connection, schema: str, table: str) -> dict[str, dict[str, object]]:
    found = _rows(
        _cursor(
            connection,
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s",
            (schema, table),
        )
    )
    return {str(row[0]): {"type": str(row[1]), "nullable": str(row[2]) == "YES"} for row in found}


def _unique_sets(connection: _Connection, schema: str, table: str) -> set[frozenset[str]]:
    constraints = _rows(
        _cursor(
            connection,
            "SELECT ARRAY(SELECT a.attname FROM unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord) "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum "
            "ORDER BY k.ord) FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = r.relnamespace "
            "WHERE n.nspname = %s AND r.relname = %s AND c.contype IN ('p', 'u')",
            (schema, table),
        )
    )
    indexes = _rows(
        _cursor(
            connection,
            "SELECT ARRAY(SELECT a.attname FROM unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord) "
            "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum "
            "ORDER BY k.ord) FROM pg_index i JOIN pg_class r ON r.oid = i.indrelid "
            "JOIN pg_namespace n ON n.oid = r.relnamespace "
            "WHERE n.nspname = %s AND r.relname = %s AND i.indisunique "
            "AND i.indpred IS NULL AND i.indisvalid",
            (schema, table),
        )
    )
    result: set[frozenset[str]] = set()
    for row in (*constraints, *indexes):
        names = cast(Sequence[object], row[0])
        columns = frozenset(str(name) for name in names)
        if columns:
            result.add(columns)
    return result


def _foreign_keys(
    connection: _Connection, schema: str, table: str
) -> list[tuple[tuple[str, ...], str, tuple[str, ...]]]:
    found = _rows(
        _cursor(
            connection,
            "SELECT ARRAY(SELECT a.attname FROM unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord) "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum "
            "ORDER BY k.ord), "
            "(SELECT n.nspname || '.' || r.relname FROM pg_class r "
            "JOIN pg_namespace n ON n.oid = r.relnamespace WHERE r.oid = c.confrelid), "
            "ARRAY(SELECT a.attname FROM unnest(c.confkey) WITH ORDINALITY AS k(attnum, ord) "
            "JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.attnum "
            "ORDER BY k.ord) "
            "FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = r.relnamespace "
            "WHERE n.nspname = %s AND r.relname = %s AND c.contype = 'f'",
            (schema, table),
        )
    )
    return [
        (
            tuple(str(name) for name in cast(Sequence[object], row[0])),
            str(row[1]),
            tuple(str(name) for name in cast(Sequence[object], row[2])),
        )
        for row in found
    ]


def _catalog(
    connection: _Connection, request: PostgresBindingRequest
) -> dict[str, dict[str, object]]:
    schema = request.host.schema
    snapshot: dict[str, dict[str, object]] = {}
    aux = request.auxiliaries
    tables = [resource.table for resource in request.resources]
    tables.extend(
        item.table
        for item in (aux.ledger, aux.decision, aux.audit, aux.outcome, aux.outbox)
        if item
    )
    for table in dict.fromkeys(tables):
        columns = _columns(connection, schema, table)
        if not columns:
            raise MappingDrift("a mapped table is absent from the host schema.")
        snapshot[table] = {
            "columns": columns,
            "unique": sorted(sorted(names) for names in _unique_sets(connection, schema, table)),
            "foreign_keys": _foreign_keys(connection, schema, table),
        }
    return snapshot


def _check_column(
    table: str,
    columns: Mapping[str, Mapping[str, object]],
    name: str,
    types: frozenset[str],
    *,
    nullable: bool,
    error: type[PostgresBindingError],
) -> None:
    found = columns.get(name)
    if found is None:
        raise error(f"a mapped column of {table!r} is absent from the catalog.")
    if found["type"] not in types or found["nullable"] is not nullable:
        raise error(f"a mapped column of {table!r} has drifted storage or nullability.")


def _check_rows(
    connection: _Connection, request: PostgresBindingRequest, resource: PostgresResource
) -> None:
    table = _qualified(request.host.schema, resource.table)
    bad = _one(
        _cursor(
            connection,
            f"SELECT 1 FROM {table} WHERE {_quoted(resource.tenant_column)} IS NULL "
            f"OR {_quoted(resource.key_column)} IS NULL LIMIT 1",
        )
    )
    if bad is not None:
        raise TenancyDrift("stored tenant or canonical key values are null.")
    duplicate = _one(
        _cursor(
            connection,
            f"SELECT 1 FROM {table} GROUP BY {_quoted(resource.tenant_column)}, "
            f"{_quoted(resource.key_column)} HAVING COUNT(*) > 1 LIMIT 1",
        )
    )
    if duplicate is not None:
        raise TenancyDrift("stored rows violate canonical tenant/key uniqueness.")


def _check_link(
    request: PostgresBindingRequest,
    source: PostgresResource,
    link: PostgresLink,
    snapshot: Mapping[str, Mapping[str, object]],
) -> None:
    by_definition = {resource.definition: resource for resource in request.resources}
    target = by_definition.get(link.target)
    if target is None:
        raise RelationDrift("a declared link target has no exact versioned resource mapping.")
    holder, referenced = (source, target) if link.foreign_key_side == "source" else (target, source)
    if link.cardinality == "many" and link.foreign_key_side != "target":
        raise RelationDrift("source-side FKs cannot prove a many-cardinality edge.")
    if link.cardinality == "one" and link.foreign_key_side == "target" and not link.unique_target:
        raise RelationDrift("a target-side FK needs a unique target to prove one cardinality.")
    if link.unique_target:
        uniques = {
            frozenset(names)
            for names in cast(Sequence[Sequence[str]], snapshot[holder.table]["unique"])
        }
        if frozenset(link.foreign_key_columns) not in uniques:
            raise RelationDrift("a unique target was declared without a matching constraint.")
    holder_columns = cast(Mapping[str, Mapping[str, object]], snapshot[holder.table]["columns"])
    referenced_columns = cast(
        Mapping[str, Mapping[str, object]], snapshot[referenced.table]["columns"]
    )
    for name in link.foreign_key_columns:
        _check_column(
            holder.table,
            holder_columns,
            name,
            _TEXT_TYPES,
            nullable=(link.optional if link.foreign_key_side == "source" else False)
            and name != holder.tenant_column,
            error=RelationDrift,
        )
    for name in link.referenced_columns:
        _check_column(
            referenced.table,
            referenced_columns,
            name,
            _TEXT_TYPES,
            nullable=False,
            error=RelationDrift,
        )
    if (
        holder.tenant_column not in link.foreign_key_columns
        or referenced.tenant_column not in link.referenced_columns
    ):
        raise RelationDrift("the declared FK does not carry tenant scope on both endpoints.")
    wanted = (
        tuple(link.foreign_key_columns),
        f"{request.host.schema}.{referenced.table}",
        tuple(link.referenced_columns),
    )
    if wanted not in cast(Sequence[object], snapshot[holder.table]["foreign_keys"]):
        raise RelationDrift(
            f"the declared edge {link.name!r} has no matching tenant-scoped foreign key."
        )


def _check_aux(table: PostgresAuxTable, snapshot: Mapping[str, Mapping[str, object]]) -> None:
    found = snapshot.get(table.table)
    if found is None:
        raise MappingDrift("a capability's table is absent from the host schema.")
    columns = cast(Mapping[str, Mapping[str, object]], found["columns"])
    for name in table.columns:
        _check_column(
            table.table,
            columns,
            name,
            frozenset({"text", "character varying", "bigint"}),
            nullable=name in table.nullable_columns,
            error=MappingDrift,
        )
    _check_column(
        table.table,
        columns,
        table.tenant_column,
        _TEXT_TYPES,
        nullable=False,
        error=TenancyDrift,
    )
    uniques = {frozenset(names) for names in cast(Sequence[Sequence[str]], found["unique"])}
    for group in table.unique_columns:
        if frozenset(group) not in uniques:
            raise MappingDrift("a capability's uniqueness proof is absent from the catalog.")


def _check_capabilities(request: PostgresBindingRequest) -> None:
    aux = request.auxiliaries
    selected = request.capabilities
    if PostgresCapability.LINK in selected and not any(
        resource.links for resource in request.resources
    ):
        raise RelationDrift("the link capability was selected without a declared link mapping.")
    if PostgresCapability.ATOMIC in selected and aux.ledger is None:
        raise CapabilityUnavailable("the atomic capability was selected without a ledger table.")
    if PostgresCapability.CREATE in selected:
        if PostgresCapability.ATOMIC not in selected:
            raise CapabilityUnavailable(
                "guarded creates need the atomic capability for their ledger write."
            )
        if aux.ledger is None:
            raise CapabilityUnavailable(
                "guarded creates need a request ledger table beside the inserted row."
            )
    if PostgresCapability.OUTBOX in selected:
        if PostgresCapability.ATOMIC not in selected:
            raise CapabilityUnavailable("outbox intents need the atomic capability.")
        if aux.outbox is None:
            raise CapabilityUnavailable(
                "the outbox capability was selected without an outbox table."
            )
    if PostgresCapability.APPROVAL in selected:
        if PostgresCapability.ATOMIC not in selected:
            raise CapabilityUnavailable(
                "approval needs the atomic capability for its ledger write and resume."
            )
        if aux.ledger is None or aux.decision is None or aux.audit is None or aux.outcome is None:
            raise CapabilityUnavailable(
                "approval needs durable ledger, decision, audit and outcome tables."
            )
    if PostgresCapability.RELAY in selected and aux.outbox is None:
        raise CapabilityUnavailable("relay needs an outbox table with a dedup constraint.")


def _aux_payload(table: PostgresAuxTable | None) -> dict[str, object] | None:
    if table is None:
        return None
    return {
        "table": table.table,
        "tenant_column": table.tenant_column,
        "columns": list(table.columns),
        "nullable": sorted(table.nullable_columns),
        "unique": sorted(sorted(group) for group in table.unique_columns),
        "field_columns": dict(sorted(table.field_columns.items())),
    }


def _digest(request: PostgresBindingRequest, snapshot: Mapping[str, object], version: str) -> str:
    payload = {
        "capabilities": sorted(item.value for item in request.capabilities),
        "mapping_version": request.host.mapping_version,
        "schema": request.host.schema,
        "resources": [
            {
                "definition": [resource.definition.identity, resource.definition.version],
                "table": resource.table,
                "columns": dict(sorted(resource.codec.columns.items())),
                "codec_revision": resource.codec.revision,
                "codec_types": {
                    name: codec.logical_type.value
                    for name, codec in sorted(resource.codec.fields.items())
                },
                "system": [
                    resource.key_column,
                    resource.tenant_column,
                    resource.scope_column,
                    resource.revision_column,
                ],
                "links": [
                    [
                        link.name,
                        [link.target.identity, link.target.version],
                        link.cardinality,
                        link.optional,
                        link.foreign_key_side,
                        link.foreign_key_columns,
                        link.referenced_columns,
                        link.unique_target,
                    ]
                    for link in resource.links
                ],
            }
            for resource in request.resources
        ],
        "catalog": snapshot,
        "auxiliaries": {
            "ledger": _aux_payload(request.auxiliaries.ledger),
            "decision": _aux_payload(request.auxiliaries.decision),
            "audit": _aux_payload(request.auxiliaries.audit),
            "outcome": _aux_payload(request.auxiliaries.outcome),
            "outbox": _aux_payload(request.auxiliaries.outbox),
        },
        "server_version": version,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def preflight(connection: _Connection, request: PostgresBindingRequest) -> PostgresProof:
    """Check every selected capability against the live catalog and stored rows."""
    facts = session_facts(connection)
    if facts["role"] != request.host.writer_role or facts["read_only"] is True:
        raise SessionInvalid("preflight needs the host-declared writable session.")
    snapshot = _catalog(connection, request)
    for resource in request.resources:
        columns = cast(Mapping[str, Mapping[str, object]], snapshot[resource.table]["columns"])
        _check_column(
            resource.table,
            columns,
            resource.key_column,
            _TEXT_TYPES,
            nullable=False,
            error=MappingDrift,
        )
        _check_column(
            resource.table,
            columns,
            resource.tenant_column,
            _TEXT_TYPES,
            nullable=False,
            error=TenancyDrift,
        )
        _check_column(
            resource.table,
            columns,
            resource.scope_column,
            _TEXT_TYPES,
            nullable=False,
            error=TenancyDrift,
        )
        _check_column(
            resource.table,
            columns,
            resource.revision_column,
            _I64_TYPES,
            nullable=False,
            error=MappingDrift,
        )
        for name, codec in resource.codec.fields.items():
            _check_column(
                resource.table,
                columns,
                resource.codec.columns[name],
                _LOGICAL_TYPES[codec.logical_type],
                nullable=codec.nullable,
                error=CodecDrift,
            )
        wanted = frozenset({resource.tenant_column, resource.key_column})
        if wanted not in {
            frozenset(names)
            for names in cast(Sequence[Sequence[str]], snapshot[resource.table]["unique"])
        }:
            raise TenancyDrift("canonical tenant/key uniqueness is not enforced in the catalog.")
        _check_rows(connection, request, resource)
        for link in resource.links:
            _check_link(request, resource, link, snapshot)
    _check_capabilities(request)
    aux = request.auxiliaries
    for table in (aux.ledger, aux.decision, aux.audit, aux.outcome, aux.outbox):
        if table is not None:
            _check_aux(table, snapshot)
    digest = _digest(request, snapshot, str(facts["server_version"]))
    resources = {
        f"{item.definition.identity}@{item.definition.version}": hashlib.sha256(
            json.dumps(
                [item.table, dict(sorted(item.codec.columns.items()))], sort_keys=True
            ).encode()
        ).hexdigest()
        for item in request.resources
    }
    return PostgresProof(
        schema=request.host.schema,
        mapping_version=request.host.mapping_version,
        server_version=str(facts["server_version"]),
        writer_role=request.host.writer_role,
        reader_role=request.host.reader_role,
        capabilities=request.capabilities,
        resources=MappingProxyType(resources),
        catalog_digest=digest,
    )


def verify_session(
    connection: _Connection, proof: PostgresProof, *, role: str, writable: bool
) -> SessionInvalid | None:
    """Re-check the session's role and server before mapping work starts."""
    facts = session_facts(connection)
    if facts["role"] != role:
        return SessionInvalid("the session role is not the host-declared role.")
    if writable and (facts["read_only"] is True or facts["server_version"] != proof.server_version):
        return SessionInvalid("the session cannot serve the mapped writes.")
    return None


def recheck(
    connection: _Connection,
    request: PostgresBindingRequest,
    proof: PostgresProof,
    *,
    role: str,
    writable: bool,
) -> PostgresBindingError | None:
    """Check that a later physical session still matches the bound proof."""
    problem = verify_session(connection, proof, role=role, writable=writable)
    if problem is not None:
        return problem
    version = str(session_facts(connection)["server_version"])
    if _digest(request, _catalog(connection, request), version) != proof.catalog_digest:
        return MappingDrift("the catalog drifted after the binding proof was issued.")
    return None


__all__ = [
    "CapabilityUnavailable",
    "CodecDrift",
    "CreateConflict",
    "InvalidPostgresRequest",
    "MappingDrift",
    "PostgresAuxTable",
    "PostgresAuxiliaries",
    "PostgresBindingError",
    "PostgresBindingRequest",
    "PostgresCapability",
    "PostgresHost",
    "PostgresLink",
    "PostgresProof",
    "PostgresResource",
    "RelationDrift",
    "SessionInvalid",
    "TenancyDrift",
    "preflight",
    "session_facts",
    "recheck",
    "verify_session",
]
