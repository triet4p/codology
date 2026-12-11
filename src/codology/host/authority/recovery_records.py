"""Immutable records and error types for the operator recovery anchor.

These values describe what the operator has recorded for a credential and why
the authority store no longer matches it. They contain no credential material,
session or permission. The anchor owns persistence; this module owns the shape
of the data it reads and writes.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Literal

from codology.host.authority.schema import AuthorityStoreError
from codology.host.authority.store import Account

RecoveryEventState = Literal["planned", "applied", "abandoned", "reconciled"]
RestoreIssueKind = Literal[
    "epoch_below_floor", "status_reopened", "missing_account", "unfinished_recovery"
]
CheckOutcome = Literal["clean", "issues"]


class RecoveryStateError(AuthorityStoreError):
    """The operator recovery record is missing, unreadable or inconsistent."""


class RecoveryStateUnavailable(RecoveryStateError):
    """The anchor file cannot be opened, configured or validated."""


class RecoveryNotArmed(RecoveryStateUnavailable):
    """No recovery anchor exists for this authority store."""


class RecoveryStateMismatch(RecoveryStateError):
    """The file is not this exact versioned recovery schema."""


class RecoveryStateConflict(RecoveryStateError):
    """Another recovery event is unfinished or the input is inconsistent."""


class RestoreDetected(RecoveryStateError):
    """The authority store is older than the operator recovery record."""


@dataclass(frozen=True, slots=True)
class CredentialFloor:
    """The highest credential epoch the operator has recorded for one account."""

    account_id: str
    floor_epoch: int
    expected_active: bool
    generation: int
    updated_at: str


@dataclass(frozen=True, slots=True)
class RecoveryEvent:
    """One operator credential change and the epoch it was meant to produce."""

    event_id: int
    occurred_at: str
    actor: str
    action: str
    account_id: str
    prior_epoch: int
    planned_epoch: int
    expected_active: bool
    observed_epoch: int | None
    state: RecoveryEventState
    detail: str


@dataclass(frozen=True, slots=True)
class RestoreIssue:
    """One reason the authority store does not match the recovery record."""

    account_id: str
    kind: RestoreIssueKind
    observed_epoch: int | None
    floor_epoch: int | None
    expected_active: bool | None
    event_id: int | None = None


@dataclass(frozen=True, slots=True)
class RestoreReport:
    """The operator-visible result of comparing the store with the anchor."""

    issues: tuple[RestoreIssue, ...]
    checked_at: str

    @property
    def clean(self) -> bool:
        return not self.issues


@dataclass(frozen=True, slots=True)
class RestoreCheck:
    check_id: int
    occurred_at: str
    actor: str
    outcome: CheckOutcome
    detail: str


def credential_floor_from_row(row: sqlite3.Row) -> CredentialFloor:
    return CredentialFloor(
        account_id=str(row["account_id"]),
        floor_epoch=int(row["floor_epoch"]),
        expected_active=bool(row["expected_active"]),
        generation=int(row["generation"]),
        updated_at=str(row["updated_at"]),
    )


def recovery_event_from_row(row: sqlite3.Row) -> RecoveryEvent:
    return RecoveryEvent(
        event_id=int(row["event_id"]),
        occurred_at=str(row["occurred_at"]),
        actor=str(row["actor"]),
        action=str(row["action"]),
        account_id=str(row["account_id"]),
        prior_epoch=int(row["prior_epoch"]),
        planned_epoch=int(row["planned_epoch"]),
        expected_active=bool(row["expected_active"]),
        observed_epoch=None if row["observed_epoch"] is None else int(row["observed_epoch"]),
        state=row["state"],
        detail=str(row["detail"]),
    )


def active_flag(account: Account) -> int:
    return int(account.status == "active" and account.credential_hash is not None)


__all__ = [
    "CheckOutcome",
    "CredentialFloor",
    "RecoveryEvent",
    "RecoveryEventState",
    "RecoveryNotArmed",
    "RecoveryStateConflict",
    "RecoveryStateError",
    "RecoveryStateMismatch",
    "RecoveryStateUnavailable",
    "RestoreCheck",
    "RestoreDetected",
    "RestoreIssue",
    "RestoreIssueKind",
    "RestoreReport",
    "active_flag",
    "credential_floor_from_row",
    "recovery_event_from_row",
]
