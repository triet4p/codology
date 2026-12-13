"""PostgreSQL product transactions: guarded writes, request ledger and outbox.

The host asks a bound product adapter for a transaction provider and names the
same session label its deployment enlists. Every ``begin`` opens exactly one
physical connection and one server transaction; the guarded business writes,
the scoped request ledger entry and any pending outbox intents are written on
that transaction and commit once. A failed or ambiguous commit is reported to
the engine, never repaired by a second transaction or a partial retry.

Nothing in this module delivers an effect, opens a relay, or reads process
environment or test configuration. The host owns the schema, roles, DDL and
ledger/outbox column mapping.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from codology.actions.binding import Capability, SessionPlan
from codology.actions.ledger import DuplicateRequest, LedgerEntry, RequestScope, serialize
from codology.actions.outbox import EffectConflict, EffectEnvelope, EffectNotBound
from codology.actions.ports import (
    ApplyResult,
    CommitOutcomeUnknown,
    FreshnessGuard,
    GuardedCreate,
    GuardedWrite,
    SessionMismatch,
    StalePlan,
    TransactionUnavailable,
)
from codology.adapters.postgres.binding import (
    CapabilityUnavailable,
    ConnectionLike,
    CreateConflict,
    CursorLike,
    InvalidPostgresRequest,
    MappingDrift,
    PostgresAuxTable,
    PostgresBindingError,
    PostgresBindingRequest,
    PostgresCapability,
    PostgresProof,
    PostgresResource,
    recheck,
    session_facts,
)
from codology.model.snapshot import DefinitionKey
from codology.read.query import QueryRow, ReadGrant, VersionedRef

_PROVIDER = "codology.postgres"
_COMPARE = {
    "==": "=",
    "!=": "<>",
    ">": ">",
    ">=": ">=",
    "<": "<",
    "<=": "<=",
}

_LEDGER_ROLES = (
    "principal",
    "action",
    "request_key",
    "intent_fingerprint",
    "execution_id",
    "action_version",
    "status",
    "payload",
)
_OUTBOX_ROLES = ("id", "dedup_id", "payload", "status")
_LEDGER_SELECT = ("intent_fingerprint", "execution_id", "action_version", "status", "payload")


class _Reader(Protocol):
    """The governed read port a session exposes."""

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None: ...


class _Session(Protocol):
    """The physical session surface a unit executes against."""

    @property
    def connection(self) -> ConnectionLike: ...

    @property
    def label(self) -> str: ...

    @property
    def role(self) -> str: ...

    @property
    def closed(self) -> bool: ...

    def reader(self) -> _Reader: ...

    def begin(self, plan: SessionPlan, *, session_name: str | None = None) -> PostgresUnit: ...

    def close(self) -> None: ...


class _Bound(Protocol):
    """The binding surface the product provider and its unit rely on."""

    @property
    def request(self) -> PostgresBindingRequest: ...

    @property
    def proof(self) -> PostgresProof: ...

    def require(self, capability: PostgresCapability) -> None: ...

    def resource(self, definition: DefinitionKey) -> PostgresResource: ...

    def resource_named(self, name: str) -> PostgresResource: ...

    def open_session(self, *, writable: bool = True) -> _Session: ...


def _quoted(name: str) -> str:
    return '"' + name + '"'


def _qualified(schema: str, table: str) -> str:
    return f"{_quoted(schema)}.{_quoted(table)}"


def _execute(
    connection: ConnectionLike, statement: str, params: Sequence[object] = ()
) -> CursorLike:
    return connection.execute(statement, tuple(params))


def _one(cursor: CursorLike) -> tuple[object, ...] | None:
    row = cursor.fetchone()
    return None if row is None else tuple(row)


def _sqlstate(error: BaseException) -> str | None:
    value = getattr(error, "sqlstate", None)
    return value if isinstance(value, str) else None


def _stored_entry(
    scope: RequestScope, request_key: str, row: Sequence[object]
) -> LedgerEntry | None:
    status = str(row[3])
    if status not in ("COMMITTED", "AWAITING_APPROVAL", "REJECTED"):
        return None
    return LedgerEntry(
        scope,
        request_key,
        str(row[0]),
        str(row[1]),
        str(row[2]),
        status,
        str(row[4]),
    )


def ledger_columns(table: PostgresAuxTable) -> dict[str, str]:
    """Resolve the ledger's logical roles and prove its claim key is unique."""
    mapping = {role: table.column(role) for role in _LEDGER_ROLES}
    mapping["tenant"] = table.tenant_column
    wanted = frozenset(mapping[role] for role in ("tenant", "principal", "action", "request_key"))
    if wanted not in table.unique_columns:
        raise InvalidPostgresRequest(
            "the request ledger needs a unique (tenant, principal, action, request_key) proof."
        )
    return mapping


