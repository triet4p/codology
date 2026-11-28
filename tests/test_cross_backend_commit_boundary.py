"""PostgreSQL commit-boundary UNKNOWN through the same host gates.

The fault is injected by the harness at a named boundary of the real transaction;
the lost acknowledgement case still sends a genuine COMMIT and suppresses only
its delivery. The host invoke gate refuses instead of publishing an unknown
outcome, and the record gate reconciles with the original scoped key. No failover
or retry of the handler is claimed.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from cross_backend_support import (
    HANDLER_COUNTS,
    POSTGRES,
    Case,
    body,
    build_case,
    first_handle,
    reset_counts,
)

from conformance.commit_fault import CommitFault

BEFORE: tuple[object, ...] = ("PENDING_APPROVAL", None, 1, 0, 1, 0, "PENDING_APPROVAL")
AFTER: tuple[object, ...] = ("APPROVED", 40_000, 2, 40_000, 2, 1, "PENDING_APPROVAL")


@pytest.fixture(autouse=True)
def _counts() -> None:
    reset_counts()


def handles(case: Case) -> tuple[str, str]:
    order, _ = first_handle(case.query("procurement.purchase_order"))
    budget, _ = first_handle(case.query("finance.budget"))
    return order, budget


def test_lost_acknowledgement_is_not_published_and_reconciles(tmp_path: Path) -> None:
    fault = CommitFault("after_commit", "cross-backend lost acknowledgement")
    case = build_case(POSTGRES, tmp_path / POSTGRES, commit_probe=fault)
    order, budget = handles(case)

    invoke = case.invoke_order(order, budget)
    assert invoke.is_error is True
    assert fault.fired == ["after_commit"]
    assert case.state() == AFTER
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (1, 1)

    reconciled = body(case.record_execution())
    assert reconciled["status"] == "COMMITTED"
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (1, 1)
    assert case.state() == AFTER


def test_definite_no_commit_stays_unknown_on_reconcile(tmp_path: Path) -> None:
    fault = CommitFault("before_commit", "cross-backend pre-commit failure")
    case = build_case(POSTGRES, tmp_path / POSTGRES, commit_probe=fault)
    order, budget = handles(case)

    invoke = case.invoke_order(order, budget)
    assert invoke.is_error is True
    assert fault.fired == ["before_commit"]
    assert case.state() == BEFORE
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (1, 1)

    reconciled = body(case.record_execution())
    assert reconciled["status"] == "UNKNOWN"
    assert case.state() == BEFORE
    assert case.environment["backend"] == cast(str, POSTGRES)
