"""Host-bound Databricks read adapter: governed reads and declared-link hops.

The host calls :func:`bind_databricks` once with a complete declaration and
a transport factory. Each session owns one host-supplied statement executor
against one SQL warehouse; the adapter never reads a credential store or
the environment, never creates or seeds schema objects, and opens no write
path of any kind. Every operation checks the binding's selected capability
and the catalog proof before touching a row. Traversal is one declared
source-side link at a time: multi-hop governed route planning is not
provided by this read binding, and a fetch that asks for traversal is
refused instead of being approximated.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from hashlib import sha256
from typing import Protocol, cast

from codology.actions.ports import TransactionUnavailable
from codology.adapters.databricks.binding import (
    CapabilityUnavailable,
    DatabricksBindingError,
    DatabricksBindingRequest,
    DatabricksCapability,
    DatabricksLink,
    DatabricksProof,
    DatabricksResource,
    MappingDrift,
    RelationDrift,
    recheck,
)
from codology.adapters.databricks.binding import (
    preflight as preflight_binding,
)
from codology.adapters.databricks.declaration import (
    InvalidDatabricksRequest,
    PermissionRefused,
    StatementExecutor,
    WarehouseUnavailable,
)
from codology.adapters.databricks.declaration import (
    nonempty_text as _text,
)
from codology.adapters.value_codec import ValueCodec
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    AllOf,
    Comparison,
    OrderBy,
    QueryPage,
    QueryPredicate,
    QueryRequest,
    QueryRow,
    ReadGrant,
    UnsupportedSecureQuery,
    VersionedRef,
    is_issued_ref,
    issue_cursor,
    issue_provenance,
    issued_provenance,
)

_PROVIDER = "codology.databricks"
_COMPARE = {
    "==": "=",
    "!=": "<>",
    ">": ">",
    ">=": ">=",
    "<": "<",
    "<=": "<=",
}
ConnectFactory = Callable[[], StatementExecutor]


class _SqlCursor(Protocol):
    """The cursor surface the lazy connector executor uses."""

    def execute(self, statement: str, parameters: tuple[object, ...]) -> None: ...

    def fetchall(self) -> Sequence[Sequence[object]]: ...

    def close(self) -> None: ...


class _SqlConnection(Protocol):
    """The connection surface the lazy connector executor uses."""

    def cursor(self) -> _SqlCursor: ...

    def close(self) -> None: ...


def _quoted(name: str) -> str:
    return "`" + name + "`"


def _qualified(catalog: str, schema: str, table: str) -> str:
    return f"{_quoted(catalog)}.{_quoted(schema)}.{_quoted(table)}"


def _rows(
    executor: StatementExecutor, statement: str, parameters: Sequence[object] = ()
) -> list[tuple[object, ...]]:
    return [tuple(row) for row in executor.execute(statement, tuple(parameters))]


def _one(
    executor: StatementExecutor, statement: str, parameters: Sequence[object] = ()
) -> tuple[object, ...] | None:
    found = _rows(executor, statement, parameters)
    return None if not found else found[0]


class _DbSqlExecutor:
    """Statement executor over one lazily imported Databricks SQL connection."""

    def __init__(self, connection: _SqlConnection) -> None:
        self._connection = connection
        self._closed = False

    def execute(self, statement: str, parameters: tuple[object, ...]) -> list[tuple[object, ...]]:
        cursor = self._connection.cursor()
        try:
            cursor.execute(statement, parameters)
            return [tuple(row) for row in cursor.fetchall()]
        except Exception as error:
            detail = f"{type(error).__name__}: {error}".lower()
            if any(
                marker in detail
                for marker in ("permission", "access denied", "not authorized", "unauthorized")
            ):
                raise PermissionRefused("the source denied this read.") from error
            raise WarehouseUnavailable("the warehouse could not execute this read.") from error
        finally:
            cursor.close()

    def close(self) -> None:
        if not self._closed:
            self._connection.close()
            self._closed = True


def connect_databricks_sql(
    *, server_hostname: str, http_path: str, access_token: str
) -> ConnectFactory:
    """Return a factory for executors over the Databricks SQL connector.

    The connector is imported only when a session is opened, so importing
    ``codology`` or selecting another backend never requires it. The token
    stays in this closure and is never stored on the binding or its proof.
    """
    _text(server_hostname, "server_hostname")
    _text(http_path, "http_path")
    _text(access_token, "access_token")

    def factory() -> StatementExecutor:
        try:
            from databricks.sql import connect as sql_connect  # pyright: ignore
        except ImportError as error:
            raise WarehouseUnavailable(
                "the Databricks SQL connector is not installed in this environment."
            ) from error
        connection = cast(
            _SqlConnection,
            sql_connect(
                server_hostname=server_hostname,
                http_path=http_path,
                access_token=access_token,
            ),
        )
        return _DbSqlExecutor(connection)

    return factory


def _unconfigured_factory() -> StatementExecutor:
    raise WarehouseUnavailable("no statement transport was configured for this Databricks binding.")


class BoundDatabricks:
    """One host binding: capability gates and a factory for read sessions."""

    def __init__(
        self,
        request: DatabricksBindingRequest,
        proof: DatabricksProof,
        connect: ConnectFactory,
    ) -> None:
        self._request = request
        self._proof = proof
        self._connect = connect

    @property
    def proof(self) -> DatabricksProof:
        """The secret-free catalog proof; no endpoint or credential is exposed."""
        return self._proof

    @property
    def request(self) -> DatabricksBindingRequest:
        """The exact host declaration this binding was proven against."""
        return self._request

    def declaration(self, source: DefinitionKey, name: str) -> DatabricksLink:
        """Find one host-declared directed link, never infer one from the catalog."""
        resource = self.resource(source)
        for link in resource.links:
            if link.name == name:
                return link
        raise MappingDrift("no declared link carries this source and name.")

    def recheck_read(self, session: DatabricksSession) -> DatabricksBindingError | None:
        """Recheck a read session's identity and live catalog before mapping rows."""
        return recheck(session.executor, self._request, self._proof)

    def require(self, capability: DatabricksCapability) -> None:
        """Refuse an operation whose capability the host did not select."""
        if capability not in self._proof.capabilities:
            raise CapabilityUnavailable("this binding does not include the requested capability.")

    def resource(self, definition: DefinitionKey) -> DatabricksResource:
        """Find one exact versioned resource mapping without a latest fallback."""
        for item in self._request.resources:
            if item.definition == definition:
                return item
        raise MappingDrift("no exact versioned mapping exists for this definition.")

    def resource_named(self, name: str) -> DatabricksResource:
        for item in self._request.resources:
            identity = f"{item.definition.identity}@{item.definition.version}"
            if name in (item.definition.identity, identity):
                return item
        raise MappingDrift("no mapped resource carries this logical name.")

    def open_session(self, *, writable: bool = False) -> DatabricksSession:
        """Open one read-only warehouse session and recheck it against the proof."""
        if writable:
            raise CapabilityUnavailable(
                "this Databricks binding is read-only; no write capability exists."
            )
        executor = self._connect()
        try:
            problem = recheck(executor, self._request, self._proof)
            if problem is not None:
                raise problem
            found = _one(executor, "SELECT current_user()")
            principal = None if found is None or found[0] is None else str(found[0])
        except Exception:
            executor.close()
            raise
        return DatabricksSession(self, executor, principal)


