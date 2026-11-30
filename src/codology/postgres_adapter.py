"""Installable PostgreSQL product adapter: bound sessions, governed reads and writes.

The host calls :func:`bind_postgres` once with a complete declaration. The
adapter opens only the physical sessions the host named, never reads test
configuration or the environment, never creates or seeds schema objects, and
exposes no observer. Every operation checks the binding's selected capability
and the catalog proof before touching a row. Logical identity, key and row
revision come from the host mapping, so a physical rename changes only proof
digests, not the ref or key a consumer sees.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from hashlib import sha256
from typing import cast

from codology.binding import SessionPlan
from codology.link_graph import BoundLinkGraph
from codology.link_traversal import LinkTraversalAdapter
from codology.ports import (
    ApplyResult,
    GuardedWrite,
    SessionMismatch,
    StalePlan,
    TransactionUnavailable,
)
from codology.postgres_binding import (
    CapabilityUnavailable,
    ConnectionLike,
    CursorLike,
    InvalidPostgresRequest,
    MappingDrift,
    PostgresBindingError,
    PostgresBindingRequest,
    PostgresCapability,
    PostgresLink,
    PostgresProof,
    PostgresResource,
    recheck,
    session_facts,
)
from codology.postgres_binding import preflight as preflight_binding
from codology.query import (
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
from codology.snapshot import DefinitionKey
from codology.value_codec import ValueCodec

_Connection = ConnectionLike
_Cursor = CursorLike
_PROVIDER = "codology.postgres"
_COMPARE = {
    "==": "=",
    "!=": "<>",
    ">": ">",
    ">=": ">=",
    "<": "<",
    "<=": "<=",
}
Connect = Callable[[str], object]


def _quoted(name: str) -> str:
    return '"' + name + '"'


def _qualified(schema: str, table: str) -> str:
    return f"{_quoted(schema)}.{_quoted(table)}"


def _driver_connect(dsn: str) -> object:
    try:
        from psycopg import connect
    except ImportError as error:  # pragma: no cover - depends on host packaging
        raise PostgresBindingError(
            "psycopg 3 is optional and is not installed in this environment."
        ) from error
    return connect(dsn)


def _cursor(connection: _Connection, statement: str, params: Sequence[object] = ()) -> _Cursor:
    return connection.execute(statement, tuple(params))


def _one(cursor: _Cursor) -> tuple[object, ...] | None:
    row = cursor.fetchone()
    return None if row is None else tuple(row)


class BoundPostgres:
    """One host binding: capability gates and a factory for physical sessions."""

    def __init__(
        self, request: PostgresBindingRequest, proof: PostgresProof, connect: Connect
    ) -> None:
        self._request = request
        self._proof = proof
        self._connect = connect

    @property
    def proof(self) -> PostgresProof:
        """The secret-free catalog proof; no endpoint or credential is exposed."""
        return self._proof

    @property
    def request(self) -> PostgresBindingRequest:
        """The exact host declaration this binding was proven against."""
        return self._request

    def declaration(self, source: DefinitionKey, name: str) -> PostgresLink:
        """Find one host-declared directed link, never infer one from the catalog."""
        resource = self.resource(source)
        for link in resource.links:
            if link.name == name:
                return link
        raise MappingDrift("no declared link carries this source and name.")

    def recheck_read(self, session: PostgresSession) -> PostgresBindingError | None:
        """Recheck a read session's role and live catalog before mapping rows."""
        return recheck(
            session.connection,
            self._request,
            self._proof,
            role=session.role,
            writable=False,
        )

    def link_routes(self, graph: BoundLinkGraph) -> LinkTraversalAdapter:
        """Bind a versioned link graph to the product PostgreSQL route executor."""
        from codology.postgres_link_routes import PostgresLinkRoutes

        return PostgresLinkRoutes(self, graph)

    def require(self, capability: PostgresCapability) -> None:
        """Refuse an operation whose capability the host did not select."""
        if capability not in self._proof.capabilities:
            raise CapabilityUnavailable("this binding does not include the requested capability.")

    def resource(self, definition: DefinitionKey) -> PostgresResource:
        """Find one exact versioned resource mapping without a latest fallback."""
        for item in self._request.resources:
            if item.definition == definition:
                return item
        raise MappingDrift("no exact versioned mapping exists for this definition.")

    def resource_named(self, name: str) -> PostgresResource:
        for item in self._request.resources:
            identity = f"{item.definition.identity}@{item.definition.version}"
            if name in (item.definition.identity, identity):
                return item
        raise MappingDrift("no mapped resource carries this logical name.")

    def open_session(self, *, writable: bool = True) -> PostgresSession:
        """Open one physical session and recheck it against the binding proof."""
        host = self._request.host
        dsn = host.dsn if writable else (host.read_dsn or host.dsn)
        role = host.writer_role if writable else (host.reader_role or host.writer_role)
        connection = cast(_Connection, self._connect(dsn))
        try:
            _cursor(connection, f"SET search_path TO {_quoted(self._proof.schema)}")
            problem = recheck(connection, self._request, self._proof, role=role, writable=writable)
            if problem is not None:
                raise problem
        except Exception:
            connection.close()
            raise
        return PostgresSession(self, connection, role, writable)

    def recheck_session(self, session: PostgresSession) -> Exception | None:
        """Check the writer session again before a transaction commits."""
        problem = recheck(
            session.connection,
            self._request,
            self._proof,
            role=session.role,
            writable=True,
        )
        if problem is not None:
            return problem
        if session_facts(session.connection)["read_only"] is True:
            return SessionMismatch("the session became read-only before commit.")
        return None


