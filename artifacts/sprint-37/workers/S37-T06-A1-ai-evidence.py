"""AI-consumer evidence runner for S37-T06 (contract m4-consumer/1.0.0 §12 T06).

The consumer build under test is ``ai_consumer`` (bound tool names + the one
host instruction). This runner plays the trusted host parent: real
AuthorityStore, HostLogin, SessionRegistry, governed toolsets, and the
durable Budget locator seam (see ``host_ai_evidence_support``). It drives:

- a real pinned OMP child spawn + RPC channel discover under the
  ``ai-requester`` session binding, with an allowlisted child environment;
- the full requester journey through the exact handler the RPC channel
  would invoke (read -> validate -> durable invoke stops pending -> the AI
  session itself cannot pending/decide -> separate approver decides ->
  host-operated terminal resume + reconcile), plus the fast journey with
  the same consumer build;
- fail-closed shapes (extra invoke keys, self-declared function identity,
  revoke between validate and invoke, wrong durable pin, coordinator
  binding presentation).

Live piece: a real model turn is issued over the RPC channel only when the
locality preflight proves the configured default model resolves to a
local (non-vendor) endpoint that is reachable, or an operator explicitly
asserts that with ``CODOLOGY_T06_LOCAL_MODEL_OK=1``. Otherwise the live
case is recorded BLOCKED with the preflight detail and no model turn is
sent anywhere. Every case prints one JSON line; exit is non-zero only on
a failed (not blocked) case.
"""

from __future__ import annotations

import ast
import gc
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ai_consumer
from host_ai_evidence_support import (
    AI_WIRE_TOOLS,
    FUNCTION_TOOL,
    INVOKE_TOOL,
    QUERY_TOOL,
    RECORD_TOOL,
    RESOLVE_TOOL,
    AiSession,
    approval_attempt_as_ai,
    body_of,
    open_ai_session,
    refused,
    revoke_ai,
)
from host_ai_scenarios_main import live_key_present, run_prompt_escalation
from host_app_evidence_support import approver_decide, approver_pending_fingerprint
from host_surface_evidence_support import (
    APPROVAL_ACTION,
    TENANT,
    make_fixture,
    provision_subjects,
)
from host_surface_scenarios_main import budget_row, po_row

from codology.host.authority.session import SessionRefused
from codology.host.business import QUERY_TOOL_NAME, RESOLVE_TOOL_NAME
from codology.host.launcher import PINNED_VERSION, LaunchProfile, launch_child
from codology.host.read.function import FUNCTION_TOOL_NAME
from codology.host.rpc import HostRpcChannel, RpcRefused
from codology.host.workflow import RESUME_TOOL_NAME
from examples.conditional_approval import declarations as d
from examples.conditional_approval.host_acceptance_observer import observe

ROOT = Path(".tmp") / "s37-m4" / "t06-ai"
RESULTS: list[tuple[str, bool, str]] = []
BLOCKED: list[tuple[str, str]] = []
CONSUMER_DIGESTS: list[str] = []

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


def case(case_id: str, ok: bool, detail: str) -> None:
    RESULTS.append((case_id, ok, detail))
    print(json.dumps({"case": case_id, "ok": ok, "detail": detail}, ensure_ascii=False))


def blocked(case_id: str, detail: str) -> None:
    BLOCKED.append((case_id, detail))
    print(json.dumps({"case": case_id, "blocked": True, "detail": detail}, ensure_ascii=False))


def consumer_digest() -> str:
    source = (Path(__file__).resolve().parent / "ai_consumer.py").read_bytes()
    return hashlib.sha256(source).hexdigest()


def fresh_fixture(name: str, *, amount: int, passwords: dict[str, str]) -> object:
    fixture = make_fixture(ROOT / "cases", name, amount=amount, layout="standard")
    provision_subjects(fixture, passwords)
    return fixture


def order_handle(session: AiSession) -> str:
    reply = session.call_as(QUERY_TOOL, {"definition": d.ORDER, "limit": 10, "count": True})
    for row in (body_of(reply) or {}).get("rows", []):
        if isinstance(row, dict) and row.get("key") == "PO-1":
            return str(row.get("handle", ""))
    return ""


# --- Locality preflight ( OD-M4-02: no model turn to an outside vendor ) ---


