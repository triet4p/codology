"""Noninteractive host acceptance through real Python host tools."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import cast

from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.host.workflow import RESUME_TOOL_NAME
from examples.conditional_approval import declarations as d
from examples.conditional_approval.host_acceptance_observer import observe
from examples.conditional_approval.host_acceptance_support import (
    AcceptanceFailure,
    RequesterHost,
    approve_execution,
    call_function,
    check,
    handle_keys,
    invoke_host,
    make_fixture,
    make_requester,
    record_reply,
    reply_body,
)
from examples.conditional_approval.host_acceptance_vectors import (
    authority_vectors,
    guard_vectors,
    lost_ack_vectors,
    material_reapproval,
    pin_vectors,
    resume_gate_vectors,
)


class AcceptanceBlocked(RuntimeError):
    """A required local SQLite capability is unavailable; no fallback is used."""

    def __init__(self, case: str) -> None:
        super().__init__(case)
        self.case = case


def _close(host: RequesterHost | None) -> None:
    if host is not None:
        host.close()


def _fast_path(root: Path) -> None:
    fixture = make_fixture(root, "fast", amount=99_999, layout="standard")
    host = make_requester(fixture)
    try:
        function = call_function(host)
        check(function.get("result") == 99_999, "function_projection")
        before = observe(fixture.business, fixture.layout)
        order, budget = handle_keys(host)
        result = invoke_host(host, order, budget, "acceptance-fast-001")
        check(result.get("status") == "COMMITTED", "fast_commit")
        check(result.get("children") == [d.RESERVE], "fast_child_dispatch")
        after = observe(fixture.business, fixture.layout)
        check(before.orders[0][3:6] == ("PENDING", 99_999, 1), "fast_before_order")
        check(before.budgets[0][4:6] == (0, 1), "fast_before_budget")
        check(len(after.ledger) == 1 and after.ledger[0][-1] == "COMMITTED", "fast_ledger")
        check(len(after.outbox) == 1 and after.outbox[0][-1] == "PENDING", "fast_intent")
        check(after.orders[0][3:6] == ("APPROVED", 99_999, 2), "fast_order")
        check(after.budgets[0][4:6] == (99_999, 2), "fast_budget")
        handler_reads = host.provider.fetch_calls
        writes: list[int] = []

        def record_write(_write: WriteStatement) -> None:
            writes.append(1)

        host.raw_provider.write_observer = record_write
        replay = invoke_host(host, order, budget, "acceptance-fast-001")
        check(replay.get("deduplicated") is True, "fast_replay")
        check(host.provider.fetch_calls == handler_reads, "fast_replay_no_handler_read")
        check(not writes, "fast_replay_no_handler_write")
        reconciled = record_reply(host, "acceptance-fast-001")
        check(reconciled.get("status") == "COMMITTED", "fast_reconcile")
        check(observe(fixture.business, fixture.layout) == after, "fast_replay_observer")
    finally:
        host.close()


def _wait_resume(root: Path) -> None:
    fixture = make_fixture(root, "wait-resume", amount=120_000, layout="standard")
    host = make_requester(fixture)
    try:
        before = observe(fixture.business, fixture.layout)
        order, budget = handle_keys(host)
        pending = invoke_host(host, order, budget, "acceptance-wait-001")
        check(pending.get("status") == "AWAITING_APPROVAL", "wait_status")
        execution_id = cast(str, pending["execution_id"])
        waiting = observe(fixture.business, fixture.layout)
        check(
            waiting.orders == before.orders and waiting.budgets == before.budgets,
            "wait_no_business_write",
        )
        check(not waiting.outbox and not waiting.decisions, "wait_no_intent_or_decision")
        check(
            len(waiting.ledger) == 1 and waiting.ledger[0][-1] == "AWAITING_APPROVAL", "wait_ledger"
        )
        with closing(
            sqlite3.connect(fixture.business, timeout=0.2, isolation_level=None)
        ) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.rollback()

        approve_execution(fixture, host.resume_provider, execution_id)
        decided = observe(fixture.business, fixture.layout)
        check(
            decided.orders == before.orders and decided.budgets == before.budgets,
            "decision_no_business_write",
        )
        check(
            len(decided.decisions) == 1 and decided.decisions[0][2] == "APPROVE",
            "decision_recorded",
        )
        check(not decided.outbox, "decision_no_outbox")
        host.close()
        host = None  # type: ignore[assignment]

        reopened = make_requester(fixture, default_next=True)
        try:
            resumed = reply_body(
                reopened.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}),
                "resume_exact_pin",
            )
            check(resumed.get("status") == "COMMITTED", "resume_commit")
            after = observe(fixture.business, fixture.layout)
            check(after.orders[0][3:6] == ("APPROVED", 120_000, 2), "resume_order")
            check(after.budgets[0][4:6] == (120_000, 2), "resume_budget")
            check(len(after.outbox) == 1 and after.outbox[0][-1] == "PENDING", "resume_intent")
            check(
                len(after.resume_outcomes) == 1 and after.resume_outcomes[0][-1] == "COMMITTED",
                "resume_outcome",
            )
            check(
                record_reply(reopened, "acceptance-wait-001").get("status") == "COMMITTED",
                "resume_reconcile",
            )
            check(len(after.decisions) == 1, "resume_one_decision")
        finally:
            reopened.close()
    finally:
        _close(host)


def _field_remap(root: Path) -> None:
    fixture = make_fixture(root, "field-remap", amount=99_999, layout="field_remap")
    host = make_requester(fixture)
    try:
        before = observe(fixture.business, fixture.layout)
        order, budget = handle_keys(host)
        result = invoke_host(host, order, budget, "acceptance-remap-001")
        check(result.get("status") == "COMMITTED", "remap_fast_commit")
        check(result.get("children") == [d.RESERVE], "remap_child_dispatch")
        after = observe(fixture.business, fixture.layout)
        check(after.orders[0][3:6] == ("APPROVED", 99_999, 2), "remap_order")
        check(after.budgets[0][4:6] == (99_999, 2), "remap_budget")
        check(len(after.outbox) == 1 and after.outbox[0][-1] == "PENDING", "remap_intent")
        check(before.orders[0][3:6] == ("PENDING", 99_999, 1), "remap_before")
    finally:
        host.close()


def _main_run(root: Path) -> tuple[str, ...]:
    _fast_path(root)
    _wait_resume(root)
    _field_remap(root)
    authority_vectors(root)
    guard_vectors(root)
    pin_vectors(root)
    resume_gate_vectors(root)
    material_reapproval(root)
    lost_ack_vectors(root)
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
