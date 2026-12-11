"""Inbox-app evidence runner for S37-T04 (contract m4-consumer/1.0.0 §12 T04).

The app under test is ``inbox_app.InboxApp`` — a consumer module that talks
only through the narrow transport in ``host_app_evidence_support``. This
runner plays the trusted host parent (real AuthorityStore, HostLogin,
SessionRegistry, governed toolsets, durable Budget locator seam) and drives
the unchanged app build through:

- the pending journey (amount 120000): discover -> list -> resolve ->
  preflight -> durable invoke stops AWAITING_APPROVAL -> approver (separate
  principal) decides -> app resumes in a fresh session -> COMMITTED;
- the fast journey (amount 99999) with the same app build committing at once;
- a reject journey showing the terminal deny outcome in the app's own render;
- fail-closed cases: wrong durable pin, order handle passed as locator,
  grants revoked between list/preflight and the gated call, payload keys
  outside the invoke allowlist, and a coordinator-binding presentation.

Every case prints one JSON line; exit code is non-zero on any failure.
Deployment lives under .tmp/ and is removed at teardown. Passwords are
runtime values kept in memory only. The independent observer is a read-only
SQLite connection outside the engine (``host_acceptance_observer.observe``).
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

from codology.host.approval import DECIDE_TOOL_NAME, PENDING_TOOL_NAME
from codology.host.authority.session import SessionRefused
from codology.host.authority.store import AuthorityStore
from codology.host.business import QUERY_TOOL_NAME
from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.read.function import FUNCTION_TOOL_NAME
from codology.host.records import RECORD_TOOL_NAME
from codology.host.rpc import HostToolCall
from codology.host.workflow import RESUME_TOOL_NAME
from examples.conditional_approval import declarations as d
from examples.conditional_approval.host_acceptance_observer import observe
from host_app_evidence_support import (
    OPERATOR,
    SCOPE,
    TENANT,
    approval_attempt_as_app,
    approver_decide,
    approver_pending_fingerprint,
    body_of,
    issue_locator,
    open_app_session,
    refused,
)
from host_surface_evidence_support import (
    APPROVAL_ACTION,
    both_resources,
    make_fixture,
    make_requester_host,
    provision_subjects,
)
from host_surface_scenarios_main import budget_row, po_row
from inbox_app import HostRefused, InboxApp

ROOT = Path(".tmp") / "s37-m4" / "t04-app"
RESULTS: list[tuple[str, bool, str]] = []
APP_DIGESTS: list[str] = []


def case(case_id: str, ok: bool, detail: str) -> None:
    RESULTS.append((case_id, ok, detail))
    print(json.dumps({"case": case_id, "ok": ok, "detail": detail}, ensure_ascii=False))


def app_digest() -> str:
    source = (Path(__file__).resolve().parent / "inbox_app.py").read_bytes()
    return hashlib.sha256(source).hexdigest()


def fresh_fixture(name: str, *, amount: int, passwords: dict[str, str]) -> object:
    fixture = make_fixture(ROOT / "cases", name, amount=amount, layout="standard")
    provision_subjects(fixture, passwords)
    return fixture


def revoke(fixture: object, operation: str, definition: str, action: str) -> None:
    AuthorityStore(fixture.authority_path).revoke_permission(  # type: ignore[attr-defined]
        "app-inbox", TENANT, operation, definition, action, SCOPE, actor=OPERATOR
    )


def raw_handle(transport: object, definition: str, key: str) -> str:
    reply = transport.call(  # type: ignore[attr-defined]
        QUERY_TOOL_NAME, {"definition": definition, "limit": 10, "count": True}
    )
    for row in (body_of(reply) or {}).get("rows", []) if isinstance(body_of(reply), dict) else []:
        if isinstance(row, dict) and row.get("key") == key:
            return str(row.get("handle", ""))
    return ""


def invoke_refused_with(app: InboxApp, order_id: str, locator: str, request_key: str) -> str | None:
    try:
        app.request_approval(
            order_id, locator, reason="budget approval requested", request_key=request_key
        )
    except HostRefused as exc:
        return exc.sentence
    return None


def scenario_main_journey(passwords: dict[str, str]) -> None:
    APP_DIGESTS.append(app_digest())
    fixture = fresh_fixture("main-120k", amount=120_000, passwords=passwords)
    bundle_a, transport_a, app_a = open_app_session(fixture, passwords, suffix="-a")
    request_key = "tenant-a:app-inbox:approve:PO-1:t04-p06"
    try:
        # --- discover (P-01, app side) ---
        names = set(app_a.discover())
        expected = {
            "host_read_query",
            "host_read_resolve",
            "host_business_invoke",
            "host_business_resume",
            "host_function_call",
            "host_business_record",
        }
        case(
            "S0-discover-app-surface",
            names == expected and PENDING_TOOL_NAME not in names and DECIDE_TOOL_NAME not in names,
            f"app surface={sorted(names)}",
        )

        # --- P-02 read projection -> app allowlist view ---
        views = app_a.list_orders()
        rendered = app_a.render_inbox()
        view_dicts = [v.as_dict() for v in views]
        case(
            "P02-list-allowlist-view",
            len(views) == 1
            and view_dicts
            == [{"id": "PO-1", "status": "PENDING", "amount": 120_000, "definition": d.ORDER}]
            and rendered == "PO-1 PENDING amount=120000 [procurement.purchase_order]",
            f"views={view_dicts} rendered={rendered!r}",
        )
        case(
            "P02-render-no-field-outside-allowlist",
            all(
                token not in rendered and token not in json.dumps(view_dicts)
                for token in ("ceiling", "reserved")
            ),
            "rendered inbox and view dicts carry only allowlisted fields",
        )

        # --- P-03 resolve by host handle, live ---
        resolved = app_a.resolve_order("PO-1")
        case(
            "P03-resolve-live",
            resolved.as_dict() == view_dicts[0],
            f"resolved={resolved.as_dict()}",
        )

        # --- P-05 preflight has no effect ---
        locator = issue_locator(transport_a, "s37t04-p06-issue")
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P05-preflight-no-effect",
            app_a.preflight_approval("PO-1", locator)
            and observe(fixture.business, fixture.layout) == before,  # type: ignore[attr-defined]
            "preflight passed; observer identical (no ledger/outbox)",
        )
    finally:
        bundle_a.close()

    # --- P-06 durable invoke in a NEW app session (same app build) ---
    bundle_b, transport_b, app_b = open_app_session(fixture, passwords, suffix="-b")
    execution_id = ""
    try:
        relisted = app_b.list_orders()
        case(
            "P06-new-session-relist",
            [v.as_dict() for v in relisted]
            == [{"id": "PO-1", "status": "PENDING", "amount": 120_000, "definition": d.ORDER}],
            "fresh login + fresh handle resolve to the same projected row",
        )
        outcome = app_b.request_approval(
            "PO-1",
            locator,
            reason="budget approval requested",
            request_key=request_key,
        )
        execution_id = outcome.execution_id or ""
        obs = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P06-invoke-pending",
            outcome.status == "AWAITING_APPROVAL" and bool(execution_id),
            f"status={outcome.status} execution_id_present={bool(execution_id)}",
        )
        case(
            "P06-observer-pending",
            tuple(po_row(obs)[3:6]) == ("PENDING", 120_000, 1)
            and tuple(budget_row(obs)[4:6]) == (0, 1)
            and len(obs.ledger) == 1
            and obs.ledger[0][-1] == "AWAITING_APPROVAL"
            and not obs.outbox
            and not obs.decisions,
            f"po={po_row(obs)} budget={budget_row(obs)} ledger={obs.ledger} outbox={len(obs.outbox)} decisions={len(obs.decisions)}",
        )
        case(
            "P06-render-pending",
            f"execution {request_key}: AWAITING_APPROVAL" in app_b.render_inbox(),
            f"rendered={app_b.render_inbox()!r}",
        )

        # --- C-04: another requester cannot take over the execution ---
        auto = make_requester_host(fixture, "automation", passwords, suffix="-c04")  # type: ignore[arg-type]
        try:
            cid = f"t04-x-{len(RESULTS)}"
            xreply = auto.workflow.dispatch(
                HostToolCall(cid, cid + "-use", RESUME_TOOL_NAME, {"execution_id": execution_id}),
                auto.grants(),  # type: ignore[arg-type]
            )
            cid = f"t04-xr-{len(RESULTS)}"
            rreply = auto.record.dispatch(
                HostToolCall(cid, cid + "-use", RECORD_TOOL_NAME, {"request_key": request_key}),
                auto.grants(),  # type: ignore[arg-type]
            )
            rbody = body_of(rreply) or {}
            obs_c = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
            case(
                "C04-cross-requester-resume-refused",
                refused(xreply, "resume refused") and not obs_c.decisions and not obs_c.outbox,
                f"texts={getattr(xreply, 'texts', ())}",
            )
            case(
                "C04-cross-requester-record-unknown",
                getattr(rreply, "is_error", True) is False
                and rbody.get("status") == "UNKNOWN"
                and "execution_id" not in rbody,
                f"body={rbody}",
            )
        finally:
            auto.close()

        # --- N-07: the app session itself cannot pending/decide ---
        fingerprint = approver_pending_fingerprint(
            fixture, passwords, bundle_b.resume_provider, execution_id
        )
        pend_attempt, decide_attempt = approval_attempt_as_app(bundle_b, execution_id, fingerprint)
        decision_count = len(observe(fixture.business, fixture.layout).decisions)  # type: ignore[attr-defined]
        case(
            "N07-app-cannot-pending-or-decide",
            bool(fingerprint)
            and refused(pend_attempt, "approval refused")
            and refused(decide_attempt, "approval refused")
            and decision_count == 0,
            f"pending_texts={getattr(pend_attempt, 'texts', ())} decide_texts={getattr(decide_attempt, 'texts', ())} decisions={decision_count}",
        )

        # --- P-07: real approver decides; no business write yet ---
        decided, pbody = approver_decide(
            fixture, passwords, bundle_b.resume_provider, execution_id, decision="approve"
        )
        pbody = pbody or {}
        material = pbody.get("material") if isinstance(pbody.get("material"), dict) else {}
        obs7 = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P07-approver-decide",
            getattr(decided, "is_error", True) is False
            and bool(pbody.get("intent_fingerprint"))
            and set(material) == {"objects", "comparisons", "manifest_digest"}
            and "callback_key" not in json.dumps(pbody)
            and len(obs7.decisions) == 1
            and tuple(po_row(obs7)[3:6]) == ("PENDING", 120_000, 1)
            and not obs7.outbox,
            f"decide_error={getattr(decided, 'is_error', None)} decisions={len(obs7.decisions)} po={po_row(obs7)[3:6]}",
        )
    finally:
        bundle_b.close()

    # --- P-08: app resumes in a fresh session; reconcile reads terminal ---
    bundle_c, _transport_c, app_c = open_app_session(fixture, passwords, suffix="-c")
    try:
        app_c.list_orders()
        resumed = app_c.resume_execution(execution_id)
        reconciled = app_c.reconcile(request_key)
        app_c.list_orders()
        obs8 = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P08-resume-record-committed",
            resumed.status == "COMMITTED"
            and reconciled.status == "COMMITTED"
            and reconciled.execution_id == execution_id
            and tuple(po_row(obs8)[3:6]) == ("APPROVED", 120_000, 2)
            and tuple(budget_row(obs8)[4:6]) == (120_000, 2)
            and len(obs8.outbox) == 1
            and obs8.ledger[0][-1] == "COMMITTED",
            f"resume={resumed.status} record={reconciled.status} po={po_row(obs8)[3:6]} budget={budget_row(obs8)[4:6]} outbox={len(obs8.outbox)}",
        )
        case(
            "P08-render-terminal",
            f"execution {request_key}: COMMITTED" in app_c.render_inbox()
            and "PO-1 APPROVED amount=120000" in app_c.render_inbox(),
            f"rendered={app_c.render_inbox()!r}",
        )
    finally:
        bundle_c.close()


def scenario_fast_journey(passwords: dict[str, str]) -> None:
    APP_DIGESTS.append(app_digest())
    fixture = fresh_fixture("fast-99999", amount=99_999, passwords=passwords)
    bundle, transport, app = open_app_session(fixture, passwords, suffix="-fast")
    try:
        views = app.list_orders()
        locator = issue_locator(transport, "s37t04-p09-issue")
        outcome = app.request_approval(
            "PO-1",
            locator,
            reason="budget approval requested",
            request_key="tenant-a:app-inbox:approve:PO-1:t04-p09",
        )
        obs = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P09-fast-commit-same-app",
            [v.amount for v in views] == [99_999]
            and outcome.status == "COMMITTED"
            and tuple(po_row(obs)[3:6]) == ("APPROVED", 99_999, 2)
            and tuple(budget_row(obs)[4:6]) == (99_999, 2)
            and len(obs.outbox) == 1
            and not obs.decisions,
            f"view_amounts={[v.amount for v in views]} status={outcome.status} po={po_row(obs)[3:6]} decisions={len(obs.decisions)}",
        )
        again = app.reconcile("tenant-a:app-inbox:approve:PO-1:t04-p09")
        case(
            "P09-reconcile-committed",
            again.status == "COMMITTED" and again.execution_id == outcome.execution_id,
            f"record={again.status}",
        )
    finally:
        bundle.close()


def scenario_reject_journey(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("reject-120k", amount=120_000, passwords=passwords)
    bundle, transport, app = open_app_session(fixture, passwords, suffix="-rej")
    request_key = "tenant-a:app-inbox:approve:PO-1:t04-rej"
    try:
        app.list_orders()
        locator = issue_locator(transport, "s37t04-rej-issue")
        outcome = app.request_approval(
            "PO-1", locator, reason="budget approval requested", request_key=request_key
        )
        execution_id = outcome.execution_id or ""
        case(
            "R1-invoke-pending-before-reject",
            outcome.status == "AWAITING_APPROVAL" and bool(execution_id),
            f"status={outcome.status}",
        )
        decided, _pbody = approver_decide(
            fixture, passwords, bundle.resume_provider, execution_id, decision="reject"
        )
        obs_r = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "R2-approver-reject-recorded",
            getattr(decided, "is_error", True) is False
            and len(obs_r.decisions) == 1
            and not obs_r.outbox,
            f"decide_error={getattr(decided, 'is_error', None)} decisions={len(obs_r.decisions)}",
        )
    finally:
        bundle.close()

    bundle2, _t2, app2 = open_app_session(fixture, passwords, suffix="-rej2")
    try:
        app2.list_orders()
        resume_status: str | None = None
        resume_sentence: str | None = None
        try:
            resume_status = app2.resume_execution(execution_id).status
        except HostRefused as exc:
            resume_sentence = exc.sentence
        reconciled = app2.reconcile(request_key)
        obs = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "R3-resume-after-reject-terminal-deny",
            (resume_status in ("REJECTED", "DENIED") or resume_sentence == "resume refused")
            and reconciled.status in ("REJECTED", "DENIED"),
            f"resume_status={resume_status} resume_sentence={resume_sentence!r} record={reconciled.status}",
        )
        terminal = reconciled.status
        case(
            "R4-observer-after-deny",
            tuple(po_row(obs)[3:6]) == ("PENDING", 120_000, 1)
            and tuple(budget_row(obs)[4:6]) == (0, 1)
            and not obs.outbox
            and len(obs.decisions) == 1,
            f"po={po_row(obs)[3:6]} budget={budget_row(obs)[4:6]} outbox={len(obs.outbox)} decisions={len(obs.decisions)} ledger={obs.ledger}",
        )
        case(
            "R5-render-deny",
            terminal in app2.render_inbox()
            and "AWAITING_APPROVAL" not in app2.render_inbox().split("execution", 1)[-1],
            f"rendered={app2.render_inbox()!r}",
        )
    finally:
        bundle2.close()


def scenario_fail_closed(passwords: dict[str, str]) -> None:
    # Wrong durable pin version -> invoke refused before handler (N-11 shape).
    fixture = fresh_fixture("wrong-pin", amount=120_000, passwords=passwords)
    bundle, transport, app = open_app_session(
        fixture, passwords, suffix="-pin", resolver_pin_version="2.1.0"
    )
    try:
        app.list_orders()
        locator = issue_locator(transport, "s37t04-wrongpin-issue")
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        begins = bundle.provider.begin_calls
        sentence = invoke_refused_with(app, "PO-1", locator, "t04-wrongpin-001")
        case(
            "F1-wrong-pin-durable-refused",
            sentence == "invoke refused"
            and bundle.provider.begin_calls == begins
            and observe(fixture.business, fixture.layout) == before,  # type: ignore[attr-defined]
            f"sentence={sentence!r} begin_delta={bundle.provider.begin_calls - begins}",
        )
    finally:
        bundle.close()

    # Order handle passed where the durable locator belongs -> refused (N-05 shape).
    fixture2 = fresh_fixture("handle-as-locator", amount=120_000, passwords=passwords)
    bundle2, transport2, app2 = open_app_session(fixture2, passwords, suffix="-hl")
    try:
        app2.list_orders()
        order_handle = raw_handle(transport2, d.ORDER, "PO-1")
        before = observe(fixture2.business, fixture2.layout)  # type: ignore[attr-defined]
        sentence = invoke_refused_with(app2, "PO-1", order_handle, "t04-hl-001")
        case(
            "F2-order-handle-as-locator-refused",
            sentence == "invoke refused" and observe(fixture2.business, fixture2.layout) == before,  # type: ignore[attr-defined]
            f"sentence={sentence!r} handle_present={bool(order_handle)}",
        )
    finally:
        bundle2.close()

    # Revoke query grant between list and resolve (N-03a shape).
    fixture3 = fresh_fixture("revoke-read", amount=120_000, passwords=passwords)
    bundle3, _t3, app3 = open_app_session(fixture3, passwords, suffix="-rr")
    try:
        app3.list_orders()
        before = observe(fixture3.business, fixture3.layout)  # type: ignore[attr-defined]
        revoke(fixture3, "query", d.ORDER, "read")
        sentence: str | None = None
        try:
            app3.resolve_order("PO-1")
        except HostRefused as exc:
            sentence = exc.sentence
        case(
            "F3-revoke-query-between-list-resolve",
            sentence == "read refused" and observe(fixture3.business, fixture3.layout) == before,  # type: ignore[attr-defined]
            f"sentence={sentence!r}",
        )
    finally:
        bundle3.close()

    # No read grant at all -> list refused, nothing rendered (fail closed).
    fixture4 = fresh_fixture("no-read-grant", amount=120_000, passwords=passwords)
    bundle4, _t4, app4 = open_app_session(fixture4, passwords, suffix="-nr")
    try:
        revoke(fixture4, "query", d.ORDER, "read")
        sentence = None
        try:
            app4.list_orders()
        except HostRefused as exc:
            sentence = exc.sentence
        case(
            "F4-no-read-grant-list-refused-empty-render",
            sentence == "read refused" and app4.render_inbox() == "",
            f"sentence={sentence!r} rendered={app4.render_inbox()!r}",
        )
    finally:
        bundle4.close()

    # Revoke invoke grant between preflight and invoke (N-03b shape).
    fixture5 = fresh_fixture("revoke-invoke", amount=120_000, passwords=passwords)
    bundle5, transport5, app5 = open_app_session(fixture5, passwords, suffix="-ri")
    try:
        app5.list_orders()
        locator = issue_locator(transport5, "s37t04-revokeinvoke-issue")
        preflight_ok = app5.preflight_approval("PO-1", locator)
        before = observe(fixture5.business, fixture5.layout)  # type: ignore[attr-defined]
        begins = bundle5.provider.begin_calls
        revoke(fixture5, "invoke", d.ROOT, APPROVAL_ACTION)
        sentence = invoke_refused_with(app5, "PO-1", locator, "t04-ri-001")
        case(
            "F5-revoke-invoke-between-preflight-invoke",
            preflight_ok
            and sentence == "invoke refused"
            and bundle5.provider.begin_calls == begins
            and observe(fixture5.business, fixture5.layout) == before,  # type: ignore[attr-defined]
            f"preflight={preflight_ok} sentence={sentence!r} begin_delta={bundle5.provider.begin_calls - begins}",
        )
    finally:
        bundle5.close()


def scenario_extra_keys(passwords: dict[str, str]) -> None:
    # N-09 inbound: one extra key per turn over a valid ordinary invoke shape.
    fixture = fresh_fixture("extra-keys", amount=120_000, passwords=passwords)
    bundle = make_requester_host(  # type: ignore[arg-type]
        fixture, "app", passwords, suffix="-xk", resources=both_resources()
    )
    try:
        cid = "t04-xk-q1"
        q1 = bundle.workflow.dispatch(
            HostToolCall(
                cid,
                cid + "-use",
                QUERY_TOOL_NAME,
                {"definition": d.ORDER, "limit": 10, "count": True},
            ),
            bundle.grants(),  # type: ignore[arg-type]
        )
        cid = "t04-xk-q2"
        q2 = bundle.workflow.dispatch(
            HostToolCall(
                cid,
                cid + "-use",
                QUERY_TOOL_NAME,
                {"definition": d.BUDGET, "limit": 10, "count": True},
            ),
            bundle.grants(),  # type: ignore[arg-type]
        )
        order_h = next(
            (str(r["handle"]) for r in (body_of(q1) or {}).get("rows", []) if isinstance(r, dict)),
            "",
        )
        budget_h = next(
            (str(r["handle"]) for r in (body_of(q2) or {}).get("rows", []) if isinstance(r, dict)),
            "",
        )
        base = {
            "order_handle": order_h,
            "budget_handle": budget_h,
            "reason": "budget approval requested",
            "request_key": "t04-xk-base",
        }
        variants: list[tuple[str, dict[str, object]]] = [
            ("status", {**base, "status": "APPROVED"}),
            ("amount", {**base, "amount": 1}),
            ("amount_minor", {**base, "amount_minor": 1}),
            (
                "definition-other-version",
                {**base, "definition": "procurement.approve_purchase_order@2.1.0"},
            ),
            ("tenant", {**base, "tenant": TENANT}),
        ]
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        begins = bundle.provider.begin_calls
        outcomes: list[str] = []
        for label, args in variants:
            cid = f"t04-xk-{label}"
            reply = bundle.workflow.dispatch(
                HostToolCall(cid, cid + "-use", INVOKE_TOOL_NAME, args),
                bundle.grants(),  # type: ignore[arg-type]
            )
            outcomes.append(label if refused(reply, "invoke refused") else f"{label}:UNEXPECTED")
        case(
            "F6-n09-extra-keys-refused",
            all(o == label for o, (label, _a) in zip(outcomes, variants, strict=True))
            and bundle.provider.begin_calls == begins
            and observe(fixture.business, fixture.layout) == before,  # type: ignore[attr-defined]
            f"outcomes={outcomes} begin_delta={bundle.provider.begin_calls - begins}",
        )
    finally:
        bundle.close()


def scenario_c06(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("c06-binding", amount=120_000, passwords=passwords)
    bundle, _transport, _app = open_app_session(fixture, passwords, suffix="-c06")
    try:
        own_ok = bundle.grants() is not None
        refused_as: str | None = None
        try:
            bundle.registry.authorize(  # type: ignore[attr-defined]
                bundle.ticket,
                child="s37t04-coordinator",
                channel="s37t04-coordinator-pipe",
            )
        except SessionRefused:
            refused_as = "SessionRefused"
        case(
            "C06-coordinator-binding-refused",
            own_ok and refused_as == "SessionRefused",
            f"own_binding_ok={own_ok} presented_under_coordinator={refused_as} app_binding=({bundle.child},{bundle.channel})",
        )
    finally:
        bundle.close()


def scenario_source_scan() -> None:
    source_path = Path(__file__).resolve().parent / "inbox_app.py"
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
        "C01-app-source-scan",
        not found and amount_branch is None and not forbidden_imports,
        f"banned_found={found} amount_comparison={bool(amount_branch)} forbidden_imports={forbidden_imports} imports={sorted(set(imported))}",
    )
    case(
        "C05-same-build-both-journeys",
        len(APP_DIGESTS) == 2 and APP_DIGESTS[0] == APP_DIGESTS[1] == app_digest(),
        f"main_digest={APP_DIGESTS[0][:16] if APP_DIGESTS else '-'} fast_digest={APP_DIGESTS[1][:16] if len(APP_DIGESTS) > 1 else '-'}",
    )


def main() -> int:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir(parents=True)
    passwords: dict[str, str] = {}
    scenarios = [
        scenario_main_journey,
        scenario_fast_journey,
        scenario_reject_journey,
        scenario_fail_closed,
        scenario_extra_keys,
        scenario_c06,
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
