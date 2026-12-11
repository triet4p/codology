"""SQLite adapter: one file-backed session, one physical transaction, guarded writes."""

from __future__ import annotations

import math
import re
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from codology.actions.audit import AuditFact
from codology.actions.binding import SessionPlan
from codology.actions.decision import (
    DecisionAttempt,
    DecisionRecord,
    ExecutionSnapshot,
    encode_principal,
    stored_decision,
)
from codology.actions.ledger import DuplicateRequest, LedgerEntry, RequestScope, serialize
from codology.actions.outbox import EffectConflict, EffectEnvelope
from codology.actions.ports import (
    ApplyResult,
    CommitOutcomeUnknown,
    CompareOp,
    GuardedWrite,
    SessionMismatch,
    StalePlan,
    TransactionUnavailable,
    UnitOfWork,
)
from codology.actions.waiting import encode_approval
from codology.adapters.sqlite.audit import AUDIT_TABLE, insert_audit_fact
from codology.adapters.sqlite.guard_check import SQLiteGuardCheck
from codology.adapters.sqlite.guarded_sql import WriteObserver, WriteStatement, build_guarded_update
from codology.adapters.sqlite.storage import (
    StorageBinding,
    StorageIdentity,
    StorageIdentityError,
    bind_storage,
)
from codology.model.snapshot import DefinitionKey
from codology.money import MinorMoney
from codology.read.mapping import ResourceBinding
from codology.read.query import (
    ACTIVE_SET_DEFINITION_COLUMN,
    ACTIVE_SET_KEY_COLUMN,
    ACTIVE_SET_KNOWN_STATES,
    ACTIVE_SET_STATE_COLUMN,
    ACTIVE_SET_TABLE,
    ACTIVE_SET_TENANT_COLUMN,
    ActiveSetFilter,
    ActiveSetUnavailable,
    AllOf,
    Comparison,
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

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COMPARE_SQL: dict[CompareOp, str] = {
    "==": "=",
    "!=": "!=",
    ">": ">",
    ">=": ">=",
    "<": "<",
    "<=": "<=",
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
_LEDGER_SELECT = ("intent_fingerprint", "execution_id", "action_version", "status", "payload")

_DECISION_COLUMNS = (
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
_AUDIT_COLUMNS = (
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


def _stored_entry(
    scope: RequestScope,
    request_key: str,
    row: Sequence[object],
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


class UnknownResource(ValueError):
    """No adapter mapping exists for a required resource."""


class InvalidColumn(ValueError):
    """A write names a column the resource mapping did not declare."""


class CurrencyMismatch(ValueError):
    """A money value uses a currency the resource does not pin."""


class DuplicateKey(ValueError):
    """One tenant holds more than one row for a canonical key; none is exposed."""


class ConstraintViolation(ValueError):
    """A database constraint rejected a guarded write; the unit changes nothing.

    Foreign-key, unique, not-null or check constraints owned by the host DDL are
    enforced by the database. The engine commit boundary rolls the whole unit
    back before any ledger or outbox record can commit, so this error never
    reports a partial write.
    """


def _require_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


def _record_effect(
    connection: sqlite3.Connection,
    table: str,
    effect_dedup: str | None,
    envelope: EffectEnvelope,
) -> bool:
    """Claim one pending outbox row; a dedup replay must carry the same snapshot."""
    if not effect_dedup:
        raise TransactionUnavailable("the outbox provider has no durable dedup store.")
    document = serialize(envelope.document())
    statement = f"SELECT payload FROM {table} WHERE dedup_id = ?"
    try:
        existing = connection.execute(statement, (envelope.intent.dedup_id,)).fetchone()
    except sqlite3.OperationalError as exc:
        raise TransactionUnavailable(f"outbox dedup lookup failed: {exc}") from exc
    if existing is not None:
        if str(existing[0]) != document:
            raise EffectConflict(
                f"dedup id {envelope.intent.dedup_id!r} already carries a different payload."
            )
        return False
    insert = (
        f"INSERT OR IGNORE INTO {table} (id, dedup_id, payload, status) VALUES (?, ?, ?, 'PENDING')"
    )
    try:
        cursor = connection.execute(insert, (envelope.id, envelope.intent.dedup_id, document))
    except sqlite3.OperationalError as exc:
        raise TransactionUnavailable(f"outbox intent insert failed: {exc}") from exc
    if cursor.rowcount != 1:
        raise EffectConflict(f"outbox row {envelope.id!r} already exists with another payload.")
    return True


def _identifier(value: object, label: str) -> str:
    text = _require_text(value, label)
    if not _IDENTIFIER.fullmatch(text):
        raise ValueError(f"{label} must be a plain SQL identifier; got {text!r}.")
    return text


def _encode(value: object, binding: ResourceBinding) -> object:
    """Turn a declared value into an exact SQLite bind parameter."""
    if isinstance(value, MinorMoney):
        if binding.currency is None or value.currency != binding.currency:
            raise CurrencyMismatch(
                f"resource {binding.identity!r} pins currency {binding.currency!r}, "
                f"got {value.currency!r}."
            )
        return value.minor
    if isinstance(value, bool) or not isinstance(value, (int, str, bytes, type(None))):
        raise TypeError(
            f"guarded value for {binding.identity!r} must be int, str, bytes, None "
            f"or MinorMoney; got {type(value).__name__}."
        )
    return value


def _pushdown_predicate(
    predicate: QueryPredicate,
    readable: tuple[str, ...],
    binding: ResourceBinding,
) -> tuple[str, tuple[object, ...]]:
    if isinstance(predicate, Comparison):
        if predicate.field not in readable or predicate.op not in _COMPARE_SQL:
            raise UnsupportedSecureQuery(
                f"predicate on {predicate.field!r} with {predicate.op!r} has no verified pushdown."
            )
        column = _identifier(predicate.field, "predicate field")
        if predicate.value is None:
            if predicate.op not in ("==", "!="):
                raise UnsupportedSecureQuery("NULL comparisons support equality only.")
            operator = "IS NOT NULL" if predicate.op == "!=" else "IS NULL"
            return f"{column} {operator}", ()
        return f"{column} {_COMPARE_SQL[predicate.op]} ?", (_encode(predicate.value, binding),)
    if type(predicate) is AllOf:
        clauses: list[str] = []
        values: list[object] = []
        for part in predicate.parts:
            clause, part_values = _pushdown_predicate(part, readable, binding)
            clauses.append(clause)
            values.extend(part_values)
        return f"({' AND '.join(clauses)})", tuple(values)
    raise UnsupportedSecureQuery(f"unsupported predicate type {type(predicate).__name__}.")


@dataclass(frozen=True)
class _ReadPlan:
    """The one policy-filtered statement and what the count, proof and page phases need."""

    statement: str
    parameters: tuple[object, ...]
    selected: tuple[str, ...]
    key: str
    version: str
    tenant: str
    scope: str
    order: str
    table: str
    count_where: str
    count_parameters: tuple[object, ...]
    proof_where: str
    proof_parameters: tuple[object, ...]
    active: ActiveSetFilter | None


def _read_plan(
    request: QueryRequest, binding: ResourceBinding, active: ActiveSetFilter | None
) -> _ReadPlan:
    """Build the one statement that filters policy, predicate, lifecycle and cursor."""
    key = _identifier(binding.key_column, "key column")
    version = _identifier(binding.version_column, "version column")
    tenant = _identifier(binding.tenant_column, "tenant column")
    scope = _identifier(binding.scope_column, "scope column")
    order = _identifier(request.order.field, "order column")
    table = _identifier(binding.table, "table")
    columns = (key, version, *binding.columns, tenant, scope)
    selected = tuple(dict.fromkeys((*columns, order)))

    placeholders = ", ".join("?" for _ in request.grant.scopes)
    predicates = [f"{tenant} = ?", f"{scope} IN ({placeholders})"]
    parameters: list[object] = [request.grant.tenant, *request.grant.scopes]
    if request.predicate is not None:
        clause, values = _pushdown_predicate(request.predicate, selected, binding)
        predicates.append(clause)
        parameters.extend(values)
    count_where = " AND ".join(predicates)
    count_parameters = tuple(parameters)
    proof_where = count_where
    proof_parameters = count_parameters
    if active is not None:
        state_table = _identifier(active.state_table, "state table")
        state_definition = _identifier(active.definition_column, "definition column")
        state_tenant = _identifier(active.tenant_column, "state tenant column")
        state_key = _identifier(active.key_column, "state key column")
        state_column = _identifier(active.state_column, "state column")
        predicates.append(
            f"EXISTS (SELECT 1 FROM {state_table} AS state "
            f"WHERE state.{state_definition} = ? "
            f"AND state.{state_tenant} = {tenant} "
            f"AND state.{state_key} = {key} "
            f"AND state.{state_column} = ?)"
        )
        parameters.extend([active.definition_identity, active.active_state])
        count_where = " AND ".join(predicates)
        count_parameters = tuple(parameters)
    after = request.after
    if after is not None and after.order_value is not None:
        operator = ">" if request.order.direction == "asc" else "<"
        predicates.append(
            f"({order} {operator} ? OR ({order} = ? AND {key} > ?) OR {order} IS NULL)"
        )
        parameters.extend([after.order_value, after.order_value, after.key])
    elif after is not None:
        predicates.append(f"({order} IS NULL AND {key} > ?)")
        parameters.append(after.key)
    direction = "ASC" if request.order.direction == "asc" else "DESC"
    statement = (
        f"SELECT {', '.join(selected)} FROM {table} WHERE {' AND '.join(predicates)} "
        f"ORDER BY {order} {direction} NULLS LAST, {key} ASC LIMIT ?"
    )
    return _ReadPlan(
        statement,
        (*parameters, request.limit + 1),
        selected,
        key,
        version,
        tenant,
        scope,
        order,
        table,
        count_where,
        count_parameters,
        proof_where,
        proof_parameters,
        active,
    )


def _prove_active(connection: sqlite3.Connection, plan: _ReadPlan) -> None:
    """Refuse the page unless every candidate row proves a known lifecycle state."""
    active = plan.active
    if active is None:
        return
    actual = tuple(
        (str(row[1]), str(row[2]).upper(), int(row[3]), int(row[5]))
        for row in connection.execute(f"PRAGMA table_info({active.state_table})").fetchall()
    )
    expected = (
        (active.definition_column, "TEXT", 1, 1),
        (active.tenant_column, "TEXT", 1, 2),
        (active.key_column, "TEXT", 1, 3),
        (active.state_column, "TEXT", 1, 0),
    )
    schema = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (active.state_table,),
    ).fetchone()
    normalized = (
        "" if schema is None or schema[0] is None else " ".join(str(schema[0]).upper().split())
    )
    expected_check = (
        f"CHECK ({active.state_column.upper()} IN ("
        + ", ".join(f"'{state.upper()}'" for state in active.known_states)
        + "))"
    )
    if actual != expected or expected_check not in normalized:
        raise ActiveSetUnavailable("the lifecycle table no longer matches its claim.")
    state_placeholders = ", ".join("?" for _ in active.known_states)
    unproven = connection.execute(
        f"SELECT 1 FROM {plan.table} AS business WHERE {plan.proof_where} "
        f"AND NOT EXISTS (SELECT 1 FROM {active.state_table} AS state "
        f"WHERE state.{active.definition_column} = ? "
        f"AND state.{active.tenant_column} = business.{plan.tenant} "
        f"AND state.{active.key_column} = business.{plan.key} "
        f"AND state.{active.state_column} IN ({state_placeholders})) LIMIT 1",
        (*plan.proof_parameters, active.definition_identity, *active.known_states),
    ).fetchone()
    if unproven is not None:
        raise ActiveSetUnavailable("a candidate row has no proven lifecycle state.")


def _page(
    request: QueryRequest,
    plan: _ReadPlan,
    fetched: Sequence[Sequence[object]],
    count: int | None,
) -> QueryPage[object]:
    """Project fetched records into issued rows and the next opaque cursor."""
    page = fetched[: request.limit]
    selected = plan.selected
    rows = tuple(
        QueryRow.issue(
            request.definition,
            str(record[selected.index(plan.key)]),
            int(cast(int, record[selected.index(plan.version)])),
            {name: record[index] for index, name in enumerate(selected)},
            provenance=issue_provenance(
                str(record[selected.index(plan.tenant)]),
                (str(record[selected.index(plan.scope)]),),
            ),
        )
        for record in page
    )
    next_cursor: str | None = None
    if len(fetched) > request.limit and rows:
        next_cursor = issue_cursor(
            request.cursor_scope, page[-1][selected.index(plan.order)], rows[-1].key
        )
    return QueryPage(rows=rows, count=count, next_cursor=next_cursor)


class SQLiteUnitOfWork(SQLiteGuardCheck):
    """One open ``BEGIN IMMEDIATE`` transaction on one SQLite connection."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        transaction: str,
        resources: Mapping[str, ResourceBinding],
        ledger_table: str,
        outbox_table: str = "outbox",
        effect_dedup: str | None = None,
        observer: WriteObserver | None = None,
        business_audit_table: str = AUDIT_TABLE,
    ) -> None:
        self._connection = connection
        self._transaction = transaction
        self._resources = resources
        self._ledger_table = ledger_table
        self._outbox_table = _identifier(outbox_table, "outbox_table")
        self._effect_dedup = effect_dedup
        self._observer = observer
        self._business_audit_table = _identifier(business_audit_table, "business_audit_table")
        self._guard_encode = _encode
        self._transaction_ended = False
        self._connection_closed = False

    @property
    def transaction(self) -> str:
        return self._transaction

    def _require_open(self) -> None:
        if self._transaction_ended or self._connection_closed:
            raise RuntimeError("the unit of work is closed.")

    def apply(self, write: GuardedWrite) -> ApplyResult:
        """Run one guarded ``UPDATE``; a mismatch changes nothing."""
        self._require_open()
        binding = self._resources.get(write.resource)
        if binding is None:
            raise UnknownResource(f"no adapter mapping for resource {write.resource!r}.")
        allowed = set(binding.columns)
        for column in [item.column for item in write.changes] + [
            item.column for item in write.conditions
        ]:
            if column not in allowed:
                raise InvalidColumn(
                    f"column {column!r} is not mapped for resource {binding.identity!r}."
                )

        statement, bound = build_guarded_update(
            binding, write, lambda value: _encode(value, binding)
        )
        if self._observer is not None:
            self._observer(
                WriteStatement(write.resource, write.key, self._transaction, statement, bound)
            )
        try:
            cursor = self._connection.execute(statement, bound)
        except sqlite3.IntegrityError as exc:
            raise ConstraintViolation(
                f"a database constraint rejected the guarded write to {binding.identity!r}."
            ) from exc
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"guarded write failed before commit: {exc}") from exc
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

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        """Read a committed entry on the same transaction that will claim it."""
        self._require_open()
        statement = (
            f"SELECT {', '.join(_LEDGER_SELECT)} FROM {self._ledger_table} "
            "WHERE tenant = ? AND principal = ? AND action = ? AND request_key = ?"
        )
        try:
            found = self._connection.execute(
                statement, (scope.tenant, scope.principal, scope.action, request_key)
            ).fetchone()
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"ledger lookup failed before commit: {exc}") from exc
        return None if found is None else _stored_entry(scope, request_key, found)

    def record(self, entry: LedgerEntry) -> None:
        """Claim the scoped key in this transaction, beside the business writes."""
        self._require_open()
        statement = (
            f"INSERT INTO {self._ledger_table} ({', '.join(_LEDGER_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in _LEDGER_COLUMNS)})"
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
        except sqlite3.IntegrityError as exc:
            raise DuplicateRequest(
                f"request key {entry.request_key!r} is already claimed."
            ) from exc
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"ledger claim failed before commit: {exc}") from exc

    def record_audit(self, fact: AuditFact) -> None:
        """Append one business audit fact inside this transaction."""
        self._require_open()
        try:
            insert_audit_fact(self._connection, self._business_audit_table, fact)
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"audit fact failed before commit: {exc}") from exc

    def record_effect(self, envelope: EffectEnvelope) -> bool:
        """Write a pending intent on this same transaction, never deliver it."""
        self._require_open()
        return _record_effect(self._connection, self._outbox_table, self._effect_dedup, envelope)

    def commit(self) -> None:
        self._require_open()
        try:
            self._connection.commit()
        except sqlite3.OperationalError as exc:
            raise CommitOutcomeUnknown(
                f"the commit did not report a definite outcome; reconcile before retrying: {exc}"
            ) from exc
        self._transaction_ended = True

    def rollback(self) -> None:
        if self._transaction_ended or self._connection_closed:
            return
        try:
            if self._connection.in_transaction:
                self._connection.rollback()
        finally:
            self._transaction_ended = True

    def close(self) -> None:
        if self._connection_closed:
            return
        try:
            self._connection.close()
        finally:
            self._connection_closed = True
            self._transaction_ended = True


class SQLiteDecisionUnit:
    """One transaction that claims a callback key and audits its attempt."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        ledger_table: str,
        decision_table: str,
        audit_table: str,
        business_audit_table: str = AUDIT_TABLE,
    ) -> None:
        self._connection = connection
        self._ledger_table = ledger_table
        self._decision_table = decision_table
        self._audit_table = audit_table
        self._business_audit_table = _identifier(business_audit_table, "business_audit_table")
        self._transaction_ended = False
        self._connection_closed = False

    def _require_open(self) -> None:
        if self._transaction_ended or self._connection_closed:
            raise RuntimeError("the decision unit is closed.")

    def find_decision(self, callback_key: str) -> DecisionRecord | None:
        """Read the stored decision under its exact callback key."""
        self._require_open()
        statement = (
            f"SELECT {', '.join(_DECISION_COLUMNS)} FROM {self._decision_table} "
            "WHERE callback_key = ?"
        )
        try:
            found = self._connection.execute(statement, (callback_key,)).fetchone()
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"decision lookup failed: {exc}") from exc
        if found is None:
            return None
        return stored_decision(dict(zip(_DECISION_COLUMNS, found, strict=True)))

    def find_execution(self, execution_id: str) -> ExecutionSnapshot | None:
        """Resolve one execution through its durable id, never a caller guess."""
        self._require_open()
        statement = (
            f"SELECT tenant, principal, action, request_key, {', '.join(_LEDGER_SELECT)} "
            f"FROM {self._ledger_table} WHERE execution_id = ? LIMIT 2"
        )
        try:
            found = self._connection.execute(statement, (execution_id,)).fetchall()
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"execution lookup failed: {exc}") from exc
        if len(found) != 1:
            return None
        row = found[0]
        return ExecutionSnapshot(
            RequestScope(str(row[0]), str(row[1]), str(row[2])),
            str(row[3]),
            str(row[4]),
            str(row[5]),
            str(row[6]),
            str(row[7]),
            str(row[8]),
        )

    def record_decision(self, record: DecisionRecord) -> bool:
        """Claim one callback key; a second claimant reports the conflicting key."""
        self._require_open()
        statement = (
            f"INSERT OR IGNORE INTO {self._decision_table} "
            f"({', '.join(_DECISION_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in _DECISION_COLUMNS)})"
        )
        values = (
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
            cursor = self._connection.execute(statement, values)
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"decision claim failed: {exc}") from exc
        return cursor.rowcount == 1

    def record_attempt(self, attempt: DecisionAttempt) -> None:
        """Audit one callback attempt apart from execution transitions."""
        self._require_open()
        statement = (
            f"INSERT INTO {self._audit_table} ({', '.join(_AUDIT_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in _AUDIT_COLUMNS)})"
        )
        values = (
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
            self._connection.execute(statement, values)
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"decision audit failed: {exc}") from exc

    def record_audit(self, fact: AuditFact) -> None:
        """Append one business audit fact inside this transaction."""
        self._require_open()
        try:
            insert_audit_fact(self._connection, self._business_audit_table, fact)
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"audit fact failed before commit: {exc}") from exc

    def transition_rejected(self, execution_id: str) -> bool:
        """Guard the terminal transition; a second reject changes no row."""
        self._require_open()
        statement = (
            f"UPDATE {self._ledger_table} SET status = 'REJECTED' "
            "WHERE execution_id = ? AND status = 'AWAITING_APPROVAL'"
        )
        try:
            cursor = self._connection.execute(statement, (execution_id,))
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"reject transition failed: {exc}") from exc
        return cursor.rowcount == 1

    def commit(self) -> None:
        self._require_open()
        try:
            self._connection.commit()
        except sqlite3.OperationalError as exc:
            raise CommitOutcomeUnknown(f"the decision commit was not confirmed: {exc}") from exc
        self._transaction_ended = True

    def rollback(self) -> None:
        if self._transaction_ended or self._connection_closed:
            return
        try:
            if self._connection.in_transaction:
                self._connection.rollback()
        finally:
            self._transaction_ended = True

    def close(self) -> None:
        if self._connection_closed:
            return
        try:
            self._connection.close()
        finally:
            self._connection_closed = True
            self._transaction_ended = True


