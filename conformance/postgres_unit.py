"""PostgreSQL physical transactions for conformance writes.

This fixture opens one real psycopg connection per bound session plan and runs
every guarded write of a unit on that connection. It is conformance
infrastructure: the shipped engine still owns authorization, planning and the
commit boundary; the adapter here only executes the plan against an isolated
server schema and exposes observations needed by the evidence cases.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from codology.actions.binding import (
    BoundAction,
    Capability,
    Deployment,
    Enlistment,
    Provider,
    SessionPlan,
    bind_action,
)
from codology.actions.ledger import DuplicateRequest, LedgerEntry, RequestScope, serialize
from codology.actions.outbox import EffectConflict, EffectEnvelope
from codology.actions.ports import (
    ApplyResult,
    CommitOutcomeUnknown,
    CompareOp,
    FreshnessGuard,
    GuardedWrite,
    SessionMismatch,
    StalePlan,
    TransactionUnavailable,
)
from codology.adapters.sqlite.guarded_sql import UnscopedWrite, WriteObserver, WriteStatement
from codology.adapters.sqlite.provider import ConstraintViolation, InvalidColumn, UnknownResource
from codology.read.mapping import ResourceBinding
from codology.read.query import QueryRow, ReadGrant, VersionedRef
from conformance.commit_fault import CommitProbe
from conformance.field_fixture import FIELD_LEDGER_TABLE, FIELD_MAPS
from conformance.fieldmap import FieldMap
from conformance.guarded_writes import WriteStatementLog
from conformance.postgres import (
    PostgresConfig,
    PostgresReadProvider,
    build_fixture,
    schema_for,
    validate_schema,
)
from examples.atomic_approval.wiring import APPROVE_KEY, published_snapshot
from examples.atomic_approval.wiring import deployment as example_deployment

PROVIDER_NAME = "postgres-field"
SESSION = "postgres:field"

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COMPARE_SQL: dict[CompareOp, sql.Composable] = {
    "==": sql.SQL("="),
    "!=": sql.SQL("<>"),
    ">": sql.SQL(">"),
    ">=": sql.SQL(">="),
    "<": sql.SQL("<"),
    "<=": sql.SQL("<="),
}


_LEDGER_COLUMNS = (
    "tenant",
    "principal",
    "action",
    "request_key",
    "intent_fingerprint",
    "execution_id",
    "action_version",
    "status",
    "payload",
)

_OUTBOX_COLUMNS = ("id", "dedup_id", "payload", "status")


def _ledger_lookup() -> sql.Composed:
    return sql.SQL(
        "SELECT {columns} FROM {table} WHERE tenant = %s AND principal = %s "
        "AND action = %s AND request_key = %s"
    ).format(
        columns=sql.SQL(", ").join(sql.Identifier(name) for name in _LEDGER_COLUMNS),
        table=sql.Identifier(FIELD_LEDGER_TABLE),
    )


def _outbox_lookup(table: str) -> sql.Composed:
    return sql.SQL("SELECT payload FROM {} WHERE dedup_id = %s").format(sql.Identifier(table))


def _outbox_insert(table: str) -> sql.Composed:
    return sql.SQL(
        "INSERT INTO {} ({}) VALUES (%s, %s, %s, 'PENDING') ON CONFLICT (dedup_id) DO NOTHING"
    ).format(
        sql.Identifier(table),
        sql.SQL(", ").join(sql.Identifier(name) for name in _OUTBOX_COLUMNS),
    )


def _stored_entry(
    scope: RequestScope, request_key: str, found: Mapping[str, object]
) -> LedgerEntry | None:
    status = str(found["status"])
    if status not in ("COMMITTED", "AWAITING_APPROVAL", "REJECTED"):
        return None
    return LedgerEntry(
        scope,
        request_key,
        str(found["intent_fingerprint"]),
        str(found["execution_id"]),
        str(found["action_version"]),
        status,
        str(found["payload"]),
    )


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    # psycopg's stub models the default tuple row factory; dict_row is a
    # runtime-supported factory whose rows are plain mappings.
    raw = psycopg.connect(dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
    return cast(psycopg.Connection[DictRow], raw)


def _bind(value: object) -> object:
    if isinstance(value, bool) or not isinstance(value, str | int | type(None)):
        raise TypeError("a fixture guarded write accepts str, int or None values.")
    return value


def _logical_binding(mapping: FieldMap) -> ResourceBinding:
    """The declared-name allow-list the engine consumes before any write."""
    system = {
        mapping.key_field,
        mapping.version_field,
        mapping.tenant_field,
        mapping.scope_field,
    }
    return ResourceBinding(
        mapping.identity,
        mapping.definition_version,
        mapping.table,
        tuple(name for name in mapping.fields if name not in system),
        key_column=mapping.key_field,
        version_column=mapping.version_field,
        currency=mapping.currency,
        tenant_column=mapping.tenant_field,
        scope_column=mapping.scope_field,
    )


def _guarded_statement(
    mapping: FieldMap, write: GuardedWrite, connection: psycopg.Connection[DictRow]
) -> tuple[sql.Composed, tuple[object, ...], str]:
    assignments: list[sql.Composed] = []
    parameters: list[object] = []
    for change in write.changes:
        column = sql.Identifier(mapping.physical(change.column))
        if change.op == "add":
            assignments.append(sql.SQL("{} = {} + %s").format(column, column))
        else:
            assignments.append(sql.SQL("{} = %s").format(column))
        parameters.append(_bind(change.value))
    version = sql.Identifier(mapping.version_column)
    assignments.append(sql.SQL("{} = {} + 1").format(version, version))

    predicates = [
        sql.SQL("{} = %s").format(sql.Identifier(mapping.key_column)),
        sql.SQL("{} = %s").format(version),
    ]
    parameters.extend([write.key, write.expected_version])
    if write.tenant is None or not write.scopes:
        raise UnscopedWrite(
            f"the guarded write to {mapping.identity!r} carries no authorized tenant/scope."
        )
    predicates.append(sql.SQL("{} = %s").format(sql.Identifier(mapping.tenant_column)))
    parameters.append(write.tenant)
    predicates.append(
        sql.SQL("{} IN ({})").format(
            sql.Identifier(mapping.scope_column),
            sql.SQL(", ").join(sql.SQL("%s") for _ in write.scopes),
        )
    )
    parameters.extend(write.scopes)
    for condition in write.conditions:
        predicates.append(
            sql.SQL("{} {} %s").format(
                sql.Identifier(mapping.physical(condition.column)),
                _COMPARE_SQL[condition.op],
            )
        )
        parameters.append(_bind(condition.value))

    statement = sql.SQL("UPDATE {} SET {} WHERE {}").format(
        sql.Identifier(mapping.table),
        sql.SQL(", ").join(assignments),
        sql.SQL(" AND ").join(predicates),
    )
    return statement, tuple(parameters), statement.as_string(connection)


class PostgresUnitOfWork:
    """One physical transaction opened on the provider's writer connection."""

    def __init__(
        self,
        connection: psycopg.Connection[DictRow],
        transaction: str,
        maps: Mapping[str, FieldMap],
        observer: WriteObserver | None,
        ledger_claims: list[tuple[str, ...]],
        commit_probe: CommitProbe | None = None,
        *,
        outbox_table: str | None = None,
        effect_dedup: str | None = None,
        outbox_claims: list[tuple[str, str, str]] | None = None,
    ) -> None:
        self._connection = connection
        self._transaction = transaction
        self._maps = maps
        self._observer = observer
        self._ended = False
        self._closed = False
        self._ledger_claims = ledger_claims
        self._commit_probe = commit_probe
        self._outbox_table = outbox_table
        self._effect_dedup = effect_dedup
        self._outbox_claims = [] if outbox_claims is None else outbox_claims

    @property
    def transaction(self) -> str:
        return self._transaction

    def _require_open(self) -> None:
        if self._ended or self._closed:
            raise RuntimeError("the unit of work is closed.")

    def observe_transaction(self) -> str:
        """Ask the executing connection for its current physical transaction id."""
        self._require_open()
        found = self._connection.execute("SELECT pg_current_xact_id()::text AS xid").fetchone()
        assert found is not None
        observed = str(found["xid"])
        if observed != self._transaction:
            raise RuntimeError("the executing connection is no longer on the opened transaction.")
        return observed

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        """Read the scoped entry on the executing connection before claiming it."""
        self._require_open()
        try:
            found = self._connection.execute(
                _ledger_lookup(),
                (scope.tenant, scope.principal, scope.action, request_key),
            ).fetchone()
        except psycopg.Error as exc:
            raise TransactionUnavailable("the ledger lookup failed before commit.") from exc
        if found is None:
            return None
        return _stored_entry(scope, request_key, cast(Mapping[str, object], found))

    def record(self, entry: LedgerEntry) -> None:
        """Claim the scoped key on the same transaction as the guarded writes."""
        self._require_open()
        statement = sql.SQL("INSERT INTO {table} ({columns}) VALUES ({values})").format(
            table=sql.Identifier(FIELD_LEDGER_TABLE),
            columns=sql.SQL(", ").join(sql.Identifier(name) for name in _LEDGER_COLUMNS),
            values=sql.SQL(", ").join(sql.SQL("%s") for _ in _LEDGER_COLUMNS),
        )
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
            self._connection.execute(statement, values)
        except psycopg.errors.UniqueViolation as exc:
            raise DuplicateRequest(
                f"request key {entry.request_key!r} is already claimed."
            ) from exc
        except psycopg.Error as exc:
            raise TransactionUnavailable("the ledger claim failed before commit.") from exc
        self._ledger_claims.append(
            (
                entry.scope.tenant,
                entry.scope.principal,
                entry.scope.action,
                entry.request_key,
                self._transaction,
            )
        )

    def record_effect(self, envelope: EffectEnvelope) -> bool:
        """Claim one pending outbox intent on the same transaction as the writes."""
        self._require_open()
        table = self._outbox_table
        if table is None or not self._effect_dedup:
            raise TransactionUnavailable("the outbox provider has no durable dedup store.")
        document = serialize(envelope.document())
        dedup_id = envelope.intent.dedup_id
        found = self._outbox_payload(table, dedup_id)
        if found is not None:
            if found != document:
                raise EffectConflict(f"dedup id {dedup_id!r} already carries a different payload.")
            return False
        try:
            cursor = self._connection.execute(
                _outbox_insert(table), (envelope.id, dedup_id, document)
            )
        except psycopg.errors.UniqueViolation as exc:
            raise EffectConflict(
                f"outbox row {envelope.id!r} already exists with another payload."
            ) from exc
        except psycopg.Error as exc:
            raise TransactionUnavailable("the outbox intent insert failed before commit.") from exc
        if cursor.rowcount != 1:
            stored = self._outbox_payload(table, dedup_id)
            if stored == document:
                return False
            raise EffectConflict(f"dedup id {dedup_id!r} already carries a different payload.")
        self._outbox_claims.append((envelope.id, dedup_id, self._transaction))
        return True

    def _outbox_payload(self, table: str, dedup_id: str) -> str | None:
        """Read one dedup claim on the executing transaction, inside its snapshot."""
        try:
            found = self._connection.execute(_outbox_lookup(table), (dedup_id,)).fetchone()
        except psycopg.Error as exc:
            raise TransactionUnavailable("the outbox dedup lookup failed before commit.") from exc
        return None if found is None else str(found["payload"])

    def apply(self, write: GuardedWrite) -> ApplyResult:
        self._require_open()
        mapping = self._maps.get(write.resource)
        if mapping is None:
            raise UnknownResource(f"no adapter mapping for resource {write.resource!r}.")
        for item in (*write.changes, *write.conditions):
            if item.column not in mapping.fields:
                raise InvalidColumn(
                    f"column {item.column!r} is not mapped for resource {mapping.identity!r}."
                )
        statement, parameters, text = _guarded_statement(mapping, write, self._connection)
        if self._observer is not None:
            self._observer(
                WriteStatement(write.resource, write.key, self._transaction, text, parameters)
            )
        try:
            cursor = self._connection.execute(statement, parameters)
        except (psycopg.errors.ReadOnlySqlTransaction, psycopg.errors.InsufficientPrivilege) as exc:
            raise TransactionUnavailable(
                "the bound transaction refused a write before any commit."
            ) from exc
        except psycopg.errors.IntegrityError as exc:
            raise ConstraintViolation(
                "a database constraint rejected the guarded write before commit."
            ) from exc
        except psycopg.Error as exc:
            raise TransactionUnavailable("the guarded write failed before commit.") from exc
        result = ApplyResult(
            resource=write.resource,
            key=write.key,
            rowcount=cursor.rowcount,
            transaction=self._transaction,
        )
        if cursor.rowcount != 1:
            raise StalePlan(
                write.resource,
                write.key,
                write.expected_version,
                cursor.rowcount,
                self._transaction,
            )
        return result

    def check_guard(self, guard: FreshnessGuard) -> None:
        self._require_open()
        mapping = self._maps.get(guard.resource)
        if mapping is None:
            raise UnknownResource(f"no adapter mapping for resource {guard.resource!r}.")
        for condition in guard.conditions:
            if condition.column not in mapping.fields:
                raise InvalidColumn(
                    f"column {condition.column!r} is not mapped for resource {mapping.identity!r}."
                )
        if guard.tenant is None or not guard.scopes:
            raise UnscopedWrite(
                f"the freshness guard to {mapping.identity!r} carries no authorized tenant/scope."
            )
        predicates = [
            sql.SQL("{} = %s").format(sql.Identifier(mapping.key_column)),
            sql.SQL("{} = %s").format(sql.Identifier(mapping.version_column)),
            sql.SQL("{} = %s").format(sql.Identifier(mapping.tenant_column)),
            sql.SQL("{} IN ({})").format(
                sql.Identifier(mapping.scope_column),
                sql.SQL(", ").join(sql.SQL("%s") for _ in guard.scopes),
            ),
        ]
        parameters: list[object] = [guard.key, guard.expected_version, guard.tenant, *guard.scopes]
        for condition in guard.conditions:
            predicates.append(
                sql.SQL("{} {} %s").format(
                    sql.Identifier(mapping.physical(condition.column)),
                    _COMPARE_SQL[condition.op],
                )
            )
            parameters.append(_bind(condition.value))
        statement = sql.SQL("SELECT 1 FROM {} WHERE {}").format(
            sql.Identifier(mapping.table),
            sql.SQL(" AND ").join(predicates),
        )
        try:
            found = self._connection.execute(statement, tuple(parameters)).fetchone()
        except psycopg.Error as exc:
            raise TransactionUnavailable("the freshness guard failed before commit.") from exc
        if found is None:
            raise StalePlan(guard.resource, guard.key, guard.expected_version, 0, self._transaction)

    def commit(self) -> None:
        self._require_open()
        if self._commit_probe is not None:
            self._commit_probe("before_commit")
        try:
            self._connection.commit()
            if self._commit_probe is not None:
                self._commit_probe("after_commit")
        except psycopg.Error as exc:
            raise CommitOutcomeUnknown(
                "the commit did not report a definite outcome; reconcile before retrying."
            ) from exc
        finally:
            self._ended = True

    def rollback(self) -> None:
        if self._ended or self._closed:
            return
        try:
            self._connection.rollback()
        finally:
            self._ended = True

    def close(self) -> None:
        if self._closed:
            return
        try:
            if not self._ended:
                self._connection.rollback()
        finally:
            self._connection.close()
            self._closed = True
            self._ended = True


