"""Stored resume outcomes and their replay as attempt results.

This module owns the portable ``ResumeOutcome`` record written beside the
ledger transition it completed, plus the pure reconstructions that turn a
stored decision and snapshot back into the caller's attempt result. It
opens no transaction and makes no business decision; the resume gate owns
the unit lifecycle and calls these helpers inside it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast

from codology.actions.decision import DecisionRecord, ExecutionSnapshot
from codology.actions.freshness import GuardRegistrations
from codology.actions.ledger import LedgerEntry, LedgerStatus
from codology.actions.outbox import EffectIntent
from codology.actions.results import (
    ActionResult,
    AttemptOutcome,
    ExecutionRecord,
    outcome,
    replay,
)
from codology.actions.uow_context import _Registration  # pyright: ignore[reportPrivateUsage]
from codology.actions.waiting import AwaitingExecution, decode_awaiting
from codology.declarations import Action
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal

ResumeOutcomeCode = Literal["COMMITTED", "REAPPROVAL", "REJECTED"]
_UNAVAILABLE_DETAIL = "the resume could not complete; reconcile before retrying."


class ResumeRace(Exception):
    """Another writer changed the execution while this resume held the unit."""


@dataclass(frozen=True, slots=True)
class ResumeOutcome:
    """The outcome recorded beside the ledger transition it completed."""

    callback_key: str
    execution_id: str
    outcome: ResumeOutcomeCode
    detail: str | None
    recorded_at: str

    def document(self) -> dict[str, object]:
        return {
            "callback_key": self.callback_key,
            "execution_id": self.execution_id,
            "outcome": self.outcome,
            "detail": self.detail,
            "recorded_at": self.recorded_at,
        }


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


def stored_outcome(document: object) -> ResumeOutcome | None:
    """Decode one persisted resume outcome, failing closed on malformed content."""
    if not isinstance(document, dict):
        return None
    items = cast(Mapping[str, object], document)
    if set(items) != {
        "callback_key",
        "execution_id",
        "outcome",
        "detail",
        "recorded_at",
    }:
        return None
    try:
        code = _text(items["outcome"], "outcome")
        if code not in ("COMMITTED", "REAPPROVAL", "REJECTED"):
            return None
        detail = items["detail"]
        if detail is not None and not isinstance(detail, str):
            return None
        return ResumeOutcome(
            _text(items["callback_key"], "callback_key"),
            _text(items["execution_id"], "execution_id"),
            code,  # type: ignore[arg-type]
            detail,
            _text(items["recorded_at"], "recorded_at"),
        )
    except (KeyError, TypeError, ValueError):
        return None


def denied_result(detail: str, *, reason: str | None = None) -> ActionResult:
    return outcome("DENIED", detail, reason=reason)


def unavailable_result() -> ActionResult:
    return outcome("UNKNOWN", _UNAVAILABLE_DETAIL)


def ledger_entry(snapshot: ExecutionSnapshot) -> LedgerEntry:
    return LedgerEntry(
        snapshot.scope,
        snapshot.request_key,
        snapshot.intent_fingerprint,
        snapshot.execution_id,
        snapshot.action_version,
        cast(LedgerStatus, snapshot.status),
        snapshot.payload,
    )


def finished_result(
    snapshot: ExecutionSnapshot, principal: Principal, decision: DecisionRecord
) -> ActionResult:
    """Replay a terminal or waiting record only to the requester it belongs to."""
    requester = decision.approval.requester
    if principal.identity != requester.identity or principal.tenant != requester.tenant:
        return denied_result("the resume caller is not the requester of this execution.")
    replayed = replay(ledger_entry(snapshot))
    return (
        replayed
        if replayed is not None
        else denied_result("the stored execution cannot be verified.")
    )


def waiting_result(
    waiting: AwaitingExecution,
    status: Literal["AWAITING_APPROVAL", "REJECTED"],
    *,
    request_key: str,
    fingerprint: str,
    deduplicated: bool,
    detail: str | None = None,
    reason: str | None = None,
) -> ActionResult:
    intent = waiting.material_intent
    record = ExecutionRecord(
        waiting.execution_id,
        status,
        waiting.action,
        waiting.requester,
        (),
        intent.child_keys,
        deduplicated,
        waiting.pinned_manifest,
        intent,
        waiting.required_approval,
        waiting.canonical_input,
    )
    return ActionResult(AttemptOutcome(status, detail, request_key, fingerprint, reason), record)


def recorded_result(
    principal: Principal,
    record: ResumeOutcome,
    snapshot: ExecutionSnapshot | None,
    decision: DecisionRecord | None,
) -> ActionResult:
    """Replay an outcome already recorded with a committed transition."""
    if snapshot is None or decision is None:
        raise ResumeRace()
    expected = {
        "COMMITTED": "COMMITTED",
        "REAPPROVAL": "AWAITING_APPROVAL",
        "REJECTED": "REJECTED",
    }
    if snapshot.status != expected[record.outcome]:
        return unavailable_result()
    if record.outcome != "REAPPROVAL":
        return finished_result(snapshot, principal, decision)
    waiting = decode_awaiting(snapshot.payload)
    if waiting is None:
        return unavailable_result()
    return waiting_result(
        waiting,
        "AWAITING_APPROVAL",
        request_key=snapshot.request_key,
        fingerprint=snapshot.intent_fingerprint,
        deduplicated=True,
        detail=record.detail,
        reason="REAPPROVAL_REQUIRED",
    )


@dataclass(frozen=True, slots=True)
class RecomputedPlan:
    """A fresh handler run: guarded registrations, children, effects and args."""

    registrations: tuple[_Registration, ...]
    children: tuple[DefinitionKey, ...]
    arguments: Mapping[str, object]
    declaration: type[Action]
    guards: GuardRegistrations = ()
    effects: tuple[EffectIntent, ...] = ()
