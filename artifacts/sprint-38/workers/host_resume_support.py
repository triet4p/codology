# ruff: noqa: E402
"""Host restart/failure wiring for the S38-T05 resume runner.

Plays the trusted host parent like the T03/T04 supports, but drives
only restart and failure recovery through the governed toolsets: a
durable Budget locator issued in one session is resolved again under
reauthorization in fresh sessions (pending, then committed); a
fast-invoke commit whose acknowledgement is dropped after the real
SQLite commit leaves the caller with UNKNOWN and no execution
receipt, and a fresh session reconciles the same request key to
COMMITTED with no second commit on replay; and an error raised
between guarded writes mid-invoke rolls the whole unit back, leaving
no stored record, so the same request key commits exactly once on
retry. Every vector snapshots the independent observer around the
recovery step.
"""

from __future__ import annotations

from pathlib import Path

from host_deny_support import (
    body,
    call,
    fresh_fixture,
    handle_for,
    invoke_args,
    obs,
    query_budgets,
    query_orders,
    refused,
    texts_of,
)
from host_journey_support import Reporter, rec
from host_surface_evidence_support import (
    Bundle,
    DurableEnv,
    both_resources,
    make_durable,
    make_requester_host,
)
from host_surface_scenarios_main import budget_row, decide_approve, po_row

from codology.actions.binding import SessionPlan
from codology.actions.ledger import LedgerEntry, RequestScope
from codology.actions.ports import UnitOfWork
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit
from codology.host.authority.principal import PrincipalBoundary
from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.records import RECORD_TOOL_NAME
from codology.host.rpc import HostToolCall
from codology.host.workflow import RESUME_TOOL_NAME
from examples.conditional_approval import wiring
from examples.conditional_approval.host_acceptance_support import make_raw_provider

RESUME_VECTORS = (
    "resume-fresh-resolve-locator-after-restart",
    "resume-fresh-durable-invoke-pending",
    "resume-fresh-replay-same-execution-pin",
    "resume-fresh-resume-committed",
    "resume-fresh-record-after-commit",
    "resume-lost-receipt-unknown-but-committed",
    "resume-lost-receipt-reconcile-committed",
    "resume-lost-receipt-replay-no-second-commit",
    "resume-mid-invoke-error-rollback",
    "resume-mid-invoke-error-no-stored-record",
    "resume-mid-invoke-error-retry-commits-once",
)

_RECORD_COUNTER = 0
ACTION = "procurement.approve_purchase_order"
PIN = "2.0.0"


class _CountingResumeProvider(ResumeSQLiteProvider):
    """Count calls on the resume provider bound into the record toolset.

    The record/reconcile path executes through this instance (its
    ``lookup``), not through the invoke path's ``ProviderProbe``, so
    a nonzero lookup delta proves the replay really ran through the
    counted object while zero ``begin``/``resume_unit`` deltas prove
    it opened no write unit on that same object.
    """

    def __init__(self, provider: SQLiteProvider) -> None:
        super().__init__(provider)
        self.lookup_calls = 0
        self.begin_calls = 0
        self.resume_unit_calls = 0

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        self.lookup_calls += 1
        return super().lookup(scope, request_key)

    def begin(self, plan: SessionPlan) -> UnitOfWork:
        self.begin_calls += 1
        return super().begin(plan)

    def resume_unit(self) -> ResumeSQLiteUnit:
        self.resume_unit_calls += 1
        return super().resume_unit()


def record(bundle: Bundle, request_key: str) -> tuple[dict[str, object], object]:
    global _RECORD_COUNTER
    _RECORD_COUNTER += 1
    cid = f"t05-record-{_RECORD_COUNTER:03d}"
    reply = bundle.record.dispatch(
        HostToolCall(cid, cid + "-use", RECORD_TOOL_NAME, {"request_key": request_key}),
        bundle.grants(),  # type: ignore[arg-type]
    )
    return body(reply) or {}, reply


def _pending_ok(state: object, amount: int) -> bool:
    ledger = state.ledger  # type: ignore[attr-defined]
    return (
        tuple(po_row(state)[3:6]) == ("PENDING", amount, 1)  # type: ignore[arg-type]
        and tuple(budget_row(state)[4:6]) == (0, 1)  # type: ignore[arg-type]
        and len(ledger) == 1
        and ledger[0][2] == ACTION
        and ledger[0][5] == PIN
        and ledger[0][6] == "AWAITING_APPROVAL"
        and not state.outbox  # type: ignore[attr-defined]
    )