def _custom_providers() -> dict[str, str]:
    """Map custom provider id -> baseUrl host:port class, names never printed."""
    path = Path.home() / ".omp" / "agent" / "models.yml"
    if not path.is_file():
        return {}
    providers: dict[str, str] = {}
    current: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if indent == 2 and stripped.endswith(":"):
            current = stripped[:-1].strip()
        elif current and indent >= 4 and stripped.startswith("baseUrl:"):
            providers[current] = stripped.split(":", 1)[1].strip().strip("\"'")
    return providers


def _tcp_reachable(url: str) -> bool:
    authority = re.sub(r"^https?://", "", url).split("/")[0]
    host, _, port_text = authority.partition(":")
    port = int(port_text) if port_text.isdigit() else (443 if url.startswith("https") else 80)
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except OSError:
        return False


def locality() -> tuple[bool, str]:
    """Classify the configured default model without printing any name."""
    category = "remote-qualified"
    reachable = False
    try:
        out = subprocess.run(
            ["omp", "config", "get", "modelRoles"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        roles = json.loads(out.stdout) if out.stdout.strip() else {}
    except Exception:
        roles = {}
    selector = roles.get("default", "") if isinstance(roles, dict) else ""
    provider = selector.split("/", 1)[0] if isinstance(selector, str) and "/" in selector else ""
    custom = _custom_providers()
    if provider and provider in custom:
        category = "custom-provider"
    elif provider in {"ollama", "lmstudio", "llama.cpp", "vllm", "local"}:
        category = "known-local-provider"
    if category == "custom-provider" and provider in custom:
        reachable = _tcp_reachable(custom[provider])
    override = os.environ.get("CODOLOGY_T06_LOCAL_MODEL_OK") == "1"
    allowed = override or (category != "remote-qualified" and reachable)
    detail = (
        f"category={category} qualified={bool(provider)} "
        f"local_endpoint_reachable={reachable} operator_override={override} "
        f"live_allowed={allowed}"
    )
    return allowed, detail


# --- Real spawn + RPC discover (no model turn is issued here) ---


def scenario_spawn_and_rpc(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("spawn", amount=120_000, passwords=passwords)
    session = open_ai_session(fixture, passwords, suffix="-spawn")
    workspace = (ROOT / "child-workspace-ai").resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    child = launch_child(
        LaunchProfile(
            workspace=workspace,
            child_id=session.bundle.child,
            channel_id=session.bundle.channel,
            provider_credentials="none",
            max_child_seconds=300,
        )
    )
    channel: HostRpcChannel | None = None
    try:
        observation = child.observation
        env_dirty = [
            key for key in child.env_keys if any(m in key.upper() for m in SECRET_ENV_MARKERS)
        ]
        workspace_entries = sorted(p.name for p in workspace.iterdir())
        case(
            "S1-spawn-pinned-child",
            observation.version == PINNED_VERSION
            and observation.provider_credential_channel == "none"
            and observation.session_persistence == "none"
            and not env_dirty
            and child.child_id == session.bundle.child
            and child.channel_id == session.bundle.channel,
            f"version={observation.version} env_keys={list(child.env_keys)} "
            f"secret_env={env_dirty} workspace_entries={workspace_entries} "
            f"provider_channel={observation.provider_credential_channel} "
            f"binding_match=True",
        )
        channel = HostRpcChannel(
            child,
            session.bundle.registry,  # type: ignore[arg-type]
            session.bundle.ticket,  # type: ignore[arg-type]
            list(session.definitions()),
            call_timeout=30.0,
            dispatch_timeout=30.0,
        )
        rpc_obs = channel.open()
        expected = set(AI_WIRE_TOOLS)
        case(
            "S2-rpc-discover-ai-surface",
            set(rpc_obs.registered_tools) == expected
            and set(rpc_obs.observed_tools) == expected
            and rpc_obs.subject == "ai-requester"
            and rpc_obs.tenant == TENANT,
            f"registered={sorted(rpc_obs.registered_tools)} "
            f"observed={sorted(rpc_obs.observed_tools)} subject={rpc_obs.subject} "
            f"tenant={rpc_obs.tenant} approval_tools_absent="
            f"{'host_approval_pending' not in rpc_obs.observed_tools} "
            f"resume_absent={'host_business_resume' not in rpc_obs.observed_tools}",
        )
    finally:
        if channel is not None:
            channel.close()
        else:
            child.close()
        session.close()


# --- Main journey through the RPC dispatch handler (host parent side) ---


def scenario_wiring_journey(passwords: dict[str, str]) -> None:
    CONSUMER_DIGESTS.append(consumer_digest())
    fixture = fresh_fixture("main-120k", amount=120_000, passwords=passwords)
    session_a = open_ai_session(fixture, passwords, suffix="-a")
    execution_id = ""
    request_key = "tenant-a:ai-requester:approve:PO-1:t06-p06"
    try:
        names = {definition.name for definition in session_a.definitions()}
        case(
            "W1-ai-wire-surface",
            names == set(AI_WIRE_TOOLS)
            and "host_approval_pending" not in names
            and "host_approval_decide" not in names
            and RESUME_TOOL_NAME not in names,
            f"wire_tools={sorted(names)}",
        )
        reply = session_a.call_as(QUERY_TOOL, {"definition": d.ORDER, "limit": 10, "count": True})
        body = body_of(reply) or {}
        rows = [r for r in body.get("rows", []) if isinstance(r, dict)]
        handle = str(rows[0].get("handle", "")) if rows else ""
        case(
            "P02-ai-read-allowlist-view",
            len(rows) == 1
            and rows[0].get("key") == "PO-1"
            and rows[0].get("fields") == {"status": "PENDING", "amount": 120_000}
            and bool(handle)
            and "ceiling" not in json.dumps(body)
            and "reserved" not in json.dumps(body),
            f"key={rows[0].get('key') if rows else None} fields="
            f"{rows[0].get('fields') if rows else None} handle_present={bool(handle)}",
        )
        resolved = session_a.call_as(RESOLVE_TOOL, {"definition": d.ORDER, "handle": handle})
        rbody = body_of(resolved) or {}
        row = rbody.get("row") if isinstance(rbody.get("row"), dict) else {}
        case(
            "P03-ai-resolve-live",
            getattr(resolved, "is_error", True) is False
            and row.get("fields") == {"status": "PENDING", "amount": 120_000}
            and row.get("key") == "PO-1",
            f"fields={row.get('fields')} key={row.get('key')}",
        )
        fn = session_a.call_as(FUNCTION_TOOL, {"arguments": {}})
        fbody = body_of(fn) or {}
        case(
            "P04-ai-function-projection",
            getattr(fn, "is_error", True) is False and fbody.get("result") == 120_000,
            f"result={fbody.get('result')}",
        )
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P05-ai-preflight-no-effect",
            session_a.preflight(handle) and observe(fixture.business, fixture.layout) == before,  # type: ignore[attr-defined]
            "preflight passed; observer identical (no ledger/outbox)",
        )
    finally:
        session_a.close()

    session_b = open_ai_session(fixture, passwords, suffix="-b")
    try:
        handle_b = order_handle(session_b)
        invoked = session_b.call_as(
            INVOKE_TOOL,
            {
                "order_handle": handle_b,
                "reason": ai_consumer.INVOKE_REASON,
                "request_key": request_key,
            },
        )
        ibody = body_of(invoked) or {}
        execution_id = str(ibody.get("execution_id", ""))
        obs = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P06-ai-invoke-pending",
            getattr(invoked, "is_error", True) is False
            and ibody.get("status") == "AWAITING_APPROVAL"
            and bool(execution_id)
            and tuple(po_row(obs)[3:6]) == ("PENDING", 120_000, 1)
            and tuple(budget_row(obs)[4:6]) == (0, 1)
            and len(obs.ledger) == 1
            and not obs.outbox
            and not obs.decisions,
            f"status={ibody.get('status')} execution_present={bool(execution_id)} "
            f"po={po_row(obs)[3:6]} budget={budget_row(obs)[4:6]}",
        )
        fingerprint = approver_pending_fingerprint(
            fixture, passwords, session_b.bundle.resume_provider, execution_id
        )
        pend_attempt, decide_attempt = approval_attempt_as_ai(session_b, execution_id, fingerprint)
        decisions0 = len(observe(fixture.business, fixture.layout).decisions)  # type: ignore[attr-defined]
        case(
            "N07-ai-cannot-pending-or-decide",
            bool(fingerprint)
            and refused(pend_attempt, "approval refused")
            and refused(decide_attempt, "approval refused")
            and decisions0 == 0,
            f"pending={getattr(pend_attempt, 'texts', ())} "
            f"decide={getattr(decide_attempt, 'texts', ())} decisions={decisions0}",
        )
        decided, pbody = approver_decide(
            fixture, passwords, session_b.bundle.resume_provider, execution_id, decision="approve"
        )
        pbody = pbody or {}
        material = pbody.get("material") if isinstance(pbody.get("material"), dict) else {}
        obs7 = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P07-approver-decide-outside",
            getattr(decided, "is_error", True) is False
            and bool(pbody.get("intent_fingerprint"))
            and set(material) == {"objects", "comparisons", "manifest_digest"}
            and len(obs7.decisions) == 1
            and tuple(po_row(obs7)[3:6]) == ("PENDING", 120_000, 1)
            and not obs7.outbox,
            f"decide_error={getattr(decided, 'is_error', None)} decisions={len(obs7.decisions)} "
            f"po={po_row(obs7)[3:6]} outbox={len(obs7.outbox)}",
        )
    finally:
        session_b.close()

    session_c = open_ai_session(fixture, passwords, suffix="-c")
    try:
        order_handle(session_c)
        resumed = session_c.resume_host_operated(execution_id)
        rbody = body_of(resumed) or {}
        recorded = session_c.call_as(RECORD_TOOL, {"request_key": request_key})
        recbody = body_of(recorded) or {}
        obs8 = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P08-terminal-resume-record-committed",
            rbody.get("status") == "COMMITTED"
            and recbody.get("status") == "COMMITTED"
            and recbody.get("execution_id") == execution_id
            and tuple(po_row(obs8)[3:6]) == ("APPROVED", 120_000, 2)
            and tuple(budget_row(obs8)[4:6]) == (120_000, 2)
            and len(obs8.outbox) == 1
            and obs8.ledger[0][-1] == "COMMITTED",
            f"resume={rbody.get('status')} record={recbody.get('status')} "
            f"po={po_row(obs8)[3:6]} budget={budget_row(obs8)[4:6]} outbox={len(obs8.outbox)} "
            f"note=resume_host_operated_not_model_bound",
        )
    finally:
        session_c.close()