def outbox_columns(table: PostgresAuxTable) -> dict[str, str]:
    """Resolve the outbox's logical roles and prove its dedup key is unique."""
    mapping = {role: table.column(role) for role in _OUTBOX_ROLES}
    mapping["tenant"] = table.tenant_column
    wanted = frozenset({mapping["tenant"], mapping["dedup_id"]})
    if wanted not in table.unique_columns:
        raise InvalidPostgresRequest(
            "the outbox needs a unique (tenant, dedup_id) proof before an intent is written."
        )
    return mapping


def _ledger_select(table_name: str, columns: Mapping[str, str]) -> str:
    selected = ", ".join(_quoted(columns[role]) for role in _LEDGER_SELECT)
    return (
        f"SELECT {selected} FROM {table_name} WHERE {_quoted(columns['tenant'])} = %s "
        f"AND {_quoted(columns['principal'])} = %s AND {_quoted(columns['action'])} = %s "
        f"AND {_quoted(columns['request_key'])} = %s"
    )


def _ledger_insert(table_name: str, columns: Mapping[str, str]) -> str:
    roles = ("tenant", *_LEDGER_ROLES)
    names = ", ".join(_quoted(columns[role]) for role in roles)
    values = ", ".join("%s" for _ in roles)
    return f"INSERT INTO {table_name} ({names}) VALUES ({values})"


def _outbox_lookup(table_name: str, columns: Mapping[str, str]) -> str:
    return (
        f"SELECT {_quoted(columns['payload'])} FROM {table_name} "
        f"WHERE {_quoted(columns['tenant'])} = %s AND {_quoted(columns['dedup_id'])} = %s"
    )


def _outbox_insert(table_name: str, columns: Mapping[str, str]) -> str:
    roles = ("id", "tenant", "dedup_id", "payload", "status")
    names = ", ".join(_quoted(columns[role]) for role in roles)
    return f"INSERT INTO {table_name} ({names}) VALUES (%s, %s, %s, %s, 'PENDING')"


def _plain(value: object) -> object:
    if isinstance(value, bool) or not isinstance(value, str | int | None):
        raise MappingDrift("a passthrough value must be text, an integer or None.")
    return value


@dataclass(frozen=True, slots=True)
class PostgresWriteResource:
    """One exact resource version and the logical columns the engine may write."""

    definition: DefinitionKey
    columns: tuple[str, ...]