def bind_postgres(
    request: PostgresBindingRequest, *, connect: Connect | None = None
) -> BoundPostgres:
    """Validate the host declaration against the live backend and bind it.

    ``connect`` is an optional host-supplied factory for a psycopg connection.
    The default imports the optional driver lazily, so ``codology`` and the
    SQLite path never require psycopg at import time.
    """
    if not isinstance(cast(object, request), PostgresBindingRequest):
        raise InvalidPostgresRequest("bind_postgres() needs a complete host request.")
    factory = _driver_connect if connect is None else connect
    connection = cast(_Connection, factory(request.host.dsn))
    try:
        proof = preflight_binding(connection, request)
    finally:
        connection.close()
    return BoundPostgres(request, proof, factory)


class PostgresSession:
    """One physical connection owned by the caller for its whole lifetime."""

    def __init__(
        self, bound: BoundPostgres, connection: _Connection, role: str, writable: bool
    ) -> None:
        self._bound = bound
        self.connection = connection
        self.role = role
        self.writable = writable
        self.closed = False
        backend = int(cast(int, session_facts(connection)["backend_pid"]))
        self.label = f"{_PROVIDER}:{bound.proof.schema}:{role}:{backend}"

    @property
    def bound(self) -> BoundPostgres:
        """The binding that issued this physical session."""
        return self._bound

    def reader(self) -> PostgresReadProvider:
        """The governed read port on this exact physical session."""
        if self.closed:
            raise TransactionUnavailable("the session is closed.")
        self._bound.require(PostgresCapability.READ_REF)
        return PostgresReadProvider(self._bound, self)

    def begin(self, plan: SessionPlan) -> PostgresUnit:
        """Open one transaction only for a plan bound to this physical session."""
        self._bound.require(PostgresCapability.ATOMIC)
        if self.closed or not self.writable:
            raise TransactionUnavailable("no writable physical session is open.")
        if plan.provider != _PROVIDER or plan.session != self.label:
            raise SessionMismatch("the plan does not name this physical session.")
        return PostgresUnit(self)

    def close(self) -> None:
        if not self.closed:
            self.connection.close()
            self.closed = True