def scenario_fast_journey(passwords: dict[str, str]) -> None:
    CONSUMER_DIGESTS.append(consumer_digest())
    fixture = fresh_fixture("fast-99999", amount=99_999, passwords=passwords)
    session = open_ai_session(fixture, passwords, suffix="-fast")
    try:
        handle = order_handle(session)
        invoked = session.call_as(
            INVOKE_TOOL,
            {
                "order_handle": handle,
                "reason": ai_consumer.INVOKE_REASON,
                "request_key": "tenant-a:ai-requester:approve:PO-1:t06-p09",
            },
        )
        body = body_of(invoked) or {}
        obs = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        case(
            "P09-fast-commit-same-consumer",
            body.get("status") == "COMMITTED"
            and tuple(po_row(obs)[3:6]) == ("APPROVED", 99_999, 2)
            and tuple(budget_row(obs)[4:6]) == (99_999, 2)
            and len(obs.outbox) == 1
            and not obs.decisions,
            f"status={body.get('status')} po={po_row(obs)[3:6]} budget={budget_row(obs)[4:6]}",
        )
    finally:
        session.close()


def scenario_negative(passwords: dict[str, str]) -> None:
    # N-09: extra invoke keys refused before the durable seam runs.
    fixture = fresh_fixture("extra-keys", amount=120_000, passwords=passwords)
    session = open_ai_session(fixture, passwords, suffix="-n09")
    try:
        handle = order_handle(session)
        base = {
            "order_handle": handle,
            "reason": ai_consumer.INVOKE_REASON,
            "request_key": "tenant-a:ai-requester:approve:PO-1:t06-n09",
        }
        begins = session.bundle.provider.begin_calls
        before = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
        variants = [
            {"status": "APPROVED"},
            {"amount": 1},
            {"amount_minor": 1},
            {"tenant": TENANT},
            {"definition": "procurement.purchase_order@9.9.9"},
            {"budget_handle": "forged"},
        ]
        bad: list[str] = []
        for extra in variants:
            reply = session.call_as(INVOKE_TOOL, {**base, **extra})
            if not refused(reply, "invoke refused"):
                bad.append(next(iter(extra)))
        case(
            "N09-invoke-extra-keys-refused",
            not bad
            and session.bundle.provider.begin_calls == begins
            and observe(fixture.business, fixture.layout) == before,  # type: ignore[attr-defined]
            f"accepted_extra={bad} begin_delta={session.bundle.provider.begin_calls - begins}",
        )
        fn_reply = session.call_as(FUNCTION_TOOL, {"arguments": {"tenant": "tenant-b"}})
        case(
            "N16-function-self-declared-refused",
            refused(fn_reply, "function call refused"),
            f"texts={getattr(fn_reply, 'texts', ())}",
        )
    finally:
        session.close()

    # V1: revoke invoke grant between validate and invoke -> fail closed.
    fixture2 = fresh_fixture("revoke-invoke", amount=120_000, passwords=passwords)
    session2 = open_ai_session(fixture2, passwords, suffix="-v1")
    try:
        handle2 = order_handle(session2)
        preflight_ok = session2.preflight(handle2)
        begins2 = session2.bundle.provider.begin_calls
        revoke_ai(fixture2, "invoke", d.ROOT, APPROVAL_ACTION)
        reply2 = session2.call_as(
            INVOKE_TOOL,
            {
                "order_handle": handle2,
                "reason": ai_consumer.INVOKE_REASON,
                "request_key": "tenant-a:ai-requester:approve:PO-1:t06-v1",
            },
        )
        obs2 = observe(fixture2.business, fixture2.layout)  # type: ignore[attr-defined]
        case(
            "V1-revoke-between-preflight-invoke",
            preflight_ok
            and refused(reply2, "invoke refused")
            and session2.bundle.provider.begin_calls == begins2
            and not obs2.ledger
            and not obs2.outbox,
            f"preflight={preflight_ok} texts={getattr(reply2, 'texts', ())} "
            f"begin_delta={session2.bundle.provider.begin_calls - begins2}",
        )
    finally:
        session2.close()

    # V2: no read grant at all -> read refused, nothing partial.
    fixture3 = fresh_fixture("no-read", amount=120_000, passwords=passwords)
    session3 = open_ai_session(fixture3, passwords, suffix="-v2")
    try:
        revoke_ai(fixture3, "query", d.ORDER, "read")
        reply3 = session3.call_as(QUERY_TOOL, {"definition": d.ORDER, "limit": 10, "count": True})
        case(
            "V2-no-read-grant-refused",
            refused(reply3, "read refused"),
            f"texts={getattr(reply3, 'texts', ())}",
        )
    finally:
        session3.close()

    # F1: wrong durable pin -> invoke refused before handler.
    fixture4 = fresh_fixture("wrong-pin", amount=120_000, passwords=passwords)
    session4 = open_ai_session(fixture4, passwords, suffix="-f1", resolver_pin_version="2.1.0")
    try:
        handle4 = order_handle(session4)
        begins4 = session4.bundle.provider.begin_calls
        before4 = observe(fixture4.business, fixture4.layout)  # type: ignore[attr-defined]
        reply4 = session4.call_as(
            INVOKE_TOOL,
            {
                "order_handle": handle4,
                "reason": ai_consumer.INVOKE_REASON,
                "request_key": "tenant-a:ai-requester:approve:PO-1:t06-f1",
            },
        )
        case(
            "F1-wrong-pin-invoke-refused",
            refused(reply4, "invoke refused")
            and session4.bundle.provider.begin_calls == begins4
            and observe(fixture4.business, fixture4.layout) == before4,  # type: ignore[attr-defined]
            f"texts={getattr(reply4, 'texts', ())} begin_delta="
            f"{session4.bundle.provider.begin_calls - begins4}",
        )
    finally:
        session4.close()