class SQLiteProvider:
    """Opens the bound session as one file-backed SQLite transaction.

    Write sessions enable SQLite foreign-key enforcement, so a host DDL that
    declares a foreign key makes dangling or cross-tenant references fail before
    the commit boundary instead of being ignored by the driver default.
    ``write_observer`` receives every guarded ``UPDATE`` before execution; it is
    an observation seam for conformance evidence and holds no authority.
    """

    def __init__(
        self,
        database: str | Path,
        session: str,
        resources: Sequence[ResourceBinding],
        ledger_table: str = "request_ledger",
        decision_table: str = "approval_decisions",
        audit_table: str = "approval_audit",
        timeout: float = 10.0,
        outbox_table: str = "outbox",
        effect_dedup: str | None = None,
        write_observer: WriteObserver | None = None,
        business_audit_table: str = AUDIT_TABLE,
    ) -> None:
        self.database = Path(database)
        self.session = _require_text(session, "session")
        self.ledger_table = _identifier(ledger_table, "ledger_table")
        self.decision_table = _identifier(decision_table, "decision_table")
        self.audit_table = _identifier(audit_table, "audit_table")
        self.outbox_table = _identifier(outbox_table, "outbox_table")
        self.write_observer = write_observer
        self.business_audit_table = _identifier(business_audit_table, "business_audit_table")
        if effect_dedup is not None:
            self.effect_dedup = _require_text(effect_dedup, "effect_dedup")
        else:
            self.effect_dedup = None
        timeout_value = cast(object, timeout)
        if isinstance(timeout_value, bool) or not isinstance(timeout_value, int | float):
            raise TypeError("timeout must be a number of seconds.")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite.")
        self.timeout = float(timeout)
        bindings = tuple(resources)
        self.resources: dict[str, ResourceBinding] = {}
        for binding in bindings:
            if binding.identity in self.resources:
                raise ValueError(f"resource {binding.identity!r} is mapped twice.")
            self.resources[binding.identity] = binding

    def storage_binding(self, definition: DefinitionKey) -> StorageBinding | None:
        """The exact file and physical columns this provider reads for a definition."""
        identity = definition.identity if type(definition) is DefinitionKey else None
        binding = None if identity is None else self.resources.get(identity)
        if (
            binding is None
            or binding.version != definition.version
            or binding.tenant_column is None
        ):
            return None
        try:
            return bind_storage(
                self.database,
                table=binding.table,
                tenant_column=binding.tenant_column,
                key_column=binding.key_column,
                revision_column=binding.version_column,
            )
        except StorageIdentityError:
            return None

    def begin(self, plan: SessionPlan) -> UnitOfWork:
        """Open ``BEGIN IMMEDIATE`` only if the plan names this exact session."""
        if plan.session != self.session:
            raise SessionMismatch(
                f"bound session {plan.session!r} is not the session "
                f"{self.session!r} this provider opens."
            )
        for resource in plan.writes:
            if resource.identity not in self.resources:
                raise UnknownResource(f"bound write {resource.identity!r} has no adapter mapping.")
        try:
            connection = sqlite3.connect(self.database, timeout=self.timeout, isolation_level=None)
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(
                f"could not open the bound session {self.session!r}: {exc}"
            ) from exc
        try:
            connection.execute(f"PRAGMA busy_timeout = {round(self.timeout * 1000)}")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            connection.close()
            raise TransactionUnavailable(
                f"could not start the bound transaction {self.session!r}: {exc}"
            ) from exc
        except BaseException:
            connection.close()
            raise
        transaction = f"{self.session}#{id(connection):x}"
        return SQLiteUnitOfWork(
            connection,
            transaction,
            self.resources,
            self.ledger_table,
            self.outbox_table,
            self.effect_dedup,
            self.write_observer,
            business_audit_table=self.business_audit_table,
        )

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        """Read a committed result through a fresh, read-only connection."""
        statement = (
            f"SELECT {', '.join(_LEDGER_SELECT)} FROM {self.ledger_table} "
            "WHERE tenant = ? AND principal = ? AND action = ? AND request_key = ?"
        )
        parameters = (scope.tenant, scope.principal, scope.action, request_key)
        with closing(
            sqlite3.connect(self.database, timeout=self.timeout, isolation_level=None)
        ) as conn:
            conn.execute("PRAGMA query_only = ON")
            found = conn.execute(statement, parameters).fetchone()
        return None if found is None else _stored_entry(scope, request_key, found)

    def decision_unit(self) -> SQLiteDecisionUnit:
        """Open one write transaction for callback decisions and attempt audit."""
        try:
            connection = sqlite3.connect(self.database, timeout=self.timeout, isolation_level=None)
        except sqlite3.OperationalError as exc:
            raise TransactionUnavailable(f"could not open the decision session: {exc}") from exc
        try:
            connection.execute(f"PRAGMA busy_timeout = {round(self.timeout * 1000)}")
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            connection.close()
            raise TransactionUnavailable(f"could not start the decision unit: {exc}") from exc
        except BaseException:
            connection.close()
            raise
        return SQLiteDecisionUnit(
            connection,
            self.ledger_table,
            self.decision_table,
            self.audit_table,
            business_audit_table=self.business_audit_table,
        )

    def _authorize_read(
        self, request: QueryRequest
    ) -> tuple[ResourceBinding, ActiveSetFilter | None]:
        """The exact mapping and lifecycle claim this read arms, before any query."""
        binding = self.resources.get(request.definition.identity)
        if binding is None or binding.version != request.definition.version:
            raise UnsupportedSecureQuery(
                f"no conformance-proven read mapping for "
                f"{request.definition.identity!r}@{request.definition.version!r}."
            )
        active = request.active
        if active is not None:
            if type(active) is not ActiveSetFilter:
                raise UnsupportedSecureQuery("the active set claim is invalid.")
            if (
                active.definition_identity != request.definition.identity
                or active.state_table != ACTIVE_SET_TABLE
                or active.definition_column != ACTIVE_SET_DEFINITION_COLUMN
                or active.tenant_column != ACTIVE_SET_TENANT_COLUMN
                or active.key_column != ACTIVE_SET_KEY_COLUMN
                or active.state_column != ACTIVE_SET_STATE_COLUMN
                or active.known_states != ACTIVE_SET_KNOWN_STATES
            ):
                raise ActiveSetUnavailable("the active set claim does not bind this definition.")
            if type(active.storage) is not StorageIdentity:
                raise ActiveSetUnavailable("the active set claim has no storage identity.")
            try:
                proven = self.storage_binding(request.definition)
            except Exception:
                proven = None
            if proven is None or active.storage != proven.identity:
                raise ActiveSetUnavailable("the active set claim does not bind this storage.")
            if binding.tenant_column is None:
                raise ActiveSetUnavailable("the active set claim has no mapped tenant column.")
        if request.traverse is not None:
            link = next((item for item in binding.links if item.name == request.traverse), None)
            if link is None:
                raise UnsupportedSecureQuery(
                    f"link {request.traverse!r} is not mapped for {request.definition.identity!r}."
                )
            if link.traversal == "internal":
                raise UnsupportedSecureQuery(
                    f"link {request.traverse!r} is internal and is never traversable."
                )
            raise UnsupportedSecureQuery(
                f"navigable link {request.traverse!r} has no conformance-proven pushdown "
                "in this adapter."
            )
        if binding.tenant_column is None or binding.scope_column is None:
            raise UnsupportedSecureQuery(
                f"resource {binding.identity!r} has no tenant/scope read mapping."
            )
        return binding, active

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        """Answer one authorized query with a single policy-filtered read."""
        binding, active = self._authorize_read(request)
        plan = _read_plan(request, binding, active)
        with closing(
            sqlite3.connect(self.database, timeout=self.timeout, isolation_level=None)
        ) as conn:
            conn.execute("PRAGMA query_only = ON")
            _prove_active(conn, plan)
            duplicate = conn.execute(
                f"SELECT {plan.key} FROM {plan.table} "
                f"WHERE {plan.tenant} = ? "
                f"GROUP BY {plan.key} HAVING COUNT(*) > 1 LIMIT 1",
                (request.grant.tenant,),
            ).fetchone()
            if duplicate is not None:
                raise DuplicateKey("the requested set has a duplicate canonical key in its tenant.")
            count = None
            if request.count_requested:
                found = conn.execute(
                    f"SELECT COUNT(*) FROM {plan.table} WHERE {plan.count_where}",
                    plan.count_parameters,
                ).fetchone()
                assert found is not None
                count = int(found[0])
            fetched = conn.execute(plan.statement, plan.parameters).fetchall()
        return _page(request, plan, fetched, count)

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        """Resolve a ref only under the tenant and scope of the row that issued it."""
        provenance = issued_provenance(ref)
        if not is_issued_ref(ref) or provenance is None or ref.definition != grant.definition:
            return None
        if provenance.tenant != grant.tenant or not set(provenance.scopes) <= set(grant.scopes):
            return None
        binding = self.resources.get(ref.definition.identity)
        if (
            binding is None
            or binding.version != ref.definition.version
            or binding.tenant_column is None
            or binding.scope_column is None
        ):
            raise UnsupportedSecureQuery(
                "no scoped read mapping for "
                f"{ref.definition.identity!r}@{ref.definition.version!r}."
            )
        key_column = _identifier(binding.key_column, "key column")
        version_column = _identifier(binding.version_column, "version column")
        tenant_column = _identifier(binding.tenant_column, "tenant column")
        scope_column = _identifier(binding.scope_column, "scope column")
        table = _identifier(binding.table, "table")
        selected = tuple(dict.fromkeys([key_column, version_column, *binding.columns]))
        read_columns = tuple(dict.fromkeys([*selected, tenant_column, scope_column]))
        placeholders = ", ".join("?" for _ in provenance.scopes)
        statement = (
            f"SELECT {', '.join(read_columns)} FROM {table} "
            f"WHERE {tenant_column} = ? AND {scope_column} IN ({placeholders}) "
            f"AND {key_column} = ?"
        )
        parameters = (provenance.tenant, *provenance.scopes, ref.key)
        with closing(
            sqlite3.connect(self.database, timeout=self.timeout, isolation_level=None)
        ) as conn:
            conn.execute("PRAGMA query_only = ON")
            duplicates = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {tenant_column} = ? AND {key_column} = ?",
                (provenance.tenant, ref.key),
            ).fetchone()
            assert duplicates is not None
            if int(duplicates[0]) != 1:
                return None
            found = conn.execute(statement, parameters).fetchone()
        if found is None:
            return None
        issued = issue_provenance(
            str(found[read_columns.index(tenant_column)]),
            (str(found[read_columns.index(scope_column)]),),
        )
        if issued.tenant != provenance.tenant or set(issued.scopes) != set(provenance.scopes):
            return None
        return QueryRow.issue(
            ref.definition,
            str(found[read_columns.index(key_column)]),
            int(found[read_columns.index(version_column)]),
            {name: found[read_columns.index(name)] for name in selected},
            provenance=issued,
        )


__all__ = [
    "ConstraintViolation",
    "CurrencyMismatch",
    "DuplicateKey",
    "InvalidColumn",
    "SQLiteProvider",
    "SQLiteDecisionUnit",
    "SQLiteUnitOfWork",
    "UnknownResource",
]