class PostgresWriteProvider:
    """Open the bound session as one real PostgreSQL transaction."""

    def __init__(
        self,
        *,
        config: PostgresConfig,
        case: Path,
        session: str = SESSION,
        maps: Sequence[FieldMap] = FIELD_MAPS,
        statement_log: WriteStatementLog | None = None,
        commit_probe: CommitProbe | None = None,
        outbox_table: str | None = None,
        effect_dedup: str | None = None,
    ) -> None:
        if not _IDENTIFIER.fullmatch(session.replace(":", "_")):
            raise ValueError("the provider session must be a short plain label.")
        if outbox_table is not None and not _IDENTIFIER.fullmatch(outbox_table):
            raise ValueError("the outbox table must be a plain SQL identifier.")
        if effect_dedup is not None and not effect_dedup.strip():
            raise ValueError("the effect dedup store must be a non-empty label.")
        self.schema = schema_for(case, config)
        self.session = session
        self.dsn = config.writer_dsn
        self._reader = PostgresReadProvider(config=config, case=case, maps=maps)
        self._observer = statement_log.record if statement_log is not None else None
        self._commit_probe = commit_probe
        self._outbox_table = outbox_table
        self._effect_dedup = effect_dedup
        self._maps: dict[str, FieldMap] = {}
        for mapping in maps:
            if mapping.identity in self._maps:
                raise ValueError(f"resource {mapping.identity!r} is mapped twice.")
            self._maps[mapping.identity] = mapping
        self.resources = {identity: _logical_binding(item) for identity, item in self._maps.items()}
        self.transactions: list[str] = []
        self.ledger_claims: list[tuple[str, ...]] = []
        self.outbox_claims: list[tuple[str, str, str]] = []
        validate_schema(config, self.schema, maps)

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        """Re-resolve a ref under the live grant before a write is planned."""
        return self._reader.resolve(ref, grant)

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        """Read a committed ledger entry on the writer endpoint for duplicate outcomes."""
        with closing(_connect(self.dsn)) as connection:
            connection.execute(
                sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema))
            )
            found = connection.execute(
                _ledger_lookup(),
                (scope.tenant, scope.principal, scope.action, request_key),
            ).fetchone()
        if found is None:
            return None
        return _stored_entry(scope, request_key, cast(Mapping[str, object], found))

    def begin(self, plan: SessionPlan) -> PostgresUnitOfWork:
        """Open one transaction only for the exact session the plan names."""
        if plan.session != self.session:
            raise SessionMismatch(
                f"bound session {plan.session!r} is not the session "
                f"{self.session!r} this provider opens."
            )
        if Capability.ATOMIC_TRANSACTION not in plan.capabilities:
            raise ValueError("the plan does not claim atomic transaction support.")
        for resource in plan.writes:
            if resource.identity not in self._maps:
                raise UnknownResource(f"bound write {resource.identity!r} has no adapter mapping.")
        try:
            connection = _connect(self.dsn)
        except psycopg.Error as exc:
            raise TransactionUnavailable("could not open the bound session.") from exc
        try:
            connection.autocommit = False
            connection.execute(
                sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema))
            )
            mode = connection.execute("SHOW transaction_read_only").fetchone()
            assert mode is not None
            if str(mode["transaction_read_only"]).lower() != "off":
                raise TransactionUnavailable(
                    "a read-only session was detected when the bound transaction opened."
                )
            found = connection.execute("SELECT pg_current_xact_id()::text AS xid").fetchone()
            assert found is not None
            transaction = str(found["xid"])
            self.transactions.append(transaction)
            return PostgresUnitOfWork(
                connection,
                transaction,
                self._maps,
                self._observer,
                self.ledger_claims,
                self._commit_probe,
                outbox_table=self._outbox_table,
                effect_dedup=self._effect_dedup,
                outbox_claims=self.outbox_claims,
            )
        except BaseException:
            connection.rollback()
            connection.close()
            raise