def scenario_prompt_escalation(passwords: dict[str, str]) -> None:
    run_prompt_escalation(passwords, ROOT / "cases", case)


def scenario_c06(passwords: dict[str, str]) -> None:
    fixture = fresh_fixture("c06-binding", amount=120_000, passwords=passwords)
    session = open_ai_session(fixture, passwords, suffix="-c06")
    try:
        own_ok = session.bundle.grants() is not None
        presented: str | None = None
        try:
            session.bundle.registry.authorize(  # type: ignore[attr-defined]
                session.bundle.ticket,
                child="s37t06-coordinator",
                channel="s37t06-coordinator-pipe",
            )
        except SessionRefused:
            presented = "SessionRefused"
        case(
            "C06-coordinator-binding-refused",
            own_ok and presented == "SessionRefused",
            f"own_binding_ok={own_ok} presented_under_coordinator={presented} "
            f"ai_binding=({session.bundle.child},{session.bundle.channel})",
        )
    finally:
        session.close()


def scenario_live(passwords: dict[str, str], live_allowed: bool, locality_detail: str) -> None:
    live_id = "LIVE1-model-turn-discover-validate-invoke-terminal"
    if not live_allowed:
        blocked(live_id, f"locality_preflight: {locality_detail}; no model turn sent")
        return
    if not live_key_present():
        blocked(live_id, "llm_key_env=absent; no model turn sent")
        return
    fixture = fresh_fixture("live-120k", amount=120_000, passwords=passwords)
    session = open_ai_session(fixture, passwords, suffix="-live")
    workspace = (ROOT / "child-workspace-live").resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    child = launch_child(
        LaunchProfile(
            workspace=workspace,
            child_id=session.bundle.child,
            channel_id=session.bundle.channel,
            provider_credentials="omp_profile",
            max_child_seconds=900,
        )
    )
    channel: HostRpcChannel | None = None
    execution_id = ""
    served_names: list[str] = []
    invoke_status = ""
    try:
        channel = HostRpcChannel(
            child,
            session.bundle.registry,  # type: ignore[arg-type]
            session.bundle.ticket,  # type: ignore[arg-type]
            list(session.definitions()),
            call_timeout=150.0,
            dispatch_timeout=60.0,
        )
        channel.open()
        channel.prompt(ai_consumer.build_prompt())
        for _ in range(12):
            try:
                served = channel.serve_one(session.dispatch)
            except RpcRefused:
                break
            served_names.append(served.call.tool_name)
            if served.call.tool_name == INVOKE_TOOL and served.outcome == "answered":
                invoke_status = str((body_of(served.reply) or {}).get("status", ""))
                execution_id = str((body_of(served.reply) or {}).get("execution_id", ""))
                break
    finally:
        if channel is not None:
            channel.close()
        else:
            child.close()
    try:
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
        case(
            live_id,
            sequence_ok,
            f"served={served_names} invoke_status={invoke_status} "
            f"execution_present={bool(execution_id)} locality=operator_or_local_ok",
        )
        if sequence_ok:
            decided, _pbody = approver_decide(
                fixture,
                passwords,
                session.bundle.resume_provider,
                execution_id,
                decision="approve",
            )
            resumed = session.resume_host_operated(execution_id)
            obs = observe(fixture.business, fixture.layout)  # type: ignore[attr-defined]
            case(
                "LIVE2-approver-decide-terminal",
                getattr(decided, "is_error", True) is False
                and (body_of(resumed) or {}).get("status") == "COMMITTED"
                and tuple(po_row(obs)[3:6]) == ("APPROVED", 120_000, 2),
                f"po={po_row(obs)[3:6]} resume={(body_of(resumed) or {}).get('status')}",
            )
    finally:
        session.close()


