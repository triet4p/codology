"""Automation-job evidence runner for S37-T05 (contract m4-consumer/1.0.0 §12 T05).

The job under test is ``automation_job.AutomationJob`` — a scheduled
consumer that talks only through the narrow transport in
``host_automation_evidence_support``. This runner plays the trusted host
parent (real AuthorityStore, HostLogin, SessionRegistry, governed
toolsets, durable Budget locator seam) and drives the unchanged job
build through:

- the pending journey (amount 120000): run 1 loses the invoke reply
  (``UNKNOWN``), run 2 in a fresh session recovers the execution by
  reconciling the original request key without invoking, the real
  approver decides, a run that only reconciles "crashes" before resume,
  the next run resumes to ``COMMITTED``, and a scheduler refire
  reconciles to the same terminal without invoking again;
- engine replay of the same key + intent while pending, and refusal of
  the same key with a changed intent;
- the fast journey (amount 99999) committing at once with the same build;
- a reject journey ending in the terminal deny read;
- fail-closed journeys: invoke grant revoked between decide and resume,
  record grant revoked before a run, read grant revoked before a run,
  and a wrong durable pin — each leaving the observer untouched;
- cross-requester record/resume refusal (N-15) and a coordinator-binding
  presentation.

Every case prints one JSON line; exit code is non-zero on any failure.
Deployment lives under .tmp/ and is removed at teardown. Passwords are
runtime values kept in memory only. The independent observer is a
read-only SQLite connection outside the engine.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import shutil
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from automation_job import AutomationJob, HostRefused, JobConfig
from host_app_evidence_support import (
    approval_attempt_as_app,
    approver_decide,
    body_of,
    refused,
)
from host_automation_evidence_support import (
    issue_locator,
    make_job,
    open_job_transport,
)
from host_surface_evidence_support import (
    OPERATOR,
    SCOPE,
    TENANT,
    make_fixture,
    make_requester_host,
    provision_subjects,
)
from host_surface_scenarios_main import budget_row, po_row

from codology.host.approval import DECIDE_TOOL_NAME, PENDING_TOOL_NAME
from codology.host.authority.session import SessionRefused
from codology.host.authority.store import AuthorityStore
from codology.host.records import RECORD_TOOL_NAME
from codology.host.rpc import HostToolCall
from codology.host.workflow import RESUME_TOOL_NAME
from examples.conditional_approval import declarations as d
from examples.conditional_approval.host_acceptance_observer import observe

ROOT = Path(".tmp") / "s37-m4" / "t05-automation"
RESULTS: list[tuple[str, bool, str]] = []
JOB_DIGESTS: list[str] = []
JOB_KEY = "tenant-a:automation-reconciler:approve:PO-1:t05-job"
REASON = "automation approval requested"


def case(case_id: str, ok: bool, detail: str) -> None:
    RESULTS.append((case_id, ok, detail))
    print(json.dumps({"case": case_id, "ok": ok, "detail": detail}, ensure_ascii=False))


def job_digest() -> str:
    source = (Path(__file__).resolve().parent / "automation_job.py").read_bytes()
    return hashlib.sha256(source).hexdigest()


def fresh_fixture(name: str, *, amount: int, passwords: dict[str, str]) -> object:
    fixture = make_fixture(ROOT / "cases", name, amount=amount, layout="standard")
    provision_subjects(fixture, passwords)
    return fixture


def revoke(fixture: object, subject: str, operation: str, definition: str, action: str) -> None:
    AuthorityStore(fixture.authority_path).revoke_permission(  # type: ignore[attr-defined]
        subject, TENANT, operation, definition, action, SCOPE, actor=OPERATOR
    )


def obs(fixture: object) -> object:
    return observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]


def business_pending(state: object) -> bool:
    return (
        tuple(po_row(state)[3:6]) == ("PENDING", 120_000, 1)  # type: ignore[arg-type]
        and tuple(budget_row(state)[4:6]) == (0, 1)  # type: ignore[arg-type]
    )


def scenario_main_journey(passwords: dict[str, str]) -> None:
    JOB_DIGESTS.append(job_digest())
    fixture = fresh_fixture("main-120k", amount=120_000, passwords=passwords)

    # --- run 1: invoke reply lost after dispatch -> UNKNOWN, no retry ---
    bundle1, transport1 = open_job_transport(fixture, passwords, suffix="-r1", dropping=True)
    execution_id = ""
    try:
        names = set(transport1.tool_names())
        expected = {
            "host_read_query",
            "host_read_resolve",
            "host_business_invoke",
            "host_business_resume",
            "host_function_call",
            "host_business_record",
        }
        case(
            "S0-discover-job-surface",
            names == expected and PENDING_TOOL_NAME not in names and DECIDE_TOOL_NAME not in names,
            f"job surface={sorted(names)}",
        )
        job1 = make_job(transport1, issue_locator(transport1, "s37t05-j02-issue"), JOB_KEY)
        views = job1.list_orders()
        view_dicts = [v.as_dict() for v in views]
        case(
            "J1-list-allowlist-view",
            view_dicts
            == [{"id": "PO-1", "status": "PENDING", "amount": 120_000, "definition": d.ORDER}]
            and all(token not in json.dumps(view_dicts) for token in ("ceiling", "reserved")),
            f"views={view_dicts}",
        )
        run1 = job1.run_once()
        state1 = obs(fixture)
        execution_id = state1.ledger[0][4] if state1.ledger else ""  # type: ignore[attr-defined]
        case(
            "J2-run1-ack-lost-unknown",
            run1.status == "UNKNOWN"
            and run1.invoked
            and run1.outcome_unknown
            and run1.execution_id is None
            and transport1.invoke_calls == 1,
            f"run={job1.describe(run1)} invoke_calls={transport1.invoke_calls}",
        )
        case(
            "J2-observer-pending-after-lost-ack",
            business_pending(state1)
            and len(state1.ledger) == 1  # type: ignore[attr-defined]
            and state1.ledger[0][-1] == "AWAITING_APPROVAL"  # type: ignore[attr-defined]
            and state1.ledger[0][3] == JOB_KEY  # type: ignore[attr-defined]
            and not state1.outbox  # type: ignore[attr-defined]
            and not state1.decisions,  # type: ignore[attr-defined]
            f"ledger={state1.ledger} outbox={len(state1.outbox)}",  # type: ignore[attr-defined]
        )
        locator = job1.config.budget_locator
    finally:
        bundle1.close()

    # --- run 2 (fresh session, job state lost): reconcile recovers it ---
    bundle2, transport2 = open_job_transport(fixture, passwords, suffix="-r2")
    try:
        job2 = make_job(transport2, locator, JOB_KEY)
        run2 = job2.run_once()
        state2 = obs(fixture)
        case(
            "J3-run2-reconcile-first-no-invoke",
            run2.status == "AWAITING_APPROVAL"
            and run2.execution_id == execution_id
            and bool(execution_id)
            and not run2.invoked
            and transport2.invoke_calls == 0
            and len(state2.ledger) == 1,  # type: ignore[attr-defined]
            f"run={job2.describe(run2)} invoke_calls={transport2.invoke_calls}",
        )

        # --- N-07 (job side): the job session cannot pending/decide ---
        pend_attempt, decide_attempt = approval_attempt_as_app(bundle2, execution_id, "x")
        case(
            "J4-job-cannot-pending-or-decide",
            refused(pend_attempt, "approval refused")
            and refused(decide_attempt, "approval refused")
            and not obs(fixture).decisions,  # type: ignore[attr-defined]
            f"pending_texts={getattr(pend_attempt, 'texts', ())} "
            f"decide_texts={getattr(decide_attempt, 'texts', ())}",
        )
    finally:
        bundle2.close()

    # --- real approver decides; still no business write ---
    bundle3, transport3 = open_job_transport(fixture, passwords, suffix="-r3")
    try:
        decided, _pbody = approver_decide(
            fixture, passwords, bundle3.resume_provider, execution_id, decision="approve"
        )
        state5 = obs(fixture)
        case(
            "J5-approver-decide-no-business-write",
            getattr(decided, "is_error", True) is False
            and len(state5.decisions) == 1  # type: ignore[attr-defined]
            and business_pending(state5)
            and not state5.outbox,  # type: ignore[attr-defined]
            f"decisions={len(state5.decisions)} outbox={len(state5.outbox)}",  # type: ignore[attr-defined]
        )

        # --- run 3 "crashes" after reconcile, before resume ---
        job3 = make_job(transport3, locator, JOB_KEY)
        known = job3.reconcile()
        case(
            "J6-crash-after-decide-reconcile-only",
            known.status == "AWAITING_APPROVAL" and known.execution_id == execution_id,
            f"reconciled={known.status} execution_id_present={bool(known.execution_id)}",
        )
    finally:
        bundle3.close()

    # --- run 4 (fresh session): resume to terminal COMMITTED ---
    bundle4, transport4 = open_job_transport(fixture, passwords, suffix="-r4")
    snapshot_after_commit: object = None
    try:
        job4 = make_job(transport4, locator, JOB_KEY)
        run4 = job4.run_once()
        state7 = obs(fixture)
        snapshot_after_commit = state7
        case(
            "J7-run4-resume-terminal-committed",
            run4.status == "COMMITTED"
            and run4.resumed
            and not run4.invoked
            and run4.terminal
            and transport4.invoke_calls == 0
            and tuple(po_row(state7)[3:6]) == ("APPROVED", 120_000, 2)  # type: ignore[arg-type]
            and tuple(budget_row(state7)[4:6]) == (120_000, 2)  # type: ignore[arg-type]
            and len(state7.outbox) == 1  # type: ignore[attr-defined]
            and len(state7.ledger) == 1  # type: ignore[attr-defined]
            and state7.ledger[0][-1] == "COMMITTED",  # type: ignore[attr-defined]
            f"run={job4.describe(run4)} po={po_row(state7)[3:6]} ledger={state7.ledger}",  # type: ignore[attr-defined]
        )
        # record under the key reads the same terminal outcome
        recorded = job4.reconcile()
        case(
            "J7-record-committed",
            recorded.status == "COMMITTED" and recorded.execution_id == execution_id,
            f"record={recorded.status}",
        )
        # a key that never existed reads UNKNOWN with no execution id (N-15)
        stranger = AutomationJob(
            transport4,
            JobConfig(
                order_id="PO-1",
                budget_locator=locator,
                request_key="tenant-a:automation-reconciler:approve:PO-1:t05-never",
                reason=REASON,
            ),
        )
        unknown = stranger.reconcile()
        case(
            "N15-job-record-unknown-key",
            unknown.status == "UNKNOWN" and unknown.execution_id is None,
            f"unknown_key_record={unknown.status} execution_id={unknown.execution_id}",
        )
    finally:
        bundle4.close()

    # --- run 5: scheduler refire after terminal -> reconcile only ---
    bundle5, transport5 = open_job_transport(fixture, passwords, suffix="-r5")
    try:
        job5 = make_job(transport5, locator, JOB_KEY)
        run5 = job5.run_once()
        case(
            "J8-scheduler-refire-replay-safe",
            run5.status == "COMMITTED"
            and run5.terminal
            and not run5.invoked
            and not run5.resumed
            and transport5.invoke_calls == 0
            and obs(fixture) == snapshot_after_commit,
            f"run={job5.describe(run5)} invoke_calls={transport5.invoke_calls}",
        )
    finally:
        bundle5.close()

    # --- N-15: another requester cannot record/resume the job execution ---
    auto_app = make_requester_host(fixture, "app", passwords, suffix="-n15")  # type: ignore[arg-type]
    try:
        cid = f"t05-x-{len(RESULTS)}"
        xreply = auto_app.workflow.dispatch(
            HostToolCall(cid, cid + "-use", RESUME_TOOL_NAME, {"execution_id": execution_id}),
            auto_app.grants(),  # type: ignore[arg-type]
        )
        cid = f"t05-xr-{len(RESULTS)}"
        rreply = auto_app.record.dispatch(
            HostToolCall(cid, cid + "-use", RECORD_TOOL_NAME, {"request_key": JOB_KEY}),
            auto_app.grants(),  # type: ignore[arg-type]
        )
        rbody = body_of(rreply) or {}
        case(
            "N15-cross-requester-resume-refused",
            refused(xreply, "resume refused"),
            f"texts={getattr(xreply, 'texts', ())}",
        )
        case(
            "N15-cross-requester-record-unknown",
            getattr(rreply, "is_error", True) is False
            and rbody.get("status") == "UNKNOWN"
            and "execution_id" not in rbody,
            f"body={rbody}",
        )
    finally:
        auto_app.close()


def scenario_replay_pending(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("replay-120k", amount=120_000, passwords=passwords)
    bundle, transport = open_job_transport(fixture, passwords, suffix="-rp")
    try:
        job = make_job(transport, issue_locator(transport, "s37t05-rp-issue"), JOB_KEY)
        run1 = job.run_once()
        before = obs(fixture)
        case(
            "P10-replay-setup-pending",
            run1.status == "AWAITING_APPROVAL" and run1.invoked,
            f"run={job.describe(run1)}",
        )
        replay = job.submit()
        case(
            "P10-replay-same-key-same-intent-dedup",
            replay.status == "AWAITING_APPROVAL"
            and replay.execution_id == run1.execution_id
            and obs(fixture) == before,
            f"replay={replay.status} same_execution={replay.execution_id == run1.execution_id}",
        )
        sentence: str | None = None
        try:
            changed = AutomationJob(
                transport,
                JobConfig(
                    order_id="PO-1",
                    budget_locator=job.config.budget_locator,
                    request_key=JOB_KEY,
                    reason="automation changed intent here",
                ),
            )
            changed.submit()
        except HostRefused as exc:
            sentence = exc.sentence
        case(
            "P10-same-key-changed-intent-refused",
            sentence == "invoke refused" and obs(fixture) == before,
            f"sentence={sentence!r}",
        )
    finally:
        bundle.close()


def scenario_fast_journey(passwords: dict[str, str]) -> None:
    JOB_DIGESTS.append(job_digest())
    fixture = fresh_fixture("fast-99999", amount=99_999, passwords=passwords)
    bundle, transport = open_job_transport(fixture, passwords, suffix="-fast")
    locator = ""
    try:
        job = make_job(transport, issue_locator(transport, "s37t05-f-issue"), JOB_KEY)
        locator = job.config.budget_locator
        run1 = job.run_once()
        state1 = obs(fixture)
        case(
            "F1-fast-commit-same-job",
            run1.status == "COMMITTED"
            and run1.invoked
            and tuple(po_row(state1)[3:6]) == ("APPROVED", 99_999, 2)  # type: ignore[arg-type]
            and tuple(budget_row(state1)[4:6]) == (99_999, 2)  # type: ignore[arg-type]
            and len(state1.outbox) == 1  # type: ignore[attr-defined]
            and not state1.decisions,  # type: ignore[attr-defined]
            f"run={job.describe(run1)}",
        )
        snapshot = state1
    finally:
        bundle.close()

    bundle2, transport2 = open_job_transport(fixture, passwords, suffix="-fast2")
    try:
        job2 = make_job(transport2, locator, JOB_KEY)
        run2 = job2.run_once()
        case(
            "F2-refire-after-commit-replay-safe",
            run2.status == "COMMITTED"
            and run2.terminal
            and not run2.invoked
            and transport2.invoke_calls == 0
            and obs(fixture) == snapshot,
            f"run={job2.describe(run2)} invoke_calls={transport2.invoke_calls}",
        )
    finally:
        bundle2.close()


def scenario_reject_journey(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("reject-120k", amount=120_000, passwords=passwords)
    bundle, transport = open_job_transport(fixture, passwords, suffix="-rej")
    locator = ""
    execution_id = ""
    try:
        job = make_job(transport, issue_locator(transport, "s37t05-rj-issue"), JOB_KEY)
        locator = job.config.budget_locator
        run1 = job.run_once()
        execution_id = run1.execution_id or ""
        case(
            "D1-invoke-pending-before-reject",
            run1.status == "AWAITING_APPROVAL" and bool(execution_id),
            f"run={job.describe(run1)}",
        )
        decided, _ = approver_decide(
            fixture, passwords, bundle.resume_provider, execution_id, decision="reject"
        )
        case(
            "D2-approver-reject-recorded",
            getattr(decided, "is_error", True) is False and len(obs(fixture).decisions) == 1,  # type: ignore[attr-defined]
            f"decide_error={getattr(decided, 'is_error', None)}",
        )
    finally:
        bundle.close()

    bundle2, transport2 = open_job_transport(fixture, passwords, suffix="-rej2")
    try:
        job2 = make_job(transport2, locator, JOB_KEY)
        run2 = job2.run_once()
        state = obs(fixture)
        case(
            "D3-run-after-reject-terminal-deny",
            run2.status == "REJECTED"
            and run2.terminal
            and not run2.invoked
            and transport2.invoke_calls == 0
            and business_pending(state)
            and not state.outbox  # type: ignore[attr-defined]
            and state.ledger[0][-1] == "REJECTED",  # type: ignore[attr-defined]
            f"run={job2.describe(run2)} ledger={state.ledger}",  # type: ignore[attr-defined]
        )
    finally:
        bundle2.close()


def scenario_revoke_between_decide_resume(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("revoke-resume", amount=120_000, passwords=passwords)
    bundle, transport = open_job_transport(fixture, passwords, suffix="-vr")
    locator = ""
    execution_id = ""
    try:
        job = make_job(transport, issue_locator(transport, "s37t05-vr-issue"), JOB_KEY)
        locator = job.config.budget_locator
        run1 = job.run_once()
        execution_id = run1.execution_id or ""
        decided, _ = approver_decide(
            fixture, passwords, bundle.resume_provider, execution_id, decision="approve"
        )
        assert getattr(decided, "is_error", True) is False
        revoke(fixture, "automation-reconciler", "invoke", d.ROOT, "approve")
    finally:
        bundle.close()

    bundle2, transport2 = open_job_transport(fixture, passwords, suffix="-vr2")
    try:
        job2 = make_job(transport2, locator, JOB_KEY)
        run2 = job2.run_once()
        state = obs(fixture)
        case(
            "V1-revoke-invoke-before-resume-fail-closed",
            run2.status == "AWAITING_APPROVAL"
            and not run2.invoked
            and not run2.resumed
            and transport2.invoke_calls == 0
            and business_pending(state)
            and not state.outbox  # type: ignore[attr-defined]
            and len(state.decisions) == 1  # type: ignore[attr-defined]
            and state.ledger[0][-1] == "AWAITING_APPROVAL",  # type: ignore[attr-defined]
            f"run={job2.describe(run2)}",
        )
    finally:
        bundle2.close()


def scenario_revoke_before_run(passwords: dict[str, str]) -> None:
    # Record grant revoked: reconcile refuses, and the run must not invoke.
    fixture = fresh_fixture("revoke-record", amount=120_000, passwords=passwords)
    revoke(fixture, "automation-reconciler", "record", d.ROOT, "approve")
    bundle, transport = open_job_transport(fixture, passwords, suffix="-vrec")
    try:
        job = make_job(transport, issue_locator(transport, "s37t05-vrec-issue"), JOB_KEY)
        sentence: str | None = None
        try:
            job.run_once()
        except HostRefused as exc:
            sentence = exc.sentence
        state = obs(fixture)
        case(
            "V2-revoke-record-before-run-fail-closed",
            sentence == "record refused"
            and transport.invoke_calls == 0
            and not state.ledger  # type: ignore[attr-defined]
            and business_pending(state),
            f"sentence={sentence!r} invoke_calls={transport.invoke_calls}",
        )
    finally:
        bundle.close()

    # Read grant revoked: listing refuses before anything else happens.
    fixture2 = fresh_fixture("revoke-read", amount=120_000, passwords=passwords)
    revoke(fixture2, "automation-reconciler", "query", d.ORDER, "read")
    bundle2, transport2 = open_job_transport(fixture2, passwords, suffix="-vread")
    try:
        job2 = make_job(transport2, issue_locator(transport2, "s37t05-vread-issue"), JOB_KEY)
        sentence2: str | None = None
        try:
            job2.run_once()
        except HostRefused as exc:
            sentence2 = exc.sentence
        state2 = obs(fixture2)
        case(
            "V3-revoke-read-before-run-fail-closed",
            sentence2 == "read refused"
            and transport2.invoke_calls == 0
            and not state2.ledger  # type: ignore[attr-defined]
            and business_pending(state2),
            f"sentence={sentence2!r} invoke_calls={transport2.invoke_calls}",
        )
    finally:
        bundle2.close()


def scenario_wrong_pin(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("wrong-pin", amount=120_000, passwords=passwords)
    bundle, transport = open_job_transport(
        fixture, passwords, suffix="-pin", resolver_pin_version="2.1.0"
    )
    try:
        job = make_job(transport, issue_locator(transport, "s37t05-pin-issue"), JOB_KEY)
        sentence: str | None = None
        try:
            job.run_once()
        except HostRefused as exc:
            sentence = exc.sentence
        state = obs(fixture)
        case(
            "W1-wrong-pin-invoke-refused",
            sentence == "invoke refused"
            and not state.ledger  # type: ignore[attr-defined]
            and business_pending(state),
            f"sentence={sentence!r}",
        )
    finally:
        bundle.close()


def scenario_coordinator_binding(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("binding", amount=120_000, passwords=passwords)
    bundle, _transport = open_job_transport(fixture, passwords, suffix="-bind")
    try:
        own_ok = bundle.grants() is not None
        refused_as: str | None = None
        try:
            bundle.registry.authorize(  # type: ignore[attr-defined]
                bundle.ticket,
                child="s37t05-coordinator",
                channel="s37t05-coordinator-pipe",
            )
        except SessionRefused:
            refused_as = "SessionRefused"
        case(
            "C06-coordinator-binding-refused",
            own_ok and refused_as == "SessionRefused",
            f"own_binding_ok={own_ok} presented_under_coordinator={refused_as} "
            f"job_binding=({bundle.child},{bundle.channel})",
        )
    finally:
        bundle.close()


def scenario_source_scan() -> None:
    source_path = Path(__file__).resolve().parent / "automation_job.py"
    source = source_path.read_text(encoding="utf-8")
    banned = [
        "sqlite3",
        "100000",
        "ceiling",
        "reserved",
        "callback",
        "fingerprint",
        "host_approval",
        "SELECT",
        "INSERT INTO",
        "UPDATE ",
        "DELETE FROM",
        "environ",
        "getenv",
        "getpid",
        "uuid",
        "time.time",
        "monotonic",
    ]
    found = [token for token in banned if token in source]
    amount_branch = re.search(r"amount\s*(>=|<=|>|<|==|!=)", source)
    tree = ast.parse(source)
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    forbidden_imports = [
        name
        for name in imported
        if name.startswith(("sqlite", "codology.adapters", "codology.host", "examples"))
        or "provider" in name
    ]
    case(
        "C01-job-source-scan",
        not found and amount_branch is None and not forbidden_imports,
        f"banned_found={found} amount_comparison={bool(amount_branch)} "
        f"forbidden_imports={forbidden_imports} imports={sorted(set(imported))}",
    )
    case(
        "C05-same-build-both-journeys",
        len(JOB_DIGESTS) == 2 and JOB_DIGESTS[0] == JOB_DIGESTS[1] == job_digest(),
        f"main_digest={JOB_DIGESTS[0][:16] if JOB_DIGESTS else '-'} "
        f"fast_digest={JOB_DIGESTS[1][:16] if len(JOB_DIGESTS) > 1 else '-'}",
    )


def main() -> int:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir(parents=True)
    passwords: dict[str, str] = {}
    scenarios = [
        scenario_main_journey,
        scenario_replay_pending,
        scenario_fast_journey,
        scenario_reject_journey,
        scenario_revoke_between_decide_resume,
        scenario_revoke_before_run,
        scenario_wrong_pin,
        scenario_coordinator_binding,
    ]
    for scenario in scenarios:
        try:
            scenario(passwords)
        except Exception:
            case(
                f"{scenario.__name__}-exception",
                False,
                traceback.format_exc(limit=8).replace("\n", " | ")[-1600:],
            )
    try:
        scenario_source_scan()
    except Exception:
        case(
            "scenario_source_scan-exception",
            False,
            traceback.format_exc(limit=8).replace("\n", " | ")[-1600:],
        )
    failed = [name for name, ok, _detail in RESULTS if not ok]
    print(json.dumps({"summary": {"total": len(RESULTS), "failed": failed}}))
    shutil.rmtree(ROOT, ignore_errors=True)
    print(json.dumps({"teardown": "removed" if not ROOT.exists() else "FAILED"}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
