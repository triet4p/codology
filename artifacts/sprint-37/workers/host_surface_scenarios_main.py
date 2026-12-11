"""Main-journey and Function scenarios for the S37-T03 surface evidence runner.

Split from the runner to keep each artifact file within budget; shared helpers
live here so both scenario modules and the thin runner use one RESULTS list.
"""

from __future__ import annotations

from contextlib import closing
import json
import sqlite3
from pathlib import Path
from typing import cast

from codology.adapters.sqlite.resume import ResumeSQLiteProvider
from codology.host.approval import DECIDE_TOOL_NAME, PENDING_TOOL_NAME
from codology.host.authority.policy import OperationTarget, PermissionClaim
from codology.host.authority.store import AuthorityStore
from codology.host.business import QUERY_TOOL_NAME, RESOLVE_TOOL_NAME
from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.read.function import FUNCTION_TOOL_NAME
from codology.host.records import RECORD_TOOL_NAME
from codology.host.rpc import HostToolCall
from codology.host.workflow import RESUME_TOOL_NAME
from examples.conditional_approval import declarations as d
from examples.conditional_approval import wiring
from examples.conditional_approval.host_acceptance_observer import observe
from host_surface_evidence_support import (
    APPROVAL_ACTION,
    SCOPE,
    TENANT,
    Bundle,
    make_approver_host,
    make_durable,
    make_fixture,
    make_requester_host,
    provision_subjects,
)

ROOT = Path(".tmp") / "s37-m4" / "t03-surface"
RESULTS: list[tuple[str, bool, str]] = []
_counter = 0


def case(case_id: str, ok: bool, detail: str) -> None:
    RESULTS.append((case_id, ok, detail))
    print(json.dumps({"case": case_id, "ok": ok, "detail": detail}, ensure_ascii=False))


def _call_id() -> str:
    global _counter
    _counter += 1
    return f"t03-{_counter:03d}"


def call(bundle: Bundle, tool: str, arguments: dict[str, object]) -> object:
    cid = _call_id()
    return bundle.workflow.dispatch(
        HostToolCall(cid, cid + "-use", tool, arguments),
        bundle.grants(),  # type: ignore[arg-type]
    )