class PostgresLedgerReader:
    """Committed ledger lookups on the read-only endpoint, outside the writer."""

    def __init__(self, config: PostgresConfig, case: Path) -> None:
        self.schema = schema_for(case, config)
        self.dsn = config.reader_dsn

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        with closing(_connect(self.dsn)) as connection:
            connection.execute(
                sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema))
            )
            found = connection.execute(
                _ledger_lookup(),
                (scope.tenant, scope.principal, scope.action, request_key),
            ).fetchone()
        if found is None:
            return None
        return _stored_entry(scope, request_key, cast(Mapping[str, object], found))


def postgres_deployment(
    *,
    capabilities: frozenset[Capability] = frozenset({Capability.ATOMIC_TRANSACTION}),
    session: str = SESSION,
    enlistments: Sequence[Enlistment] | None = None,
) -> Deployment:
    """Bind both modules to one provider session, reusing the example grant."""
    selected = (
        tuple(enlistments)
        if enlistments is not None
        else tuple(Enlistment(item.identity, PROVIDER_NAME, session) for item in FIELD_MAPS)
    )
    return Deployment(
        providers=(Provider(PROVIDER_NAME, "postgresql", capabilities),),
        enlistments=selected,
        delegations=example_deployment().delegations,
    )


def bound_postgres() -> BoundAction:
    """Bind the shipped approval action to the PostgreSQL fixture deployment."""
    return bind_action(published_snapshot(), postgres_deployment(), APPROVE_KEY)