class PostgresReadProvider:
    """SecureQueryProvider backed by exact, preflighted logical mappings."""

    def __init__(self, bound: BoundPostgres, session: PostgresSession) -> None:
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
                self._bound.proof.schema,
                self._bound.proof.mapping_version,
            ],
            separators=(",", ":"),
            sort_keys=True,
        )
        return sha256(payload.encode()).hexdigest()

    def _ensure_current(self) -> None:
        """Refuse a mapped read after role, server or catalog drift."""
        problem = self._bound.recheck_read(self._session)
        if problem is not None:
            raise problem

    def _physical(self, resource: PostgresResource, field: str) -> str:
        if field in resource.codec.columns:
            return resource.codec.columns[field]
        system = {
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
        self, resource: PostgresResource, predicate: QueryPredicate | None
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
            clauses.append(f"{_quoted(column)} {_COMPARE[item.op]} %s")
            parameters.append(item.value)

        if predicate is not None:
            add(predicate)
        return clauses, parameters

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        bound = self._bound
        bound.require(PostgresCapability.READ_REF)
        if self._session.closed:
            raise TransactionUnavailable("the read session is closed.")
        self._ensure_current()
        if request.traverse is not None:
            bound.require(PostgresCapability.LINK)
            raise UnsupportedSecureQuery("traversal is not proven by this binding.")
        resource = bound.resource(request.definition)
        schema = bound.proof.schema
        table = _qualified(schema, resource.table)
        key = _quoted(resource.key_column)
        tenant = _quoted(resource.tenant_column)
        scope = _quoted(resource.scope_column)
        clauses = [
            f"{tenant} = %s",
            f"{scope} IN ({', '.join('%s' for _ in request.grant.scopes)})",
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
        connection = self._session.connection
        try:
            duplicate = _one(
                _cursor(
                    connection,
                    f"SELECT 1 FROM {table} WHERE {tenant} = %s "
                    f"GROUP BY {key} HAVING COUNT(*) > 1 LIMIT 1",
                    (request.grant.tenant,),
                )
            )
            if duplicate is not None:
                raise MappingDrift("the authorized set has duplicate canonical keys.")
            count: int | None = None
            if request.count_requested:
                found = _one(
                    _cursor(
                        connection,
                        f"SELECT COUNT(*) FROM {table} WHERE {where}",
                        tuple(parameters),
                    )
                )
                count = int(cast(int, found[0])) if found is not None else None
            paged = where
            page_parameters = list(parameters)
            if request.after is not None:
                direction = ">" if request.order.direction == "asc" else "<"
                paged = (
                    f"{where} AND ({_quoted(order_column)} {direction} %s "
                    f"OR ({_quoted(order_column)} = %s AND {key} > %s))"
                )
                page_parameters.extend(
                    [request.after.order_value, request.after.order_value, request.after.key]
                )
            direction = "ASC" if request.order.direction == "asc" else "DESC"
            columns = ", ".join(_quoted(name) for name in selected)
            found_rows = _cursor(
                connection,
                f"SELECT {columns} FROM {table} WHERE {paged} "
                f"ORDER BY {_quoted(order_column)} {direction}, {key} ASC LIMIT %s",
                (*page_parameters, request.limit + 1),
            ).fetchall()
        finally:
            connection.rollback()
        selected_values = [
            {name: row[index] for index, name in enumerate(selected)}
            for row in found_rows[: request.limit]
        ]
        rows = tuple(self._row(request, resource, values) for values in selected_values)
        cursor = None
        if len(found_rows) > request.limit and rows:
            last = found_rows[request.limit - 1][selected.index(order_column)]
            cursor = issue_cursor(request.cursor_scope, cast(str | int | None, last), rows[-1].key)
        return QueryPage(rows=rows, count=count, next_cursor=cursor)

    def _row(
        self,
        request: QueryRequest,
        resource: PostgresResource,
        raw: Mapping[str, object],
    ) -> QueryRow[object]:
        physical = {name: raw[column] for name, column in resource.codec.columns.items()}
        values = resource.codec.decode_values(physical)
        key = str(raw[resource.key_column])
        revision = int(cast(int, raw[resource.revision_column]))
        return QueryRow.issue(
            request.definition,
            key,
            revision,
            values,
            provenance=issue_provenance(
                str(raw[resource.tenant_column]), (str(raw[resource.scope_column]),)
            ),
        )

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        self._bound.require(PostgresCapability.READ_REF)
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
        table = _qualified(self._bound.proof.schema, resource.table)
        key = _quoted(resource.key_column)
        tenant = _quoted(resource.tenant_column)
        scope = _quoted(resource.scope_column)
        connection = self._session.connection
        try:
            duplicates = _one(
                _cursor(
                    connection,
                    f"SELECT COUNT(*) FROM {table} WHERE {tenant} = %s AND {key} = %s",
                    (grant.tenant, ref.key),
                )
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
                _cursor(
                    connection,
                    f"SELECT {columns} FROM {table} WHERE {tenant} = %s AND {scope} IN "
                    f"({', '.join('%s' for _ in grant.scopes)}) AND {key} = %s",
                    (grant.tenant, *grant.scopes, ref.key),
                )
            )
        finally:
            connection.rollback()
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


class PostgresUnit:
    """One physical transaction carrying guarded writes on one session."""

    def __init__(self, session: PostgresSession) -> None:
        _cursor(session.connection, "BEGIN")
        self._session = session
        self._connection = session.connection
        self.transaction = f"pg:{session.label}"
        self._ended = False

    def _ensure_open(self) -> None:
        if self._ended or self._session.closed:
            raise TransactionUnavailable("the transaction is no longer open.")

    def apply(self, write: GuardedWrite) -> ApplyResult:
        self._ensure_open()
        resource = self._session.bound.resource_named(write.resource)
        codec = resource.codec
        if not write.tenant or not write.scopes:
            raise MappingDrift("a guarded write must carry its authorized tenant and scopes.")
        assignments: list[str] = []
        parameters: list[object] = []
        for change in write.changes:
            column = self._physical(resource, change.column)
            value = (
                codec.encode_value(change.column, change.value)
                if change.column in codec.fields
                else _plain(change.value)
            )
            assignments.append(
                f"{_quoted(column)} = {_quoted(column)} + %s"
                if change.op == "add"
                else f"{_quoted(column)} = %s"
            )
            parameters.append(value)
        revision = _quoted(resource.revision_column)
        assignments.append(f"{revision} = {revision} + 1")
        predicates = [
            f"{_quoted(resource.key_column)} = %s",
            f"{revision} = %s",
            f"{_quoted(resource.tenant_column)} = %s",
            f"{_quoted(resource.scope_column)} IN ({', '.join('%s' for _ in write.scopes)})",
        ]
        parameters.extend([write.key, write.expected_version, write.tenant, *write.scopes])
        for condition in write.conditions:
            column = self._physical(resource, condition.column)
            value = (
                codec.encode_value(condition.column, condition.value)
                if condition.column in codec.fields
                else _plain(condition.value)
            )
            predicates.append(f"{_quoted(column)} {_COMPARE[condition.op]} %s")
            parameters.append(value)
        statement = (
            f"UPDATE {_qualified(self._session.bound.proof.schema, resource.table)} "
            f"SET {', '.join(assignments)} WHERE {' AND '.join(predicates)}"
        )
        cursor = _cursor(self._connection, statement, parameters)
        if cursor.rowcount != 1:
            raise StalePlan(
                write.resource, write.key, write.expected_version, cursor.rowcount, self.transaction
            )
        return ApplyResult(write.resource, write.key, 1, self.transaction)

    def _physical(self, resource: PostgresResource, field: str) -> str:
        if field in resource.codec.columns:
            return resource.codec.columns[field]
        if field == "version":
            return resource.revision_column
        if field == "key":
            return resource.key_column
        if field == "tenant":
            return resource.tenant_column
        if field == "scope":
            return resource.scope_column
        if field in resource.codec.passthrough:
            return field
        raise MappingDrift("the write names a field with no proven physical mapping.")

    def commit(self) -> None:
        self._ensure_open()
        problem = self._session.bound.recheck_session(self._session)
        if problem is not None:
            self.rollback()
            raise problem
        _cursor(self._connection, "COMMIT")
        self._ended = True

    def rollback(self) -> None:
        if not self._ended:
            _cursor(self._connection, "ROLLBACK")
            self._ended = True

    def close(self) -> None:
        self.rollback()
        self._session.close()


def _plain(value: object) -> object:
    if isinstance(value, bool) or not isinstance(value, str | int | None):
        raise MappingDrift("a passthrough value must be text, an integer or None.")
    return value


__all__ = [
    "BoundPostgres",
    "PostgresReadProvider",
    "PostgresSession",
    "PostgresUnit",
    "bind_postgres",
]
