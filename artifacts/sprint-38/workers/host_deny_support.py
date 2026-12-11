# ruff: noqa: E402
"""Host deny-vector wiring for the S38-T04 deny runner.

Plays the trusted host parent like the T03 journey support, but drives
only refusal paths through the governed host toolsets: cross-tenant
read/invoke in both directions, grants revoked between resolve and
invoke/commit, forged/dead/cross-session handles and locators, payload
or tool shapes outside the pinned surface, and an expired pending
approval. Every vector snapshots the independent observer (and the
provider begin/fetch counters where the gate sits before the provider)
around the attack step, and requires the exact uniform refusal text
with no fixture content in the reply.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from host_journey_support import Reporter, fingerprint, rec
from host_surface_evidence_support import (
    APPROVAL_ACTION,
    OPERATOR,
    SCOPE,
    TENANT,
    Bundle,
    both_resources,
    make_approver_host,
    make_durable,
    make_fixture,
    make_requester_host,
    provision_subjects,
)
from host_surface_scenarios_main import decide_approve, validate_invoke

from codology.host.approval import DECIDE_TOOL_NAME, PENDING_TOOL_NAME
from codology.host.authority.store import AuthorityStore
from codology.host.business import QUERY_TOOL_NAME, RESOLVE_TOOL_NAME
from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.rpc import HostToolCall
from codology.host.workflow import RESUME_TOOL_NAME
from examples.conditional_approval import declarations as d
from examples.conditional_approval.host_acceptance_observer import observe

_COUNTER = 0
# Fixture content markers that must never appear in a refusal reply.
LEAK_MARKERS = ("PO-9", "B-9", "150000", "1000000")

DENY_VECTORS = (
    "deny-cross-tenant-own-reads",
    "deny-cross-tenant-resolve-both-directions",
    "deny-cross-tenant-invoke-both-directions",
    "deny-revoke-between-query-resolve",
    "deny-revoke-after-validate-invoke-replay",
    "deny-revoke-at-final-gate-rollback",
    "deny-revoke-before-resume-replay",
    "deny-forged-and-raw-id-handle",
    "deny-cross-session-handle",
    "deny-dead-session-handle",
    "deny-tampered-locator-and-handle-as-locator",
    "deny-invoke-extra-and-missing-keys",
    "deny-tool-not-on-surface",
    "deny-self-declared-query-keys",
    "deny-decide-invalid-payloads",
    "deny-decide-after-expiry",
)


def _call_id() -> str:
    global _COUNTER
    _COUNTER += 1
    return f"t04-{_COUNTER:03d}"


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


def texts_of(reply: object) -> tuple[str, ...]:
    return tuple(str(item) for item in getattr(reply, "texts", ()))


def refused(reply: object, sentence: str) -> bool:
    return getattr(reply, "is_error", False) is True and texts_of(reply) == (sentence,)


def leaked(reply: object, markers: tuple[str, ...] = LEAK_MARKERS) -> bool:
    joined = " ".join(texts_of(reply))
    return any(marker in joined for marker in markers)


def rows_of(reply: object) -> list[dict[str, object]]:
    payload = body(reply) or {}
    rows = payload.get("rows")
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []  # type: ignore[union-attr]


def handle_for(reply: object, key: str) -> str:
    for row in rows_of(reply):
        if row.get("key") == key:
            return str(row.get("handle", ""))
    return ""


def invoke_args(order: str, budget: str, request_key: str) -> dict[str, object]:
    return {
        "order_handle": order,
        "budget_handle": budget,
        "reason": "budget approval requested",
        "request_key": request_key,
    }


def fresh_fixture(
    reporter: Reporter, run_root: Path, name: str, passwords: dict[str, str], *, amount: int
) -> object:
    fixture = make_fixture(run_root / "fixtures", name, amount=amount, layout="standard")
    provision_subjects(fixture, passwords)
    for value in passwords.values():
        reporter.add_secret(value)
    return fixture


def obs(fixture: object) -> object:
    return observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]


def revoke(fixture: object, subject: str, operation: str, definition: str, action: str) -> None:
    AuthorityStore(fixture.authority_path).revoke_permission(  # type: ignore[attr-defined]
        subject, TENANT, operation, definition, action, SCOPE, actor=OPERATOR
    )


def query_orders(bundle: Bundle) -> object:
    return call(bundle, QUERY_TOOL_NAME, {"definition": d.ORDER, "limit": 10, "count": True})


def query_budgets(bundle: Bundle) -> object:
    return call(bundle, QUERY_TOOL_NAME, {"definition": d.BUDGET, "limit": 10, "count": True})


def resolve_order(bundle: Bundle, handle: str) -> object:
    return call(bundle, RESOLVE_TOOL_NAME, {"definition": d.ORDER, "handle": handle})


# --- cross-tenant ----------------------------------------------------------


def _cross_tenant(reporter: Reporter, run_root: Path, passwords: dict[str, str]) -> None:
    fixture = fresh_fixture(reporter, run_root, "deny-cross", passwords, amount=120_000)
    bundle_a = make_requester_host(fixture, "app", passwords, resources=both_resources())
    bundle_b = make_requester_host(fixture, "foreign", passwords, resources=both_resources())
    try:
        reply_a = query_orders(bundle_a)
        reply_b = query_orders(bundle_b)
        keys_a = [str(row.get("key")) for row in rows_of(reply_a)]
        keys_b = [str(row.get("key")) for row in rows_of(reply_b)]
        rec(
            reporter,
            "deny-cross-tenant-own-reads",
            keys_a == ["PO-1"] and keys_b == ["PO-9"],
            f"tenant_a_rows={len(keys_a)} only_own={keys_a == ['PO-1']} "
            f"tenant_b_rows={len(keys_b)} only_own={keys_b == ['PO-9']}",
        )
        handle_a = handle_for(reply_a, "PO-1")
        handle_b = handle_for(reply_b, "PO-9")
        budget_a = handle_for(query_budgets(bundle_a), "B-1")
        budget_b = handle_for(query_budgets(bundle_b), "B-9")
        before = obs(fixture)
        markers = (*LEAK_MARKERS, "PO-1", "120000")
        cross_ab = resolve_order(bundle_a, handle_b)
        cross_ba = resolve_order(bundle_b, handle_a)
        rec(
            reporter,
            "deny-cross-tenant-resolve-both-directions",
            refused(cross_ab, "read refused")
            and refused(cross_ba, "read refused")
            and not leaked(cross_ab, markers)
            and not leaked(cross_ba, markers)
            and obs(fixture) == before,
            f"texts_ab={texts_of(cross_ab)} texts_ba={texts_of(cross_ba)} "
            f"observer_unchanged={obs(fixture) == before}",
        )
        begins_a = bundle_a.provider.begin_calls
        begins_b = bundle_b.provider.begin_calls
        invoke_b = call(
            bundle_b,
            INVOKE_TOOL_NAME,
            invoke_args(handle_a, budget_b, "deny-cross-b-uses-a"),
        )
        invoke_a = call(
            bundle_a,
            INVOKE_TOOL_NAME,
            invoke_args(handle_b, budget_a, "deny-cross-a-uses-b"),
        )
        rec(
            reporter,
            "deny-cross-tenant-invoke-both-directions",
            refused(invoke_a, "invoke refused")
            and refused(invoke_b, "invoke refused")
            and bundle_a.provider.begin_calls == begins_a
            and bundle_b.provider.begin_calls == begins_b
            and not leaked(invoke_a, markers)
            and not leaked(invoke_b, markers)
            and obs(fixture) == before,
            f"texts_a={texts_of(invoke_a)} texts_b={texts_of(invoke_b)} "
            f"begin_delta_a={bundle_a.provider.begin_calls - begins_a} "
            f"begin_delta_b={bundle_b.provider.begin_calls - begins_b} "
            f"observer_unchanged={obs(fixture) == before}",
        )
    finally:
        bundle_a.close()
        bundle_b.close()


# --- revoke between steps ----------------------------------------------------


def _revoke_between_query_resolve(
    reporter: Reporter, run_root: Path, passwords: dict[str, str]
) -> None:
    fixture = fresh_fixture(reporter, run_root, "deny-revoke-read", passwords, amount=120_000)
    bundle = make_requester_host(fixture, "app", passwords)
    try:
        handle = handle_for(query_orders(bundle), "PO-1")
        control = resolve_order(bundle, handle)
        control_ok = getattr(control, "is_error", True) is False
        revoke(fixture, "app-inbox", "query", d.ORDER, "read")
        before = obs(fixture)
        fetches = bundle.provider.fetch_calls
        reply = resolve_order(bundle, handle)
        rec(
            reporter,
            "deny-revoke-between-query-resolve",
            control_ok
            and refused(reply, "read refused")
            and bundle.provider.fetch_calls == fetches
            and obs(fixture) == before,
            f"control_resolve_ok={control_ok} texts={texts_of(reply)} "
            f"fetch_delta={bundle.provider.fetch_calls - fetches} "
            f"observer_unchanged={obs(fixture) == before}",
        )
    finally:
        bundle.close()


def _revoke_after_validate(reporter: Reporter, run_root: Path, passwords: dict[str, str]) -> None:
    # Amount below the approval threshold: a successful invoke would
    # COMMIT, so any mutation after revoke is directly observable.
    fixture = fresh_fixture(reporter, run_root, "deny-revoke-invoke", passwords, amount=99_999)
    bundle = make_requester_host(fixture, "app", passwords, resources=both_resources())
    try:
        order = handle_for(query_orders(bundle), "PO-1")
        budget = handle_for(query_budgets(bundle), "B-1")
        validated = validate_invoke(bundle, order)
        revoke(fixture, "app-inbox", "invoke", d.ROOT, APPROVAL_ACTION)
        before = obs(fixture)
        begins = bundle.provider.begin_calls
        args = invoke_args(order, budget, "deny-revoke-after-validate")
        first = call(bundle, INVOKE_TOOL_NAME, args)
        replay = call(bundle, INVOKE_TOOL_NAME, args)
        rec(
            reporter,
            "deny-revoke-after-validate-invoke-replay",
            validated
            and refused(first, "invoke refused")
            and refused(replay, "invoke refused")
            and bundle.provider.begin_calls == begins
            and obs(fixture) == before,
            f"validated_before_revoke={validated} texts_first={texts_of(first)} "
            f"texts_replay={texts_of(replay)} "
            f"begin_delta={bundle.provider.begin_calls - begins} "
            f"observer_unchanged={obs(fixture) == before}",
        )
    finally:
        bundle.close()


def _revoke_at_final_gate(reporter: Reporter, run_root: Path, passwords: dict[str, str]) -> None:
    fixture = fresh_fixture(reporter, run_root, "deny-revoke-final", passwords, amount=99_999)
    bundle = make_requester_host(fixture, "app", passwords, resources=both_resources())
    try:
        order = handle_for(query_orders(bundle), "PO-1")
        budget = handle_for(query_budgets(bundle), "B-1")
        before = obs(fixture)
        stages: list[int] = []

        def revoke_after_stage(_statement: object) -> None:
            stages.append(1)
            if len(stages) == 1:
                revoke(fixture, "app-inbox", "write", d.ORDER, "status")

        bundle.raw_provider.write_observer = revoke_after_stage  # type: ignore[attr-defined]
        reply = call(bundle, INVOKE_TOOL_NAME, invoke_args(order, budget, "deny-revoke-final-gate"))
        rec(
            reporter,
            "deny-revoke-at-final-gate-rollback",
            bool(stages) and refused(reply, "invoke refused") and obs(fixture) == before,
            f"stages={len(stages)} texts={texts_of(reply)} "
            f"observer_unchanged={obs(fixture) == before}",
        )
    finally:
        bundle.close()


def _revoke_before_resume(reporter: Reporter, run_root: Path, passwords: dict[str, str]) -> None:
    fixture = fresh_fixture(reporter, run_root, "deny-revoke-commit", passwords, amount=120_000)
    bundle = make_requester_host(fixture, "app", passwords, resources=both_resources())
    try:
        order = handle_for(query_orders(bundle), "PO-1")
        budget = handle_for(query_budgets(bundle), "B-1")
        invoked = call(
            bundle, INVOKE_TOOL_NAME, invoke_args(order, budget, "deny-revoke-before-resume")
        )
        execution_id = str((body(invoked) or {}).get("execution_id", ""))
        decided, _pbody = decide_approve(
            fixture,
            passwords,
            bundle.resume_provider,
            execution_id,  # type: ignore[arg-type]
        )
        decided_ok = getattr(decided, "is_error", True) is False and bool(execution_id)
        revoke(fixture, "app-inbox", "invoke", d.ROOT, APPROVAL_ACTION)
        before = obs(fixture)
        first = call(bundle, RESUME_TOOL_NAME, {"execution_id": execution_id})
        replay = call(bundle, RESUME_TOOL_NAME, {"execution_id": execution_id})
        after = obs(fixture)
        rec(
            reporter,
            "deny-revoke-before-resume-replay",
            decided_ok
            and refused(first, "resume refused")
            and refused(replay, "resume refused")
            and after == before
            and not after.outbox,  # type: ignore[attr-defined]
            f"setup_pending_decided={decided_ok} texts_first={texts_of(first)} "
            f"texts_replay={texts_of(replay)} observer_unchanged={after == before} "
            f"outbox_len={len(after.outbox)}",  # type: ignore[attr-defined]
        )
    finally:
        bundle.close()


# --- handles and locators ----------------------------------------------------


def _handles(reporter: Reporter, run_root: Path, passwords: dict[str, str]) -> None:
    fixture = fresh_fixture(reporter, run_root, "deny-handles", passwords, amount=120_000)
    bundle = make_requester_host(fixture, "app", passwords)
    auto = make_requester_host(fixture, "automation", passwords)
    bundle2: Bundle | None = None
    try:
        own = handle_for(query_orders(bundle), "PO-1")
        control = resolve_order(bundle, own)
        control_ok = getattr(control, "is_error", True) is False
        before = obs(fixture)
        forged = resolve_order(bundle, "href_forged-token")
        raw_id = resolve_order(bundle, "PO-1")
        rec(
            reporter,
            "deny-forged-and-raw-id-handle",
            control_ok
            and refused(forged, "read refused")
            and refused(raw_id, "read refused")
            and obs(fixture) == before,
            f"control_resolve_ok={control_ok} forged_texts={texts_of(forged)} "
            f"raw_id_texts={texts_of(raw_id)} observer_unchanged={obs(fixture) == before}",
        )
        auto_handle = handle_for(query_orders(auto), "PO-1")
        cross = resolve_order(bundle, auto_handle)
        rec(
            reporter,
            "deny-cross-session-handle",
            refused(cross, "read refused") and obs(fixture) == before,
            f"texts={texts_of(cross)} observer_unchanged={obs(fixture) == before}",
        )
        bundle.close()
        bundle2 = make_requester_host(fixture, "app", passwords, suffix="-deny-dead")
        dead = resolve_order(bundle2, own)
        rec(
            reporter,
            "deny-dead-session-handle",
            refused(dead, "read refused") and obs(fixture) == before,
            f"texts={texts_of(dead)} observer_unchanged={obs(fixture) == before}",
        )
        durable = make_durable(fixture, bundle2)
        locator = durable.issuer.issue("deny-locator-issue")
        tampered = locator[:-1] + ("A" if locator[-1] != "A" else "B")
        fresh_handle = handle_for(query_orders(bundle2), "PO-1")
        begins = bundle2.provider.begin_calls
        r1 = durable.invoker.invoke(
            tampered,
            fresh_handle,
            reason="budget approval requested",
            request_key="deny-tampered-locator",
            grants=bundle2.grants(),
        )
        r2 = durable.invoker.invoke(
            fresh_handle,  # type: ignore[arg-type]
            fresh_handle,
            reason="budget approval requested",
            request_key="deny-handle-as-locator",
            grants=bundle2.grants(),
        )
        rec(
            reporter,
            "deny-tampered-locator-and-handle-as-locator",
            refused(r1, "invoke refused")
            and refused(r2, "invoke refused")
            and bundle2.provider.begin_calls == begins
            and obs(fixture) == before,
            f"tampered_texts={texts_of(r1)} handle_as_locator_texts={texts_of(r2)} "
            f"begin_delta={bundle2.provider.begin_calls - begins} "
            f"observer_unchanged={obs(fixture) == before}",
        )
    finally:
        auto.close()
        bundle2.close() if bundle2 is not None else None


# --- payload and tool shape --------------------------------------------------


def _payload(reporter: Reporter, run_root: Path, passwords: dict[str, str]) -> None:
    fixture = fresh_fixture(reporter, run_root, "deny-payload", passwords, amount=99_999)
    bundle = make_requester_host(fixture, "app", passwords, resources=both_resources())
    try:
        order = handle_for(query_orders(bundle), "PO-1")
        budget = handle_for(query_budgets(bundle), "B-1")
        valid = invoke_args(order, budget, "deny-payload-valid-shape")
        variants: list[dict[str, object]] = []
        for extra in (
            {"status": "APPROVED"},
            {"amount": 1},
            {"amount_minor": 1},
            {"tenant": "tenant-b"},
            {"definition": "procurement.approve_purchase_order@v9"},
        ):
            variants.append({**valid, **extra})
        missing = dict(valid)
        del missing["reason"]
        variants.append(missing)
        before = obs(fixture)
        begins = bundle.provider.begin_calls
        replies = [call(bundle, INVOKE_TOOL_NAME, variant) for variant in variants]
        rec(
            reporter,
            "deny-invoke-extra-and-missing-keys",
            all(refused(reply, "invoke refused") for reply in replies)
            and bundle.provider.begin_calls == begins
            and obs(fixture) == before,
            f"variants={len(replies)} all_invoke_refused="
            f"{all(texts_of(reply) == ('invoke refused',) for reply in replies)} "
            f"begin_delta={bundle.provider.begin_calls - begins} "
            f"observer_unchanged={obs(fixture) == before}",
        )
        unknown = call(bundle, "host_admin_export", {})
        link = call(
            bundle,
            "host_link_query",
            {"source": d.ORDER, "limit": 1, "count": True},
        )
        rec(
            reporter,
            "deny-tool-not-on-surface",
            getattr(unknown, "is_error", False) is True
            and getattr(link, "is_error", False) is True
            and not leaked(unknown)
            and not leaked(link)
            and obs(fixture) == before,
            f"unknown_texts={texts_of(unknown)} link_texts={texts_of(link)} "
            f"observer_unchanged={obs(fixture) == before}",
        )
        fetches = bundle.provider.fetch_calls
        self_declared = call(
            bundle,
            QUERY_TOOL_NAME,
            {
                "definition": d.ORDER,
                "limit": 10,
                "count": True,
                "tenant": "tenant-b",
                "permissions": ["purchase_order.read"],
            },
        )
        rec(
            reporter,
            "deny-self-declared-query-keys",
            refused(self_declared, "read refused")
            and bundle.provider.fetch_calls == fetches
            and obs(fixture) == before,
            f"texts={texts_of(self_declared)} "
            f"fetch_delta={bundle.provider.fetch_calls - fetches} "
            f"observer_unchanged={obs(fixture) == before}",
        )
    finally:
        bundle.close()


# --- expired pending approval -------------------------------------------------


def _expired_decide(reporter: Reporter, run_root: Path, passwords: dict[str, str]) -> None:
    fixture = fresh_fixture(reporter, run_root, "deny-expired", passwords, amount=120_000)
    bundle = make_requester_host(fixture, "app", passwords, resources=both_resources())
    approver = make_approver_host(fixture, "approver", passwords, bundle.resume_provider)
    try:
        order = handle_for(query_orders(bundle), "PO-1")
        budget = handle_for(query_budgets(bundle), "B-1")
        invoked = call(bundle, INVOKE_TOOL_NAME, invoke_args(order, budget, "deny-expired-pending"))
        execution_id = str((body(invoked) or {}).get("execution_id", ""))
        cid = _call_id()
        pending = approver.toolset.dispatch(
            HostToolCall(cid, cid + "-use", PENDING_TOOL_NAME, {"execution_id": execution_id}),
            approver.grants(),  # type: ignore[attr-defined]
        )
        fingerprint = str((body(pending) or {}).get("intent_fingerprint", ""))
        setup_ok = bool(execution_id) and bool(fingerprint)

        def decide(args: dict[str, object]) -> object:
            cid2 = _call_id()
            return approver.toolset.dispatch(
                HostToolCall(cid2, cid2 + "-use", DECIDE_TOOL_NAME, args),
                approver.grants(),  # type: ignore[attr-defined]
            )

        before_invalid = obs(fixture)
        base = {
            "execution_id": execution_id,
            "intent_fingerprint": fingerprint,
            "decision": "approve",
            "reason": "finance confirmed budget",
        }
        wrong_fp = decide({**base, "intent_fingerprint": "sha256:" + "0" * 64})
        wrong_enum = decide({**base, "decision": "APPROVE"})
        extra_key = decide({**base, "callback_key": "forged"})
        after_invalid = obs(fixture)
        rec(
            reporter,
            "deny-decide-invalid-payloads",
            setup_ok
            and refused(wrong_fp, "approval refused")
            and refused(wrong_enum, "approval refused")
            and refused(extra_key, "approval refused")
            and after_invalid == before_invalid,
            f"setup_pending_ok={setup_ok} "
            f"texts_wrong_fp={texts_of(wrong_fp)} texts_enum={texts_of(wrong_enum)} "
            f"texts_extra={texts_of(extra_key)} decisions={len(after_invalid.decisions)} "
            f"observer_unchanged={after_invalid == before_invalid}",  # type: ignore[attr-defined]
        )

        # Expire the stored approval in the ledger payload (host-side
        # setup, as the deadline vector of the surface lane), then a
        # well-formed decide must still be refused with no mutation.
        expired_ok = False
        expire_detail = "expires_at pattern not matched"
        try:
            with closing(sqlite3.connect(fixture.business)) as conn:  # type: ignore[attr-defined]
                row = conn.execute(
                    "SELECT payload FROM request_ledger WHERE execution_id = ?",
                    (execution_id,),
                ).fetchone()
                text = str(row[0]) if row else ""
                new_text, n = re.subn(
                    r'"expires_at"\s*:\s*"[^"]*"',
                    '"expires_at": "2000-01-01T00:00:00+00:00"',
                    text,
                    count=1,
                )
                if n:
                    conn.execute(
                        "UPDATE request_ledger SET payload = ? WHERE execution_id = ?",
                        (new_text, execution_id),
                    )
                    conn.commit()
                    before_expired = obs(fixture)
                    r_dead = decide(base)
                    after_expired = obs(fixture)
                    expired_ok = (
                        refused(r_dead, "approval refused") and after_expired == before_expired
                    )
                    expire_detail = (
                        f"texts={texts_of(r_dead)} "
                        f"observer_unchanged={after_expired == before_expired}"
                    )
                else:
                    expire_detail = "expires_at pattern not matched"
        except Exception as exc:  # setup failure stays visible, never PASS
            expire_detail = f"expiry setup error={type(exc).__name__}"
        rec(
            reporter,
            "deny-decide-after-expiry",
            setup_ok and expired_ok,
            f"setup_pending_ok={setup_ok} {expire_detail}",
        )
    finally:
        approver.close()
        bundle.close()


def run_deny_vectors(reporter: Reporter, *, run_root: Path, passwords: dict[str, str]) -> None:
    scenarios = (
        _cross_tenant,
        _revoke_between_query_resolve,
        _revoke_after_validate,
        _revoke_at_final_gate,
        _revoke_before_resume,
        _handles,
        _payload,
        _expired_decide,
    )
    for scenario in scenarios:
        try:
            scenario(reporter, run_root, passwords)
        except FileNotFoundError as exc:
            reporter.record(
                f"{scenario.__name__[1:]}",
                "BLOCKED",
                f"missing_resource error={type(exc).__name__}",
            )
        except Exception as exc:
            reporter.record(f"{scenario.__name__[1:]}", "FAIL", f"error={type(exc).__name__}")


__all__ = ["DENY_VECTORS", "Reporter", "fingerprint", "rec", "run_deny_vectors"]
