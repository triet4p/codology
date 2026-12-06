"""Experimental PostgreSQL relay claims over committed outbox intents.

This is a host-run lab path, not a supported production relay. The host owns
the endpoint, schema, roles and DDL; the module never reads configuration from
the environment, never invokes a handler and never opens a business unit of
work. A claim is a durable lease plus a fence token written before any receiver
work, so a second worker observes the claim and a superseded worker cannot
overwrite the newer attempt. Every claim and every attempt result commits on its
own short connection; no transaction stays open across receiver I/O.

Rows are eligible only when the outbox status is still deliverable and the
request ledger for the same execution is ``COMMITTED``. The candidate query asks
PostgreSQL 16 to validate the stored document and compares its execution id with
the committed ledger, so a committed outbox row whose execution is still
awaiting approval is never selected or read as a candidate. An uncommitted
intent is invisible to another connection. A row whose document cannot be
decoded is claimed as poison and recorded ``FAILED`` without being sent, so one
bad row cannot conceal the outcomes of healthy rows in the batch.

Delivery beyond the local receiver, redrive and any PostgreSQL support claim are
out of scope here.
"""

from __future__ import annotations

import contextlib
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, cast

from codology.actions.ledger import deserialize
from codology.actions.relay import (
    Delivery,
    DeliveryStatus,
    EffectStatus,
    InvalidOutboxMessage,
    LocalReceiver,
    OutboxMessage,
    PermanentDelivery,
    RelayError,
    TransientDelivery,
)

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DELIVERABLE = ("PENDING", "PENDING_RETRY")
_DELIVERY_STATUSES = frozenset({"DELIVERED", "PENDING_RETRY", "FAILED"})
_POISON_DETAIL = "the outbox document is not a valid relay intent."
APPLICATION_PREFIX = "codology.relay."


class PostgresRelayUnavailable(RuntimeError):
    """The experimental relay could not open its own short session."""


@dataclass(frozen=True, slots=True)
class Claim:
    """One durable claim generation on one outbox intent.

    ``attempt`` is the fence token. It increases every time the row is claimed
    after a release or an expired lease; ``record_attempt`` accepts only the
    exact generation it was handed.
    """

    id: str
    dedup_id: str
    owner: str
    attempt: int
    expires_at: datetime
    message: OutboxMessage | None = None
    problem: str | None = None

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.dedup_id.strip():
            raise ValueError("a claim must identify its outbox row and dedup ID.")
        if not self.owner.strip():
            raise ValueError("a claim needs a non-empty owner.")
        if type(self.attempt) is not int or self.attempt < 1:
            raise ValueError("a claim attempt must be a positive integer.")
        if self.expires_at.tzinfo is None:
            raise ValueError("a claim expiry must carry a timezone.")
        if (self.message is None) == (self.problem is None):
            raise ValueError("a claim carries either one message or one poison reason.")
        if self.message is not None and (
            self.message.id != self.id or self.message.dedup_id != self.dedup_id
        ):
            raise ValueError("a claim message does not match its durable identity.")
        if self.problem is not None and not self.problem.strip():
            raise ValueError("a poison reason must be non-empty.")


class _Cursor(Protocol):
    """The cursor surface the relay uses; a psycopg cursor satisfies it."""

    @property
    def rowcount(self) -> int: ...

    def fetchone(self) -> Sequence[object] | None: ...

    def fetchall(self) -> Sequence[Sequence[object]]: ...


class _Connection(Protocol):
    """The connection surface the relay uses; a psycopg connection satisfies it."""

    def execute(self, query: str, params: Sequence[object] = ()) -> _Cursor: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def close(self) -> None: ...


def _identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or len(value) > 63 or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"{label} must be a plain SQL identifier of at most 63 characters.")
    return value


def _quoted(name: str) -> str:
    return '"' + name + '"'


def _qualified(schema: str, table: str) -> str:
    return f"{_quoted(schema)}.{_quoted(table)}"


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{label} must be a number of seconds.")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{label} must be positive and finite.")
    return number