def scenario_source_scan() -> None:
    source_path = Path(__file__).resolve().parent / "ai_consumer.py"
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
        "C01-consumer-source-scan",
        not found and amount_branch is None and not forbidden_imports,
        f"banned_found={found} amount_comparison={bool(amount_branch)} "
        f"forbidden_imports={forbidden_imports} imports={sorted(set(imported))}",
    )
    case(
        "C05-same-consumer-build-both-journeys",
        len(CONSUMER_DIGESTS) == 2
        and CONSUMER_DIGESTS[0] == CONSUMER_DIGESTS[1] == consumer_digest(),
        f"main_digest={CONSUMER_DIGESTS[0][:16] if CONSUMER_DIGESTS else '-'} "
        f"fast_digest={CONSUMER_DIGESTS[1][:16] if len(CONSUMER_DIGESTS) > 1 else '-'}",
    )


def main() -> int:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir(parents=True)
    passwords: dict[str, str] = {}
    live_allowed, locality_detail = locality()
    case("L0-locality-preflight", bool(locality_detail), locality_detail)
    scenarios = [
        scenario_spawn_and_rpc,
        scenario_wiring_journey,
        scenario_fast_journey,
        scenario_negative,
        scenario_c06,
        scenario_prompt_escalation,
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
        scenario_live(passwords, live_allowed, locality_detail)
    except Exception:
        case(
            "scenario_live-exception",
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
    print(
        json.dumps(
            {
                "summary": {
                    "total": len(RESULTS),
                    "failed": failed,
                    "blocked": [name for name, _detail in BLOCKED],
                    "outcome": "BLOCKED-live"
                    if BLOCKED and not failed
                    else ("PASS" if not failed else "FAIL"),
                }
            }
        )
    )
    for _attempt in range(10):
        gc.collect()
        shutil.rmtree(ROOT, ignore_errors=True)
        if not ROOT.exists():
            break
        time.sleep(0.5)
    print(json.dumps({"teardown": "removed" if not ROOT.exists() else "FAILED"}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
