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

from codology.actions.binding import SessionPlan
from codology.actions.ports import (
    SessionMismatch,
    TransactionUnavailable,
)
from codology.adapters.postgres.approval import PostgresApprovalProvider
from codology.adapters.postgres.binding import (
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
from codology.adapters.postgres.binding import preflight as preflight_binding
from codology.adapters.postgres.unit import PostgresProvider, PostgresUnit
from codology.adapters.value_codec import ValueCodec
from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLinkGraph
from codology.read.link_traversal import LinkTraversalAdapter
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
        from codology.adapters.postgres.link_routes import PostgresLinkRoutes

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

    def transaction_provider(self, session: str) -> PostgresProvider:
        """Bind the product write/ledger/outbox port to one host session label.

        ``session`` is the exact session identity the host also enlists in its
        deployment plan. Every unit then opens one physical writable session
        and refuses a plan that names a different one.
        """
        return PostgresProvider(self, session)

    def approval_provider(self, session: str) -> PostgresApprovalProvider:
        """Bind the durable approval, decision audit and resume ports.

        The host must have selected the ``approval`` capability and declared
        ledger, decision, audit and outcome tables. Callback decisions and
        resume outcomes each open their own physical transaction.
        """
        return PostgresApprovalProvider(self, session)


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

    def begin(self, plan: SessionPlan, *, session_name: str | None = None) -> PostgresUnit:
        """Open one transaction only for a plan bound to this physical session.

        ``session_name`` is the host-declared session identity used by the
        product provider; without it the plan must name this connection label.
        """
        self._bound.require(PostgresCapability.ATOMIC)
        if self.closed or not self.writable:
            raise TransactionUnavailable("no writable physical session is open.")
        expected = self.label if session_name is None else session_name
        if plan.provider != _PROVIDER or plan.session != expected:
            raise SessionMismatch("the plan does not name this physical session.")
        return PostgresUnit(self._bound, self)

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


__all__ = [
    "BoundPostgres",
    "PostgresApprovalProvider",
    "PostgresProvider",
    "PostgresReadProvider",
    "PostgresSession",
    "PostgresUnit",
    "bind_postgres",
]