def bind_databricks(
    request: DatabricksBindingRequest, *, connect: ConnectFactory | None = None
) -> BoundDatabricks:
    """Validate the host declaration against the live warehouse and bind it.

    ``connect`` is a host-supplied factory returning one statement executor.
    Without it no transport is invented: binding fails closed before any
    statement runs, and no other backend is substituted.
    """
    if not isinstance(cast(object, request), DatabricksBindingRequest):
        raise InvalidDatabricksRequest("bind_databricks() needs a complete host request.")
    factory = _unconfigured_factory if connect is None else connect
    executor = factory()
    try:
        proof = preflight_binding(executor, request)
    finally:
        executor.close()
    return BoundDatabricks(request, proof, factory)


class DatabricksSession:
    """One host transport owned by the caller for its whole lifetime."""

    _PROVIDER = _PROVIDER

    def __init__(
        self, bound: BoundDatabricks, executor: StatementExecutor, principal: str | None
    ) -> None:
        self._bound = bound
        self.executor = executor
        self.principal = principal
        self.closed = False
        self.label = (
            f"{_PROVIDER}:{bound.proof.catalog}.{bound.proof.schema}:"
            f"{principal or 'unidentified'}:{bound.proof.warehouse_id}"
        )

    @property
    def bound(self) -> BoundDatabricks:
        """The binding that issued this warehouse session."""
        return self._bound

    def reader(self) -> DatabricksReadProvider:
        """The governed read port on this exact warehouse session."""
        if self.closed:
            raise TransactionUnavailable("the session is closed.")
        self._bound.require(DatabricksCapability.READ_REF)
        return DatabricksReadProvider(self._bound, self)

    def close(self) -> None:
        if not self.closed:
            self.executor.close()
            self.closed = True