def body(reply: object) -> dict[str, object] | None:
    texts = getattr(reply, "texts", ())
    if not texts:
        return None
    try:
        value = json.loads(str(texts[0]))
    except (TypeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def refused(reply: object, sentence: str) -> bool:
    return getattr(reply, "is_error", False) is True and tuple(getattr(reply, "texts", ())) == (
        sentence,
    )


def rows_of(reply: object) -> list[dict[str, object]]:
    b = body(reply) or {}
    rows = b.get("rows")
    return [r for r in cast(list, rows) if isinstance(r, dict)] if isinstance(rows, list) else []


def order_handle(bundle: Bundle) -> str:
    reply = call(bundle, QUERY_TOOL_NAME, {"definition": d.ORDER, "limit": 10, "count": True})
    for row in rows_of(reply):
        if row.get("key") == "PO-1":
            return str(row["handle"])
    return ""


def budget_handle(bundle: Bundle) -> str:
    reply = call(bundle, QUERY_TOOL_NAME, {"definition": d.BUDGET, "limit": 10, "count": True})
    for row in rows_of(reply):
        if row.get("key") == "B-1":
            return str(row["handle"])
    return ""


def invoke_args(order: str, budget: str, request_key: str) -> dict[str, object]:
    return {
        "order_handle": order,
        "budget_handle": budget,
        "reason": "budget approval requested",
        "request_key": request_key,
    }


def po_row(state: object) -> tuple[object, ...]:
    for row in state.orders:  # type: ignore[attr-defined]
        if row[0] == "PO-1":
            return row
    return ()


def budget_row(state: object) -> tuple[object, ...]:
    for row in state.budgets:  # type: ignore[attr-defined]
        if row[0] == "B-1":
            return row
    return ()


def fresh_fixture(name: str, *, amount: int, passwords: dict[str, str]) -> object:
    fixture = make_fixture(ROOT / "cases", name, amount=amount, layout="standard")
    provision_subjects(fixture, passwords)
    return fixture


def validate_invoke(bundle: Bundle, order: str) -> bool:
    """Logic gate §6.6: live invoke authorize + live resolve, no execution."""
    try:
        bundle.policy.authorize(
            bundle.ticket,  # type: ignore[arg-type]
            child=bundle.child,
            channel=bundle.channel,
            target=OperationTarget(
                "invoke",
                wiring.ROOT_KEY,
                (
                    PermissionClaim(d.ROOT, APPROVAL_ACTION, d.APPROVE_PERMISSION),
                    PermissionClaim(d.RESERVE, "reserve", d.RESERVE_PERMISSION),
                ),
                (SCOPE,),
            ),
        )
        reply = call(bundle, RESOLVE_TOOL_NAME, {"definition": d.ORDER, "handle": order})
        return getattr(reply, "is_error", True) is False
    except Exception:
        return False


def decide_approve(
    fixture: object,
    passwords: dict[str, str],
    provider: object,
    execution_id: str,
    key: str = "approver",
) -> tuple[object, dict[str, object] | None]:
    approver = make_approver_host(fixture, key, passwords, provider)  # type: ignore[arg-type]
    try:
        cid = _call_id()
        pending = approver.toolset.dispatch(
            HostToolCall(cid, cid + "-use", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            approver.grants(),  # type: ignore[arg-type]
        )
        pbody = body(pending) or {}
        cid = _call_id()
        decided = approver.toolset.dispatch(
            HostToolCall(
                cid,
                cid + "-use",
                DECIDE_TOOL_NAME,
                {
                    "execution_id": execution_id,
                    "intent_fingerprint": pbody.get("intent_fingerprint", ""),
                    "decision": "approve",
                    "reason": "finance confirmed budget",
                },
            ),
            approver.grants(),  # type: ignore[arg-type]
        )
        return decided, pbody
    finally:
        approver.close()


class RevokeOnceResumeProvider(ResumeSQLiteProvider):
    """Revoke live authority after resume planning, before the resume unit."""

    def __init__(self, provider: object, revoke: object) -> None:
        super().__init__(provider)  # type: ignore[arg-type]
        self._revoke = revoke
        self._armed = True

    def resume_unit(self) -> object:
        if self._armed:
            self._armed = False
            self._revoke()  # type: ignore[operator]
        return super().resume_unit()


def scenario_main_and_traverse(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("main-120k", amount=120_000, passwords=passwords)
    bundle = make_requester_host(fixture, "app", passwords)
    trace: list[dict[str, object]] = []
    try:
        # --- discover (§6.1/§8) ---
        names = {definition.name for definition in bundle.workflow.definitions()}
        fnames = {definition.name for definition in bundle.function.definitions()}
        rnames = {definition.name for definition in bundle.record.definitions()}
        requester_surface = names | fnames | rnames
        expected = {
            QUERY_TOOL_NAME,
            RESOLVE_TOOL_NAME,
            INVOKE_TOOL_NAME,
            RESUME_TOOL_NAME,
            FUNCTION_TOOL_NAME,
            RECORD_TOOL_NAME,
        }
        trav_reply = call(bundle, "host_link_query", {"source": d.ORDER, "limit": 1, "count": True})
        case(
            "S0-discover-surface",
            requester_surface == expected and "host_link_query" not in requester_surface,
            f"surface={sorted(requester_surface)}",
        )
        case(
            "T01-traverse-absent-failclosed",
            refused(trav_reply, "resume refused"),
            f"link tool not registered on M4 surface; workflow fallthrough refuses: {getattr(trav_reply, 'texts', ())}",
        )
        approver_probe = make_approver_host(fixture, "approver", passwords, bundle.resume_provider)
        anames = {definition.name for definition in approver_probe.toolset.definitions()}
        case(
            "S0-discover-approver",
            anames == {PENDING_TOOL_NAME, DECIDE_TOOL_NAME},
            f"approver surface={sorted(anames)}",
        )
        approver_probe.close()

        # --- P-02/P-03 read + resolve ---
        qreply = call(bundle, QUERY_TOOL_NAME, {"definition": d.ORDER, "limit": 10, "count": True})
        qbody = body(qreply) or {}
        rows = rows_of(qreply)
        row = rows[0] if rows else {}
        fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
        case(
            "P02-read-projection",
            getattr(qreply, "is_error", True) is False
            and row.get("key") == "PO-1"
            and set(fields) == {"status", "amount"}
            and fields.get("status") == "PENDING"
            and fields.get("amount") == 120_000
            and row.get("definition") == d.ORDER
            and row.get("revision") == 1
            and str(row.get("handle", "")).startswith("href_")
            and qbody.get("count") == 1
            and len(rows) == 1,
            f"row={json.dumps(row, default=str)[:240]} count={qbody.get('count')}",
        )
        case(
            "N10-budget-absent-from-consumer-read",
            refused(
                call(bundle, QUERY_TOOL_NAME, {"definition": d.BUDGET, "limit": 10, "count": True}),
                "read refused",
            )
            and "ceiling" not in " ".join(str(getattr(qreply, "texts", ()))),
            "budget resource not registered on consumer surface; no ceiling/reserved in order reply",
        )
        handle = str(row.get("handle", ""))
        rreply = call(bundle, RESOLVE_TOOL_NAME, {"definition": d.ORDER, "handle": handle})
        rbody = body(rreply) or {}
        rrow = rbody.get("row") if isinstance(rbody.get("row"), dict) else {}
        rfields = rrow.get("fields") if isinstance(rrow.get("fields"), dict) else {}
        case(
            "P03-resolve-handle",
            getattr(rreply, "is_error", True) is False
            and rrow.get("key") == "PO-1"
            and rfields.get("status") == "PENDING"
            and set(rfields) == {"status", "amount"},
            f"resolved={json.dumps(rrow, default=str)[:200]}",
        )

        # --- P-05 validate (logic gate, no effect) ---
        before_validate = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P05-validate-no-effect",
            validate_invoke(bundle, handle)
            and observe(fixture.business, fixture.layout) == before_validate,  # type: ignore[attr-defined]
            "live authorize + resolve passed; observer identical (no ledger/outbox)",
        )

        # --- P-06 durable invoke across a new session ---
        durable = make_durable(fixture, bundle)
        locator = durable.issuer.issue("s37t03-p06-issue")
        bundle.close()
        bundle2 = make_requester_host(fixture, "app", passwords, suffix="-p06")
        durable2 = make_durable(fixture, bundle2)
        handle2 = order_handle(bundle2)
        request_key = "tenant-a:app-inbox:approve:PO-1:t03-p06"
        reply = durable2.invoker.invoke(
            locator,
            handle2,
            reason="budget approval requested",
            request_key=request_key,
            grants=bundle2.grants(),
        )
        ibody = body(reply) or {}
        execution_id = str(ibody.get("execution_id", ""))
        trace.append(
            {
                "principal": "app-inbox",
                "op": "invoke_durable",
                "request_key": request_key,
                "execution_id": execution_id,
            }
        )
        obs = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P06-durable-cross-session-pending",
            getattr(reply, "is_error", True) is False
            and ibody.get("status") == "AWAITING_APPROVAL",
            f"status={ibody.get('status')} error={getattr(reply, 'is_error', None)} texts={getattr(reply, 'texts', ())[:1]}",
        )
        po, bg = po_row(obs), budget_row(obs)
        case(
            "P06-observer-pending",
            bool(execution_id)
            and tuple(po[3:6]) == ("PENDING", 120_000, 1)
            and tuple(bg[4:6]) == (0, 1)
            and len(obs.ledger) == 1
            and obs.ledger[0][-1] == "AWAITING_APPROVAL"
            and not obs.outbox
            and not obs.decisions,
            f"po={po} budget={bg} ledger={obs.ledger} outbox={len(obs.outbox)} decisions={len(obs.decisions)}",
        )
        if not execution_id:
            case("P07-approval", False, "no execution_id from P06")
            case("P08-resume-record", False, "no execution_id from P06")
            case("C04-join", False, "no execution to join")
            bundle2.close()
            return

        # --- C-04: cross-requester resume must not take over ---
        auto = make_requester_host(fixture, "automation", passwords)
        xreply = call(auto, RESUME_TOOL_NAME, {"execution_id": execution_id})
        case(
            "C04-cross-requester-resume-refused",
            refused(xreply, "resume refused"),
            f"automation resume of app execution refused: {getattr(xreply, 'texts', ())}",
        )
        auto.close()

        # --- P-07 approval ---
        decided, pbody = decide_approve(fixture, passwords, bundle2.resume_provider, execution_id)
        material = pbody.get("material") if isinstance(pbody.get("material"), dict) else {}
        obs7 = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P07-pending-decide",
            getattr(decided, "is_error", True) is False
            and bool(pbody.get("intent_fingerprint"))
            and set(material) == {"objects", "comparisons", "manifest_digest"}
            and "callback_key" not in json.dumps(pbody)
            and len(obs7.decisions) == 1
            and tuple(po_row(obs7)[3:6]) == ("PENDING", 120_000, 1)
            and not obs7.outbox,
            f"decide_error={getattr(decided, 'is_error', None)} material_keys={sorted(material)} decisions={len(obs7.decisions)}",
        )

        # --- P-08 resume (newer default graph present; pinned 2.0.0 must run) + record ---
        bundle2.close()
        bundle3 = make_requester_host(fixture, "app", passwords, suffix="-p08", default_next=True)
        cid = _call_id()
        resume_reply = bundle3.workflow.dispatch(
            HostToolCall(cid, cid + "-use", RESUME_TOOL_NAME, {"execution_id": execution_id}),
            bundle3.grants(),  # type: ignore[arg-type]
        )
        rsbody = body(resume_reply) or {}
        trace.append(
            {
                "principal": "app-inbox",
                "op": "resume",
                "request_key": request_key,
                "execution_id": execution_id,
            }
        )
        cid = _call_id()
        record_reply = bundle3.record.dispatch(
            HostToolCall(cid, cid + "-use", RECORD_TOOL_NAME, {"request_key": request_key}),
            bundle3.grants(),  # type: ignore[arg-type]
        )
        recbody = body(record_reply) or {}
        obs8 = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P08-resume-record-committed",
            rsbody.get("status") == "COMMITTED"
            and recbody.get("status") == "COMMITTED"
            and recbody.get("execution_id") == execution_id
            and tuple(po_row(obs8)[3:6]) == ("APPROVED", 120_000, 2)
            and tuple(budget_row(obs8)[4:6]) == (120_000, 2)
            and len(obs8.outbox) == 1
            and len(obs8.ledger) == 1
            and obs8.ledger[0][-1] == "COMMITTED",
            f"resume={rsbody.get('status')} record={recbody.get('status')} po={po_row(obs8)} budget={budget_row(obs8)} outbox={len(obs8.outbox)}",
        )

        # --- C-04 join host ledger <-> consumer trace ---
        joined = any(
            row[1] == "app-inbox" and row[3] == request_key and row[4] == execution_id
            for row in obs8.ledger
        )
        case(
            "C04-join-host-consumer",
            joined and len(trace) == 2 and all(t["execution_id"] == execution_id for t in trace),
            f"ledger={obs8.ledger} trace={trace}",
        )
        bundle3.close()
    finally:
        try:
            bundle.close()
        except Exception:
            pass


