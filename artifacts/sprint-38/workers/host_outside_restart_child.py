# ruff: noqa: E402
"""Two-process outside-checkout restart child for the S38-T09 evidence lane.

This script is copied by the parent runner into a harness directory under a
real directory outside the checkout, next to copies of the S37 host-surface
support modules. It is launched with the installed candidate interpreter in
isolated mode (``-I``), with the staged consumer app (examples plus wiring)
and this harness directory inserted explicitly. ``codology`` itself is only
available from the installed environment's site-packages.

Mode ``A`` creates the conditional-approval fixture, provisions the lab
subjects, issues a durable Budget locator, invokes it so the execution is
pending (``AWAITING_APPROVAL``), writes a handoff record inside the run
directory, closes every bundle and exits. Mode ``B`` is a fresh process: it
reopens the same fixture files, opens a new session, re-resolves the durable
locator under a fresh authorization snapshot, replays the invoke (same
execution, observer unchanged), approves, resumes to one committed ledger
row, and replays the record lookup with no second commit (observer
unchanged). Both modes print one ``RESULT`` JSON line carrying only the
probe facts and check booleans the parent runner declassifies.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import cast

_INITIAL_SYS_PATH = list(sys.path)
FIXTURE_NAME = "outside-restart"
AMOUNT = 120_000
REQUEST_KEY = "tenant-a:app-inbox:approve:PO-1:t09-outside"
ACTION = "procurement.approve_purchase_order"
PIN = "2.0.0"
_COUNTER = 0


def _call_id() -> str:
    global _COUNTER
    _COUNTER += 1
    return f"t09-{_COUNTER:03d}"


def _body(reply: object) -> dict[str, object] | None:
    texts = getattr(reply, "texts", ())
    if not texts:
        return None
    try:
        value = json.loads(str(texts[0]))
    except (TypeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _call(bundle: object, tool: str, arguments: dict[str, object]) -> object:
    cid = _call_id()
    from codology.host.rpc import HostToolCall

    return bundle.workflow.dispatch(  # type: ignore[attr-defined]
        HostToolCall(cid, cid + "-use", tool, arguments),
        bundle.grants(),  # type: ignore[attr-defined]
    )


def _handle_for(reply: object, key: str) -> str:
    payload = _body(reply) or {}
    rows = payload.get("rows")
    if not isinstance(rows, list):
        return ""
    for row in rows:
        if isinstance(row, dict) and row.get("key") == key:
            return str(row.get("handle", ""))
    return ""


def _summary(state: object) -> dict[str, object]:
    ledger = state.ledger  # type: ignore[attr-defined]
    orders = state.orders  # type: ignore[attr-defined]
    budgets = state.budgets  # type: ignore[attr-defined]
    digest = hashlib.sha256(
        repr(
            (
                orders,
                budgets,
                ledger,
                state.decisions,
                state.audit,
                state.resume_outcomes,
                state.outbox,
            )
        ).encode()
    ).hexdigest()[:16]
    return {
        "digest": digest,
        "ledger_rows": len(ledger),
        "ledger_status": ledger[0][6] if ledger else None,
        "ledger_pin": ledger[0][5] if ledger else None,
        "ledger_action": ledger[0][2] if ledger else None,
        "decisions": len(state.decisions),  # type: ignore[attr-defined]
        "outbox_rows": len(state.outbox),  # type: ignore[attr-defined]
        "po_status": orders[0][3] if orders else None,
        "po_amount": orders[0][4] if orders else None,
        "po_version": orders[0][5] if orders else None,
        "budget_reserved": budgets[0][4] if budgets else None,
        "budget_version": budgets[0][5] if budgets else None,
    }


def _pending_ok(state: object) -> bool:
    from host_surface_scenarios_main import budget_row, po_row

    ledger = state.ledger  # type: ignore[attr-defined]
    return (
        tuple(po_row(state)[3:6]) == ("PENDING", AMOUNT, 1)
        and tuple(budget_row(state)[4:6]) == (0, 1)
        and len(ledger) == 1
        and ledger[0][2] == ACTION
        and ledger[0][5] == PIN
        and ledger[0][6] == "AWAITING_APPROVAL"
        and not state.outbox  # type: ignore[attr-defined]
    )


def _committed_ok(state: object) -> bool:
    from host_surface_scenarios_main import budget_row, po_row

    ledger = state.ledger  # type: ignore[attr-defined]
    return (
        tuple(po_row(state)[3:6]) == ("APPROVED", AMOUNT, 2)
        and tuple(budget_row(state)[4:6]) == (AMOUNT, 2)
        and len(ledger) == 1
        and ledger[0][2] == ACTION
        and ledger[0][5] == PIN
        and ledger[0][6] == "COMMITTED"
        and len(state.outbox) == 1  # type: ignore[attr-defined]
        and len(state.decisions) == 1  # type: ignore[attr-defined]
    )


def _resolve_locator(durable: object, bundle: object, locator: str) -> object | None:
    from codology.host.authority.principal import PrincipalBoundary
    from examples.conditional_approval import wiring

    try:
        snapshot = durable.resolver.authority.snapshot(  # type: ignore[attr-defined]
            bundle.policy,  # type: ignore[attr-defined]
            bundle.ticket,  # type: ignore[attr-defined]
            child=bundle.child,  # type: ignore[attr-defined]
            channel=bundle.channel,  # type: ignore[attr-defined]
            declared={},
            boundary=PrincipalBoundary(bundle.policy),  # type: ignore[attr-defined]
        )
        return durable.resolver.resolve(  # type: ignore[attr-defined]
            locator,
            snapshot=snapshot,
            expected_definition=wiring.BUDGET_KEY,
            revision="exact",
        )
    except Exception:
        return None


def _run_a(args: argparse.Namespace, passwords: dict[str, str]) -> dict[str, object]:
    from host_surface_evidence_support import make_durable, make_requester_host, provision_subjects

    from examples.conditional_approval.host_acceptance_observer import observe
    from examples.conditional_approval.host_acceptance_support import make_fixture

    run_root = args.run_root
    fixture = make_fixture(run_root / "fixtures", FIXTURE_NAME, amount=AMOUNT, layout="standard")
    provision_subjects(fixture, passwords)
    bundle = make_requester_host(fixture, "app", passwords, suffix="-t09a")
    execution_id = ""
    status: object = None
    pending_ok = False
    observer: dict[str, object] = {}
    try:
        durable = make_durable(fixture, bundle)
        locator = durable.issuer.issue("t09-outside-issue")
        from codology.host.business import QUERY_TOOL_NAME
        from examples.conditional_approval import declarations as d

        order = _handle_for(
            _call(bundle, QUERY_TOOL_NAME, {"definition": d.ORDER, "limit": 10, "count": True}),
            "PO-1",
        )
        reply = durable.invoker.invoke(
            locator,
            order,
            reason="budget approval requested",
            request_key=REQUEST_KEY,
            grants=bundle.grants(),
        )
        ibody = _body(reply) or {}
        status = ibody.get("status")
        execution_id = str(ibody.get("execution_id", ""))
        state = observe(fixture.business, fixture.layout)
        pending_ok = bool(execution_id) and _pending_ok(state)
        observer = _summary(state)
        handoff = {
            "locator": locator,
            "execution_id": execution_id,
            "request_key": REQUEST_KEY,
            "amount": AMOUNT,
        }
        (run_root / "handoff.json").write_text(
            json.dumps(handoff, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        ok = (
            getattr(reply, "is_error", True) is False
            and status == "AWAITING_APPROVAL"
            and pending_ok
        )
    finally:
        bundle.close()
    return {
        "ok": ok,
        "status": status,
        "execution_id": execution_id,
        "locator_present": bool(locator),
        "locator_fingerprint": "sha256:" + hashlib.sha256(locator.encode()).hexdigest()[:12],
        "request_key": REQUEST_KEY,
        "pending_ok": pending_ok,
        "observer": observer,
    }


def _run_b(args: argparse.Namespace, passwords: dict[str, str]) -> dict[str, object]:
    from host_surface_evidence_support import make_durable, make_requester_host
    from host_surface_scenarios_main import decide_approve

    from examples.conditional_approval import declarations as d
    from examples.conditional_approval import wiring
    from examples.conditional_approval.host_acceptance_observer import observe
    from examples.conditional_approval.host_acceptance_support import Fixture

    run_root = args.run_root
    handoff = cast(
        dict[str, object],
        json.loads((run_root / "handoff.json").read_text(encoding="utf-8")),
    )
    locator = str(handoff["locator"])
    execution_id = str(handoff["execution_id"])
    request_key = str(handoff["request_key"])
    case_root = run_root / "fixtures" / FIXTURE_NAME
    fixture = Fixture(
        case_root,
        case_root / "business.sqlite3",
        case_root / "authority.sqlite3",
        "standard",
    )
    bundle = make_requester_host(fixture, "app", passwords, suffix="-t09b")
    resolved_info: dict[str, object] = {}
    replay_status: object = None
    replay_same = False
    replay_observer_equal = False
    decided_ok = False
    resume_status: object = None
    committed_ok = False
    record_info: dict[str, object] = {}
    record_observer_equal = False
    observer: dict[str, object] = {}
    try:
        durable = make_durable(fixture, bundle)
        resolved = _resolve_locator(durable, bundle, locator)
        if resolved is not None:
            resolved_info = {
                "key": getattr(resolved, "key", None),
                "definition": str(getattr(resolved, "definition", "")),
                "revision": getattr(resolved, "revision", None),
                "values": dict(resolved.values),  # type: ignore[attr-defined]
            }
        from codology.host.business import QUERY_TOOL_NAME
        from codology.host.records import RECORD_TOOL_NAME
        from codology.host.rpc import HostToolCall
        from codology.host.workflow import RESUME_TOOL_NAME

        before = observe(fixture.business, fixture.layout)
        order = _handle_for(
            _call(bundle, QUERY_TOOL_NAME, {"definition": d.ORDER, "limit": 10, "count": True}),
            "PO-1",
        )
        replay = durable.invoker.invoke(
            locator,
            order,
            reason="budget approval requested",
            request_key=request_key,
            grants=bundle.grants(),
        )
        rbody = _body(replay) or {}
        replay_status = rbody.get("status")
        replay_same = (
            getattr(replay, "is_error", True) is False
            and str(rbody.get("execution_id", "")) == execution_id
        )
        after_replay = observe(fixture.business, fixture.layout)
        replay_observer_equal = after_replay == before

        decided, _pbody = decide_approve(fixture, passwords, bundle.resume_provider, execution_id)
        decided_ok = getattr(decided, "is_error", True) is False

        resumed = _call(bundle, RESUME_TOOL_NAME, {"execution_id": execution_id})
        resume_status = (_body(resumed) or {}).get("status")
        after_resume = observe(fixture.business, fixture.layout)
        committed_ok = _committed_ok(after_resume)

        cid = _call_id()
        recorded_reply = bundle.record.dispatch(
            HostToolCall(cid, cid + "-use", RECORD_TOOL_NAME, {"request_key": request_key}),
            bundle.grants(),
        )
        record_info = _body(recorded_reply) or {}
        after_record = observe(fixture.business, fixture.layout)
        record_observer_equal = after_record == after_resume
        observer = _summary(after_record)
        resolved_definition_ok = resolved_info.get("definition") == str(wiring.BUDGET_KEY)
        ok = (
            resolved_info.get("key") == "B-1"
            and resolved_definition_ok
            and resolved_info.get("revision") == 1
            and resolved_info.get("values") == {"ceiling": 1_000_000, "reserved": 0}
            and replay_same
            and replay_status == "AWAITING_APPROVAL"
            and replay_observer_equal
            and decided_ok
            and resume_status == "COMMITTED"
            and committed_ok
            and record_info.get("status") == "COMMITTED"
            and record_info.get("execution_id") == execution_id
            and record_info.get("replayed") is True
            and record_observer_equal
        )
    finally:
        bundle.close()
    return {
        "ok": ok,
        "execution_id": execution_id,
        "resolved": resolved_info,
        "replay_status": replay_status,
        "replay_same_execution": replay_same,
        "replay_observer_equal": replay_observer_equal,
        "decided_ok": decided_ok,
        "resume_status": resume_status,
        "committed_ok": committed_ok,
        "record_status": record_info.get("status"),
        "record_same_execution": record_info.get("execution_id") == execution_id,
        "record_replayed": record_info.get("replayed"),
        "record_observer_equal": record_observer_equal,
        "observer": observer,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Outside-checkout restart child process")
    parser.add_argument("--mode", choices=("A", "B"), required=True)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--staged-app", type=Path, required=True)
    parser.add_argument("--checkout-root", type=Path, required=True)
    args = parser.parse_args()

    harness_dir = Path(__file__).resolve().parent
    for entry in (str(args.staged_app), str(harness_dir)):
        if entry not in sys.path:
            sys.path.insert(0, entry)

    import codology

    passwords = cast(dict[str, str], json.loads(os.environ["CODOLOGY_T09_PASSWORDS_JSON"]))
    result = _run_a(args, passwords) if args.mode == "A" else _run_b(args, passwords)
    origin = Path(str(codology.__file__)).resolve()
    checkout = args.checkout_root.resolve()
    result.update(
        {
            "mode": args.mode,
            "pid": os.getpid(),
            "origin": str(origin),
            "origin_outside_checkout": not origin.is_relative_to(checkout),
            "prefix": str(Path(sys.prefix).resolve()),
            "initial_sys_path": _INITIAL_SYS_PATH,
            "checkout_in_initial_sys_path": any(
                Path(entry).resolve().is_relative_to(checkout)
                for entry in _INITIAL_SYS_PATH
                if entry
            ),
            "examples_origin": str(Path(__import__("examples").__file__).resolve()),
        }
    )
    print("RESULT " + json.dumps(result, sort_keys=True))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
