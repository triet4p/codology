"""Commit-outcome recovery on the installed candidate pair (FIELD remap).

Every phase runs in a fresh child process of an installed candidate
environment; the parent judges only through independent read-only
observers over the real files. Faults are injected at named barriers
inside the child (a commit fault that exits before commit, a lost
commit acknowledgement after a real commit, and a park/release race
barrier); no sleep decides an outcome.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
from durable_workflows_observers import proc_observe, proc_record
from pending_restart_support import (
    PINNED_REVISION,
    CandidatePair,
    Provisioned,
    finish_child,
    pair_facts,
    run_child,
    sealed_revision,
    spawn_child,
)

pytestmark = pytest.mark.usefixtures("provisioned_pair")

RESOLVER_B_HOST = "budget-resolver-b"
ISSUER_B_HOST = "budget-issuer-b"
NAMESPACE = "durable-budget-namespace"

SEED_ORDER = ("PENDING_APPROVAL", None, 40_000, 1)
SEED_BUDGET = (100_000, 0, None, None, None, None, None, 1)
SEED_LIMIT = ("B-1", 100_000, 1)
FAST_ORDER = ("APPROVED", 40_000, 40_000, 2)
FAST_BUDGET = (100_000, 40_000, 60_000, "BL-1", 1, 100_000, 40_000, 2)
APPROVAL_PENDING_ORDER = ("PENDING_APPROVAL", None, 120_000, 1)
APPROVAL_PENDING_BUDGET = (100_000, 0, None, None, None, None, None, 1)
APPROVAL_LIMIT = ("B-1", 200_000, 2)
APPROVAL_ORDER = ("APPROVED", 120_000, 120_000, 2)
APPROVAL_BUDGET = (100_000, 120_000, 80_000, "BL-1", 2, 200_000, 120_000, 2)

_CASES: list[dict[str, object]] = []


def _record(claim_id: str, **extra: object) -> None:
    _CASES.append({"claim_id": claim_id, "verdict": "PASS", **extra})


@pytest.fixture(autouse=True, scope="session")
def _write_recovery_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_COMMIT_OUTCOME_REPORT")
    if report_path:
        payload = {
            "pinned_revision": PINNED_REVISION,
            "domain": "procurement_finance",
            "layout": "field",
            "claims": _CASES,
        }
        Path(report_path).write_text(
            json.dumps(payload, sort_keys=True, indent=1) + "\n", encoding="utf-8"
        )


@pytest.fixture
def work_root(tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "commit-outcome"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _ro_connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.execute("PRAGMA query_only = ON")
    return connection


def _snapshot(work: Path) -> dict[str, object]:
    """Independent observer state: business rows, ledger, decisions, hashes."""
    observed = proc_observe(work, "field")
    with closing(_ro_connect(work / "business.sqlite3")) as connection:
        payloads = connection.execute(
            "SELECT request_key, payload FROM ledger_entry ORDER BY request_key"
        ).fetchall()
        decisions = connection.execute(
            "SELECT execution_id, decision, principal, approval FROM approval_decisions "
            "ORDER BY execution_id"
        ).fetchall()
    digest = hashlib.sha256()
    executions: dict[str, object] = {}
    for request_key, payload in payloads:
        digest.update(str(request_key).encode())
        digest.update(str(payload).encode())
        document = cast(dict[str, object], json.loads(str(payload) or "{}"))
        result = cast(dict[str, object], document.get("result") or {})
        executions[str(request_key)] = document.get("execution_id") or result.get("execution_id")
    observed["ledger_payload_sha256"] = digest.hexdigest()
    observed["ledger_executions"] = executions
    observed["approval_decisions"] = [
        (row[0], row[1], cast(dict[str, object], json.loads(str(row[2])))["identity"])
        for row in decisions
    ]
    return observed


def _ledger_keys(snapshot: dict[str, object]) -> list[tuple[object, ...]]:
    return cast(list[tuple[object, ...]], snapshot["ledger"])


def _enrollment(work: Path) -> list[tuple[object, ...]]:
    with closing(_ro_connect(work / "resolver-trust.sqlite3")) as connection:
        cursor = connection.execute("SELECT * FROM host_enrollment ORDER BY host_id, role")
        columns = [d[0] for d in cursor.description]
        rows = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
    keep = ("host_id", "role", "namespace", "audience")
    return [tuple(row.get(name) for name in keep) for row in rows]


def _seed(pair: CandidatePair, work: Path, options: dict[str, object]) -> tuple[int, str]:
    pid, seeded = run_child(pair, "seed_issue", work, options)
    assert seeded["status"] == "ISSUED", seeded
    return pid, str(seeded["locator"])


def _body(event: object) -> dict[str, object]:
    mapping = cast(dict[str, object], event)
    return cast(dict[str, object], mapping.get("body") or {})


def _resume_event(report: dict[str, object]) -> dict[str, object]:
    events = cast(list[dict[str, object]], report.get("events") or [])
    return next(e for e in events if "resume" in e)


def _wait_ready(directory: Path, slot: str) -> dict[str, object]:
    marker = directory / f"ready-{slot}.json"
    deadline = time.monotonic() + 120.0
    while not marker.is_file():
        assert time.monotonic() < deadline, f"race barrier not reached for slot {slot}"
        time.sleep(0.01)
    payload = cast(dict[str, object], json.loads(marker.read_text(encoding="utf-8")))
    assert payload["barrier"] == "race_release" and payload["slot"] == slot, payload
    assert isinstance(payload["pid"], int) and payload["pid"] != os.getpid(), payload
    return payload


def test_cross_host_approval_field_after_cutover(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    extended = provisioned_pair.pairs["extended"]
    work = work_root / "cross-host"
    work.mkdir(parents=True)
    pids: dict[str, int] = {}

    pids["seed_issue"], locator = _seed(
        baseline,
        work,
        {
            "settlement": 120_000,
            "ceiling": 200_000,
            "operation_ref": "op-cross-host-field",
            "resolver": "b",
        },
    )
    record = proc_record(work, locator, RESOLVER_B_HOST)
    assert record["audience"] == RESOLVER_B_HOST, record
    assert record["issuer"] == ISSUER_B_HOST, record
    assert record["namespace"] == NAMESPACE, record
    assert record["key"] == "B-1", record

    pids["invoke"], invoked = run_child(
        baseline,
        "invoke",
        work,
        {"resolver": "b", "request_key": "cross-host-1", "reason": "budget confirmed"},
        locator=locator,
    )
    assert invoked["status"] == "AWAITING_APPROVAL", invoked
    execution_id = str(invoked["execution_id"])
    assert execution_id

    pending = _snapshot(work)
    assert pending["order"] == APPROVAL_PENDING_ORDER, pending
    assert pending["budget"] == APPROVAL_PENDING_BUDGET, pending
    assert pending["limit"] == APPROVAL_LIMIT, pending
    assert len(_ledger_keys(pending)) == 1 and _ledger_keys(pending)[0][4] == "AWAITING_APPROVAL"
    sealed = sealed_revision(work)
    assert sealed == baseline.revision, sealed
    closure_root = cast(dict[str, str], pending["closure_roots"])["cross-host-1"]
    assert closure_root == baseline.wheel_digest, closure_root
    enrollment_pending = _enrollment(work)
    assert (RESOLVER_B_HOST, "resolver", NAMESPACE, RESOLVER_B_HOST) in enrollment_pending
    assert (ISSUER_B_HOST, "issuer", NAMESPACE, RESOLVER_B_HOST) in enrollment_pending

    pids["revoked_decide"], revoked = run_child(
        extended,
        "decide_resume",
        work,
        {"resolver": "b", "revoke_approver_first": True, "stop_after_revoked_decide": True},
        execution_id=execution_id,
    )
    revoked_events = cast(list[dict[str, object]], revoked.get("events") or [])
    assert revoked_events[0]["revoked_approver_decide"]["decide_error"] is True, revoked  # type: ignore[index]
    assert _snapshot(work) == pending

    pids["decide_resume"], resumed = run_child(
        extended,
        "decide_resume",
        work,
        {"resolver": "b", "decision": "approve"},
        execution_id=execution_id,
    )
    assert _body(_resume_event(resumed)["resume"]) == {
        "execution_id": execution_id,
        "status": "COMMITTED",
    }, resumed

    committed = _snapshot(work)
    assert committed["order"] == APPROVAL_ORDER, committed
    assert committed["budget"] == APPROVAL_BUDGET, committed
    assert committed["limit"] == APPROVAL_LIMIT, committed
    ledger = _ledger_keys(committed)
    assert len(ledger) == 1 and ledger[0][3] == "cross-host-1" and ledger[0][4] == "COMMITTED"
    assert committed["approval_decisions"] == [(execution_id, "APPROVE", "finance-approver")], (
        committed
    )
    enrollment = _enrollment(work)
    assert (RESOLVER_B_HOST, "resolver", NAMESPACE, RESOLVER_B_HOST) in enrollment

    pids["replay"], replayed = run_child(
        baseline,
        "decide_resume",
        work,
        {"decision": "none"},
        execution_id=execution_id,
    )
    assert _body(_resume_event(replayed)["resume"]) == {
        "execution_id": execution_id,
        "status": "COMMITTED",
    }, replayed
    assert _snapshot(work) == committed

    all_pids = [os.getpid(), *pids.values()]
    assert len(set(all_pids)) == len(all_pids), pids
    _record(
        "cross_host_approval_field",
        child_pids=pids,
        locator_record=record,
        enrollment=enrollment,
        sealed_revision=sealed,
        closure_root_digest=closure_root,
        execution_id=execution_id,
        revoked_decide_error=True,
        pending_preserved_after_revoke=True,
        ledger_rows=1,
        handler_delta_inferred=1,
        handler_reruns_on_replay=0,
        create_candidate=pair_facts(baseline),
        resume_candidate=pair_facts(extended),
        build_digests=list(provisioned_pair.build_digests),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def _crash_case(
    pair: CandidatePair, work: Path, label: str, seed_options: dict[str, object], key: str
) -> dict[str, object]:
    _seed_pid, locator = _seed(pair, work, seed_options)
    before = _snapshot(work)
    process = spawn_child(
        pair,
        "invoke",
        work,
        {"request_key": key, "reason": "budget confirmed", "commit_fault": "crash_before_commit"},
        locator=locator,
    )
    pid = process.pid
    _stdout, stderr = process.communicate(timeout=120)
    assert process.returncode == 86, (process.returncode, stderr[-2000:])
    marker = cast(
        dict[str, object],
        json.loads((work / "fault-barrier.json").read_text(encoding="utf-8")),
    )
    assert marker["barrier"] == "crash_before_commit" and marker["mode"] == "crash_before_commit"
    assert isinstance(marker["pid"], int) and marker["pid"] != os.getpid()
    after = _snapshot(work)
    assert after == before, (label, before, after)
    assert all(row[3] != key for row in _ledger_keys(after))
    return {"label": label, "pid": pid, "request_key": key, "exit_code": 86, "marker": marker}


def test_crash_before_commit_leaves_no_partial_state(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    fast_work = work_root / "crash-fast"
    fast_work.mkdir(parents=True)
    fast = _crash_case(
        baseline,
        fast_work,
        "fast",
        {"settlement": 40_000, "operation_ref": "op-crash-fast"},
        "crash-fast-1",
    )
    approval_work = work_root / "crash-approval"
    approval_work.mkdir(parents=True)
    approval = _crash_case(
        baseline,
        approval_work,
        "approval",
        {"settlement": 120_000, "ceiling": 200_000, "operation_ref": "op-crash-approval"},
        "crash-approval-1",
    )
    _record(
        "crash_before_commit",
        barrier="crash_before_commit",
        variants=[fast, approval],
        ledger_rows=0,
        candidate=pair_facts(baseline),
        build_digests=list(provisioned_pair.build_digests),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_lost_ack_after_commit_reconciles_to_stored_committed(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    work = work_root / "lost-ack"
    work.mkdir(parents=True)
    seed_pid, locator = _seed(
        baseline, work, {"settlement": 40_000, "operation_ref": "op-lost-ack"}
    )
    invoke_pid, invoked = run_child(
        baseline,
        "invoke",
        work,
        {
            "request_key": "lost-ack-1",
            "reason": "budget confirmed",
            "commit_fault": "lost_ack_after_commit",
        },
        locator=locator,
    )
    assert invoked["status"] == "UNKNOWN", invoked
    assert invoked["execution_id"] is None, invoked

    committed = _snapshot(work)
    assert committed["order"] == FAST_ORDER, committed
    assert committed["budget"] == FAST_BUDGET, committed
    assert committed["limit"] == SEED_LIMIT, committed
    ledger = _ledger_keys(committed)
    assert len(ledger) == 1 and ledger[0][3] == "lost-ack-1" and ledger[0][4] == "COMMITTED"
    stored_execution = cast(dict[str, object], committed["ledger_executions"])["lost-ack-1"]
    assert stored_execution

    reconcile_pid, reconciled = run_child(
        baseline, "reconcile", work, {"request_key": "lost-ack-1"}
    )
    assert reconciled["status"] == "COMMITTED", reconciled
    assert reconciled["execution_id"] == stored_execution, reconciled
    assert reconciled["record_grant_present"] is True, reconciled
    assert _snapshot(work) == committed

    _record(
        "lost_ack_after_commit",
        barrier="lost_ack_after_commit",
        child_pids={"seed_issue": seed_pid, "invoke": invoke_pid, "reconcile": reconcile_pid},
        caller_status="UNKNOWN",
        stored_execution_id=stored_execution,
        reconciled_status=reconciled["status"],
        ledger_rows=1,
        handler_delta_inferred=1,
        handler_reruns_on_reconcile=0,
        candidate=pair_facts(baseline),
        build_digests=list(provisioned_pair.build_digests),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_restart_replay_does_not_rerun_handler(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    extended = provisioned_pair.pairs["extended"]
    work = work_root / "restart-replay"
    work.mkdir(parents=True)
    _seed_pid, locator = _seed(
        baseline, work, {"settlement": 40_000, "operation_ref": "op-restart-replay"}
    )
    _invoke_pid, invoked = run_child(
        baseline,
        "invoke",
        work,
        {"request_key": "restart-replay-1", "reason": "budget confirmed"},
        locator=locator,
    )
    assert invoked["status"] == "COMMITTED", invoked
    execution_id = str(invoked["execution_id"])
    committed = _snapshot(work)
    assert committed["order"] == FAST_ORDER and committed["budget"] == FAST_BUDGET

    reconcile_pid, reconciled = run_child(
        extended, "reconcile", work, {"request_key": "restart-replay-1"}
    )
    assert reconciled["status"] == "COMMITTED" and reconciled["execution_id"] == execution_id
    assert _snapshot(work) == committed

    replay_pid, replayed = run_child(
        baseline, "reconcile", work, {"request_key": "restart-replay-1"}
    )
    assert replayed["status"] == "COMMITTED" and replayed["execution_id"] == execution_id
    assert _snapshot(work) == committed
    _record(
        "restart_replay",
        child_pids={"reconcile_extended": reconcile_pid, "reconcile_baseline": replay_pid},
        execution_id=execution_id,
        ledger_rows=1,
        handler_delta_inferred=1,
        handler_reruns_on_replay=0,
        create_candidate=pair_facts(baseline),
        replay_candidate=pair_facts(extended),
        build_digests=list(provisioned_pair.build_digests),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_wrong_pin_scope_and_unknown_without_ledger_are_not_guessed(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    observations: dict[str, object] = {}

    for label, pin_mode in (("wrong_pin", "wrong"), ("missing_pin", "missing")):
        work = work_root / label
        work.mkdir(parents=True)
        _seed_pid, locator = _seed(
            baseline, work, {"settlement": 40_000, "operation_ref": f"op-{label}"}
        )
        before = _snapshot(work)
        assert before["order"] == SEED_ORDER and before["budget"] == SEED_BUDGET
        _pid, refused = run_child(
            baseline,
            "invoke",
            work,
            {"pin": pin_mode, "request_key": f"{label}-1", "reason": "budget confirmed"},
            locator=locator,
        )
        assert refused["is_error"] is True, refused
        assert _snapshot(work) == before
        observations[label] = {"is_error": refused["is_error"], "status": refused["status"]}

    unknown_work = work_root / "unknown-no-ledger"
    unknown_work.mkdir(parents=True)
    _seed(baseline, unknown_work, {"settlement": 40_000, "operation_ref": "op-unknown"})
    before_unknown = _snapshot(unknown_work)
    _pid, unknown = run_child(
        baseline, "reconcile", unknown_work, {"request_key": "never-committed-1"}
    )
    assert unknown["status"] == "UNKNOWN" and unknown["execution_id"] is None, unknown
    assert _snapshot(unknown_work) == before_unknown
    assert _ledger_keys(before_unknown) == []
    observations["unknown_without_ledger"] = "UNKNOWN"

    committed_work = work_root / "scope-probes"
    committed_work.mkdir(parents=True)
    _seed_pid, locator = _seed(
        baseline, committed_work, {"settlement": 40_000, "operation_ref": "op-scope-probes"}
    )
    _pid, invoked = run_child(
        baseline,
        "invoke",
        committed_work,
        {"request_key": "scope-probe-1", "reason": "budget confirmed"},
        locator=locator,
    )
    assert invoked["status"] == "COMMITTED", invoked
    execution_id = str(invoked["execution_id"])
    committed = _snapshot(committed_work)

    _pid, wrong_scope = run_child(
        baseline,
        "reconcile",
        committed_work,
        {"request_key": "scope-probe-1", "principal_tenant": "tenant-b"},
    )
    assert wrong_scope["status"] == "UNKNOWN" and wrong_scope["execution_id"] is None, wrong_scope
    assert _snapshot(committed_work) == committed
    observations["wrong_scope_reconcile"] = "UNKNOWN"

    _pid, control = run_child(
        baseline, "reconcile", committed_work, {"request_key": "scope-probe-1"}
    )
    assert control["status"] == "COMMITTED" and control["execution_id"] == execution_id, control
    observations["correct_scope_reconcile"] = "COMMITTED"

    _pid, changed = run_child(
        baseline,
        "invoke",
        committed_work,
        {"request_key": "scope-probe-1", "reason": "a different reason"},
        locator=locator,
    )
    assert changed["is_error"] is True or changed["status"] == "DENIED", changed
    assert _snapshot(committed_work) == committed
    observations["changed_intent_same_key"] = {
        "status": changed["status"],
        "is_error": changed["is_error"],
    }

    _pid, no_grant = run_child(
        baseline,
        "reconcile",
        committed_work,
        {"request_key": "scope-probe-1", "revoke_record_first": True},
    )
    assert no_grant["status"] == "DENIED" and no_grant["record_grant_present"] is False, no_grant
    assert _snapshot(committed_work) == committed
    observations["revoked_record_grant_reconcile"] = "DENIED"

    _record(
        "wrong_pin_scope_unknown",
        observations=observations,
        execution_id=execution_id,
        ledger_rows_committed_world=1,
        candidate=pair_facts(baseline),
        build_digests=list(provisioned_pair.build_digests),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_parallel_same_key_single_decision(provisioned_pair: Provisioned, work_root: Path) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    extended = provisioned_pair.pairs["extended"]
    work = work_root / "parallel"
    work.mkdir(parents=True)
    _seed_pid, locator = _seed(
        baseline, work, {"settlement": 40_000, "operation_ref": "op-parallel"}
    )
    race_dir = work / "race-barrier"
    first = spawn_child(
        baseline,
        "invoke",
        work,
        {
            "request_key": "parallel-1",
            "reason": "budget confirmed",
            "race_slot": "one",
            "race_dir": str(race_dir),
        },
        locator=locator,
    )
    second = spawn_child(
        extended,
        "invoke",
        work,
        {
            "request_key": "parallel-1",
            "reason": "budget confirmed",
            "race_slot": "two",
            "race_dir": str(race_dir),
        },
        locator=locator,
    )
    ready_one = _wait_ready(race_dir, "one")
    ready_two = _wait_ready(race_dir, "two")
    (race_dir / "release.json").write_text("{}\n", encoding="utf-8")
    pid_one, report_one = finish_child(first, "invoke")
    pid_two, report_two = finish_child(second, "invoke")
    statuses = [report_one["status"], report_two["status"]]
    assert statuses.count("COMMITTED") >= 1, (report_one, report_two)

    committed = _snapshot(work)
    assert committed["order"] == FAST_ORDER, committed
    assert committed["budget"] == FAST_BUDGET, committed
    ledger = [row for row in _ledger_keys(committed) if row[3] == "parallel-1"]
    assert len(ledger) == 1 and ledger[0][4] == "COMMITTED", committed
    stored_execution = cast(dict[str, object], committed["ledger_executions"])["parallel-1"]

    _pid, reconciled = run_child(baseline, "reconcile", work, {"request_key": "parallel-1"})
    assert reconciled["status"] == "COMMITTED" and reconciled["execution_id"] == stored_execution
    assert _snapshot(work) == committed

    _pid, changed = run_child(
        baseline,
        "invoke",
        work,
        {"request_key": "parallel-1", "reason": "a different reason"},
        locator=locator,
    )
    assert changed["is_error"] is True or changed["status"] == "DENIED", changed
    assert _snapshot(work) == committed

    _record(
        "parallel_same_key",
        barrier="race_release",
        ready_markers=[ready_one, ready_two],
        child_pids={"one": pid_one, "two": pid_two},
        child_statuses=statuses,
        stored_execution_id=stored_execution,
        changed_intent_status=changed["status"],
        ledger_rows=1,
        handler_delta_inferred=1,
        first_candidate=pair_facts(baseline),
        second_candidate=pair_facts(extended),
        build_digests=list(provisioned_pair.build_digests),
        wheel_digest=provisioned_pair.wheel_digest,
    )
