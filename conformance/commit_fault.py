"""Controlled commit-boundary faults for the conformance transaction fixture.

A fault is injected by the harness at a named boundary; it never fakes a server
outcome, a network partition or a failover. The lost-acknowledgement case still
performs the real server COMMIT and suppresses only the delivery of its result
to the caller, so the durable state an independent observer reads is genuine.
Each fault records where it actually fired for the evidence record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

import psycopg

from codology.actions.ports import TransactionUnavailable

CommitBoundary = Literal["before_commit", "after_commit"]


class InjectedPreCommitFailure(TransactionUnavailable):
    """Injected where no commit frame has been sent; nothing can be durable."""


class InjectedAcknowledgementLoss(psycopg.OperationalError):
    """Injected after COMMIT was processed, suppressing only its acknowledgement."""


class CommitProbe(Protocol):
    """Called by the unit at the named boundary of one commit attempt."""

    def __call__(self, stage: CommitBoundary) -> None: ...


@dataclass(slots=True)
class CommitFault:
    """One controlled fault at one commit boundary, with a record of where it fired."""

    boundary: CommitBoundary
    detail: str
    fired: list[CommitBoundary] = field(default_factory=list[CommitBoundary])

    def __call__(self, stage: CommitBoundary) -> None:
        if stage != self.boundary:
            return
        self.fired.append(stage)
        if stage == "before_commit":
            raise InjectedPreCommitFailure(f"{self.detail}: no commit frame was sent")
        raise InjectedAcknowledgementLoss(
            f"{self.detail}: commit acknowledgement was not delivered"
        )


__all__ = [
    "CommitBoundary",
    "CommitFault",
    "CommitProbe",
    "InjectedAcknowledgementLoss",
    "InjectedPreCommitFailure",
]