class PostgresUnit:
    """One physical transaction carrying writes, the ledger and outbox intents."""

    def __init__(self, bound: _Bound, session: _Session) -> None:
        self._bound = bound
        self._session = session
        self._connection = session.connection
        self._role = session.role
        self._ledger_table = bound.request.auxiliaries.ledger
        self._outbox_table = bound.request.auxiliaries.outbox
        self._outbox_enabled = PostgresCapability.OUTBOX in bound.proof.capabilities
        self._tenant: str | None = None
        self._ended = False
        try:
            _execute(self._connection, "BEGIN")
            found = _one(
                _execute(self._connection, "SELECT pg_backend_pid(), pg_current_xact_id()::text")
            )
        except Exception as exc:
            self._ended = True
            raise TransactionUnavailable("the physical transaction could not be opened.") from exc
        if found is None:
            self._ended = True
            raise TransactionUnavailable("the physical transaction could not be identified.")
        self.transaction = f"pg:{found[0]}:{found[1]}"

    def _ensure_open(self) -> None:
        if self._ended or self._session.closed:
            raise TransactionUnavailable("the transaction is no longer open.")

    def _remember_tenant(self, tenant: str | None) -> None:
        if not tenant:
            raise MappingDrift("a unit record must carry its authorized tenant.")
        if self._tenant is None:
            self._tenant = tenant
            return
        if self._tenant != tenant:
            raise MappingDrift("one transaction cannot span more than one tenant.")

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
        raise MappingDrift("the write names a field with no proven physical mapping.")

    def apply(self, write: GuardedWrite) -> ApplyResult:
        """Execute one guarded UPDATE on this unit's physical connection."""
        self._ensure_open()
        self._remember_tenant(write.tenant)
        resource = self._bound.resource_named(write.resource)
        codec = resource.codec
        if not write.scopes:
            raise MappingDrift("a guarded write must carry its authorized scopes.")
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
            f"UPDATE {_qualified(self._bound.proof.schema, resource.table)} "
            f"SET {', '.join(assignments)} WHERE {' AND '.join(predicates)}"
        )
        try:
            cursor = _execute(self._connection, statement, parameters)
        except Exception as exc:
            raise TransactionUnavailable("the guarded write failed before any commit.") from exc
        if cursor.rowcount != 1:
            raise StalePlan(
                write.resource,
                write.key,
                write.expected_version,
                cursor.rowcount,
                self.transaction,
            )
        return ApplyResult(write.resource, write.key, 1, self.transaction)

    def create(self, create: GuardedCreate) -> ApplyResult:
        """Insert one guarded new row at version 1 on this transaction.

        The row is born under the create's authorized tenant and first
        scope beside its key; there is no prior row to condition on, so a
        key or constraint rejection refuses the insert and the caller
        rolls the whole unit back — never an upsert. Bindings that did
        not select the create capability refuse before any statement.
        """
        self._ensure_open()
        self._bound.require(PostgresCapability.CREATE)
        tenant = create.tenant
        if tenant is None or not create.scopes:
            raise MappingDrift("a guarded create must carry its authorized tenant and scopes.")
        self._remember_tenant(tenant)
        resource = self._bound.resource_named(create.resource)
        codec = resource.codec
        system = {
            resource.key_column,
            resource.tenant_column,
            resource.scope_column,
            resource.revision_column,
        }
        columns: list[str] = [
            resource.key_column,
            resource.tenant_column,
            resource.scope_column,
            resource.revision_column,
        ]
        parameters: list[object] = [create.key, tenant, create.scopes[0], 1]
        for assignment in create.values:
            column = self._physical(resource, assignment.column)
            if column in system or column in columns:
                raise MappingDrift(
                    "a guarded create cannot assign a structural or repeated column."
                )
            value = (
                codec.encode_value(assignment.column, assignment.value)
                if assignment.column in codec.fields
                else _plain(assignment.value)
            )
            columns.append(column)
            parameters.append(value)
        statement = (
            f"INSERT INTO {_qualified(self._bound.proof.schema, resource.table)} "
            f"({', '.join(_quoted(column) for column in columns)}) "
            f"VALUES ({', '.join('%s' for _ in columns)})"
        )
        try:
            cursor = _execute(self._connection, statement, parameters)
        except Exception as exc:
            if _sqlstate(exc) in {"23505", "23503", "23502", "23514"}:
                raise CreateConflict(
                    f"a database constraint refused the guarded create to {create.resource!r}."
                ) from exc
            raise TransactionUnavailable("the guarded create failed before commit.") from exc
        if cursor.rowcount != 1:
            raise StalePlan(create.resource, create.key, 0, cursor.rowcount, self.transaction)
        return ApplyResult(create.resource, create.key, 1, self.transaction)

    def check_guard(self, guard: FreshnessGuard) -> None:
        """Prove one guarded row still matches on this transaction."""
        self._ensure_open()
        tenant = guard.tenant
        if tenant is None or not guard.scopes:
            raise MappingDrift("a freshness guard must carry its authorized scopes.")
        self._remember_tenant(tenant)
        resource = self._bound.resource_named(guard.resource)
        codec = resource.codec
        revision = _quoted(resource.revision_column)
        predicates = [
            f"{_quoted(resource.key_column)} = %s",
            f"{revision} = %s",
            f"{_quoted(resource.tenant_column)} = %s",
            f"{_quoted(resource.scope_column)} IN ({', '.join('%s' for _ in guard.scopes)})",
        ]
        parameters: list[object] = [guard.key, guard.expected_version, tenant, *guard.scopes]
        for condition in guard.conditions:
            column = self._physical(resource, condition.column)
            value = (
                codec.encode_value(condition.column, condition.value)
                if condition.column in codec.fields
                else _plain(condition.value)
            )
            predicates.append(f"{_quoted(column)} {_COMPARE[condition.op]} %s")
            parameters.append(value)
        statement = (
            f"SELECT 1 FROM {_qualified(self._bound.proof.schema, resource.table)} "
            f"WHERE {' AND '.join(predicates)}"
        )
        try:
            found = _one(_execute(self._connection, statement, parameters))
        except Exception as exc:
            raise TransactionUnavailable("the freshness guard failed before any commit.") from exc
        if found is None:
            raise StalePlan(guard.resource, guard.key, guard.expected_version, 0, self.transaction)

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        """Read the scoped entry on this transaction before claiming it."""
        self._ensure_open()
        table = self._ledger_table
        if table is None:
            raise CapabilityUnavailable("this binding has no request ledger table.")
        columns = ledger_columns(table)
        statement = _ledger_select(_qualified(self._bound.proof.schema, table.table), columns)
        try:
            found = _one(
                _execute(
                    self._connection,
                    statement,
                    (scope.tenant, scope.principal, scope.action, request_key),
                )
            )
        except Exception as exc:
            raise TransactionUnavailable("the ledger lookup failed before commit.") from exc
        if found is None:
            return None
        return _stored_entry(scope, request_key, found)

    def record(self, entry: LedgerEntry) -> None:
        """Claim the scoped request key on the same transaction as the writes."""
        self._ensure_open()
        self._remember_tenant(entry.scope.tenant)
        table = self._ledger_table
        if table is None:
            raise CapabilityUnavailable("this binding has no request ledger table.")
        columns = ledger_columns(table)
        statement = _ledger_insert(_qualified(self._bound.proof.schema, table.table), columns)
        values = (
            entry.scope.tenant,
            entry.scope.principal,
            entry.scope.action,
            entry.request_key,
            entry.intent_fingerprint,
            entry.execution_id,
            entry.action_version,
            entry.status,
            entry.payload,
        )
        try:
            _execute(self._connection, statement, values)
        except Exception as exc:
            if _sqlstate(exc) == "23505":
                raise DuplicateRequest(
                    f"request key {entry.request_key!r} is already claimed."
                ) from exc
            raise TransactionUnavailable("the ledger claim failed before commit.") from exc

    def record_effect(self, envelope: EffectEnvelope) -> bool:
        """Write one pending intent on this transaction; never deliver it."""
        self._ensure_open()
        if not self._outbox_enabled:
            raise EffectNotBound("the host binding did not select the outbox capability.")
        table = self._outbox_table
        if table is None:
            raise EffectNotBound("the host binding declares no outbox table.")
        tenant = self._tenant
        if tenant is None:
            raise TransactionUnavailable("an outbox intent needs the unit's tenant.")
        columns = outbox_columns(table)
        qualified = _qualified(self._bound.proof.schema, table.table)
        document = serialize(envelope.document())
        dedup_id = envelope.intent.dedup_id
        existing = self._outbox_payload(qualified, columns, tenant, dedup_id)
        if existing is not None:
            if existing != document:
                raise EffectConflict(f"dedup id {dedup_id!r} already carries a different payload.")
            return False
        try:
            cursor = _execute(
                self._connection,
                _outbox_insert(qualified, columns),
                (envelope.id, tenant, dedup_id, document),
            )
        except Exception as exc:
            if _sqlstate(exc) == "23505":
                stored = self._outbox_payload(qualified, columns, tenant, dedup_id)
                if stored == document:
                    return False
                raise EffectConflict(
                    f"dedup id {dedup_id!r} already carries a different payload."
                ) from exc
            raise TransactionUnavailable("the outbox intent insert failed before commit.") from exc
        if cursor.rowcount != 1:
            stored = self._outbox_payload(qualified, columns, tenant, dedup_id)
            if stored == document:
                return False
            raise EffectConflict(f"outbox row {envelope.id!r} already exists with another payload.")
        return True

    def _outbox_payload(
        self, qualified: str, columns: Mapping[str, str], tenant: str, dedup_id: str
    ) -> str | None:
        statement = _outbox_lookup(qualified, columns)
        try:
            found = _one(_execute(self._connection, statement, (tenant, dedup_id)))
        except Exception as exc:
            raise TransactionUnavailable("the outbox dedup lookup failed before commit.") from exc
        return None if found is None else str(found[0])

    def commit(self) -> None:
        """Recheck this exact session, then commit once; ambiguity stays unknown."""
        self._ensure_open()
        try:
            problem = recheck(
                self._connection,
                self._bound.request,
                self._bound.proof,
                role=self._role,
                writable=True,
            )
            if problem is None and session_facts(self._connection)["read_only"] is True:
                problem = SessionMismatch("the session became read-only before commit.")
        except PostgresBindingError:
            self.rollback()
            raise
        except Exception as exc:
            self.rollback()
            raise TransactionUnavailable(
                "the pre-commit session recheck did not complete."
            ) from exc
        if problem is not None:
            self.rollback()
            raise problem
        try:
            _execute(self._connection, "COMMIT")
        except Exception as exc:
            raise CommitOutcomeUnknown(
                "the commit did not report a definite outcome; reconcile before retrying."
            ) from exc
        finally:
            self._ended = True

    def rollback(self) -> None:
        """Best-effort cleanup; a failed rollback must not mask the unit's outcome."""
        if self._ended or self._session.closed:
            return
        try:
            _execute(self._connection, "ROLLBACK")
        except Exception:
            pass
        finally:
            self._ended = True

    def close(self) -> None:
        if self._session.closed:
            self._ended = True
            return
        try:
            self._session.close()
        finally:
            self._ended = True


