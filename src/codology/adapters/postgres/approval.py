"""PostgreSQL product ports for durable approval, decision audit and resume.

A waiting execution is claimed in the request ledger like any other scoped
request, so it survives a process restart without leaving a transaction open.
An authorized callback opens its own physical transaction, writes only the
accepted decision and its attempt audit, and commits before any resume starts.
Resume then opens a fresh transaction, rechecks the live approver authority and
the pinned closure, and commits the guarded business writes, the ledger
transition, pending outbox intents and its outcome exactly once. The callback
and resume units never share a transaction, and nothing here delivers an effect.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from codology.actions.decision import (
    DecisionAttempt,
    DecisionRecord,
    ExecutionSnapshot,
    encode_principal,
    stored_decision,
)
from codology.actions.ledger import RequestScope
from codology.actions.ports import TransactionUnavailable
from codology.actions.resume import ResumeOutcome, stored_outcome
from codology.actions.waiting import encode_approval
from codology.adapters.postgres.binding import (
    CapabilityUnavailable,
    ConnectionLike,
    CursorLike,
    InvalidPostgresRequest,
    MappingDrift,
    PostgresAuxTable,
    PostgresBindingRequest,
    PostgresCapability,
)
from codology.adapters.postgres.unit import (  # pyright: ignore[reportPrivateUsage]
    PostgresProvider,
    PostgresUnit,
    _Bound,  # pyright: ignore[reportPrivateUsage]
    _Session,  # pyright: ignore[reportPrivateUsage]
    ledger_columns,
)

_DECISION_ROLES = (
    "callback_key",
    "execution_id",
    "approval_id",
    "decision",
    "intent_fingerprint",
    "reason",
    "principal",
    "approval",
    "authority_revision",
    "recorded_at",
)
_AUDIT_ROLES = (
    "attempt_id",
    "callback_key",
    "execution_id",
    "principal",
    "code",
    "detail",
    "decision",
    "intent_fingerprint",
    "recorded_at",
)
_OUTCOME_ROLES = ("callback_key", "execution_id", "outcome", "detail", "recorded_at")
_SNAPSHOT_ROLES = (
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


def _quoted(name: str) -> str:
    return '"' + name + '"'


def _qualified(schema: str, table: str) -> str:
    return f"{_quoted(schema)}.{_quoted(table)}"


def _execute(
    connection: ConnectionLike, statement: str, params: Sequence[object] = ()
) -> CursorLike:
    return connection.execute(statement, tuple(params))


def _rows(cursor: CursorLike) -> list[tuple[object, ...]]:
    return [tuple(row) for row in cursor.fetchall()]


def _one(cursor: CursorLike) -> tuple[object, ...] | None:
    row = cursor.fetchone()
    return None if row is None else tuple(row)


def _mapped(table: PostgresAuxTable, roles: Sequence[str], unique_role: str) -> Mapping[str, str]:
    mapping = {role: table.column(role) for role in roles}
    mapping["tenant"] = table.tenant_column
    if frozenset({mapping[unique_role]}) not in table.unique_columns:
        raise InvalidPostgresRequest(
            f"auxiliary table {table.table!r} needs a unique proof on {unique_role!r}."
        )
    return mapping


def decision_columns(table: PostgresAuxTable) -> Mapping[str, str]:
    """Resolve callback-decision roles and prove the callback key is unique."""
    return _mapped(table, _DECISION_ROLES, "callback_key")


def audit_columns(table: PostgresAuxTable) -> Mapping[str, str]:
    """Resolve attempt-audit roles and prove the attempt key is unique."""
    return _mapped(table, _AUDIT_ROLES, "attempt_id")


def outcome_columns(table: PostgresAuxTable) -> Mapping[str, str]:
    """Resolve resume-outcome roles and prove the callback key is unique."""
    return _mapped(table, _OUTCOME_ROLES, "callback_key")


@dataclass(frozen=True, slots=True)
class ApprovalTables:
    """Host-declared physical tables and columns for the approval records."""

    ledger: Mapping[str, str]
    ledger_table: str
    decision: Mapping[str, str]
    decision_table: str
    audit: Mapping[str, str]
    audit_table: str
    outcome: Mapping[str, str]
    outcome_table: str


def approval_tables(request: PostgresBindingRequest) -> ApprovalTables:
    """Resolve every required approval table, failing closed when one is absent."""
    aux = request.auxiliaries
    if aux.ledger is None or aux.decision is None or aux.audit is None or aux.outcome is None:
        raise CapabilityUnavailable(
            "approval needs durable ledger, decision, audit and outcome tables."
        )
    return ApprovalTables(
        ledger_columns(aux.ledger),
        aux.ledger.table,
        decision_columns(aux.decision),
        aux.decision.table,
        audit_columns(aux.audit),
        aux.audit.table,
        outcome_columns(aux.outcome),
        aux.outcome.table,
    )


def _select(columns: Mapping[str, str], roles: Sequence[str]) -> str:
    return ", ".join(_quoted(columns[role]) for role in roles)


def _execution_snapshot(
    connection: ConnectionLike,
    schema: str,
    tables: ApprovalTables,
    execution_id: str,
) -> ExecutionSnapshot | None:
    columns = tables.ledger
    statement = (
        f"SELECT {_select(columns, _SNAPSHOT_ROLES)} "
        f"FROM {_qualified(schema, tables.ledger_table)} "
        f"WHERE {_quoted(columns['execution_id'])} = %s LIMIT 2"
    )
    try:
        found = _rows(_execute(connection, statement, (execution_id,)))
    except Exception as exc:
        raise TransactionUnavailable("the execution lookup failed.") from exc
    if len(found) != 1:
        return None
    values = dict(zip(_SNAPSHOT_ROLES, found[0], strict=True))
    return ExecutionSnapshot(
        RequestScope(str(values["tenant"]), str(values["principal"]), str(values["action"])),
        str(values["request_key"]),
        str(values["intent_fingerprint"]),
        str(values["execution_id"]),
        str(values["action_version"]),
        str(values["status"]),
        str(values["payload"]),
    )


def _decision_record(
    connection: ConnectionLike,
    schema: str,
    tables: ApprovalTables,
    callback_key: str,
) -> DecisionRecord | None:
    columns = tables.decision
    statement = (
        f"SELECT {_select(columns, _DECISION_ROLES)} "
        f"FROM {_qualified(schema, tables.decision_table)} "
        f"WHERE {_quoted(columns['callback_key'])} = %s"
    )
    try:
        found = _one(_execute(connection, statement, (callback_key,)))
    except Exception as exc:
        raise TransactionUnavailable("the decision lookup failed.") from exc
    if found is None:
        return None
    return stored_decision(dict(zip(_DECISION_ROLES, found, strict=True)))


class PostgresDecisionUnit(PostgresUnit):
    """One callback transaction: decision and attempt audit only.

    The unit reuses the product transaction lifecycle and session recheck but
    never applies a guarded business write or records an outbox intent.
    """

    def __init__(self, bound: _Bound, session: _Session, tables: ApprovalTables) -> None:
        super().__init__(bound, session)
        self._approval = tables

    def find_execution(self, execution_id: str) -> ExecutionSnapshot | None:
        self._ensure_open()
        return _execution_snapshot(
            self._connection, self._bound.proof.schema, self._approval, execution_id
        )

    def find_decision(self, callback_key: str) -> DecisionRecord | None:
        self._ensure_open()
        return _decision_record(
            self._connection, self._bound.proof.schema, self._approval, callback_key
        )

    def record_decision(self, record: DecisionRecord) -> bool:
        self._ensure_open()
        if record.principal.tenant != record.approval.tenant:
            raise MappingDrift("a decision cannot span two tenants.")
        self._remember_tenant(record.approval.tenant)
        columns = self._approval.decision
        roles = ("tenant", *_DECISION_ROLES)
        statement = (
            f"INSERT INTO {_qualified(self._bound.proof.schema, self._approval.decision_table)} "
            f"({_select(columns, roles)}) VALUES ({', '.join('%s' for _ in roles)}) "
            "ON CONFLICT DO NOTHING"
        )
        values = (
            record.approval.tenant,
            record.callback_key,
            record.execution_id,
            record.approval_id,
            record.decision,
            record.intent_fingerprint,
            record.reason,
            encode_principal(record.principal),
            encode_approval(record.approval),
            record.authority_revision,
            record.recorded_at,
        )
        try:
            cursor = _execute(self._connection, statement, values)
        except Exception as exc:
            raise TransactionUnavailable("the decision claim failed.") from exc
        return cursor.rowcount == 1

    def record_attempt(self, attempt: DecisionAttempt) -> None:
        self._ensure_open()
        self._remember_tenant(attempt.principal.tenant)
        columns = self._approval.audit
        roles = ("tenant", *_AUDIT_ROLES)
        statement = (
            f"INSERT INTO {_qualified(self._bound.proof.schema, self._approval.audit_table)} "
            f"({_select(columns, roles)}) VALUES ({', '.join('%s' for _ in roles)})"
        )
        values = (
            attempt.principal.tenant,
            attempt.attempt_id,
            attempt.callback_key,
            attempt.execution_id,
            encode_principal(attempt.principal),
            attempt.code,
            attempt.detail,
            attempt.decision,
            attempt.intent_fingerprint,
            attempt.recorded_at,
        )
        try:
            _execute(self._connection, statement, values)
        except Exception as exc:
            raise TransactionUnavailable("the decision audit failed.") from exc

    def transition_rejected(self, execution_id: str) -> bool:
        self._ensure_open()
        columns = self._approval.ledger
        statement = (
            f"UPDATE {_qualified(self._bound.proof.schema, self._approval.ledger_table)} "
            f"SET {_quoted(columns['status'])} = 'REJECTED' "
            f"WHERE {_quoted(columns['execution_id'])} = %s "
            f"AND {_quoted(columns['status'])} = 'AWAITING_APPROVAL'"
        )
        try:
            return _execute(self._connection, statement, (execution_id,)).rowcount == 1
        except Exception as exc:
            raise TransactionUnavailable("the reject transition failed.") from exc


class PostgresResumeUnit(PostgresUnit):
    """One resume transaction: guards, writes, ledger, outbox and outcome."""

    def __init__(self, bound: _Bound, session: _Session, tables: ApprovalTables) -> None:
        super().__init__(bound, session)
        self._approval = tables

    def find_execution(self, execution_id: str) -> ExecutionSnapshot | None:
        self._ensure_open()
        return _execution_snapshot(
            self._connection, self._bound.proof.schema, self._approval, execution_id
        )

    def find_decision(self, callback_key: str) -> DecisionRecord | None:
        self._ensure_open()
        return _decision_record(
            self._connection, self._bound.proof.schema, self._approval, callback_key
        )

    def find_outcome(self, callback_key: str) -> ResumeOutcome | None:
        self._ensure_open()
        columns = self._approval.outcome
        statement = (
            f"SELECT {_select(columns, _OUTCOME_ROLES)} "
            f"FROM {_qualified(self._bound.proof.schema, self._approval.outcome_table)} "
            f"WHERE {_quoted(columns['callback_key'])} = %s"
        )
        try:
            found = _one(_execute(self._connection, statement, (callback_key,)))
        except Exception as exc:
            raise TransactionUnavailable("the resume outcome lookup failed.") from exc
        if found is None:
            return None
        return stored_outcome(dict(zip(_OUTCOME_ROLES, found, strict=True)))

    def _transition(self, statement: str, params: Sequence[object], label: str) -> bool:
        self._ensure_open()
        try:
            return _execute(self._connection, statement, params).rowcount == 1
        except Exception as exc:
            raise TransactionUnavailable(f"{label} failed.") from exc

    def transition_committed(
        self, execution_id: str, fingerprint: str, action_version: str, payload: str
    ) -> bool:
        columns = self._approval.ledger
        statement = (
            f"UPDATE {_qualified(self._bound.proof.schema, self._approval.ledger_table)} "
            f"SET {_quoted(columns['status'])} = 'COMMITTED', "
            f"{_quoted(columns['intent_fingerprint'])} = %s, "
            f"{_quoted(columns['action_version'])} = %s, "
            f"{_quoted(columns['payload'])} = %s "
            f"WHERE {_quoted(columns['execution_id'])} = %s "
            f"AND {_quoted(columns['status'])} = 'AWAITING_APPROVAL'"
        )
        return self._transition(
            statement,
            (fingerprint, action_version, payload, execution_id),
            "the commit transition",
        )

    def transition_reapproval(self, execution_id: str, fingerprint: str, payload: str) -> bool:
        columns = self._approval.ledger
        statement = (
            f"UPDATE {_qualified(self._bound.proof.schema, self._approval.ledger_table)} "
            f"SET {_quoted(columns['intent_fingerprint'])} = %s, "
            f"{_quoted(columns['payload'])} = %s "
            f"WHERE {_quoted(columns['execution_id'])} = %s "
            f"AND {_quoted(columns['status'])} = 'AWAITING_APPROVAL'"
        )
        return self._transition(
            statement, (fingerprint, payload, execution_id), "the reapproval transition"
        )

    def transition_rejected(self, execution_id: str) -> bool:
        columns = self._approval.ledger
        statement = (
            f"UPDATE {_qualified(self._bound.proof.schema, self._approval.ledger_table)} "
            f"SET {_quoted(columns['status'])} = 'REJECTED' "
            f"WHERE {_quoted(columns['execution_id'])} = %s "
            f"AND {_quoted(columns['status'])} = 'AWAITING_APPROVAL'"
        )
        return self._transition(statement, (execution_id,), "the reject transition")

    def record_outcome(self, record: ResumeOutcome) -> bool:
        self._ensure_open()
        tenant = self._execution_tenant(record.execution_id)
        self._remember_tenant(tenant)
        columns = self._approval.outcome
        roles = ("tenant", *_OUTCOME_ROLES)
        statement = (
            f"INSERT INTO {_qualified(self._bound.proof.schema, self._approval.outcome_table)} "
            f"({_select(columns, roles)}) VALUES ({', '.join('%s' for _ in roles)}) "
            "ON CONFLICT DO NOTHING"
        )
        values = (
            tenant,
            record.callback_key,
            record.execution_id,
            record.outcome,
            record.detail,
            record.recorded_at,
        )
        try:
            cursor = _execute(self._connection, statement, values)
        except Exception as exc:
            raise TransactionUnavailable("the resume outcome claim failed.") from exc
        return cursor.rowcount == 1

    def _execution_tenant(self, execution_id: str) -> str:
        columns = self._approval.ledger
        statement = (
            f"SELECT {_quoted(columns['tenant'])} "
            f"FROM {_qualified(self._bound.proof.schema, self._approval.ledger_table)} "
            f"WHERE {_quoted(columns['execution_id'])} = %s LIMIT 2"
        )
        try:
            found = _rows(_execute(self._connection, statement, (execution_id,)))
        except Exception as exc:
            raise TransactionUnavailable("the resume tenant lookup failed.") from exc
        if len(found) != 1:
            raise MappingDrift("the resume outcome has no unique execution tenant.")
        return str(found[0][0])


class PostgresApprovalProvider(PostgresProvider):
    """Product engine, decision and resume ports for one approval session."""

    def __init__(self, bound: _Bound, session: str) -> None:
        super().__init__(bound, session)
        bound.require(PostgresCapability.APPROVAL)
        self._approval = approval_tables(bound.request)

    def _open(self, capability: PostgresCapability) -> _Session:
        self._bound.require(capability)
        return self._bound.open_session(writable=True)

    def decision_unit(self) -> PostgresDecisionUnit:
        """Open the callback transaction: decisions and attempt audit only."""
        session = self._open(PostgresCapability.APPROVAL)
        try:
            return PostgresDecisionUnit(self._bound, session, self._approval)
        except BaseException:
            session.close()
            raise

    def resume_unit(self) -> PostgresResumeUnit:
        """Open the single transaction resume uses for writes and its outcome."""
        session = self._open(PostgresCapability.ATOMIC)
        try:
            return PostgresResumeUnit(self._bound, session, self._approval)
        except BaseException:
            session.close()
            raise

    def find_execution(self, execution_id: str) -> ExecutionSnapshot | None:
        """Resolve one execution through a read-only session, never a guess."""
        session = self._bound.open_session(writable=False)
        try:
            return _execution_snapshot(
                session.connection, self._bound.proof.schema, self._approval, execution_id
            )
        finally:
            session.close()

    def read_decision(self, callback_key: str) -> DecisionRecord | None:
        """Read one committed callback decision on a read-only session."""
        session = self._bound.open_session(writable=False)
        try:
            return _decision_record(
                session.connection, self._bound.proof.schema, self._approval, callback_key
            )
        finally:
            session.close()


__all__ = [
    "ApprovalTables",
    "PostgresApprovalProvider",
    "PostgresDecisionUnit",
    "PostgresResumeUnit",
    "approval_tables",
    "audit_columns",
    "decision_columns",
    "outcome_columns",
]
