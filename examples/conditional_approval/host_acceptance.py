"""Noninteractive host acceptance through real Python host tools."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit
from codology.host.approval import DECIDE_TOOL_NAME, PENDING_TOOL_NAME
from codology.host.business import QUERY_TOOL_NAME
from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.read.function import FUNCTION_TOOL_NAME
from codology.host.records import RECORD_TOOL_NAME
from codology.host.rpc import HostToolCall, ToolReply
from codology.host.workflow import RESUME_TOOL_NAME
from examples.conditional_approval import database, declarations as d, wiring
from examples.conditional_approval.host_acceptance_support import (
    AcceptanceFailure,
    FUNCTION_ONLY,
    NO_BUDGET_READ,
    NO_DELEGATION,
    NO_FIELD_WRITE,
    REQUESTER,
    SCOPE,
    TENANT,
    WRONG_SCOPE,
    ApproverHost,
    LostFastAckProvider,
    LostResumeAckProvider,
    RequesterHost,
    _approve,
    _approver,
    _body,
    _call_function,
    _check,
    _fixture,
    _handles,
    _invoke,
    _record,
    _refused,
    _requester,
    _raw_provider,
)

from examples.conditional_approval.host_acceptance_vectors import (
    _authority_vectors,
    _guard_vectors,
    _lost_ack_vectors,
    _material_reapproval,
    _pin_vectors,
    _resume_gate_vectors,
)
from examples.conditional_approval.host_acceptance_observer import _observe


class AcceptanceBlocked(RuntimeError):
    """A required local SQLite capability is unavailable; no fallback is used."""

    def __init__(self, case: str) -> None:
        super().__init__(case)
        self.case = case


def _close(host: RequesterHost | None) -> None:
    if host is not None:
        host.close()


def _fast_path(root: Path) -> None:
    fixture = _fixture(root, "fast", amount=99_999, layout="standard")
    host = _requester(fixture)
    try:
        function = _call_function(host)
        _check(function.get("result") == 99_999, "function_projection")
        before = _observe(fixture.business, fixture.layout)
        order, budget = _handles(host)
        result = _invoke(host, order, budget, "acceptance-fast-001")
        _check(result.get("status") == "COMMITTED", "fast_commit")
        _check(result.get("children") == [d.RESERVE], "fast_child_dispatch")
        after = _observe(fixture.business, fixture.layout)
        _check(before.orders[0][3:6] == ("PENDING", 99_999, 1), "fast_before_order")
        _check(before.budgets[0][4:6] == (0, 1), "fast_before_budget")
        _check(len(after.ledger) == 1 and after.ledger[0][-1] == "COMMITTED", "fast_ledger")
        _check(len(after.outbox) == 1 and after.outbox[0][-1] == "PENDING", "fast_intent")
        _check(after.orders[0][3:6] == ("APPROVED", 99_999, 2), "fast_order")
        _check(after.budgets[0][4:6] == (99_999, 2), "fast_budget")
        handler_reads = host.provider.fetch_calls
        writes: list[int] = []
        host.raw_provider.write_observer = lambda _write: writes.append(1)
        replay = _invoke(host, order, budget, "acceptance-fast-001")
        _check(replay.get("deduplicated") is True, "fast_replay")
        _check(host.provider.fetch_calls == handler_reads, "fast_replay_no_handler_read")
        _check(not writes, "fast_replay_no_handler_write")
        reconciled = _record(host, "acceptance-fast-001")
        _check(reconciled.get("status") == "COMMITTED", "fast_reconcile")
        _check(_observe(fixture.business, fixture.layout) == after, "fast_replay_observer")
    finally:
        host.close()


def _wait_resume(root: Path) -> None:
    fixture = _fixture(root, "wait-resume", amount=120_000, layout="standard")
    host = _requester(fixture)
    try:
        before = _observe(fixture.business, fixture.layout)
        order, budget = _handles(host)
        pending = _invoke(host, order, budget, "acceptance-wait-001")
        _check(pending.get("status") == "AWAITING_APPROVAL", "wait_status")
        execution_id = cast(str, pending["execution_id"])
        waiting = _observe(fixture.business, fixture.layout)
        _check(waiting.orders == before.orders and waiting.budgets == before.budgets, "wait_no_business_write")
        _check(not waiting.outbox and not waiting.decisions, "wait_no_intent_or_decision")
        _check(len(waiting.ledger) == 1 and waiting.ledger[0][-1] == "AWAITING_APPROVAL", "wait_ledger")
        with closing(sqlite3.connect(fixture.business, timeout=0.2, isolation_level=None)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.rollback()

        _approve(fixture, host.resume_provider, execution_id)
        decided = _observe(fixture.business, fixture.layout)
        _check(decided.orders == before.orders and decided.budgets == before.budgets, "decision_no_business_write")
        _check(len(decided.decisions) == 1 and decided.decisions[0][2] == "APPROVE", "decision_recorded")
        _check(not decided.outbox, "decision_no_outbox")
        host.close()
        host = None  # type: ignore[assignment]

        reopened = _requester(fixture, default_next=True)
        try:
            resumed = _body(
                reopened.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}),
                "resume_exact_pin",
            )
            _check(resumed.get("status") == "COMMITTED", "resume_commit")
            after = _observe(fixture.business, fixture.layout)
            _check(after.orders[0][3:6] == ("APPROVED", 120_000, 2), "resume_order")
            _check(after.budgets[0][4:6] == (120_000, 2), "resume_budget")
            _check(len(after.outbox) == 1 and after.outbox[0][-1] == "PENDING", "resume_intent")
            _check(len(after.resume_outcomes) == 1 and after.resume_outcomes[0][-1] == "COMMITTED", "resume_outcome")
            _check(_record(reopened, "acceptance-wait-001").get("status") == "COMMITTED", "resume_reconcile")
            _check(len(after.decisions) == 1, "resume_one_decision")
        finally:
            reopened.close()
    finally:
        _close(host)


def _field_remap(root: Path) -> None:
    fixture = _fixture(root, "field-remap", amount=99_999, layout="field_remap")
    host = _requester(fixture)
    try:
        before = _observe(fixture.business, fixture.layout)
        order, budget = _handles(host)
        result = _invoke(host, order, budget, "acceptance-remap-001")
        _check(result.get("status") == "COMMITTED", "remap_fast_commit")
        _check(result.get("children") == [d.RESERVE], "remap_child_dispatch")
        after = _observe(fixture.business, fixture.layout)
        _check(after.orders[0][3:6] == ("APPROVED", 99_999, 2), "remap_order")
        _check(after.budgets[0][4:6] == (99_999, 2), "remap_budget")
        _check(len(after.outbox) == 1 and after.outbox[0][-1] == "PENDING", "remap_intent")
        _check(before.orders[0][3:6] == ("PENDING", 99_999, 1), "remap_before")
    finally:
        host.close()



def _main_run(root: Path) -> tuple[str, ...]:
    _fast_path(root)
    _wait_resume(root)
    _field_remap(root)
    _authority_vectors(root)
    _guard_vectors(root)
    _pin_vectors(root)
    _resume_gate_vectors(root)
    _material_reapproval(root)
    _lost_ack_vectors(root)
    return (
        "function-authority",
        "guard-and-field-remap",
        "pinned-approval-resume",
        "fast-and-resume-reconcile",
        "composed-host-entry",
    )


def run() -> tuple[str, ...]:
    """Execute the disposable host fixture and return passing lane names."""
    if sqlite3.sqlite_version_info < (3, 25, 0):
        raise AcceptanceBlocked("sqlite_rename_column_unavailable")
    parent = Path(".tmp/acceptance-host")
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="acceptance-", dir=parent) as directory:
        return _main_run(Path(directory))


def main() -> int:
    try:
        cases = run()
    except AcceptanceBlocked as exc:
        print(json.dumps({"status": "BLOCKED", "case": exc.case}, sort_keys=True))
        return 2
    except AcceptanceFailure as exc:
        print(json.dumps({"status": "FAIL", "case": exc.case}, sort_keys=True))
        return 1
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "case": type(exc).__name__}, sort_keys=True))
        return 1
    print(json.dumps({"status": "PASS", "cases": cases}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