class DatabricksReadProvider:
    """SecureQueryProvider backed by exact, preflighted logical mappings."""

    def __init__(self, bound: BoundDatabricks, session: DatabricksSession) -> None:
        self._bound = bound
        self._session = session

    def codec_for(self, definition: DefinitionKey) -> ValueCodec | None:
        """The exact pinned codec for a typed predicate, or no codec."""
        for resource in self._bound.request.resources:
            if resource.definition == definition:
                return resource.codec
        return None

    def query_binding_fingerprint(self, definition: DefinitionKey) -> str | None:
        """Bind an issued cursor to this exact mapping and catalog proof."""
        digest = self._bound.proof.resources.get(f"{definition.identity}@{definition.version}")
        if digest is None:
            return None
        payload = json.dumps(
            [
                digest,
                self._bound.proof.catalog_digest,
                f"{self._bound.proof.catalog}.{self._bound.proof.schema}",
                self._bound.proof.mapping_version,
            ],
            separators=(",", ":"),
            sort_keys=True,
        )
        return sha256(payload.encode()).hexdigest()

    def _ensure_current(self) -> None:
        """Refuse a mapped read after identity or catalog drift."""
        problem = self._bound.recheck_read(self._session)
        if problem is not None:
            raise problem

    def _table(self, resource: DatabricksResource) -> str:
        proof = self._bound.proof
        return _qualified(proof.catalog, proof.schema, resource.table)

    def _physical(self, resource: DatabricksResource, field: str) -> str:
        if field in resource.codec.columns:
            return resource.codec.columns[field]
        system = {
            "id": resource.key_column,
            "key": resource.key_column,
            "version": resource.revision_column,
            "tenant": resource.tenant_column,
            "scope": resource.scope_column,
        }
        if field in system:
            return system[field]
        if field in resource.codec.passthrough:
            return field
        raise UnsupportedSecureQuery("the requested field has no proven physical mapping.")

    def _predicate(
        self, resource: DatabricksResource, predicate: QueryPredicate | None
    ) -> tuple[list[str], list[object]]:
        clauses: list[str] = []
        parameters: list[object] = []

        def add(item: QueryPredicate) -> None:
            if isinstance(item, AllOf):
                for part in item.parts:
                    add(part)
                return
            if type(item) is not Comparison:
                raise UnsupportedSecureQuery("unsupported predicate type.")
            if item.field in ("id", "key", "version", "tenant", "scope"):
                encoded = item
            else:
                encoded = resource.codec.encode_predicate(item)
            if type(encoded) is not Comparison:
                raise UnsupportedSecureQuery("unsupported predicate type.")
            item = encoded
            column = self._physical(resource, item.field)
            if item.value is None:
                operator = "IS NULL" if item.op == "==" else "IS NOT NULL"
                if item.op not in ("==", "!="):
                    raise UnsupportedSecureQuery("NULL supports equality only.")
                clauses.append(f"{_quoted(column)} {operator}")
                return
            clauses.append(f"{_quoted(column)} {_COMPARE[item.op]} ?")
            parameters.append(item.value)

        if predicate is not None:
            add(predicate)
        return clauses, parameters

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        bound = self._bound
        bound.require(DatabricksCapability.READ_REF)
        if self._session.closed:
            raise TransactionUnavailable("the read session is closed.")
        self._ensure_current()
        if request.traverse is not None:
            bound.require(DatabricksCapability.LINK)
            raise UnsupportedSecureQuery(
                "multi-hop traversal is not proven by this read binding; "
                "traverse one declared link at a time."
            )
        if type(request.limit) is not int or request.limit < 1:
            raise UnsupportedSecureQuery("a read needs a positive integer limit.")
        resource = bound.resource(request.definition)
        table = self._table(resource)
        key = _quoted(resource.key_column)
        tenant = _quoted(resource.tenant_column)
        scope = _quoted(resource.scope_column)
        clauses = [
            f"{tenant} = ?",
            f"{scope} IN ({', '.join('?' for _ in request.grant.scopes)})",
        ]
        parameters: list[object] = [request.grant.tenant, *request.grant.scopes]
        extra, values = self._predicate(resource, request.predicate)
        clauses.extend(extra)
        parameters.extend(values)
        where = " AND ".join(clauses)
        order_column = self._physical(resource, request.order.field)
        selected = list(
            dict.fromkeys(
                [
                    resource.key_column,
                    resource.revision_column,
                    resource.tenant_column,
                    resource.scope_column,
                    *resource.codec.columns.values(),
                    order_column,
                ]
            )
        )
        executor = self._session.executor
        duplicate = _one(
            executor,
            f"SELECT 1 FROM {table} WHERE {tenant} = ? GROUP BY {key} HAVING COUNT(*) > 1 LIMIT 1",
            (request.grant.tenant,),
        )
        if duplicate is not None:
            raise MappingDrift("the authorized set has duplicate canonical keys.")
        count: int | None = None
        if request.count_requested:
            found = _one(
                executor,
                f"SELECT COUNT(*) FROM {table} WHERE {where}",
                tuple(parameters),
            )
            count = int(cast(int, found[0])) if found is not None else None
        paged = where
        page_parameters = list(parameters)
        if request.after is not None:
            direction = ">" if request.order.direction == "asc" else "<"
            paged = (
                f"{where} AND ({_quoted(order_column)} {direction} ? "
                f"OR ({_quoted(order_column)} = ? AND {key} > ?))"
            )
            page_parameters.extend(
                [request.after.order_value, request.after.order_value, request.after.key]
            )
        direction = "ASC" if request.order.direction == "asc" else "DESC"
        columns = ", ".join(_quoted(name) for name in selected)
        found_rows = _rows(
            executor,
            f"SELECT {columns} FROM {table} WHERE {paged} "
            f"ORDER BY {_quoted(order_column)} {direction}, {key} ASC LIMIT {request.limit + 1}",
            tuple(page_parameters),
        )
        selected_values = [
            {name: row[index] for index, name in enumerate(selected)}
            for row in found_rows[: request.limit]
        ]
        rows = tuple(self._row(request, resource, values_) for values_ in selected_values)
        cursor = None
        if len(found_rows) > request.limit and rows:
            last = found_rows[request.limit - 1][selected.index(order_column)]
            cursor = issue_cursor(request.cursor_scope, cast(str | int | None, last), rows[-1].key)
        return QueryPage(rows=rows, count=count, next_cursor=cursor)

    def _row(
        self,
        request: QueryRequest,
        resource: DatabricksResource,
        raw: Mapping[str, object],
    ) -> QueryRow[object]:
        physical = {name: raw[column] for name, column in resource.codec.columns.items()}
        values = resource.codec.decode_values(physical)
        key_raw = raw[resource.key_column]
        revision_raw = raw[resource.revision_column]
        tenant_raw = raw[resource.tenant_column]
        scope_raw = raw[resource.scope_column]
        if key_raw is None or revision_raw is None or tenant_raw is None or scope_raw is None:
            raise MappingDrift("a mapped row carries a null system value.")
        key = str(key_raw)
        revision = int(cast(int, revision_raw))
        return QueryRow.issue(
            request.definition,
            key,
            revision,
            values,
            provenance=issue_provenance(str(tenant_raw), (str(scope_raw),)),
        )

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        self._bound.require(DatabricksCapability.READ_REF)
        provenance = issued_provenance(ref)
        if (
            not is_issued_ref(ref)
            or provenance is None
            or provenance.tenant != grant.tenant
            or not set(provenance.scopes) & set(grant.scopes)
            or ref.definition != grant.definition
        ):
            return None
        if self._session.closed:
            raise TransactionUnavailable("the read session is closed.")
        self._ensure_current()
        resource = self._bound.resource(ref.definition)
        table = self._table(resource)
        key = _quoted(resource.key_column)
        tenant = _quoted(resource.tenant_column)
        scope = _quoted(resource.scope_column)
        executor = self._session.executor
        duplicates = _one(
            executor,
            f"SELECT COUNT(*) FROM {table} WHERE {tenant} = ? AND {key} = ?",
            (grant.tenant, ref.key),
        )
        if duplicates is None or int(cast(int, duplicates[0])) != 1:
            return None
        columns = ", ".join(
            _quoted(name)
            for name in dict.fromkeys(
                [
                    *resource.codec.columns.values(),
                    resource.tenant_column,
                    resource.scope_column,
                    resource.key_column,
                    resource.revision_column,
                ]
            )
        )
        found = _one(
            executor,
            f"SELECT {columns} FROM {table} WHERE {tenant} = ? AND {scope} IN "
            f"({', '.join('?' for _ in grant.scopes)}) AND {key} = ?",
            (grant.tenant, *grant.scopes, ref.key),
        )
        if found is None:
            return None
        order = OrderBy(next(iter(resource.codec.columns)), "asc")
        request = QueryRequest(
            definition=ref.definition,
            grant=grant,
            predicate=None,
            order=order,
            after=None,
            limit=1,
            count_requested=False,
            traverse=None,
            cursor_scope="",
        )
        names = dict.fromkeys(
            [
                *resource.codec.columns.values(),
                resource.tenant_column,
                resource.scope_column,
                resource.key_column,
                resource.revision_column,
            ]
        )
        raw = {name: found[list(names).index(name)] for name in names}
        return self._row(request, resource, raw)

    def _source_value(
        self,
        source: QueryRow[object],
        resource: DatabricksResource,
        *,
        tenant: str,
        scope: str,
        column: str,
    ) -> object:
        if column == resource.key_column:
            return source.key
        if column == resource.tenant_column:
            return tenant
        if column == resource.scope_column:
            return scope
        if column == resource.revision_column:
            return source.instance_version
        logical = next(
            (name for name, physical in resource.codec.columns.items() if physical == column),
            None,
        )
        if logical is None or logical not in source.values:
            raise RelationDrift("a link column has no value on the source row.")
        return source.values[logical]

    def traverse(
        self, source: QueryRow[object], link_name: str, grant: ReadGrant
    ) -> QueryRow[object] | None:
        """Traverse one declared source-side one-link to its single target row.

        The target is read through the declared mapping only: tenant and
        scope come from the issued source row, the foreign values from its
        typed fields, and the lookup itself is pushed to the warehouse. A
        required link whose value is null, whose target is absent or whose
        target is duplicated refuses the traversal; an optional link with a
        null value returns ``None``.
        """
        self._bound.require(DatabricksCapability.LINK)
        if self._session.closed:
            raise TransactionUnavailable("the read session is closed.")
        provenance = issued_provenance(source)
        if provenance is None or len(provenance.scopes) != 1:
            raise RelationDrift("the source row carries no single-scope provenance.")
        scope = provenance.scopes[0]
        link = self._bound.declaration(source.definition, link_name)
        if grant.definition != link.target or grant.tenant != provenance.tenant:
            raise RelationDrift("the grant does not cover this link target.")
        if link.foreign_key_side != "source" or link.cardinality != "one":
            raise RelationDrift("only a source-side one-link is proven by this binding.")
        self._ensure_current()
        source_resource = self._bound.resource(source.definition)
        target = self._bound.resource(link.target)
        pairs = tuple(zip(link.foreign_key_columns, link.referenced_columns, strict=True))
        values = [
            self._source_value(
                source, source_resource, tenant=provenance.tenant, scope=scope, column=fk
            )
            for fk, _ref in pairs
        ]
        if any(value is None for value in values):
            if link.optional:
                return None
            raise RelationDrift("a required link value is null on the source row.")
        clauses: list[str] = []
        parameters: list[object] = []
        for (_fk, ref), value in zip(pairs, values, strict=True):
            clauses.append(f"{_quoted(ref)} = ?")
            parameters.append(value)
        referenced = set(link.referenced_columns)
        if target.tenant_column not in referenced:
            clauses.append(f"{_quoted(target.tenant_column)} = ?")
            parameters.append(provenance.tenant)
        if target.scope_column not in referenced:
            clauses.append(f"{_quoted(target.scope_column)} = ?")
            parameters.append(scope)
        columns = ", ".join(
            _quoted(name)
            for name in dict.fromkeys(
                [
                    *target.codec.columns.values(),
                    target.tenant_column,
                    target.scope_column,
                    target.key_column,
                    target.revision_column,
                ]
            )
        )
        found_rows = _rows(
            self._session.executor,
            f"SELECT {columns} FROM {self._table(target)} WHERE {' AND '.join(clauses)} LIMIT 2",
            tuple(parameters),
        )
        if not found_rows:
            raise RelationDrift("the declared link target row is absent.")
        if len(found_rows) > 1:
            raise RelationDrift("the declared link target is not unique.")
        names = dict.fromkeys(
            [
                *target.codec.columns.values(),
                target.tenant_column,
                target.scope_column,
                target.key_column,
                target.revision_column,
            ]
        )
        raw = {name: found_rows[0][list(names).index(name)] for name in names}
        request = QueryRequest(
            definition=link.target,
            grant=grant,
            predicate=None,
            order=OrderBy(next(iter(target.codec.columns)), "asc"),
            after=None,
            limit=1,
            count_requested=False,
            traverse=None,
            cursor_scope="",
        )
        return self._row(request, target, raw)


__all__ = [
    "BoundDatabricks",
    "DatabricksReadProvider",
    "DatabricksSession",
    "bind_databricks",
    "connect_databricks_sql",
]