def _committed_ok(state: object, amount: int) -> bool:
    ledger = state.ledger  # type: ignore[attr-defined]
    return (
        tuple(po_row(state)[3:6]) == ("APPROVED", amount, 2)  # type: ignore[arg-type]
        and tuple(budget_row(state)[4:6]) == (amount, 2)  # type: ignore[arg-type]
        and len(ledger) == 1
        and ledger[0][2] == ACTION
        and ledger[0][5] == PIN
        and ledger[0][6] == "COMMITTED"
        and len(state.outbox) == 1  # type: ignore[attr-defined]
    )


def _pin_of(state: object) -> object:
    ledger = state.ledger  # type: ignore[attr-defined]
    return ledger[0][5] if ledger else None


def _resolve_locator(durable: DurableEnv, bundle: Bundle, locator: str) -> object | None:
    try:
        snapshot = durable.resolver.authority.snapshot(
            bundle.policy,
            bundle.ticket,  # type: ignore[arg-type]
            child=bundle.child,
            channel=bundle.channel,
            declared={},
            boundary=PrincipalBoundary(bundle.policy),
        )
        return durable.resolver.resolve(
            locator,
            snapshot=snapshot,
            expected_definition=wiring.BUDGET_KEY,
            revision="exact",
        )
    except Exception:
        return None


# --- fresh session after restart ----------------------------------------------


def _fresh_session_durable(reporter: Reporter, run_root: Path, passwords: dict[str, str]) -> None:
    fixture = fresh_fixture(reporter, run_root, "resume-fresh-durable", passwords, amount=120_000)
    request_key = "tenant-a:app-inbox:approve:PO-1:t05-fresh"
    issuer_bundle = make_requester_host(fixture, "app", passwords, suffix="-t05a1")
    try:
        locator = make_durable(fixture, issuer_bundle).issuer.issue("t05-fresh-issue")
    finally:
        issuer_bundle.close()

    execution_id = ""
    bundle2 = make_requester_host(fixture, "app", passwords, suffix="-t05a2")
    try:
        durable2 = make_durable(fixture, bundle2)
        resolved = _resolve_locator(durable2, bundle2, locator)
        values = dict(resolved.values) if resolved is not None else {}  # type: ignore[attr-defined]
        rec(
            reporter,
            "resume-fresh-resolve-locator-after-restart",
            resolved is not None
            and resolved.key == "B-1"  # type: ignore[attr-defined]
            and resolved.definition == wiring.BUDGET_KEY  # type: ignore[attr-defined]
            and resolved.revision == 1  # type: ignore[attr-defined]
            and values == {"ceiling": 1_000_000, "reserved": 0},
            f"resolved_key={getattr(resolved, 'key', None)} "
            f"revision={getattr(resolved, 'revision', None)} values={values} "
            "reauthorized=fresh_session_snapshot",
        )
        order = handle_for(query_orders(bundle2), "PO-1")
        reply = durable2.invoker.invoke(
            locator,
            order,
            reason="budget approval requested",
            request_key=request_key,
            grants=bundle2.grants(),
        )
        ibody = body(reply) or {}
        execution_id = str(ibody.get("execution_id", ""))
        state = obs(fixture)
        rec(
            reporter,
            "resume-fresh-durable-invoke-pending",
            getattr(reply, "is_error", True) is False
            and ibody.get("status") == "AWAITING_APPROVAL"
            and bool(execution_id)
            and _pending_ok(state, 120_000),
            f"status={ibody.get('status')} pin={_pin_of(state)} "
            f"execution_present={bool(execution_id)}",
        )
    finally:
        bundle2.close()

    if not execution_id:
        for vector in (
            "resume-fresh-replay-same-execution-pin",
            "resume-fresh-resume-committed",
            "resume-fresh-record-after-commit",
        ):
            rec(reporter, vector, False, "no execution_id from durable invoke")
        return

    bundle3 = make_requester_host(fixture, "app", passwords, suffix="-t05a3")
    try:
        durable3 = make_durable(fixture, bundle3)
        resolved3 = _resolve_locator(durable3, bundle3, locator)
        order3 = handle_for(query_orders(bundle3), "PO-1")
        before = obs(fixture)
        begins = bundle3.provider.begin_calls
        replay = durable3.invoker.invoke(
            locator,
            order3,
            reason="budget approval requested",
            request_key=request_key,
            grants=bundle3.grants(),
        )
        rbody = body(replay) or {}
        state3 = obs(fixture)
        rec(
            reporter,
            "resume-fresh-replay-same-execution-pin",
            resolved3 is not None
            and getattr(resolved3, "revision", None) == 1
            and getattr(replay, "is_error", True) is False
            and rbody.get("status") == "AWAITING_APPROVAL"
            and rbody.get("execution_id") == execution_id
            and _pending_ok(state3, 120_000)
            and state3 == before,
            f"replay={rbody.get('status')} "
            f"same_execution={rbody.get('execution_id') == execution_id} "
            f"pin={_pin_of(state3)} observer_unchanged={state3 == before} "
            f"begin_delta={bundle3.provider.begin_calls - begins}",
        )
        decided, _pbody = decide_approve(fixture, passwords, bundle3.resume_provider, execution_id)
        decided_ok = getattr(decided, "is_error", True) is False
    finally:
        bundle3.close()

    bundle4 = make_requester_host(fixture, "app", passwords, suffix="-t05a4")
    try:
        resumed = call(bundle4, RESUME_TOOL_NAME, {"execution_id": execution_id})
        rsbody = body(resumed) or {}
        state4 = obs(fixture)
        rec(
            reporter,
            "resume-fresh-resume-committed",
            decided_ok
            and getattr(resumed, "is_error", True) is False
            and rsbody.get("status") == "COMMITTED"
            and rsbody.get("execution_id") == execution_id
            and _committed_ok(state4, 120_000)
            and len(state4.decisions) == 1,  # type: ignore[attr-defined]
            f"resume={rsbody.get('status')} pin={_pin_of(state4)} "
            f"decisions={len(state4.decisions)}",  # type: ignore[attr-defined]
        )
        before_record = obs(fixture)
        recorded, _rreply = record(bundle4, request_key)
        state5 = obs(fixture)
        rec(
            reporter,
            "resume-fresh-record-after-commit",
            recorded.get("status") == "COMMITTED"
            and recorded.get("execution_id") == execution_id
            and recorded.get("action") == ACTION
            and recorded.get("replayed") is True
            and _pin_of(state5) == PIN
            and state5 == before_record,
            f"record={recorded.get('status')} same_execution="
            f"{recorded.get('execution_id') == execution_id} pin={_pin_of(state5)} "
            f"observer_unchanged={state5 == before_record}",
        )
    finally:
        bundle4.close()