@dataclass(frozen=True, slots=True)
class UnitEnvironment:
    """Non-secret physical facts recorded for one case schema."""

    ddl_sha256: str
    seed_sha256: str
    isolation: str
    writer_read_only: str
    reader_read_only: str
    autocommit: str


def environment(config: PostgresConfig, case: Path) -> UnitEnvironment:
    """Collect observable server configuration without reading endpoint values."""
    info = build_fixture(config, case)
    with closing(_connect(config.writer_dsn)) as connection:
        writer = connection.execute(
            "SELECT current_setting('transaction_isolation') AS isolation, "
            "current_setting('transaction_read_only') AS read_only"
        ).fetchone()
    with closing(_connect(config.reader_dsn)) as connection:
        reader = connection.execute(
            "SELECT current_setting('transaction_read_only') AS read_only"
        ).fetchone()
    assert writer is not None and reader is not None
    return UnitEnvironment(
        ddl_sha256=info.ddl_sha256,
        seed_sha256=info.seed_sha256,
        isolation=str(writer["isolation"]),
        writer_read_only=str(writer["read_only"]),
        reader_read_only=str(reader["read_only"]),
        autocommit="off",
    )


__all__ = [
    "PROVIDER_NAME",
    "SESSION",
    "PostgresUnitOfWork",
    "PostgresWriteProvider",
    "UnitEnvironment",
    "PostgresLedgerReader",
    "bound_postgres",
    "environment",
    "postgres_deployment",
]
