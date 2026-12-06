"""PostgreSQL decision and resume ports for the approval conformance fixture.

The unit here adds callback decisions, attempt audit, the guarded ledger
transitions and the resume outcome to one real PostgreSQL transaction. The
callback unit and the resume unit are separate physical transactions; neither
delivers an effect, and the shipped engine still owns authorization, planning
and the commit boundary.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import cast

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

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
from conformance.fieldmap import FieldMap
from conformance.postgres import PostgresConfig
from conformance.postgres_approval import (
    AUDIT_TABLE,
    DECISION_TABLE,
    LEDGER_TABLE,
    MAPS,
    OUTBOX_TABLE,
    OUTCOME_TABLE,
    SESSION,
)
from conformance.postgres_unit import PostgresUnitOfWork, PostgresWriteProvider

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
_OUTCOME_COLUMNS = ("callback_key", "execution_id", "outcome", "detail", "recorded_at")


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    # psycopg's stub models the default tuple row factory; dict_row is a
    # runtime-supported factory whose rows are plain mappings.
    raw = psycopg.connect(dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
    return cast(psycopg.Connection[DictRow], raw)


class PostgresApprovalUnit(PostgresUnitOfWork):
    """One approval transaction with decision and resume persistence ports."""

    def __init__(
        self,
        connection: psycopg.Connection[DictRow],
        transaction: str,
        maps: Mapping[str, FieldMap],
        ledger_claims: list[tuple[str, ...]],
        *,
        decision_table: str = DECISION_TABLE,
        audit_table: str = AUDIT_TABLE,
        outcome_table: str = OUTCOME_TABLE,
        outbox_table: str | None = None,
        effect_dedup: str | None = None,
        outbox_claims: list[tuple[str, str, str]] | None = None,
    ) -> None:
        super().__init__(
            connection,
            transaction,
            maps,
            None,
            ledger_claims,
            outbox_table=outbox_table,
            effect_dedup=effect_dedup,
            outbox_claims=outbox_claims,
        )
        self._decision_table = decision_table
        self._audit_table = audit_table
        self._outcome_table = outcome_table

    def _execute(
        self,
        statement: sql.Composed,
        parameters: Sequence[object],
        label: str,
    ) -> psycopg.Cursor[DictRow]:
        self._require_open()
        try:
            return self._connection.execute(statement, tuple(parameters))
        except psycopg.Error as exc:
            raise TransactionUnavailable(f"{label} failed before commit.") from exc

    def find_execution(self, execution_id: str) -> ExecutionSnapshot | None:
        """Resolve one execution by durable id on the executing transaction."""
        statement = sql.SQL(
            "SELECT tenant, principal, action, request_key, intent_fingerprint, "
            "execution_id, action_version, status, payload FROM {} "
            "WHERE execution_id = %s LIMIT 2"
        ).format(sql.Identifier(LEDGER_TABLE))
        found = self._execute(statement, (execution_id,), "the execution lookup").fetchall()
        if len(found) != 1:
            return None
        row = found[0]
        return ExecutionSnapshot(
            RequestScope(str(row["tenant"]), str(row["principal"]), str(row["action"])),
            str(row["request_key"]),
            str(row["intent_fingerprint"]),
            str(row["execution_id"]),
            str(row["action_version"]),
            str(row["status"]),
            str(row["payload"]),
        )

    def find_decision(self, callback_key: str) -> DecisionRecord | None:
        """Read the stored decision under its exact callback key."""
        statement = sql.SQL("SELECT * FROM {} WHERE callback_key = %s").format(
            sql.Identifier(self._decision_table)
        )
        found = self._execute(statement, (callback_key,), "the decision lookup").fetchone()
        return None if found is None else stored_decision(dict(found))

    def record_decision(self, record: DecisionRecord) -> bool:
        """Claim one callback key; a second claimant reports the conflict."""
        statement = sql.SQL(
            "INSERT INTO {} ({}) VALUES ({}) ON CONFLICT (callback_key) DO NOTHING"
        ).format(
            sql.Identifier(self._decision_table),
            sql.SQL(", ").join(sql.Identifier(name) for name in _DECISION_COLUMNS),
            sql.SQL(", ").join(sql.Placeholder() for _ in _DECISION_COLUMNS),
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
        return self._execute(statement, values, "the decision claim").rowcount == 1

    def record_attempt(self, attempt: DecisionAttempt) -> None:
        """Audit one callback attempt apart from execution transitions."""
        statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(self._audit_table),
            sql.SQL(", ").join(sql.Identifier(name) for name in _AUDIT_COLUMNS),
            sql.SQL(", ").join(sql.Placeholder() for _ in _AUDIT_COLUMNS),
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
        self._execute(statement, values, "the decision audit")

    def _transition(
        self, statement: sql.Composed, parameters: Sequence[object], label: str
    ) -> bool:
        return self._execute(statement, parameters, label).rowcount == 1

    def transition_rejected(self, execution_id: str) -> bool:
        """Guard the terminal transition; a second reject changes no row."""
        statement = sql.SQL(
            "UPDATE {} SET status = 'REJECTED' "
            "WHERE execution_id = %s AND status = 'AWAITING_APPROVAL'"
        ).format(sql.Identifier(LEDGER_TABLE))
        return self._transition(statement, (execution_id,), "the reject transition")

    def transition_committed(
        self, execution_id: str, fingerprint: str, action_version: str, payload: str
    ) -> bool:
        """Guard the committed transition against another resume winner."""
        statement = sql.SQL(
            "UPDATE {} SET status = 'COMMITTED', intent_fingerprint = %s, "
            "action_version = %s, payload = %s "
            "WHERE execution_id = %s AND status = 'AWAITING_APPROVAL'"
        ).format(sql.Identifier(LEDGER_TABLE))
        return self._transition(
            statement,
            (fingerprint, action_version, payload, execution_id),
            "the commit transition",
        )

    def transition_reapproval(self, execution_id: str, fingerprint: str, payload: str) -> bool:
        """Replace the pinned approval in place, still awaiting a decision."""
        statement = sql.SQL(
            "UPDATE {} SET intent_fingerprint = %s, payload = %s "
            "WHERE execution_id = %s AND status = 'AWAITING_APPROVAL'"
        ).format(sql.Identifier(LEDGER_TABLE))
        return self._transition(
            statement,
            (fingerprint, payload, execution_id),
            "the reapproval transition",
        )

    def find_outcome(self, callback_key: str) -> ResumeOutcome | None:
        """Read a recorded resume outcome under its callback key."""
        statement = sql.SQL("SELECT * FROM {} WHERE callback_key = %s").format(
            sql.Identifier(self._outcome_table)
        )
        found = self._execute(statement, (callback_key,), "the resume outcome lookup").fetchone()
        return None if found is None else stored_outcome(dict(found))

    def record_outcome(self, record: ResumeOutcome) -> bool:
        """Claim one resume outcome beside the ledger transition it completed."""
        statement = sql.SQL(
            "INSERT INTO {} ({}) VALUES ({}) ON CONFLICT (callback_key) DO NOTHING"
        ).format(
            sql.Identifier(self._outcome_table),
            sql.SQL(", ").join(sql.Identifier(name) for name in _OUTCOME_COLUMNS),
            sql.SQL(", ").join(sql.Placeholder() for _ in _OUTCOME_COLUMNS),
        )
        values = (
            record.callback_key,
            record.execution_id,
            record.outcome,
            record.detail,
            record.recorded_at,
        )
        return self._execute(statement, values, "the resume outcome claim").rowcount == 1


class PostgresApprovalProvider(PostgresWriteProvider):
    """PostgreSQL write, decision and resume ports over one private schema."""

    def __init__(
        self,
        *,
        config: PostgresConfig,
        case: Path,
        session: str = SESSION,
        maps: Sequence[FieldMap] = MAPS,
        outbox_table: str | None = OUTBOX_TABLE,
        effect_dedup: str | None = SESSION,
    ) -> None:
        super().__init__(
            config=config,
            case=case,
            session=session,
            maps=maps,
            outbox_table=outbox_table,
            effect_dedup=effect_dedup,
        )
        self._reader_dsn = config.reader_dsn
        self.decision_transactions: list[str] = []
        self.resume_transactions: list[str] = []

    def _open_unit(self) -> tuple[psycopg.Connection[DictRow], str]:
        try:
            connection = _connect(self.dsn)
        except psycopg.Error as exc:
            raise TransactionUnavailable("could not open the approval unit.") from exc
        try:
            connection.autocommit = False
            connection.execute(
                sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema))
            )
            mode = connection.execute("SHOW transaction_read_only").fetchone()
            assert mode is not None
            if str(mode["transaction_read_only"]).lower() != "off":
                raise TransactionUnavailable(
                    "a read-only session was detected when the approval unit opened."
                )
            found = connection.execute("SELECT pg_current_xact_id()::text AS xid").fetchone()
            assert found is not None
            return connection, str(found["xid"])
        except psycopg.Error as exc:
            connection.rollback()
            connection.close()
            raise TransactionUnavailable("could not open the approval unit.") from exc
        except BaseException:
            connection.rollback()
            connection.close()
            raise

    def _unit(
        self, connection: psycopg.Connection[DictRow], transaction: str
    ) -> PostgresApprovalUnit:
        return PostgresApprovalUnit(
            connection,
            transaction,
            self._maps,
            self.ledger_claims,
            decision_table=DECISION_TABLE,
            audit_table=AUDIT_TABLE,
            outcome_table=OUTCOME_TABLE,
            outbox_table=self._outbox_table,
            effect_dedup=self._effect_dedup,
            outbox_claims=self.outbox_claims,
        )

    def decision_unit(self) -> PostgresApprovalUnit:
        """Open the callback transaction: decisions and attempt audit only."""
        connection, transaction = self._open_unit()
        self.decision_transactions.append(transaction)
        return self._unit(connection, transaction)

    def resume_unit(self) -> PostgresApprovalUnit:
        """Open the single transaction resume uses for writes and its outcome."""
        connection, transaction = self._open_unit()
        self.resume_transactions.append(transaction)
        return self._unit(connection, transaction)

    def _read(
        self, statement: sql.Composed, parameters: Sequence[object], label: str
    ) -> list[Mapping[str, object]]:
        with closing(_connect(self._reader_dsn)) as connection:
            connection.execute(
                sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema))
            )
            try:
                found = connection.execute(statement, tuple(parameters)).fetchall()
            except psycopg.Error as exc:
                raise TransactionUnavailable(f"{label} failed.") from exc
        return [cast(Mapping[str, object], row) for row in found]

    def find_execution(self, execution_id: str) -> ExecutionSnapshot | None:
        """Resolve one execution through the read-only endpoint, never a guess."""
        statement = sql.SQL(
            "SELECT tenant, principal, action, request_key, intent_fingerprint, "
            "execution_id, action_version, status, payload FROM {} "
            "WHERE execution_id = %s LIMIT 2"
        ).format(sql.Identifier(LEDGER_TABLE))
        found = self._read(statement, (execution_id,), "the execution lookup")
        if len(found) != 1:
            return None
        row = found[0]
        return ExecutionSnapshot(
            RequestScope(str(row["tenant"]), str(row["principal"]), str(row["action"])),
            str(row["request_key"]),
            str(row["intent_fingerprint"]),
            str(row["execution_id"]),
            str(row["action_version"]),
            str(row["status"]),
            str(row["payload"]),
        )

    def read_decision(self, callback_key: str) -> DecisionRecord | None:
        """Read a committed decision on the read-only endpoint."""
        statement = sql.SQL("SELECT * FROM {} WHERE callback_key = %s").format(
            sql.Identifier(DECISION_TABLE)
        )
        found = self._read(statement, (callback_key,), "the decision lookup")
        return None if not found else stored_decision(dict(found[0]))


def approval_provider(
    config: PostgresConfig,
    case: Path,
    *,
    outbox_table: str | None = OUTBOX_TABLE,
    effect_dedup: str | None = SESSION,
) -> PostgresApprovalProvider:
    """Open the conditional-approval session through the PostgreSQL adapter."""
    return PostgresApprovalProvider(
        config=config,
        case=case,
        session=SESSION,
        maps=MAPS,
        outbox_table=outbox_table,
        effect_dedup=effect_dedup,
    )


__all__ = [
    "PostgresApprovalProvider",
    "PostgresApprovalUnit",
    "approval_provider",
]
