"""Pending work resumes in a new OS process under the other candidate default.

Each direction seeds and invokes waiting work in child processes of the
creating candidate's installation, flips the default, then approves and
resumes in a fresh child process of the opposite installation. The parent
records every child PID, asserts they differ from each other and from the
parent, and judges rows through the independent read-only observer. A
further child of the creating installation replays the committed resume
and must observe the settled state byte-identically.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from durable_workflows_observers import proc_observe
from pending_default_support import record_case, write_report
from pending_restart_support import (
    PINNED_REVISION,
    CandidatePair,
    Provisioned,
    pair_facts,
    run_child,
    sealed_revision,
)

pytestmark = pytest.mark.usefixtures("provisioned_pair")

PENDING_ORDER = ("PENDING_APPROVAL", None, 120_000, 1)
PENDING_BUDGET = (100_000, 0, None, None, None, None, None, 1)
COMMITTED_ORDER = ("APPROVED", 120_000, 120_000, 2)
COMMITTED_BUDGET = (100_000, 120_000, 80_000, "BL-1", 2, 200_000, 120_000, 2)
COMMITTED_LIMIT = ("B-1", 200_000, 2)


@pytest.fixture(autouse=True, scope="session")
def _write_restart_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_PENDING_DEFAULT_REPORT")
    if report_path:
        write_report(report_path)


@pytest.fixture
def work_root(tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "pending-restart"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _body(event: object) -> dict[str, object]:
    mapping = cast(dict[str, object], event)
    return cast(dict[str, object], mapping.get("body") or {})


def _run_direction(
    provisioned: Provisioned,
    work: Path,
    work_name: str,
    create_name: str,
    resume_name: str,
    request_key: str,
) -> None:
    create_pair: CandidatePair = provisioned.pairs[create_name]
    resume_pair: CandidatePair = provisioned.pairs[resume_name]
    case_work = work / work_name
    case_work.mkdir(parents=True)
    parent_pid = os.getpid()
    pids: dict[str, int] = {}

    seed_pid, seed = run_child(
        create_pair,
        "seed_issue",
        case_work,
        {
            "settlement": 120_000,
            "ceiling": 200_000,
            "operation_ref": f"op-{request_key}",
        },
    )
    pids["seed_issue"] = seed_pid
    locator = str(seed["locator"])

    invoke_pid, invoked = run_child(
        create_pair,
        "invoke",
        case_work,
        {"request_key": request_key, "reason": "budget confirmed"},
        locator=locator,
    )
    pids["invoke"] = invoke_pid
    invoke_body = _body(invoked)
    assert invoke_body["status"] == "AWAITING_APPROVAL", invoked
    execution_id = str(invoke_body["execution_id"])
    assert execution_id

    pending = proc_observe(case_work, "field")
    assert pending["order"] == PENDING_ORDER
    assert pending["budget"] == PENDING_BUDGET
    assert pending["limit"] == COMMITTED_LIMIT  # ceiling writer already bumped it to rev 2
    assert pending["outbox_tables"] == []
    ledger = cast(list[tuple[object, ...]], pending["ledger"])
    sealed = sealed_revision(case_work)
    assert len(ledger) == 1 and ledger[0][4] == "AWAITING_APPROVAL"
    assert sealed == create_pair.revision
    closure_root = cast(dict[str, str], pending["closure_roots"]).get(request_key)

    resume_pid, resumed = run_child(
        resume_pair, "decide_resume", case_work, {}, execution_id=execution_id
    )
    pids["decide_resume"] = resume_pid
    events = cast(list[dict[str, object]], resumed.get("events") or [])
    resume_event = next(e for e in events if "resume" in e)
    assert _body(resume_event["resume"]) == {
        "execution_id": execution_id,
        "status": "COMMITTED",
    }, resumed

    committed = proc_observe(case_work, "field")
    assert committed["order"] == COMMITTED_ORDER
    assert committed["budget"] == COMMITTED_BUDGET
    assert committed["limit"] == COMMITTED_LIMIT
    ledger = cast(list[tuple[object, ...]], committed["ledger"])
    assert len(ledger) == 1 and ledger[0][3] == request_key and ledger[0][4] == "COMMITTED"

    replay_pid, replayed = run_child(
        create_pair,
        "decide_resume",
        case_work,
        {"decision": "none"},
        execution_id=execution_id,
    )
    pids["resume_replay"] = replay_pid
    replay_events = cast(list[dict[str, object]], replayed.get("events") or [])
    replay_event = next(e for e in replay_events if "resume" in e)
    assert _body(replay_event["resume"]) == {
        "execution_id": execution_id,
        "status": "COMMITTED",
    }, replayed
    assert proc_observe(case_work, "field") == committed

    all_pids = [parent_pid, *pids.values()]
    assert len(set(all_pids)) == len(all_pids), pids
    record_case(
        f"process_restart.{create_name}_to_{resume_name}",
        "procurement_finance",
        "field",
        verdict="PASS",
        pinned_revision=PINNED_REVISION,
        parent_pid=parent_pid,
        child_pids=pids,
        default_at_create=create_name,
        default_at_resume=resume_name,
        sealed_revision=sealed,
        execution_id=execution_id,
        handler_calls_delta=1,
        handler_reruns_on_replay=0,
        ledger_rows=1,
        create_candidate=pair_facts(create_pair),
        resume_candidate=pair_facts(resume_pair),
        build_digests=list(provisioned.build_digests),
        wheel_digest=provisioned.wheel_digest,
        closure_root_digest=closure_root,
    )


def test_process_restart_baseline_pending_resumes_under_extended(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    _run_direction(
        provisioned_pair,
        work_root,
        "baseline-to-extended",
        "baseline",
        "extended",
        "restart-b1-pending-1",
    )


def test_process_restart_extended_pending_resumes_under_baseline(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    _run_direction(
        provisioned_pair,
        work_root,
        "extended-to-baseline",
        "extended",
        "baseline",
        "restart-b2-pending-1",
    )


__all__: list[str] = []