# --- confirmation lost at the commit boundary ---------------------------------


def _lost_receipt(reporter: Reporter, run_root: Path, passwords: dict[str, str]) -> None:
    fixture = fresh_fixture(reporter, run_root, "resume-lost-receipt", passwords, amount=99_999)
    request_key = "t05-lost-receipt"
    raw = make_raw_provider(fixture, lost_fast_ack=True)
    bundle = make_requester_host(
        fixture, "app", passwords, suffix="-t05b1", resources=both_resources(), raw_provider=raw
    )
    committed: object = None
    try:
        order = handle_for(query_orders(bundle), "PO-1")
        budget = handle_for(query_budgets(bundle), "B-1")
        reply = call(bundle, INVOKE_TOOL_NAME, invoke_args(order, budget, request_key))
        rbody = body(reply) or {}
        committed = obs(fixture)
        rec(
            reporter,
            "resume-lost-receipt-unknown-but-committed",
            rbody.get("status") == "UNKNOWN"
            and "execution_id" not in rbody
            and _committed_ok(committed, 99_999),
            f"reply_status={rbody.get('status')} execution_in_reply={'execution_id' in rbody} "
            f"observer_status={committed.ledger[0][6] if committed.ledger else None} "  # type: ignore[attr-defined]
            f"pin={_pin_of(committed)}",
        )
    finally:
        bundle.close()

    raw2 = make_raw_provider(fixture)
    counting = _CountingResumeProvider(raw2)
    bundle2 = make_requester_host(
        fixture,
        "app",
        passwords,
        suffix="-t05b2",
        resources=both_resources(),
        raw_provider=raw2,
        resume_provider=counting,
    )
    try:
        lookups_before_first = counting.lookup_calls
        first, _first_reply = record(bundle2, request_key)
        execution_id = str(first.get("execution_id", ""))
        state = obs(fixture)
        rec(
            reporter,
            "resume-lost-receipt-reconcile-committed",
            first.get("status") == "COMMITTED"
            and bool(execution_id)
            and first.get("action") == ACTION
            and counting.lookup_calls > lookups_before_first
            and _committed_ok(state, 99_999)
            and state == committed,
            f"record={first.get('status')} execution_present={bool(execution_id)} "
            f"pin={_pin_of(state)} observer_unchanged={state == committed} "
            f"lookup_delta_first={counting.lookup_calls - lookups_before_first}",
        )
        before_second = obs(fixture)
        lookups_before_second = counting.lookup_calls
        begins_before_second = counting.begin_calls
        units_before_second = counting.resume_unit_calls
        second, _second_reply = record(bundle2, request_key)
        state2 = obs(fixture)
        rec(
            reporter,
            "resume-lost-receipt-replay-no-second-commit",
            second.get("status") == "COMMITTED"
            and second.get("execution_id") == execution_id
            and counting.lookup_calls > lookups_before_second
            and counting.begin_calls == begins_before_second
            and counting.resume_unit_calls == units_before_second
            and len(state2.ledger) == 1  # type: ignore[attr-defined]
            and state2 == before_second
            and state2 == committed,
            f"replay={second.get('status')} same_execution="
            f"{second.get('execution_id') == execution_id} "
            f"lookup_delta_second={counting.lookup_calls - lookups_before_second} "
            f"begin_delta_second={counting.begin_calls - begins_before_second} "
            f"resume_unit_delta_second={counting.resume_unit_calls - units_before_second} "
            f"ledger_rows={len(state2.ledger)} "  # type: ignore[attr-defined]
            f"observer_unchanged_second={state2 == before_second}",
        )
    finally:
        bundle2.close()