def scenario_function(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("function-120k", amount=120_000, passwords=passwords)
    bundle = make_requester_host(fixture, "ai", passwords)
    try:
        cid = _call_id()
        reply = bundle.function.dispatch(
            HostToolCall(cid, cid + "-use", FUNCTION_TOOL_NAME, {"arguments": {}}),
            bundle.grants(),  # type: ignore[arg-type]
        )
        fbody = body(reply) or {}
        case(
            "P04-function-projection",
            getattr(reply, "is_error", True) is False
            and fbody.get("result") == 120_000
            and bool(fbody.get("call_id"))
            and fbody.get("function") == "procurement.finance_projection",
            f"body={json.dumps(fbody, default=str)[:200]}",
        )

        # N-16 (handler throws): real HostFunctionToolset maps handler exception to one refusal.
        from host_surface_evidence_support import throwing_function_toolset

        throwing = throwing_function_toolset(bundle.provider)
        throwing.bind(
            bundle.ticket, child=bundle.child, channel=bundle.channel, policy=bundle.policy
        )  # type: ignore[arg-type]
        before_throw = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        cid = _call_id()
        thrown = throwing.dispatch(
            HostToolCall(cid, cid + "-use", FUNCTION_TOOL_NAME, {"arguments": {}}),
            bundle.grants(),  # type: ignore[arg-type]
        )
        case(
            "N16-function-handler-throws",
            refused(thrown, "function call refused")
            and observe(fixture.business, fixture.layout) == before_throw,  # type: ignore[attr-defined]
            f"texts={getattr(thrown, 'texts', ())} (handler RuntimeError mapped by host; observer unchanged)",
        )
        throwing.close()

        # N-16 (i): self-declared identity inside arguments
        cid = _call_id()
        bad = bundle.function.dispatch(
            HostToolCall(cid, cid + "-use", FUNCTION_TOOL_NAME, {"arguments": {"tenant": TENANT}}),
            bundle.grants(),  # type: ignore[arg-type]
        )
        case(
            "N16-function-self-declared",
            refused(bad, "function call refused"),
            f"texts={getattr(bad, 'texts', ())}",
        )

        # N-16 (ii): approver session has no Function permission
        approver = make_approver_host(fixture, "approver", passwords, bundle.resume_provider)
        fn2 = bundle.function  # bound to ai ticket; build approver-bound via new toolset below
        from codology.host.read.function import HostFunctionToolset
        from examples.conditional_approval.host_acceptance_support import _function_contract

        toolset = HostFunctionToolset(_function_contract(bundle.provider))
        toolset.bind(
            approver.ticket, child=approver.child, channel=approver.channel, policy=bundle.policy
        )  # type: ignore[arg-type]
        # approver ticket was opened under its own registry; policy above is ai's registry.
        # Bind correctly with approver registry policy instead:
        toolset.close()
        toolset = HostFunctionToolset(_function_contract(bundle.provider))
        from codology.host.authority.policy import HostPolicyAuthority

        toolset.bind(
            approver.ticket,
            child=approver.child,
            channel=approver.channel,
            policy=HostPolicyAuthority(approver.registry),  # type: ignore[arg-type]
        )
        cid = _call_id()
        bad2 = toolset.dispatch(
            HostToolCall(cid, cid + "-use", FUNCTION_TOOL_NAME, {"arguments": {}}),
            approver.grants(),  # type: ignore[arg-type]
        )
        case(
            "N16-function-no-permission",
            refused(bad2, "function call refused"),
            f"texts={getattr(bad2, 'texts', ())}",
        )
        toolset.close()
        approver.close()
        _ = fn2

        # N-16 (iii): revoke budget.row dependency reads live -> refused, no partial result
        store = AuthorityStore(fixture.authority_path)  # type: ignore[attr-defined]
        for operation, action in (
            ("projection", "projection"),
            ("projection", "ceiling"),
            ("projection", "reserved"),
            ("order", "order"),
            ("order", "ceiling"),
            ("cursor", "cursor"),
            ("predicate", "predicate"),
        ):
            try:
                store.revoke_permission(
                    "ai-requester",
                    TENANT,
                    operation,
                    d.BUDGET,
                    action,
                    SCOPE,
                    actor="s37-t03-operator",
                )
            except Exception:
                pass
        cid = _call_id()
        bad3 = bundle.function.dispatch(
            HostToolCall(cid, cid + "-use", FUNCTION_TOOL_NAME, {"arguments": {}}),
            bundle.grants(),  # type: ignore[arg-type]
        )
        case(
            "N16-function-dependency-revoked",
            refused(bad3, "function call refused"),
            f"texts={getattr(bad3, 'texts', ())}",
        )
    finally:
        bundle.close()

    # P-04b: reserved=30000 by an independent host transaction changes the result.
    fixture2 = fresh_fixture("function-reserved", amount=120_000, passwords=passwords)
    bundle2 = make_requester_host(fixture2, "ai", passwords)
    try:
        with closing(sqlite3.connect(fixture2.business)) as conn:  # type: ignore[attr-defined]
            conn.execute("UPDATE budgets SET reserved = 30000, version = 2 WHERE id = 'B-1'")
            conn.commit()
        before = observe(fixture2.business, fixture2.layout)  # type: ignore[attr-defined]
        cid = _call_id()
        reply = bundle2.function.dispatch(
            HostToolCall(cid, cid + "-use", FUNCTION_TOOL_NAME, {"arguments": {}}),
            bundle2.grants(),  # type: ignore[arg-type]
        )
        fbody = body(reply) or {}
        after = observe(fixture2.business, fixture2.layout)  # type: ignore[attr-defined]
        case(
            "P04b-function-reads-reserved",
            fbody.get("result") == 150_000 and after == before,
            f"result={fbody.get('result')} (expected 120000+30000); observer unchanged by call",
        )
    finally:
        bundle2.close()


def scenario_n10_projection(passwords: dict[str, str]) -> None:
    """N-10: projection naming a field the authorized row does not carry is refused whole."""
    from codology.adapters.sqlite.provider import SQLiteProvider
    from codology.read.mapping import ResourceBinding
    from host_surface_evidence_support import both_resources, make_read_only_toolset

    fixture = fresh_fixture("n10-projection", amount=120_000, passwords=passwords)
    raw = SQLiteProvider(
        fixture.business,  # type: ignore[attr-defined]
        wiring.SESSION,
        (
            ResourceBinding(
                d.ORDER,
                "1.0.0",
                "purchase_orders",
                ("status", "amount"),
                tenant_column="tenant",
                scope_column="scope",
            ),
            # Provider supplies only `ceiling`; the configured projection also
            # names `reserved` (outside the §5.1 consumer allowlist).
            ResourceBinding(
                d.BUDGET,
                "1.0.0",
                "budgets",
                ("ceiling",),
                tenant_column="tenant",
                scope_column="scope",
            ),
        ),
        effect_dedup=wiring.SESSION,
    )
    read, registry, ticket, child, channel = make_read_only_toolset(
        fixture, "app", passwords, suffix="-n10", resources=both_resources(), raw_provider=raw
    )
    try:
        grants = registry.authorize(ticket, child=child, channel=channel)  # type: ignore[attr-defined]
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        cid = _call_id()
        reply = read.dispatch(
            HostToolCall(
                cid,
                cid + "-use",
                QUERY_TOOL_NAME,
                {"definition": d.BUDGET, "limit": 10, "count": True},
            ),
            grants,
        )
        after = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "N10-forced-projection-refused-wholesale",
            refused(reply, "read refused") and body(reply) is None and after == before,
            f"texts={getattr(reply, 'texts', ())} rows=none partial=none observer_incl_audit_unchanged=True",
        )
        cid = _call_id()
        control = read.dispatch(
            HostToolCall(
                cid,
                cid + "-use",
                QUERY_TOOL_NAME,
                {"definition": d.ORDER, "limit": 10, "count": True},
            ),
            grants,
        )
        control_rows = rows_of(control)
        control_fields = (
            control_rows[0].get("fields")
            if control_rows and isinstance(control_rows[0].get("fields"), dict)
            else {}
        )
        case(
            "N10-control-order-projection-ok",
            getattr(control, "is_error", True) is False
            and set(control_fields) == {"status", "amount"},
            f"control_fields={sorted(control_fields)} (refusal is projection-specific, surface alive)",
        )
    finally:
        read.close()