def _owner(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("owner must be a non-empty string.")
    if len(value) > 40 or any(character < " " for character in value):
        raise ValueError("owner must be at most 40 printable characters.")
    return value


def _positive_int(value: object, label: str) -> int:
    if type(value) is not int or value < 1:
        raise ValueError(f"{label} must be a positive integer.")
    return value


def _capacity(value: object) -> float:
    number = _number(value, "lease_seconds")
    if number > 86_400:
        raise ValueError("lease_seconds must be at most one day.")
    return number


def _connect(dsn: str, application_name: str) -> _Connection:
    try:
        from psycopg import connect
    except ModuleNotFoundError as exc:
        raise PostgresRelayUnavailable(
            "psycopg 3 is optional and is not installed in this environment."
        ) from exc
    try:
        raw = connect(dsn, application_name=application_name)
    except Exception as exc:
        raise PostgresRelayUnavailable(
            f"could not open the relay session: {type(exc).__name__}"
        ) from exc
    return cast(_Connection, raw)


def _rollback(connection: _Connection) -> None:
    with contextlib.suppress(Exception):
        connection.rollback()


class PostgresRelayStore:
    """Claim committed outbox rows on PostgreSQL and advance their effect state."""

    def __init__(
        self,
        dsn: str,
        *,
        schema: str,
        outbox_table: str = "outbox",
        ledger_table: str = "request_ledger",
        claim_table: str = "relay_claim",
        attempt_table: str = "relay_attempt",
        containment_table: str = "relay_containment",
    ) -> None:
        if not dsn.strip():
            raise ValueError("dsn must be a non-empty connection string.")
        self._dsn = dsn
        self.schema = _identifier(schema, "schema")
        self.outbox = _qualified(self.schema, _identifier(outbox_table, "outbox_table"))
        self.ledger = _qualified(self.schema, _identifier(ledger_table, "ledger_table"))
        self.claim_table = _qualified(self.schema, _identifier(claim_table, "claim_table"))
        self.attempt_table = _qualified(self.schema, _identifier(attempt_table, "attempt_table"))
        self._containment = _qualified(
            self.schema, _identifier(containment_table, "containment_table")
        )
        self._candidates = (
            f"SELECT o.id, o.dedup_id, o.payload, o.status FROM {self.outbox} o "
            "WHERE o.status IN ('PENDING', 'PENDING_RETRY') AND o.id > %s "
            "AND NOT EXISTS ("
            f"SELECT 1 FROM {self.claim_table} active "
            "WHERE active.dedup_id = o.dedup_id "
            "AND active.expires_at IS NOT NULL AND active.expires_at > now()"
            ") AND NOT EXISTS ("
            f"SELECT 1 FROM {self._containment} contained "
            "WHERE contained.dedup_id = o.dedup_id AND contained.state = 'QUARANTINED'"
            ") AND CASE WHEN pg_input_is_valid(o.payload::text, 'jsonb') "
            "THEN (o.payload::jsonb ->> 'execution_id') IN ("
            f"SELECT committed.execution_id FROM {self.ledger} committed "
            "WHERE committed.status = 'COMMITTED'"
            ") ELSE TRUE END "
            "ORDER BY o.id LIMIT %s"
        )
        self._ledger = (
            f"SELECT 1 FROM {self.ledger} WHERE execution_id = %s AND status = 'COMMITTED' LIMIT 1"
        )
        self._claim = (
            f"INSERT INTO {self.claim_table} AS claimed "
            "(dedup_id, id, owner, attempt, expires_at) "
            "VALUES (%s, %s, %s, 1, now() + make_interval(secs => %s)) "
            "ON CONFLICT (dedup_id) DO UPDATE SET "
            "id = EXCLUDED.id, owner = EXCLUDED.owner, "
            "attempt = claimed.attempt + 1, expires_at = EXCLUDED.expires_at "
            "WHERE claimed.expires_at IS NULL OR claimed.expires_at <= now() "
            "RETURNING owner, attempt, expires_at"
        )
        self._release = (
            f"UPDATE {self.claim_table} SET owner = NULL, expires_at = NULL "
            "WHERE dedup_id = %s AND owner = %s AND attempt = %s"
        )
        self._outbox_row = (
            f"SELECT status FROM {self.outbox} WHERE id = %s AND dedup_id = %s FOR UPDATE"
        )
        self._outbox_update = (
            f"UPDATE {self.outbox} SET status = %s "
            "WHERE id = %s AND dedup_id = %s "
            "AND status IN ('PENDING', 'PENDING_RETRY')"
        )
        self._attempt_count = f"SELECT attempts FROM {self.attempt_table} WHERE dedup_id = %s"
        self._attempt_upsert = (
            f"INSERT INTO {self.attempt_table} AS recorded "
            "(dedup_id, id, status, attempts, detail) VALUES (%s, %s, %s, 1, %s) "
            "ON CONFLICT (dedup_id) DO UPDATE SET "
            "id = EXCLUDED.id, status = EXCLUDED.status, "
            "attempts = recorded.attempts + 1, detail = EXCLUDED.detail"
        )
        self._lock_claim = (
            f"SELECT owner, attempt FROM {self.claim_table} WHERE dedup_id = %s FOR UPDATE"
        )

    def __repr__(self) -> str:
        return (
            f"PostgresRelayStore(schema={self.schema!r}, outbox={self.outbox!r}, "
            f"ledger={self.ledger!r})"
        )

    def _session(self, owner: str) -> _Connection:
        return _connect(self._dsn, f"{APPLICATION_PREFIX}{owner}")

    def claim(
        self,
        owner: str,
        *,
        limit: int = 20,
        lease_seconds: float = 30.0,
    ) -> tuple[Claim, ...]:
        """Claim deliverable committed rows and commit the lease before returning.

        Calls never touch a receiver. The connection is closed before the caller
        can perform I/O, and each claim generation is durable for other workers.
        """
        owner = _owner(owner)
        limit = _positive_int(limit, "limit")
        lease = _capacity(lease_seconds)
        connection = self._session(owner)
        claims: list[Claim] = []
        batch = max(limit * 4, 32)
        after = ""
        try:
            while len(claims) < limit:
                rows = connection.execute(self._candidates, (after, batch)).fetchall()
                for row in rows:
                    item = self._claim_row(connection, row, owner, lease)
                    if item is not None:
                        claims.append(item)
                        if len(claims) == limit:
                            break
                if len(rows) < batch or not rows:
                    break
                after = str(rows[-1][0])
            connection.commit()
            return tuple(claims)
        except BaseException:
            _rollback(connection)
            raise
        finally:
            connection.close()

    def _claim_row(
        self,
        connection: _Connection,
        row: Sequence[object],
        owner: str,
        lease: float,
    ) -> Claim | None:
        row_id = str(row[0])
        dedup_id = str(row[1])
        payload = row[2]
        status = str(row[3])
        document = deserialize(payload) if isinstance(payload, str) else None
        problem: str | None = None
        if document is None:
            problem = _POISON_DETAIL
        else:
            execution_id = document.get("execution_id")
            if not isinstance(execution_id, str) or not execution_id.strip():
                problem = _POISON_DETAIL
            elif connection.execute(self._ledger, (execution_id,)).fetchone() is None:
                return None
        claimed = connection.execute(self._claim, (dedup_id, row_id, owner, lease)).fetchone()
        if claimed is None:
            return None
        attempt = int(cast(int, claimed[1]))
        expires_at = cast(datetime, claimed[2])
        current = connection.execute(self._outbox_row, (row_id, dedup_id)).fetchone()
        if current is None or str(current[0]) not in _DELIVERABLE:
            connection.execute(self._release, (dedup_id, owner, attempt))
            return None
        counted = connection.execute(self._attempt_count, (dedup_id,)).fetchone()
        attempts = 0 if counted is None else int(cast(int, counted[0]))
        message: OutboxMessage | None = None
        if problem is None and document is not None:
            try:
                message = OutboxMessage(
                    row_id,
                    dedup_id,
                    document,
                    cast(EffectStatus, status),
                    attempts,
                )
            except RelayError:
                problem = _POISON_DETAIL
        return Claim(row_id, dedup_id, owner, attempt, expires_at, message, problem)

    def record_attempt(
        self,
        claim: Claim,
        status: DeliveryStatus,
        detail: str | None,
    ) -> bool:
        """Record one attempt only for the exact claim generation.

        ``False`` means the claim expired and a newer generation exists, the row
        was already terminal, or another attempt owns the state. A stale worker
        therefore cannot overwrite a newer attempt.
        """
        if status not in _DELIVERY_STATUSES:
            raise ValueError(f"unsupported delivery status {status!r}.")
        # ``detail`` is host-owned text; a non-string would be a caller error.

        connection = self._session(claim.owner)
        try:
            locked = connection.execute(self._lock_claim, (claim.dedup_id,)).fetchone()
            if locked is None:
                _rollback(connection)
                return False
            if str(locked[0]) != claim.owner or int(cast(int, locked[1])) != claim.attempt:
                _rollback(connection)
                return False
            current = connection.execute(self._outbox_row, (claim.id, claim.dedup_id)).fetchone()
            if current is None or str(current[0]) not in _DELIVERABLE:
                _rollback(connection)
                return False
            updated = connection.execute(self._outbox_update, (status, claim.id, claim.dedup_id))
            if updated.rowcount != 1:
                _rollback(connection)
                return False
            connection.execute(self._attempt_upsert, (claim.dedup_id, claim.id, status, detail))
            released = connection.execute(
                self._release, (claim.dedup_id, claim.owner, claim.attempt)
            )
            if released.rowcount != 1:
                _rollback(connection)
                return False
            connection.commit()
            return True
        except BaseException:
            _rollback(connection)
            raise
        finally:
            connection.close()


def create_relay_schema(
    dsn: str,
    *,
    schema: str,
    claim_table: str = "relay_claim",
    attempt_table: str = "relay_attempt",
    containment_table: str = "relay_containment",
    event_table: str = "relay_containment_event",
) -> None:
    """Install the host-owned claim, attempt and containment tables in a schema."""
    qualified_claim = _qualified(
        _identifier(schema, "schema"), _identifier(claim_table, "claim_table")
    )
    qualified_attempt = _qualified(
        _identifier(schema, "schema"), _identifier(attempt_table, "attempt_table")
    )
    qualified_containment = _qualified(
        _identifier(schema, "schema"), _identifier(containment_table, "containment_table")
    )
    qualified_event = _qualified(
        _identifier(schema, "schema"), _identifier(event_table, "event_table")
    )
    connection = _connect(dsn, f"{APPLICATION_PREFIX}bootstrap")
    try:
        connection.execute(
            f"CREATE TABLE IF NOT EXISTS {qualified_claim} ("
            "dedup_id TEXT PRIMARY KEY, "
            "id TEXT NOT NULL, "
            "owner TEXT, "
            "attempt BIGINT NOT NULL, "
            "expires_at TIMESTAMPTZ)"
        )
        connection.execute(
            f"CREATE TABLE IF NOT EXISTS {qualified_attempt} ("
            "dedup_id TEXT PRIMARY KEY, "
            "id TEXT NOT NULL, "
            "status TEXT NOT NULL, "
            "attempts INTEGER NOT NULL, "
            "detail TEXT)"
        )
        connection.execute(
            f"CREATE TABLE IF NOT EXISTS {qualified_containment} ("
            "dedup_id TEXT PRIMARY KEY, "
            "tenant TEXT NOT NULL, "
            "outbox_id TEXT NOT NULL, "
            "state TEXT NOT NULL, "
            "restore_point TEXT NOT NULL, "
            "reason TEXT NOT NULL, "
            "duplicate_risk BOOLEAN NOT NULL, "
            "escalation TEXT, "
            "notification_id TEXT, "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        connection.execute(
            f"CREATE TABLE IF NOT EXISTS {qualified_event} ("
            "event_id BIGSERIAL PRIMARY KEY, "
            "dedup_id TEXT NOT NULL, "
            "tenant TEXT NOT NULL, "
            "restore_point TEXT NOT NULL, "
            "event TEXT NOT NULL, "
            "reason TEXT NOT NULL, "
            "duplicate_risk BOOLEAN NOT NULL, "
            "escalation TEXT, "
            "notification_id TEXT, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        connection.commit()
    except BaseException:
        _rollback(connection)
        raise
    finally:
        connection.close()


def deliver_claimed(
    store: PostgresRelayStore,
    receiver: LocalReceiver,
    *,
    owner: str,
    limit: int = 20,
    lease_seconds: float = 30.0,
) -> tuple[Delivery, ...]:
    """Claim, send outside any transaction, then fence the attempt result."""
    deliveries: list[Delivery] = []
    for claim in store.claim(owner, limit=limit, lease_seconds=lease_seconds):
        if claim.message is None:
            recorded = store.record_attempt(claim, "FAILED", claim.problem)
            deliveries.append(
                Delivery(
                    claim.id,
                    claim.dedup_id,
                    "FAILED",
                    recorded=recorded,
                    detail=claim.problem,
                )
            )
            continue
        replayed = False
        try:
            receipt = receiver.receive(claim.message)
            if receipt.dedup_id != claim.dedup_id:
                raise InvalidOutboxMessage("the receiver acknowledged a different dedup ID.")
            replayed = receipt.replayed
            status: DeliveryStatus = "DELIVERED"
            detail: str | None = receipt.notification_id
        except InvalidOutboxMessage as exc:
            # A mismatched receipt leaves receiver outcome ambiguous.
            status = "PENDING_RETRY"
            detail = str(exc) or "the receiver acknowledged a different dedup ID."
        except TransientDelivery as exc:
            status = "PENDING_RETRY"
            detail = str(exc) or "the receiver could not confirm delivery."
        except PermanentDelivery as exc:
            status = "FAILED"
            detail = str(exc) or "the receiver rejected the notification permanently."
        recorded = store.record_attempt(claim, status, detail)
        deliveries.append(
            Delivery(
                claim.id,
                claim.dedup_id,
                status,
                replayed=replayed,
                recorded=recorded,
                detail=detail,
            )
        )
    return tuple(deliveries)


__all__ = [
    "APPLICATION_PREFIX",
    "Claim",
    "PostgresRelayStore",
    "PostgresRelayUnavailable",
    "create_relay_schema",
    "deliver_claimed",
]