class PostgresProvider:
    """The product transaction and ledger port for one declared host session.

    ``begin`` opens a fresh physical writable session per unit. Scoped reads and
    committed ledger lookups use short-lived read sessions, so a handler cannot
    observe or roll back the unit's transaction through a read port.
    """

    def __init__(self, bound: _Bound, session: str) -> None:
        if type(session) is not str or not session.strip():
            raise ValueError("a provider needs the host-declared session label.")
        self._bound = bound
        self._session_name = session
        self._resources: Mapping[str, PostgresWriteResource] = {
            resource.definition.identity: PostgresWriteResource(
                resource.definition, tuple(resource.codec.columns)
            )
            for resource in bound.request.resources
        }

    @property
    def resources(self) -> Mapping[str, PostgresWriteResource]:
        """The logical columns the engine may write for each mapped identity."""
        return self._resources

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        """Resolve a scoped ref on a separate read session through the live gate."""
        session = self._bound.open_session(writable=False)
        try:
            return session.reader().resolve(ref, grant)
        finally:
            session.close()

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        """Read one committed ledger entry outside the writer transaction."""
        self._bound.require(PostgresCapability.ATOMIC)
        table = self._bound.request.auxiliaries.ledger
        if table is None:
            raise CapabilityUnavailable("this binding has no request ledger table.")
        columns = ledger_columns(table)
        statement = _ledger_select(_qualified(self._bound.proof.schema, table.table), columns)
        session: _Session | None = None
        try:
            session = self._bound.open_session(writable=False)
            found = _one(
                _execute(
                    session.connection,
                    statement,
                    (scope.tenant, scope.principal, scope.action, request_key),
                )
            )
        except Exception as exc:
            raise TransactionUnavailable("the ledger lookup failed.") from exc
        finally:
            if session is not None:
                session.close()
        if found is None:
            return None
        try:
            return _stored_entry(scope, request_key, found)
        except ValueError:
            return None

    def begin(self, plan: SessionPlan) -> PostgresUnit:
        """Open exactly one physical transaction for the plan this host declared."""
        self._bound.require(PostgresCapability.ATOMIC)
        if plan.provider != _PROVIDER or plan.session != self._session_name:
            raise SessionMismatch(
                "the plan does not name the physical session this provider opens."
            )
        request = self._bound.request
        if Capability.OUTBOX in plan.capabilities:
            if PostgresCapability.OUTBOX not in self._bound.proof.capabilities:
                raise CapabilityUnavailable(
                    "the bound plan declares effects but the host binding did not "
                    "select the outbox capability."
                )
            table = request.auxiliaries.outbox
            if table is None:
                raise CapabilityUnavailable("the bound plan needs an outbox table.")
            outbox_columns(table)
        ledger = request.auxiliaries.ledger
        if ledger is None:
            raise CapabilityUnavailable("the bound plan needs a request ledger table.")
        ledger_columns(ledger)
        for resource in plan.writes:
            self._bound.resource(resource)
        session = self._bound.open_session(writable=True)
        try:
            return session.begin(plan, session_name=self._session_name)
        except BaseException:
            session.close()
            raise


__all__ = [
    "PostgresProvider",
    "PostgresUnit",
    "PostgresWriteResource",
    "ledger_columns",
    "outbox_columns",
]