# --- error mid-invoke ----------------------------------------------------------


def _mid_invoke_error(reporter: Reporter, run_root: Path, passwords: dict[str, str]) -> None:
    fixture = fresh_fixture(reporter, run_root, "resume-mid-error", passwords, amount=99_999)
    request_key = "t05-mid-invoke-error"
    bundle = make_requester_host(
        fixture, "app", passwords, suffix="-t05c1", resources=both_resources()
    )
    try:
        order = handle_for(query_orders(bundle), "PO-1")
        budget = handle_for(query_budgets(bundle), "B-1")
        before = obs(fixture)
        stages: list[int] = []

        def fail_on_second_write(_statement: object) -> None:
            stages.append(1)
            if len(stages) == 2:
                raise RuntimeError("simulated mid-invoke write failure")

        bundle.raw_provider.write_observer = fail_on_second_write  # type: ignore[attr-defined]
        reply = call(bundle, INVOKE_TOOL_NAME, invoke_args(order, budget, request_key))
        after = obs(fixture)
        rec(
            reporter,
            "resume-mid-invoke-error-rollback",
            len(stages) >= 2 and refused(reply, "invoke refused") and after == before,
            f"stages={len(stages)} texts={texts_of(reply)} observer_unchanged={after == before}",
        )
        recorded, _rreply = record(bundle, request_key)
        rec(
            reporter,
            "resume-mid-invoke-error-no-stored-record",
            recorded.get("status") == "UNKNOWN" and obs(fixture) == before,
            f"record={recorded.get('status')} observer_unchanged={obs(fixture) == before}",
        )
    finally:
        bundle.close()

    bundle2 = make_requester_host(
        fixture, "app", passwords, suffix="-t05c2", resources=both_resources()
    )
    try:
        order2 = handle_for(query_orders(bundle2), "PO-1")
        budget2 = handle_for(query_budgets(bundle2), "B-1")
        begins = bundle2.provider.begin_calls
        retry = call(bundle2, INVOKE_TOOL_NAME, invoke_args(order2, budget2, request_key))
        rbody = body(retry) or {}
        state = obs(fixture)
        rec(
            reporter,
            "resume-mid-invoke-error-retry-commits-once",
            getattr(retry, "is_error", True) is False
            and rbody.get("status") == "COMMITTED"
            and rbody.get("deduplicated") is False
            and _committed_ok(state, 99_999),
            f"retry={rbody.get('status')} deduplicated={rbody.get('deduplicated')} "
            f"pin={_pin_of(state)} begin_delta={bundle2.provider.begin_calls - begins}",
        )
    finally:
        bundle2.close()


def run_resume_vectors(reporter: Reporter, *, run_root: Path, passwords: dict[str, str]) -> None:
    _fresh_session_durable(reporter, run_root, passwords)
    _lost_receipt(reporter, run_root, passwords)
    _mid_invoke_error(reporter, run_root, passwords)
