"""Post-restore containment for committed PostgreSQL effects.

A backup taken before a receiver committed an effect restores an outbox row to
``PENDING`` even though the receiver may already hold the notification. This
experimental surface never inserts an outbox intent, invokes a handler or
sends a notification. It records a durable quarantine for each rewound effect
until the host supplies an authentic receiver receipt, and it exposes a
read-only retention dry-run for the state an old backup still needs.

The relay claim query excludes rows whose containment state is
``QUARANTINED``, so a quarantined effect cannot be claimed by a host-run relay.
A receipt that matches the exact stored intent opens the row for the normal
relay path; the receiver dedup store then returns the original receipt and the
effect is not repeated. A missing, mismatched or unverifiable receipt keeps the
row quarantined with the duplicate risk and escalation recorded.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

from codology.adapters.postgres.relay import (
    APPLICATION_PREFIX,
    _connect,  # pyright: ignore[reportPrivateUsage]
    _Connection,  # pyright: ignore[reportPrivateUsage]
    _identifier,  # pyright: ignore[reportPrivateUsage]
    _qualified,  # pyright: ignore[reportPrivateUsage]
    _rollback,  # pyright: ignore[reportPrivateUsage]
)

ContainmentState = Literal["QUARANTINED", "RECONCILED"]
ReceiverRetention = Literal["VERIFIED", "MISMATCH", "UNKNOWN"]
_Q: ContainmentState = "QUARANTINED"
_R: ContainmentState = "RECONCILED"
_DELIVERABLE = ("PENDING", "PENDING_RETRY")
_ESCALATION = (
    "host operator: reconcile the receiver receipt and dedup store, restore point "
    "and backup manifest before opening this effect; do not release the hold to send"
)


class ContainmentDenied(PermissionError):
    """A rewind containment decision failed closed."""


@dataclass(frozen=True, slots=True)
class RestorePoint:
    """Identity and receiver-retention trust of one restored backup."""

    restore_point_id: str
    backup_id: str
    created_at: datetime
    receiver_retention: ReceiverRetention


@dataclass(frozen=True, slots=True)
class BackupReference:
    """One retained backup that may still need receiver dedup state."""

    backup_id: str
    restore_point_id: str
    created_at: datetime
    dedup_ids: tuple[str, ...]
    receiver_dedup_retention_seconds: int | None


@dataclass(frozen=True, slots=True)
class ReceiptEvidence:
    """Authentic receiver receipt observed for one exact stored intent."""

    dedup_id: str
    intent_digest: str
    notification_id: str


@dataclass(frozen=True, slots=True)
class ContainmentRecord:
    """Durable containment state for one rewound effect."""

    dedup_id: str
    tenant: str
    outbox_id: str
    state: ContainmentState
    reason: str
    duplicate_risk: bool
    escalation: str | None
    notification_id: str | None


@dataclass(frozen=True, slots=True)
class RetentionDecision:
    """One dry-run retention decision."""

    dedup_id: str
    decision: Literal["HOLD", "ELIGIBLE_ARCHIVE_PRUNE"]
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RetentionDryRun:
    """Read-only inventory of state that a conservative retention pass keeps."""

    decisions: tuple[RetentionDecision, ...]
    relay_holds: tuple[str, ...]
    receiver_dedup_held: tuple[str, ...]


def intent_digest(payload: str | Mapping[str, object]) -> str:
    """Canonical digest of the raw stored relay intent document."""
    try:
        document: object = json.loads(payload) if isinstance(payload, str) else payload
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ValueError("a relay intent must be readable JSON.") from exc
    if not isinstance(document, Mapping):
        raise ValueError("a relay intent must be a JSON object.")
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class PostgresRewindContainment:
    """Quarantine and reconcile effects rewound by a pre-delivery restore."""

    def __init__(
        self,
        dsn: str,
        *,
        schema: str,
        outbox_table: str = "outbox",
        claim_table: str = "relay_claim",
        redrive_audit_table: str = "relay_redrive_audit",
        containment_table: str = "relay_containment",
        event_table: str = "relay_containment_event",
    ) -> None:
        if not dsn.strip():
            raise ValueError("dsn must be a non-empty connection string.")
        self._dsn = dsn
        self.schema = _identifier(schema, "schema")
        self._outbox = _qualified(self.schema, _identifier(outbox_table, "outbox_table"))
        self._claims = _qualified(self.schema, _identifier(claim_table, "claim_table"))
        self._containment = _qualified(
            self.schema, _identifier(containment_table, "containment_table")
        )
        self._events = _qualified(self.schema, _identifier(event_table, "event_table"))
        self._redrive = _qualified(
            self.schema, _identifier(redrive_audit_table, "redrive_audit_table")
        )

    def begin_rewind(self, restore_point: RestorePoint) -> tuple[ContainmentRecord, ...]:
        """Quarantine every restored deliverable effect before the relay opens."""
        restore_point = _restore_point(restore_point)
        connection = _connect(self._dsn, f"{APPLICATION_PREFIX}containment-rewind")
        records: list[ContainmentRecord] = []
        try:
            rows = connection.execute(
                f"SELECT id, tenant, dedup_id FROM {self._outbox} "
                "WHERE status IN ('PENDING', 'PENDING_RETRY') "
                "ORDER BY dedup_id FOR UPDATE"
            ).fetchall()
            for row in rows:
                record = self._record(
                    str(row[2]),
                    str(row[1]),
                    str(row[0]),
                    _Q,
                    "rewind_unreconciled",
                    True,
                    _ESCALATION,
                    None,
                )
                self._store(connection, restore_point, record, "QUARANTINED")
                records.append(record)
            connection.commit()
            return tuple(records)
        except BaseException:
            _rollback(connection)
            raise
        finally:
            connection.close()

    def reconcile(
        self,
        restore_point: RestorePoint,
        *,
        tenant: str,
        dedup_id: str,
        receipt: ReceiptEvidence | None,
    ) -> ContainmentRecord:
        """Open the exact effect only when an authentic matching receipt exists."""
        restore_point = _restore_point(restore_point)
        tenant = _text(tenant, "tenant", 200)
        dedup_id = _text(dedup_id, "dedup_id", 200)
        if receipt is not None:
            if not isinstance(cast(object, receipt), ReceiptEvidence):
                raise TypeError("receipt must be ReceiptEvidence or None.")
            _text(receipt.dedup_id, "receipt dedup_id", 200)
            _text(receipt.intent_digest, "receipt intent_digest", 128)
            _text(receipt.notification_id, "notification_id", 300)
        connection = _connect(self._dsn, f"{APPLICATION_PREFIX}containment-reconcile")
        try:
            contained = connection.execute(
                f"SELECT state, restore_point FROM {self._containment} "
                "WHERE dedup_id = %s FOR UPDATE",
                (dedup_id,),
            ).fetchone()
            if contained is None or str(contained[0]) != _Q:
                raise ContainmentDenied("the effect is not quarantined by this rewind.")
            if str(contained[1]) != restore_point.restore_point_id:
                raise ContainmentDenied("the quarantine belongs to a different restore point.")
            row = connection.execute(
                f"SELECT id, tenant, dedup_id, payload, status FROM {self._outbox} "
                "WHERE tenant = %s AND dedup_id = %s FOR UPDATE",
                (tenant, dedup_id),
            ).fetchone()
            if row is None or str(row[1]) != tenant or str(row[2]) != dedup_id:
                raise ContainmentDenied("the effect is not in this tenant's outbox.")
            if str(row[4]) not in _DELIVERABLE:
                raise ContainmentDenied("the effect is not a deliverable rewound row.")
            outbox_id = str(row[0])
            if not isinstance(row[3], str):
                raise ContainmentDenied("the stored effect intent cannot be verified.")
            reason: str
            duplicate_risk: bool
            escalation: str | None
            notification_id: str | None = None
            if restore_point.receiver_retention != "VERIFIED":
                reason = f"receiver_retention_{restore_point.receiver_retention.lower()}"
                duplicate_risk = True
                escalation = _ESCALATION
                notification_id = (
                    None
                    if receipt is None
                    else _text(receipt.notification_id, "notification_id", 300)
                )
            elif receipt is None:
                reason = "receipt_missing"
                duplicate_risk = True
                escalation = _ESCALATION
            elif _text(receipt.dedup_id, "receipt dedup_id", 200) != dedup_id:
                reason = "receipt_ambiguous"
                duplicate_risk = True
                escalation = _ESCALATION
            elif _text(receipt.intent_digest, "receipt intent_digest", 128) != intent_digest(
                row[3]
            ):
                reason = "receipt_intent_mismatch"
                duplicate_risk = True
                escalation = _ESCALATION
            else:
                reason = "receipt_authentic"
                duplicate_risk = False
                escalation = None
                notification_id = _text(receipt.notification_id, "notification_id", 300)
            state: ContainmentState = _R if reason == "receipt_authentic" else _Q
            record = self._record(
                dedup_id,
                tenant,
                outbox_id,
                state,
                reason,
                duplicate_risk,
                escalation,
                notification_id,
            )
            self._store(connection, restore_point, record, state)
            connection.commit()
            return record
        except BaseException:
            _rollback(connection)
            raise
        finally:
            connection.close()

    def retention_dry_run(
        self,
        *,
        now: datetime,
        redrive_window_seconds: int,
        backups: Sequence[BackupReference] = (),
        receiver_receipts: Mapping[str, ReceiptEvidence] | None = None,
    ) -> RetentionDryRun:
        """Return the conservative hold set without changing durable state."""
        if not isinstance(cast(object, now), datetime) or now.tzinfo is None:
            raise ValueError("now must be a timezone-aware datetime.")
        if type(redrive_window_seconds) is not int or redrive_window_seconds < 1:
            raise ValueError("redrive_window_seconds must be a positive integer.")
        checked_backups = tuple(_backup(backup) for backup in backups)
        receipts = dict(receiver_receipts or {})
        connection = _connect(self._dsn, f"{APPLICATION_PREFIX}containment-retention")
        try:
            connection.execute("SET TRANSACTION READ ONLY")
            reasons: dict[str, set[str]] = {}
            outbox_rows = connection.execute(
                f"SELECT dedup_id, status FROM {self._outbox} ORDER BY dedup_id"
            ).fetchall()
            for dedup_id, status in outbox_rows:
                name = str(dedup_id)
                reasons.setdefault(name, set())
                if str(status) in _DELIVERABLE:
                    reasons[name].add("unprocessed_outbox")
                elif str(status) == "FAILED":
                    reasons[name].add("redrive_unreconciled")
            for dedup_id, state in connection.execute(
                f"SELECT dedup_id, state FROM {self._containment}"
            ).fetchall():
                if str(state) == _Q:
                    reasons.setdefault(str(dedup_id), set()).add("quarantined_effect")
            for dedup_id, owner in connection.execute(
                f"SELECT dedup_id, owner FROM {self._claims}"
            ).fetchall():
                if owner is not None:
                    reasons.setdefault(str(dedup_id), set()).add("relay_hold")
            redrive_exists = connection.execute(
                "SELECT to_regclass(%s)", (self._redrive,)
            ).fetchone()
            if redrive_exists is not None and redrive_exists[0] is not None:
                cutoff = now - timedelta(seconds=redrive_window_seconds)
                for dedup_id in connection.execute(
                    f"SELECT DISTINCT dedup_id FROM {self._redrive} WHERE created_at >= %s",
                    (cutoff,),
                ).fetchall():
                    reasons.setdefault(str(dedup_id[0]), set()).add("redrive_window")
            receiver_held: set[str] = set()
            for backup in checked_backups:
                if backup.receiver_dedup_retention_seconds is None:
                    for dedup_id in backup.dedup_ids:
                        reasons.setdefault(dedup_id, set()).add("receiver_dedup_retention_unknown")
                    continue
                if now - backup.created_at > timedelta(
                    seconds=backup.receiver_dedup_retention_seconds
                ):
                    continue
                for dedup_id in backup.dedup_ids:
                    receiver_held.add(dedup_id)
                    if dedup_id in receipts:
                        reasons.setdefault(dedup_id, set()).add("receiver_dedup_needed_by_backup")
                    else:
                        reasons.setdefault(dedup_id, set()).add("receiver_dedup_missing_for_backup")
            decisions = tuple(
                RetentionDecision(
                    dedup_id,
                    "HOLD" if sorted(values) else "ELIGIBLE_ARCHIVE_PRUNE",
                    tuple(sorted(values)),
                )
                for dedup_id, values in sorted(reasons.items())
            )
            relay_holds = tuple(item.dedup_id for item in decisions if "relay_hold" in item.reasons)
            return RetentionDryRun(decisions, relay_holds, tuple(sorted(receiver_held)))
        finally:
            _rollback(connection)
            connection.close()

    def _store(
        self,
        connection: _Connection,
        restore_point: RestorePoint,
        record: ContainmentRecord,
        event: str,
    ) -> None:
        connection.execute(
            f"INSERT INTO {self._containment} "
            "(dedup_id, tenant, outbox_id, state, restore_point, reason, "
            "duplicate_risk, escalation, notification_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (dedup_id) DO UPDATE SET "
            "tenant = EXCLUDED.tenant, outbox_id = EXCLUDED.outbox_id, "
            "state = EXCLUDED.state, restore_point = EXCLUDED.restore_point, "
            "reason = EXCLUDED.reason, duplicate_risk = EXCLUDED.duplicate_risk, "
            "escalation = EXCLUDED.escalation, notification_id = EXCLUDED.notification_id, "
            "updated_at = now()",
            (
                record.dedup_id,
                record.tenant,
                record.outbox_id,
                record.state,
                restore_point.restore_point_id,
                record.reason,
                record.duplicate_risk,
                record.escalation,
                record.notification_id,
            ),
        )
        connection.execute(
            f"INSERT INTO {self._events} "
            "(dedup_id, tenant, restore_point, event, reason, duplicate_risk, "
            "escalation, notification_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                record.dedup_id,
                record.tenant,
                restore_point.restore_point_id,
                event,
                record.reason,
                record.duplicate_risk,
                record.escalation,
                record.notification_id,
            ),
        )

    @staticmethod
    def _record(
        dedup_id: str,
        tenant: str,
        outbox_id: str,
        state: ContainmentState,
        reason: str,
        duplicate_risk: bool,
        escalation: str | None,
        notification_id: str | None,
    ) -> ContainmentRecord:
        return ContainmentRecord(
            dedup_id,
            tenant,
            outbox_id,
            state,
            reason,
            duplicate_risk,
            escalation,
            notification_id,
        )


def _text(value: object, name: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{name} must be non-empty text within {limit} characters.")
    if any(ord(character) < 32 for character in value):
        raise ValueError(f"{name} must not contain control characters.")
    return value


def _restore_point(value: RestorePoint) -> RestorePoint:
    if not isinstance(cast(object, value), RestorePoint):
        raise TypeError("restore_point must be a RestorePoint.")
    _text(value.restore_point_id, "restore_point_id", 200)
    _text(value.backup_id, "backup_id", 200)
    if not isinstance(cast(object, value.created_at), datetime) or value.created_at.tzinfo is None:
        raise ValueError("restore_point.created_at must be timezone-aware.")
    if value.receiver_retention not in ("VERIFIED", "MISMATCH", "UNKNOWN"):
        raise ValueError("receiver_retention must be VERIFIED, MISMATCH or UNKNOWN.")
    return value


def _backup(value: BackupReference) -> BackupReference:
    if not isinstance(cast(object, value), BackupReference):
        raise TypeError("backups must contain BackupReference values.")
    _text(value.backup_id, "backup_id", 200)
    _text(value.restore_point_id, "restore_point_id", 200)
    if not isinstance(cast(object, value.created_at), datetime) or value.created_at.tzinfo is None:
        raise ValueError("backup.created_at must be timezone-aware.")
    if not isinstance(cast(object, value.dedup_ids), tuple):
        raise TypeError("backup.dedup_ids must be a tuple.")
    for dedup_id in value.dedup_ids:
        _text(dedup_id, "backup dedup_id", 200)
    retention = value.receiver_dedup_retention_seconds
    if retention is not None and (type(retention) is not int or retention < 1):
        raise ValueError("receiver_dedup_retention_seconds must be a positive integer.")
    return value


def utc_now() -> datetime:
    """Return an aware UTC clock value for fixed lab or host timestamps."""
    return datetime.now(UTC)


__all__ = [
    "BackupReference",
    "ContainmentDenied",
    "ContainmentRecord",
    "PostgresRewindContainment",
    "ReceiptEvidence",
    "RestorePoint",
    "RetentionDecision",
    "RetentionDryRun",
    "intent_digest",
    "utc_now",
]
