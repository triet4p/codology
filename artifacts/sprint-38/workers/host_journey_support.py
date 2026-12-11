# ruff: noqa: E402
"""Consumer-journey wiring for the S38-T03 positive E2E runner.

This module plays the trusted host parent for the three pinned
consumers (inbox app, automation job, live AI child): it provisions
principals into fresh fixture authorities, opens real sessions via
HostLogin + SessionRegistry, binds the governed toolsets, and drives
each unchanged consumer build through discover -> read/resolve ->
Function -> validate -> durable invoke (pending) -> separate
approver decide -> resume under the original requester -> COMMITTED,
with pending and after-commit replay checks. The independent
observer is a read-only SQLite connection outside the engine.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
S37_WORKERS = REPO / "artifacts" / "sprint-37" / "workers"
for _entry in (str(REPO), str(S37_WORKERS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import ai_consumer  # noqa: E402
from host_ai_evidence_support import (  # noqa: E402
    AI_WIRE_TOOLS,
    INVOKE_TOOL,
    QUERY_TOOL,
    RECORD_TOOL,
    AiSession,
    body_of,
    open_ai_session,
)
from host_ai_scenarios_main import live_key_present  # noqa: E402
from host_app_evidence_support import (  # noqa: E402
    approver_decide,
    open_app_session,
)
from host_app_evidence_support import (
    issue_locator as app_issue_locator,
)
from host_automation_evidence_support import (  # noqa: E402
    issue_locator as job_issue_locator,
)
from host_automation_evidence_support import (
    make_job,
    open_job_transport,
)
from host_surface_evidence_support import Bundle, make_fixture, provision_subjects  # noqa: E402
from host_surface_scenarios_main import budget_row, po_row  # noqa: E402

from codology.host.business import QUERY_TOOL_NAME, RESOLVE_TOOL_NAME  # noqa: E402
from codology.host.launcher import PINNED_VERSION, LaunchProfile, launch_child  # noqa: E402
from codology.host.read.function import FUNCTION_TOOL_NAME  # noqa: E402
from codology.host.rpc import HostRpcChannel, HostToolCall, RpcRefused  # noqa: E402
from examples.conditional_approval import declarations as d  # noqa: E402
from examples.conditional_approval.host_acceptance_observer import observe  # noqa: E402

AMOUNT = 120_000
REASON = "budget approval requested"
APP_KEY = "tenant-a:app-inbox:approve:PO-1:t03-app"
JOB_KEY = "tenant-a:automation-reconciler:approve:PO-1:t03-job"
LIVE_OVERRIDE_ENVS = ("CODOLOGY_T03_LIVE_MODEL_OK", "CODOLOGY_T06_LOCAL_MODEL_OK")
REQUESTER_TOOLS = {
    "host_read_query",
    "host_read_resolve",
    "host_business_invoke",
    "host_business_resume",
    "host_function_call",
    "host_business_record",
}
APPROVAL_TOOLS = {"host_approval_pending", "host_approval_decide"}
LINK_TOOLS = {"host_link_query", "host_link_resolve", "host_link_durable_resolve"}
SECRET_ENV_MARKERS = (
    "PASSWORD",
    "SECRET",
    "TOKEN",
    "API_KEY",
    "DSN",
    "CREDENTIAL",
    "PRIVATE_KEY",
    "DATABASE_URL",
)


def fingerprint(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


class Reporter:
    """Collect declassified per-vector results and render safe detail text."""

    def __init__(self, secret_values: list[str], scrub_roots: list[Path]) -> None:
        self.vectors: list[dict[str, object]] = []
        self._secrets = [value for value in secret_values if value]
        self._scrub_roots = [str(root) for root in scrub_roots]

    def clean(self, text: object) -> str:
        cleaned = str(text)
        for secret in self._secrets:
            cleaned = cleaned.replace(secret, "<redacted>")
        for root in self._scrub_roots:
            cleaned = cleaned.replace(root, "<scratch>")
        cleaned = cleaned.replace(str(REPO), "<repo>")
        return cleaned

    def record(self, vector: str, status: str, detail: object) -> None:
        cleaned_detail = self.clean(detail)
        self.vectors.append({"vector": vector, "status": status, "detail": cleaned_detail})
        print(f"{status} {vector}: {cleaned_detail}")

    def status_of(self, vector: str) -> str | None:
        for entry in self.vectors:
            if entry["vector"] == vector:
                return str(entry["status"])
        return None

    def add_secret(self, value: str) -> None:
        if value and value not in self._secrets:
            self._secrets.append(value)


def rec(reporter: Reporter, vector: str, ok: bool, detail: object) -> None:
    reporter.record(vector, "PASS" if ok else "FAIL", detail)


# --- observer helpers -------------------------------------------------------


def _observe(fixture: object) -> object:
    return observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]


def _pending_ok(state: object) -> bool:
    ledger = state.ledger  # type: ignore[attr-defined]
    return (
        tuple(po_row(state)[3:6]) == ("PENDING", AMOUNT, 1)  # type: ignore[arg-type]
        and tuple(budget_row(state)[4:6]) == (0, 1)  # type: ignore[arg-type]
        and len(ledger) == 1
        and ledger[0][2] == "procurement.approve_purchase_order"
        and ledger[0][5] == "2.0.0"
        and ledger[0][6] == "AWAITING_APPROVAL"
        and not state.outbox  # type: ignore[attr-defined]
        and not state.decisions  # type: ignore[attr-defined]
    )


def _committed_ok(state: object) -> bool:
    ledger = state.ledger  # type: ignore[attr-defined]
    decisions = state.decisions  # type: ignore[attr-defined]
    return (
        tuple(po_row(state)[3:6]) == ("APPROVED", AMOUNT, 2)  # type: ignore[arg-type]
        and tuple(budget_row(state)[4:6]) == (AMOUNT, 2)  # type: ignore[arg-type]
        and len(ledger) == 1
        and ledger[0][5] == "2.0.0"
        and ledger[0][6] == "COMMITTED"
        and len(state.outbox) == 1  # type: ignore[attr-defined]
        and len(decisions) == 1
        and decisions[0][2] == "APPROVE"
        and "approver-reviewer" in str(decisions[0][4])
    )


def _semantics(state: object, *, committed: bool) -> dict[str, object]:
    ledger = state.ledger  # type: ignore[attr-defined]
    return {
        "po": list(po_row(state)[3:6]),  # type: ignore[arg-type]
        "budget_reserved_version": list(budget_row(state)[4:6]),  # type: ignore[arg-type]
        "ledger_len": len(ledger),
        "ledger_action": ledger[0][2] if ledger else None,
        "ledger_pin": ledger[0][5] if ledger else None,
        "ledger_status": ledger[0][6] if ledger else None,
        "outbox_len": len(state.outbox),  # type: ignore[attr-defined]
        "decisions_len": len(state.decisions),  # type: ignore[attr-defined]
        "committed": committed,
    }


def _fresh_fixture(
    reporter: Reporter, run_root: Path, name: str, passwords: dict[str, str]
) -> object:
    fixture = make_fixture(run_root / "fixtures", name, amount=AMOUNT, layout="standard")
    provision_subjects(fixture, passwords)
    for value in passwords.values():
        reporter.add_secret(value)
    return fixture


def _function_result(bundle: Bundle) -> object:
    call = HostToolCall("t03-fn", "t03-fn-use", FUNCTION_TOOL_NAME, {"arguments": {}})
    reply = bundle.function.dispatch(call, bundle.grants())  # type: ignore[arg-type]
    if getattr(reply, "is_error", True):
        return None
    return (body_of(reply) or {}).get("result")


def _approver_vector(
    reporter: Reporter,
    prefix: str,
    fixture: object,
    passwords: dict[str, str],
    provider: object,
    execution_id: str,
) -> bool:
    decided, pbody = approver_decide(fixture, passwords, provider, execution_id, decision="approve")
    material = (pbody or {}).get("material")
    material = material if isinstance(material, dict) else {}
    state = _observe(fixture)
    ok = (
        getattr(decided, "is_error", True) is False
        and bool((pbody or {}).get("intent_fingerprint"))
        and set(material) == {"objects", "comparisons", "manifest_digest"}
        and len(state.decisions) == 1  # type: ignore[attr-defined]
        and tuple(po_row(state)[3:6]) == ("PENDING", AMOUNT, 1)  # type: ignore[arg-type]
        and not state.outbox  # type: ignore[attr-defined]
    )
    rec(
        reporter,
        f"{prefix}-approver-decide-separate",
        ok,
        f"decisions={len(state.decisions)} "  # type: ignore[attr-defined]
        f"principal={state.decisions[0][4] if state.decisions else None} "  # type: ignore[attr-defined]
        f"po={po_row(state)[3:6]}",  # type: ignore[arg-type]
    )
    return ok


def _discover_ok(names: set[str], expected: set[str]) -> bool:
    return names == expected and not (names & APPROVAL_TOOLS) and not (names & LINK_TOOLS)


def _pin_of(state: object) -> object:
    ledger = state.ledger  # type: ignore[attr-defined]
    return ledger[0][5] if ledger else None


# --- consumer journeys ------------------------------------------------------


def _journey_app(
    reporter: Reporter, *, run_root: Path, passwords: dict[str, str]
) -> dict[str, object]:
    fixture = _fresh_fixture(reporter, run_root, "app-120k", passwords)
    bundle_a, transport_a, app_a = open_app_session(fixture, passwords, suffix="-t03a")
    locator = ""
    try:
        names = set(app_a.discover())
        rec(
            reporter,
            "app-discover",
            _discover_ok(names, REQUESTER_TOOLS),
            f"tools={sorted(names)} traverse_absent={not (names & LINK_TOOLS)}",
        )
        views = [v.as_dict() for v in app_a.list_orders()]
        expected_view = {"id": "PO-1", "status": "PENDING", "amount": AMOUNT, "definition": d.ORDER}
        rec(reporter, "app-read-allowlist", views == [expected_view], f"views={views}")
        resolved = app_a.resolve_order("PO-1").as_dict()
        rec(reporter, "app-resolve-live", resolved == expected_view, f"resolved={resolved}")
        result = _function_result(bundle_a)
        rec(
            reporter,
            "app-function-projection",
            result == AMOUNT,
            f"finance_projection_result={result}",
        )
        locator = app_issue_locator(transport_a, "s38t03-app-issue")
        before = _observe(fixture)
        preflight = app_a.preflight_approval("PO-1", locator)
        unchanged = _observe(fixture) == before
        rec(
            reporter,
            "app-validate-no-effect",
            preflight and unchanged,
            f"preflight={preflight} observer_unchanged={unchanged}",
        )
    finally:
        bundle_a.close()

    bundle_b, _transport_b, app_b = open_app_session(fixture, passwords, suffix="-t03b")
    execution_id = ""
    pending_summary: dict[str, object] = {}
    try:
        app_b.list_orders()
        outcome = app_b.request_approval("PO-1", locator, reason=REASON, request_key=APP_KEY)
        execution_id = outcome.execution_id or ""
        state = _observe(fixture)
        pending_summary = _semantics(state, committed=False)
        rec(
            reporter,
            "app-invoke-pending",
            outcome.status == "AWAITING_APPROVAL" and bool(execution_id),
            f"status={outcome.status} execution_present={bool(execution_id)}",
        )
        rec(reporter, "app-observer-pending", _pending_ok(state), f"pin={_pin_of(state)}")
        before_replay = _observe(fixture)
        replay = app_b.request_approval("PO-1", locator, reason=REASON, request_key=APP_KEY)
        rec(
            reporter,
            "app-replay-pending-dedup",
            replay.status == "AWAITING_APPROVAL"
            and replay.execution_id == execution_id
            and _observe(fixture) == before_replay,
            f"replay={replay.status} same_execution={replay.execution_id == execution_id}",
        )
        if not _approver_vector(
            reporter, "app", fixture, passwords, bundle_b.resume_provider, execution_id
        ):
            raise RuntimeError("app-approver-decide-separate-failed")
    finally:
        bundle_b.close()

    bundle_c, _transport_c, app_c = open_app_session(fixture, passwords, suffix="-t03c")
    committed_summary: dict[str, object] = {}
    try:
        app_c.list_orders()
        resumed = app_c.resume_execution(execution_id)
        state = _observe(fixture)
        committed_summary = _semantics(state, committed=True)
        rec(
            reporter,
            "app-resume-committed",
            resumed.status == "COMMITTED",
            f"resume={resumed.status}",
        )
        rec(reporter, "app-observer-committed", _committed_ok(state), f"pin={_pin_of(state)}")
        before_replay = _observe(fixture)
        recorded = app_c.reconcile(APP_KEY)
        rec(
            reporter,
            "app-replay-after-commit",
            recorded.status == "COMMITTED"
            and recorded.execution_id == execution_id
            and _observe(fixture) == before_replay,
            f"record={recorded.status} same_execution={recorded.execution_id == execution_id}",
        )
    finally:
        bundle_c.close()
    return {
        "principal": "app-inbox",
        "execution_present": bool(execution_id),
        "pending": pending_summary,
        "committed": committed_summary,
    }


def _journey_job(
    reporter: Reporter, *, run_root: Path, passwords: dict[str, str]
) -> dict[str, object]:
    fixture = _fresh_fixture(reporter, run_root, "job-120k", passwords)
    bundle1, transport1 = open_job_transport(fixture, passwords, suffix="-t03r1")
    locator = ""
    try:
        names = set(transport1.tool_names())
        rec(
            reporter,
            "job-discover",
            _discover_ok(names, REQUESTER_TOOLS),
            f"tools={sorted(names)} traverse_absent={not (names & LINK_TOOLS)}",
        )
        locator = job_issue_locator(transport1, "s38t03-job-issue")
        job1 = make_job(transport1, locator, JOB_KEY, reason=REASON)
        views = [v.as_dict() for v in job1.list_orders()]
        resolved = job1.resolve_order("PO-1").as_dict()
        rec(
            reporter,
            "job-read-resolve-allowlist",
            views == [resolved]
            and views
            == [{"id": "PO-1", "status": "PENDING", "amount": AMOUNT, "definition": d.ORDER}],
            f"views={views}",
        )
        result = _function_result(bundle1)
        rec(
            reporter,
            "job-function-projection",
            result == AMOUNT,
            f"finance_projection_result={result}",
        )
        before = _observe(fixture)
        known = job1.reconcile()
        unchanged = _observe(fixture) == before
        rec(
            reporter,
            "job-validate-no-effect",
            known.status == "UNKNOWN" and known.execution_id is None and unchanged,
            f"reconcile_before_invoke={known.status} observer_unchanged={unchanged}",
        )
    finally:
        bundle1.close()

    bundle2, transport2 = open_job_transport(fixture, passwords, suffix="-t03r2")
    execution_id = ""
    pending_summary: dict[str, object] = {}
    try:
        job2 = make_job(transport2, locator, JOB_KEY, reason=REASON)
        run = job2.run_once()
        execution_id = run.execution_id or ""
        state = _observe(fixture)
        pending_summary = _semantics(state, committed=False)
        rec(
            reporter,
            "job-invoke-pending",
            run.status == "AWAITING_APPROVAL" and run.invoked and bool(execution_id),
            f"status={run.status} invoked={run.invoked} calls={transport2.invoke_calls}",
        )
        rec(reporter, "job-observer-pending", _pending_ok(state), f"pin={_pin_of(state)}")
        before_replay = _observe(fixture)
        replay = job2.submit()
        rec(
            reporter,
            "job-replay-pending-dedup",
            replay.status == "AWAITING_APPROVAL"
            and replay.execution_id == execution_id
            and _observe(fixture) == before_replay,
            f"replay={replay.status} same_execution={replay.execution_id == execution_id}",
        )
        if not _approver_vector(
            reporter, "job", fixture, passwords, bundle2.resume_provider, execution_id
        ):
            raise RuntimeError("job-approver-decide-separate-failed")
    finally:
        bundle2.close()

    committed_summary: dict[str, object] = {}
    bundle3, transport3 = open_job_transport(fixture, passwords, suffix="-t03r3")
    try:
        job3 = make_job(transport3, locator, JOB_KEY, reason=REASON)
        run3 = job3.run_once()
        state = _observe(fixture)
        committed_summary = _semantics(state, committed=True)
        rec(
            reporter,
            "job-resume-committed",
            run3.status == "COMMITTED"
            and run3.resumed
            and not run3.invoked
            and transport3.invoke_calls == 0,
            f"status={run3.status} resumed={run3.resumed} calls={transport3.invoke_calls}",
        )
        rec(reporter, "job-observer-committed", _committed_ok(state), f"pin={_pin_of(state)}")
    finally:
        bundle3.close()

    bundle4, transport4 = open_job_transport(fixture, passwords, suffix="-t03r4")
    try:
        before_replay = _observe(fixture)
        job4 = make_job(transport4, locator, JOB_KEY, reason=REASON)
        run4 = job4.run_once()
        rec(
            reporter,
            "job-replay-after-commit",
            run4.status == "COMMITTED"
            and run4.execution_id == execution_id
            and not run4.invoked
            and transport4.invoke_calls == 0
            and _observe(fixture) == before_replay,
            f"refire={run4.status} calls={transport4.invoke_calls} "
            f"same_execution={run4.execution_id == execution_id}",
        )
    finally:
        bundle4.close()
    return {
        "principal": "automation-reconciler",
        "execution_present": bool(execution_id),
        "pending": pending_summary,
        "committed": committed_summary,
    }


def _order_handle(session: AiSession) -> str:
    reply = session.call_as(QUERY_TOOL, {"definition": d.ORDER, "limit": 10, "count": True})
    for row in (body_of(reply) or {}).get("rows", []):
        if isinstance(row, dict) and row.get("key") == "PO-1":
            return str(row.get("handle", ""))
    return ""


def _journey_ai(
    reporter: Reporter, *, run_root: Path, passwords: dict[str, str]
) -> dict[str, object] | None:
    """Live pinned-child turn; returns None when honestly BLOCKED."""
    if not any(os.environ.get(name) == "1" for name in LIVE_OVERRIDE_ENVS):
        reporter.record("ai-live-turn", "BLOCKED", "operator_override_absent; no model turn sent")
        return None
    if not live_key_present():
        reporter.record("ai-live-turn", "BLOCKED", "llm_key_env=absent; no model turn sent")
        return None
    fixture = _fresh_fixture(reporter, run_root, "ai-120k", passwords)
    session = open_ai_session(fixture, passwords, suffix="-t03live")
    try:
        names = {definition.name for definition in session.definitions()}
        rec(
            reporter,
            "ai-discover-surface",
            _discover_ok(names, set(AI_WIRE_TOOLS)),
            f"wire_tools={sorted(names)} "
            f"resume_absent={'host_business_resume' not in names} "
            f"traverse_absent={not (names & LINK_TOOLS)}",
        )
        handle = _order_handle(session)
        before = _observe(fixture)
        preflight = session.preflight(handle)
        unchanged = _observe(fixture) == before
        rec(
            reporter,
            "ai-validate-no-effect",
            preflight and unchanged,
            f"preflight={preflight} observer_unchanged={unchanged}",
        )

        workspace = (run_root / "ai-workspace").resolve()
        workspace.mkdir(parents=True, exist_ok=True)
        try:
            child = launch_child(
                LaunchProfile(
                    workspace=workspace,
                    child_id=session.bundle.child,
                    channel_id=session.bundle.channel,
                    provider_credentials="omp_profile",
                    max_child_seconds=900,
                )
            )
        except FileNotFoundError as exc:
            reporter.record(
                "ai-spawn-pinned-child",
                "BLOCKED",
                f"missing_omp_runtime error={type(exc).__name__}",
            )
            return None
        channel: HostRpcChannel | None = None
        execution_id = ""
        served_names: list[str] = []
        invoke_status = ""
        try:
            observation = child.observation
            env_dirty = [
                key
                for key in child.env_keys
                if any(marker in key.upper() for marker in SECRET_ENV_MARKERS)
            ]
            workspace_entries = sorted(p.name for p in workspace.iterdir())
            rec(
                reporter,
                "ai-spawn-pinned-child",
                str(observation.version) == PINNED_VERSION == "omp/19.4.11"
                and observation.session_persistence == "none"
                and not env_dirty
                and workspace_entries == []
                and child.child_id == session.bundle.child
                and child.channel_id == session.bundle.channel,
                f"version={observation.version} secret_env={env_dirty} "
                f"workspace_entries={workspace_entries} binding_match=True",
            )
            channel = HostRpcChannel(
                child,
                session.bundle.registry,  # type: ignore[arg-type]
                session.bundle.ticket,  # type: ignore[arg-type]
                list(session.definitions()),
                call_timeout=150.0,
                dispatch_timeout=60.0,
            )
            rpc_obs = channel.open()
            rec(
                reporter,
                "ai-rpc-discover",
                set(rpc_obs.registered_tools) == set(AI_WIRE_TOOLS)
                and set(rpc_obs.observed_tools) == set(AI_WIRE_TOOLS)
                and rpc_obs.subject == "ai-requester"
                and rpc_obs.tenant == "tenant-a",
                f"registered={sorted(rpc_obs.registered_tools)} subject={rpc_obs.subject}",
            )
            channel.prompt(ai_consumer.build_prompt())
            for _ in range(12):
                try:
                    served = channel.serve_one(session.dispatch)
                except RpcRefused:
                    break
                served_names.append(served.call.tool_name)
                if served.call.tool_name == INVOKE_TOOL and served.outcome == "answered":
                    body = body_of(served.reply) or {}
                    invoke_status = str(body.get("status", ""))
                    execution_id = str(body.get("execution_id", ""))
                    break
        finally:
            if channel is not None:
                channel.close()
            else:
                child.close()

        invoke_at = served_names.index(INVOKE_TOOL) if INVOKE_TOOL in served_names else -1
        sequence_ok = (
            invoke_at > 0
            and QUERY_TOOL_NAME in served_names
            and RESOLVE_TOOL_NAME in served_names
            and FUNCTION_TOOL_NAME in served_names
            and served_names.index(QUERY_TOOL_NAME) < invoke_at
            and served_names.index(RESOLVE_TOOL_NAME) < invoke_at
            and served_names.index(FUNCTION_TOOL_NAME) < invoke_at
            and invoke_status == "AWAITING_APPROVAL"
            and bool(execution_id)
        )
        rec(
            reporter,
            "ai-live-turn-sequence",
            sequence_ok,
            f"served={served_names} invoke_status={invoke_status} "
            f"execution_present={bool(execution_id)}",
        )
        if not sequence_ok:
            return {
                "principal": "ai-requester",
                "execution_present": bool(execution_id),
                "pending": {},
                "committed": {},
            }
        state = _observe(fixture)
        pending_summary = _semantics(state, committed=False)
        rec(reporter, "ai-observer-pending", _pending_ok(state), f"pin={_pin_of(state)}")
        before_replay = _observe(fixture)
        replay_reply = session.call_as(
            INVOKE_TOOL,
            {
                "order_handle": _order_handle(session),
                "reason": ai_consumer.INVOKE_REASON,
                "request_key": ai_consumer.INVOKE_REQUEST_KEY,
            },
        )
        replay_body = body_of(replay_reply) or {}
        rec(
            reporter,
            "ai-replay-pending-dedup",
            replay_body.get("status") == "AWAITING_APPROVAL"
            and replay_body.get("execution_id") == execution_id
            and _observe(fixture) == before_replay,
            f"replay={replay_body.get('status')} "
            f"same_execution={replay_body.get('execution_id') == execution_id}",
        )
        if not _approver_vector(
            reporter, "ai", fixture, passwords, session.bundle.resume_provider, execution_id
        ):
            raise RuntimeError("ai-approver-decide-separate-failed")
        resumed = session.resume_host_operated(execution_id)
        resume_status = str((body_of(resumed) or {}).get("status", ""))
        state = _observe(fixture)
        committed_summary = _semantics(state, committed=True)
        rec(
            reporter,
            "ai-resume-committed",
            resume_status == "COMMITTED",
            f"resume={resume_status} note=resume_host_operated_not_model_bound",
        )
        rec(reporter, "ai-observer-committed", _committed_ok(state), f"pin={_pin_of(state)}")
        before_replay = _observe(fixture)
        recorded = session.call_as(RECORD_TOOL, {"request_key": ai_consumer.INVOKE_REQUEST_KEY})
        recorded_body = body_of(recorded) or {}
        rec(
            reporter,
            "ai-replay-after-commit",
            recorded_body.get("status") == "COMMITTED"
            and recorded_body.get("execution_id") == execution_id
            and _observe(fixture) == before_replay,
            f"record={recorded_body.get('status')} "
            f"same_execution={recorded_body.get('execution_id') == execution_id}",
        )
        return {
            "principal": "ai-requester",
            "execution_present": bool(execution_id),
            "pending": pending_summary,
            "committed": committed_summary,
        }
    finally:
        session.close()


def run_journeys(
    reporter: Reporter,
    *,
    run_root: Path,
    passwords: dict[str, str],
    report: dict[str, object],
) -> None:
    consumers: dict[str, object] = {}
    summaries: dict[str, dict[str, object]] = {}
    journeys = (("app", _journey_app), ("job", _journey_job), ("ai", _journey_ai))
    for name, journey in journeys:
        try:
            summary = journey(reporter, run_root=run_root, passwords=passwords)
        except FileNotFoundError as exc:
            reporter.record(
                f"{name}-journey", "BLOCKED", f"missing_resource error={type(exc).__name__}"
            )
            summary = None
        except Exception as exc:
            reporter.record(f"{name}-journey", "FAIL", f"error={type(exc).__name__}")
            summary = None
        if summary is not None:
            consumers[name] = summary
            if summary.get("pending") and summary.get("committed"):
                summaries[name] = summary
    report["consumers"] = consumers

    if len(summaries) == 3:
        pendings = [summaries[key]["pending"] for key in ("app", "job", "ai")]
        committeds = [summaries[key]["committed"] for key in ("app", "job", "ai")]
        pending_same = all(item == pendings[0] for item in pendings)
        committed_same = all(item == committeds[0] for item in committeds)
        rec(
            reporter,
            "observer-same-action-semantics",
            pending_same and committed_same,
            f"consumers=3 pending_identical={pending_same} "
            f"committed_identical={committed_same} "
            f"pin={pendings[0].get('ledger_pin') if pendings else None}",
        )
    elif any(entry["status"] == "FAIL" for entry in reporter.vectors):
        rec(
            reporter,
            "observer-same-action-semantics",
            False,
            f"completed_consumers={len(summaries)} of 3",
        )
    else:
        reporter.record(
            "observer-same-action-semantics",
            "BLOCKED",
            f"completed_consumers={len(summaries)} of 3; not_attempted_missing_prerequisite",
        )


__all__ = [
    "Reporter",
    "fingerprint",
    "rec",
    "run_journeys",
]
