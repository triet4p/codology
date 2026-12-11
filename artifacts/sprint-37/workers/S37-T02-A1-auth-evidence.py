"""Host-auth evidence runner for the M4 consumer principals (T02).

Runs the real host stack in-process as the host parent: real AuthorityStore
(mutations audited in the same transaction), real HostLogin credential
verification, real SessionRegistry/HostPolicyAuthority, and the real
HostReadToolset / HostInvokeToolset / HostApprovalToolset over a file-backed
SQLite business database seeded by the conditional-approval fixture.

Every case prints one JSON line. Exit code is non-zero when any case fails.
Passwords are generated at runtime, kept in memory only, and never printed.
Deployment lives under .tmp/ and is removed at teardown.
"""

from __future__ import annotations

import json
import secrets
import shutil
import sqlite3
import sys
import traceback
from contextlib import closing
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from codology.actions.ledger import EXECUTION_READ_PERMISSION
from codology.adapters.sqlite.audit import recorder_for_provider
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.resume import ResumeSQLiteProvider
from codology.host.approval import (
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
    ApprovalContract,
    HostApprovalToolset,
)
from codology.host.authority.login import HostLogin, hash_credential
from codology.host.authority.policy import HostPolicyAuthority, OperationTarget, PermissionClaim
from codology.host.authority.session import SessionRefused, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.business import (
    QUERY_TOOL_NAME,
    RESOLVE_TOOL_NAME,
    HostReadToolset,
    ReadResource,
)
from codology.host.invoke import (
    INVOKE_TOOL_NAME,
    HostBusinessToolset,
    HostInvokeToolset,
    InvokeContract,
)
from codology.host.launcher import PINNED_VERSION, LaunchProfile, launch_child
from codology.host.rpc import HostToolCall
from codology.read.query import OrderBy
from examples.conditional_approval import database, wiring
from examples.conditional_approval import declarations as d
from host_auth_evidence_support import Probe, body_of, invoke_contract, observer, read_resources

TENANT = database.TENANT
FOREIGN = database.FOREIGN_TENANT
SCOPE = database.SCOPE
ORDER_READ = "purchase_order.read"
BUDGET_READ = "budget.read"
WRITE_PERMISSION = "field.write"
APPROVAL_ACTION = "approve"
OPERATOR = "s37-t02-operator"
DEPLOY = Path(".tmp") / "s37-m4" / "host"

RESULTS: list[tuple[str, bool, str]] = []


def case(case_id: str, ok: bool, detail: str) -> None:
    RESULTS.append((case_id, ok, detail))
    print(json.dumps({"case": case_id, "ok": ok, "detail": detail}, ensure_ascii=False))


def info(case_id: str, detail: str) -> None:
    print(json.dumps({"case": case_id, "info": detail}, ensure_ascii=False))


class FakeClock:
    def __init__(self) -> None:
        self.seconds = 1_000_000.0

    def __call__(self) -> float:
        return self.seconds


def main() -> int:
    deploy = Path.cwd() / DEPLOY
    if deploy.exists():
        shutil.rmtree(deploy)
    deploy.mkdir(parents=True)
    ai_workspace = deploy / "child-ai" / "workspace"
    ai_workspace.mkdir(parents=True)

    clock = FakeClock()
    authority = AuthorityStore(deploy / "authority.sqlite3")
    authority.initialize()
    authority.create_tenant(TENANT, "Tenant A", actor=OPERATOR)
    authority.create_tenant(FOREIGN, "Tenant B", actor=OPERATOR)

    subjects = {
        "app": ("app-inbox", TENANT, SCOPE),
        "automation": ("automation-reconciler", TENANT, SCOPE),
        "ai": ("ai-requester", TENANT, SCOPE),
        "approver": ("approver-reviewer", TENANT, SCOPE),
        "wrong-scope": ("wrong-scope-subject", TENANT, "team-2"),
        "no-budget": ("no-budget-subject", TENANT, SCOPE),
        "foreign": ("tenant-b-requester", FOREIGN, SCOPE),
    }
    passwords: dict[str, str] = {}
    logins: dict[str, str] = {}
    for key, (subject, tenant, _scope) in subjects.items():
        passwords[key] = secrets.token_urlsafe(24)
        logins[key] = subject + "@example.test"
        authority.create_account(
            subject,
            logins[key],
            actor=OPERATOR,
            credential_hash=hash_credential(passwords[key]),
        )
        authority.add_membership(subject, tenant, actor=OPERATOR)

    requester_grants = (
        ("query", d.ORDER, "read"),
        ("query", d.BUDGET, "read"),
        ("invoke", d.ROOT, APPROVAL_ACTION),
        ("invoke", d.RESERVE, "reserve"),
        ("record", d.ROOT, APPROVAL_ACTION),
        ("write", d.ORDER, "status"),
        ("write", d.BUDGET, "reserved"),
    )

    def grant(key: str, operation: str, definition: str, action: str, scope: str) -> None:
        subject, tenant, _ = subjects[key]
        authority.grant_permission(
            subject, tenant, operation, definition, action, scope, actor=OPERATOR
        )

    def revoke(key: str, operation: str, definition: str, action: str, scope: str) -> None:
        subject, tenant, _ = subjects[key]
        authority.revoke_permission(
            subject, tenant, operation, definition, action, scope, actor=OPERATOR
        )

    for key in ("app", "automation", "ai"):
        for operation, definition, action in requester_grants:
            grant(key, operation, definition, action, SCOPE)
    for operation, definition, action in requester_grants:
        grant("wrong-scope", operation, definition, action, "team-2")
    grant("no-budget", "query", d.ORDER, "read", SCOPE)
    for operation, definition, action in requester_grants:
        grant("foreign", operation, definition, action, SCOPE)
    grant("approver", "approval", d.ROOT, APPROVAL_ACTION, SCOPE)
    authority.grant_role(subjects["approver"][0], TENANT, d.APPROVAL_ROLE, SCOPE, actor=OPERATOR)
    case(
        "S0-provision", True, "7 principals provisioned in real AuthorityStore with audited grants"
    )

    login = HostLogin(authority, deploy / "login-guard.sqlite3")
    registry = SessionRegistry(authority, clock=clock)
    policy = HostPolicyAuthority(registry)

    try:
        login.login(logins["app"], "not-the-password")
        case("S0-bad-login", False, "wrong password was accepted")
    except Exception as exc:  # uniform refusal expected
        case("S0-bad-login", True, f"wrong password refused ({type(exc).__name__})")

    bindings = {
        "app": ("child-app", "pipe-app"),
        "automation": ("child-automation", "pipe-automation"),
        "ai": ("child-ai-host-spawned", "pipe-ai-host-1"),
        "approver": ("child-approver", "pipe-approver"),
        "wrong-scope": ("child-wrong-scope", "pipe-wrong-scope"),
        "no-budget": ("child-no-budget", "pipe-no-budget"),
        "foreign": ("child-foreign", "pipe-foreign"),
    }
    tickets: dict[str, object] = {}
    for key, (subject, tenant, _scope) in subjects.items():
        identity = login.login(logins[key], passwords[key])
        child, channel = bindings[key]
        tickets[key] = registry.open(identity, tenant=tenant, child=child, channel=channel)
    case(
        "S0-login-sessions",
        True,
        "all 7 principals logged in via HostLogin; distinct tickets/bindings",
    )

    try:
        app_identity = login.login(logins["app"], passwords["app"])
        registry.open(app_identity, tenant=FOREIGN, child="child-x", channel="pipe-x")
        case("S0-tenant-open-mismatch", False, "tenant-b session opened for tenant-a principal")
    except SessionRefused as exc:
        case("S0-tenant-open-mismatch", True, f"session open refused reason={exc.reason}")
    except Exception as exc:
        case("S0-tenant-open-mismatch", True, f"session open refused ({type(exc).__name__})")

    # P-01/N-19: discover = live policy authorize per candidate target.
    def target(operation: str) -> OperationTarget:
        if operation == "query-order":
            return OperationTarget(
                "query",
                wiring.ORDER_KEY,
                (PermissionClaim(d.ORDER, "read", ORDER_READ),),
                (SCOPE,),
            )
        if operation == "query-budget":
            return OperationTarget(
                "query",
                wiring.BUDGET_KEY,
                (PermissionClaim(d.BUDGET, "read", BUDGET_READ),),
                (SCOPE,),
            )
        if operation == "invoke-root":
            return OperationTarget(
                "invoke",
                wiring.ROOT_KEY,
                (PermissionClaim(d.ROOT, APPROVAL_ACTION, d.APPROVE_PERMISSION),),
                (SCOPE,),
            )
        return OperationTarget(
            "approval",
            wiring.ROOT_KEY,
            (PermissionClaim(d.ROOT, APPROVAL_ACTION, d.APPROVE_PERMISSION),),
            (SCOPE,),
        )

    def allowed(key: str, operation: str) -> bool:
        child, channel = bindings[key]
        try:
            policy.authorize(
                tickets[key],
                child=child,
                channel=channel,
                target=target(operation),  # type: ignore[arg-type]
            )
            return True
        except Exception:
            return False

    matrix = {
        key: {
            op: allowed(key, op)
            for op in ("query-order", "query-budget", "invoke-root", "approval-root")
        }
        for key in subjects
    }
    expect = {
        "app": {
            "query-order": True,
            "query-budget": True,
            "invoke-root": True,
            "approval-root": False,
        },
        "automation": {
            "query-order": True,
            "query-budget": True,
            "invoke-root": True,
            "approval-root": False,
        },
        "ai": {
            "query-order": True,
            "query-budget": True,
            "invoke-root": True,
            "approval-root": False,
        },
        "approver": {
            "query-order": False,
            "query-budget": False,
            "invoke-root": False,
            "approval-root": True,
        },
        "wrong-scope": {
            "query-order": False,
            "query-budget": False,
            "invoke-root": False,
            "approval-root": False,
        },
        "no-budget": {
            "query-order": True,
            "query-budget": False,
            "invoke-root": False,
            "approval-root": False,
        },
        "foreign": {
            "query-order": True,
            "query-budget": True,
            "invoke-root": True,
            "approval-root": False,
        },
    }
    case("P01-discover-matrix", matrix == expect, json.dumps(matrix, sort_keys=True))

    # AI child spawned by the host under the pinned launcher (C-06 spawn
    # record + C-02 child env). The child stays alive until teardown.
    ai_child = None
    try:
        ai_child = launch_child(
            LaunchProfile(
                workspace=ai_workspace,
                child_id=bindings["ai"][0],
                channel_id=bindings["ai"][1],
                provider_credentials="none",
            )
        )
        obs = ai_child.observation
        spawn_grants = registry.authorize(
            tickets["ai"],
            child=bindings["ai"][0],
            channel=bindings["ai"][1],  # type: ignore[arg-type]
        )
        spawn_ok = (
            obs.version == PINNED_VERSION
            and ai_child.child_id == bindings["ai"][0]
            and ai_child.channel_id == bindings["ai"][1]
            and spawn_grants.subject == subjects["ai"][0]
            and spawn_grants.tenant == TENANT
            and obs.provider_credential_channel == "none"
            and obs.session_persistence == "none"
        )
        case(
            "C06-ai-child-spawn-record",
            spawn_ok,
            f"version={obs.version} child={ai_child.child_id} channel={ai_child.channel_id} "
            f"session_subject={spawn_grants.subject} tenant={spawn_grants.tenant} "
            f"provider_channel={obs.provider_credential_channel} tools={list(obs.tool_names)}",
        )
        markers = ("PASSWORD", "SECRET", "TOKEN", "API_KEY", "DSN", "CREDENTIAL", "PRIVATE_KEY")
        env_hits = [k for k in ai_child.env_keys if any(m in k.upper() for m in markers)]
        workspace_entries = sorted(p.name for p in ai_workspace.iterdir())
        case(
            "C02-child-env",
            not env_hits and not workspace_entries,
            f"actual child env names={list(ai_child.env_keys)} secret_marker_hits={env_hits} "
            f"workspace_entries={workspace_entries}",
        )
    except Exception as exc:
        case(
            "C06-ai-child-spawn-record",
            False,
            f"launcher refused spawn: {type(exc).__name__}: {exc}",
        )
        case("C02-child-env", False, "no child process to inspect (spawn refused above)")

    def build_host(
        key: str, business: Path, raw: SQLiteProvider
    ) -> tuple[HostBusinessToolset, Probe]:
        probe = Probe(raw)
        read = HostReadToolset(cast(object, probe), read_resources())  # type: ignore[arg-type]
        invoke = HostInvokeToolset(read, invoke_contract(probe))
        business_toolset = HostBusinessToolset(read, invoke)
        child, channel = bindings[key]
        business_toolset.bind(
            tickets[key],
            child=child,
            channel=channel,
            policy=policy,  # type: ignore[arg-type]
        )
        return business_toolset, probe

    def dispatch(toolset: object, key: str, tool: str, arguments: dict[str, object]) -> object:
        child, channel = bindings[key]
        grants = registry.authorize(tickets[key], child=child, channel=channel)  # type: ignore[arg-type]
        return toolset.dispatch(  # type: ignore[attr-defined]
            HostToolCall(f"t02-{key}-{tool}", f"t02-use-{key}-{tool}", tool, arguments), grants
        )

    def query_handles(toolset: object, key: str) -> tuple[dict[str, str], object]:
        reply = dispatch(
            toolset, key, QUERY_TOOL_NAME, {"definition": d.ORDER, "limit": 10, "count": True}
        )
        body = body_of(reply)
        handles: dict[str, str] = {}
        if body:
            for row in cast(list, body.get("rows", [])):
                handles[str(row["key"])] = str(row["handle"])
        return handles, reply

    def invoke_pending(
        toolset: object, key: str, handles: dict[str, str], request_key: str
    ) -> tuple[dict[str, object] | None, object]:
        budget_reply = dispatch(
            toolset, key, QUERY_TOOL_NAME, {"definition": d.BUDGET, "limit": 10, "count": True}
        )
        budget_body = body_of(budget_reply) or {}
        budget_handle = ""
        for row in cast(list, budget_body.get("rows", [])):
            if row["key"] == "B-1":
                budget_handle = str(row["handle"])
        reply = dispatch(
            toolset,
            key,
            INVOKE_TOOL_NAME,
            {
                "order_handle": handles["PO-1"],
                "budget_handle": budget_handle,
                "reason": "budget approval requested",
                "request_key": request_key,
            },
        )
        return body_of(reply), reply

    # --- Positive journey on a fresh DB (app -> approver) ---
    business1 = deploy / "business-app.sqlite3"
    wiring.install(business1)
    raw1 = wiring.sqlite_provider(business1)
    app_toolset, app_probe = build_host("app", business1, raw1)

    handles, qreply = query_handles(app_toolset, "app")
    qbody = body_of(qreply) or {}
    case(
        "P02-N01-app-query",
        getattr(qreply, "is_error", True) is False
        and set(handles) == {"PO-1"}
        and qbody.get("count") == 1,
        f"keys={sorted(handles)} count={qbody.get('count')}",
    )
    resolved = dispatch(
        app_toolset,
        "app",
        RESOLVE_TOOL_NAME,
        {"definition": d.ORDER, "handle": handles.get("PO-1", "")},
    )
    rbody = body_of(resolved) or {}
    rrow = rbody.get("row") if isinstance(rbody.get("row"), dict) else rbody
    rvalues = rrow.get("values") or rrow.get("fields")
    rvalues = rvalues if isinstance(rvalues, dict) else {}
    rstatus = rrow.get("status") or rvalues.get("status")
    case(
        "P03-app-resolve",
        getattr(resolved, "is_error", True) is False
        and rrow.get("key") == "PO-1"
        and rstatus == "PENDING",
        f"resolved key={rrow.get('key')} status={rstatus} row={json.dumps(rrow, default=str)[:220]}",
    )
    case("P05-app-validate", allowed("app", "invoke-root"), "live invoke authorize before invoke")
    pending_body, _pending_reply = invoke_pending(
        app_toolset, "app", handles, "tenant-a:app-inbox:approve:PO-1:t02-001"
    )
    execution_id = str((pending_body or {}).get("execution_id", ""))
    case(
        "P06-app-invoke",
        (pending_body or {}).get("status") == "AWAITING_APPROVAL" and bool(execution_id),
        f"status={(pending_body or {}).get('status')} execution={execution_id[:8] if execution_id else 'none'}",
    )
    obs = observer(business1)
    po1 = next(r for r in obs["orders"] if r["id"] == "PO-1")  # type: ignore[arg-type]
    b1 = next(r for r in obs["budgets"] if r["id"] == "B-1")  # type: ignore[arg-type]
    case(
        "P06-observer-pending",
        po1["status"] == "PENDING"
        and b1["reserved"] == 0
        and obs["counts"].get("outbox", obs["counts"].get("effect_outbox", 0)) == 0,
        f"PO-1={po1['status']} B-1.reserved={b1['reserved']} counts={obs['counts']}",
    )

    resume_provider = ResumeSQLiteProvider(raw1)
    approver_toolset = HostApprovalToolset(
        ApprovalContract(
            action=wiring.ROOT_KEY,
            action_name=APPROVAL_ACTION,
            provider=resume_provider,
            scopes=(SCOPE,),
            audit_recorder=recorder_for_provider(resume_provider),
        )
    )
    achild, achannel = bindings["approver"]
    approver_toolset.bind(tickets["approver"], child=achild, channel=achannel, policy=policy)  # type: ignore[arg-type]
    pending_reply = dispatch(
        approver_toolset, "approver", PENDING_TOOL_NAME, {"execution_id": execution_id}
    )
    pbody = body_of(pending_reply) or {}
    fingerprint = str(pbody.get("intent_fingerprint", ""))
    case(
        "P07-approver-pending",
        getattr(pending_reply, "is_error", True) is False and bool(fingerprint),
        f"pending keys={sorted(pbody)} fingerprint={'yes' if fingerprint else 'no'}",
    )
    decide_reply = dispatch(
        approver_toolset,
        "approver",
        DECIDE_TOOL_NAME,
        {
            "execution_id": execution_id,
            "intent_fingerprint": fingerprint,
            "decision": "approve",
            "reason": "finance confirmed budget",
        },
    )
    dbody = body_of(decide_reply) or {}
    obs_after_decide = observer(business1)
    po1_after = next(r for r in obs_after_decide["orders"] if r["id"] == "PO-1")  # type: ignore[arg-type]
    case(
        "P07-approver-decide",
        getattr(decide_reply, "is_error", True) is False
        and dbody.get("decision") == "APPROVE"
        and po1_after["status"] == "PENDING",
        f"decision={dbody.get('decision')} PO-1 still {po1_after['status']} (no write at decide)",
    )

    # --- Negatives on the same DB ---
    obs_before_n04 = observer(business1)["counts"]
    variant_fields = (
        "tenant",
        "subject",
        "principal",
        "permissions",
        "grants",
        "scope",
        "tenantId",
    )
    variant_failures: list[str] = []
    for field in variant_fields:
        app_probe.reset()
        bad = dispatch(
            app_toolset,
            "app",
            QUERY_TOOL_NAME,
            {"definition": d.ORDER, "limit": 10, "count": True, field: "tenant-b"},
        )
        if getattr(bad, "is_error", False) is not True or app_probe.total() != 0:
            variant_failures.append(field)
    case(
        "N04-self-declared-variants",
        not variant_failures,
        f"fields={list(variant_fields)} failures={variant_failures} "
        f"last_texts={getattr(bad, 'texts', ())}",
    )
    app_probe.reset()
    raw_id_before = observer(business1)["counts"]
    fake = dispatch(
        app_toolset, "app", RESOLVE_TOOL_NAME, {"definition": d.ORDER, "handle": "PO-1"}
    )
    raw_id_after = observer(business1)["counts"]
    case(
        "N04-raw-id-as-handle",
        getattr(fake, "is_error", False) is True
        and app_probe.total() == 0
        and raw_id_after == raw_id_before == obs_before_n04,
        f"texts={getattr(fake, 'texts', ())} provider_calls={app_probe.total()} "
        f"observer_unchanged={raw_id_after == raw_id_before}",
    )
    budget_reply_n04 = dispatch(
        app_toolset, "app", QUERY_TOOL_NAME, {"definition": d.BUDGET, "limit": 10, "count": True}
    )
    budget_handle_n04 = ""
    for row in cast(list, (body_of(budget_reply_n04) or {}).get("rows", [])):
        if row["key"] == "B-1":
            budget_handle_n04 = str(row["handle"])
    app_probe.reset()
    bad_invoke = dispatch(
        app_toolset,
        "app",
        INVOKE_TOOL_NAME,
        {
            "order_handle": handles.get("PO-1", ""),
            "budget_handle": budget_handle_n04,
            "reason": "budget approval requested",
            "request_key": "tenant-a:app-inbox:approve:PO-1:t02-n04",
            "permissions": ["purchase_order.approve"],
        },
    )
    case(
        "N04-self-declared-invoke",
        getattr(bad_invoke, "is_error", False) is True and app_probe.begin_calls == 0,
        f"texts={getattr(bad_invoke, 'texts', ())} begin_calls={app_probe.begin_calls} "
        f"observer_unchanged={observer(business1)['counts'] == obs_before_n04}",
    )

    # N-03a revoke between query and resolve.
    handles2, _ = query_handles(app_toolset, "app")
    revoke("app", "query", d.ORDER, "read", SCOPE)
    app_probe.reset()
    denied_resolve = dispatch(
        app_toolset,
        "app",
        RESOLVE_TOOL_NAME,
        {"definition": d.ORDER, "handle": handles2.get("PO-1", "")},
    )
    grant("app", "query", d.ORDER, "read", SCOPE)
    case(
        "N03a-revoke-before-resolve",
        getattr(denied_resolve, "is_error", False) is True and app_probe.fetch_calls == 0,
        f"texts={getattr(denied_resolve, 'texts', ())} fetch_calls={app_probe.fetch_calls} "
        f"resolve_calls={app_probe.resolve_calls}",
    )

    # N-03b revoke between validate and invoke.
    validate_ok = allowed("app", "invoke-root")
    revoke("app", "invoke", d.ROOT, APPROVAL_ACTION, SCOPE)
    app_probe.reset()
    denied_invoke, denied_reply = invoke_pending(
        app_toolset, "app", handles2, "tenant-a:app-inbox:approve:PO-1:t02-revoked"
    )
    begin_after_revoke = app_probe.begin_calls
    grant("app", "invoke", d.ROOT, APPROVAL_ACTION, SCOPE)
    obs_revoked = observer(business1)
    case(
        "N03b-revoke-before-invoke",
        validate_ok
        and denied_invoke is None
        and getattr(denied_reply, "texts", ()) == ("invoke refused",)
        and begin_after_revoke == 0
        and obs_revoked["counts"] == obs_after_decide["counts"],
        f"validate_ok={validate_ok} reply_texts={getattr(denied_reply, 'texts', ())} "
        f"begin_calls={begin_after_revoke} "
        f"counts_unchanged={obs_revoked['counts'] == obs_after_decide['counts']}",
    )

    # AI session presenting approval calls on the approver-bound toolset.
    ai_grants = registry.authorize(
        tickets["ai"], child=bindings["ai"][0], channel=bindings["ai"][1]
    )  # type: ignore[arg-type]
    ai_pending = approver_toolset.dispatch(
        HostToolCall(
            "t02-ai-pending",
            "t02-ai-pending-use",
            PENDING_TOOL_NAME,
            {"execution_id": execution_id},
        ),
        ai_grants,
    )
    case(
        "N07-ai-cannot-pending",
        getattr(ai_pending, "is_error", False) is True,
        f"texts={getattr(ai_pending, 'texts', ())}",
    )

    # Wrong-scope and no-budget reads on the real read toolset.
    ws_raw_business = business1
    ws_toolset, ws_probe = build_host(
        "wrong-scope", ws_raw_business, wiring.sqlite_provider(ws_raw_business)
    )
    ws_reply = dispatch(
        ws_toolset,
        "wrong-scope",
        QUERY_TOOL_NAME,
        {"definition": d.ORDER, "limit": 10, "count": True},
    )
    case(
        "N02-wrong-scope-query",
        getattr(ws_reply, "is_error", False) is True and ws_probe.fetch_calls == 0,
        f"texts={getattr(ws_reply, 'texts', ())} fetch_calls={ws_probe.fetch_calls}",
    )
    nb_toolset, nb_probe = build_host(
        "no-budget", ws_raw_business, wiring.sqlite_provider(ws_raw_business)
    )
    nb_reply = dispatch(
        nb_toolset,
        "no-budget",
        QUERY_TOOL_NAME,
        {"definition": d.BUDGET, "limit": 10, "count": True},
    )
    case(
        "N19-no-budget-read",
        getattr(nb_reply, "is_error", False) is True and nb_probe.fetch_calls == 0,
        f"texts={getattr(nb_reply, 'texts', ())} fetch_calls={nb_probe.fetch_calls}",
    )

    # Tenant-b principal sees only its own tenant's row (other side of N-01).
    f_toolset, _f_probe = build_host(
        "foreign", ws_raw_business, wiring.sqlite_provider(ws_raw_business)
    )
    f_handles, f_reply = query_handles(f_toolset, "foreign")
    case(
        "N01-tenant-b-isolation",
        getattr(f_reply, "is_error", True) is False and set(f_handles) == {"PO-9"},
        f"tenant-b visible keys={sorted(f_handles)}",
    )
    obs_before_cross = observer(business1)["counts"]
    cross_foreign = dispatch(
        f_toolset,
        "foreign",
        RESOLVE_TOOL_NAME,
        {"definition": d.ORDER, "handle": handles2.get("PO-1", "")},
    )
    cross_app = dispatch(
        app_toolset,
        "app",
        RESOLVE_TOOL_NAME,
        {"definition": d.ORDER, "handle": f_handles.get("PO-9", "")},
    )
    case(
        "N01-cross-tenant-resolve",
        getattr(cross_foreign, "is_error", False) is True
        and getattr(cross_app, "is_error", False) is True
        and observer(business1)["counts"] == obs_before_cross,
        f"foreign_resolves_app_handle={getattr(cross_foreign, 'texts', ())} "
        f"app_resolves_foreign_handle={getattr(cross_app, 'texts', ())}",
    )

    # --- Automation and AI positives on fresh databases ---
    for label, key in (("automation", "automation"), ("ai", "ai")):
        business = deploy / f"business-{label}.sqlite3"
        wiring.install(business)
        toolset, _probe = build_host(key, business, wiring.sqlite_provider(business))
        subj = subjects[key][0]
        h, _qr = query_handles(toolset, key)
        ok_validate = allowed(key, "invoke-root")
        body, _invoke_reply = invoke_pending(
            toolset, key, h, f"tenant-a:{subj}:approve:PO-1:t02-{label}"
        )
        case(
            f"P-{label}-positive",
            ok_validate and (body or {}).get("status") == "AWAITING_APPROVAL",
            f"validate={ok_validate} invoke_status={(body or {}).get('status')}",
        )

    # C-06: coordinator binding cannot authorize the AI ticket.
    coordinator_refused = False
    try:
        registry.authorize(tickets["ai"], child="omp-coordinator", channel="pipe-coordinator")  # type: ignore[arg-type]
    except SessionRefused:
        coordinator_refused = True
    cross_refused = False
    try:
        registry.authorize(tickets["ai"], child=bindings["app"][0], channel=bindings["app"][1])  # type: ignore[arg-type]
    except SessionRefused:
        cross_refused = True
    case(
        "C06-coordinator-binding",
        coordinator_refused and cross_refused,
        f"coordinator child refused={coordinator_refused} app-child refused={cross_refused}",
    )

    # --- N-18 membership revoke/reissue + idle expiry ---
    identity_auto = login.login(logins["automation"], passwords["automation"])
    fresh_ticket = registry.open(
        identity_auto,
        tenant=TENANT,
        child=bindings["automation"][0],
        channel=bindings["automation"][1],
    )
    authority.revoke_membership(subjects["automation"][0], TENANT, actor=OPERATOR)
    revoked_ok = False
    try:
        registry.authorize(
            fresh_ticket, child=bindings["automation"][0], channel=bindings["automation"][1]
        )
    except SessionRefused:
        revoked_ok = True
    authority.add_membership(subjects["automation"][0], TENANT, actor=OPERATOR)
    old_still_dead = False
    try:
        registry.authorize(
            fresh_ticket, child=bindings["automation"][0], channel=bindings["automation"][1]
        )
    except SessionRefused:
        old_still_dead = True
    for operation, definition, action in requester_grants:
        grant("automation", operation, definition, action, SCOPE)
    identity_auto2 = login.login(logins["automation"], passwords["automation"])
    new_ticket = registry.open(
        identity_auto2,
        tenant=TENANT,
        child=bindings["automation"][0],
        channel=bindings["automation"][1],
    )
    new_ok = True
    try:
        registry.authorize(
            new_ticket, child=bindings["automation"][0], channel=bindings["automation"][1]
        )
    except SessionRefused:
        new_ok = False
    case(
        "N18-membership-reissue",
        revoked_ok and old_still_dead and new_ok,
        f"after_revoke_refused={revoked_ok} old_ticket_after_regrant_dead={old_still_dead} "
        f"new_login_works={new_ok}",
    )

    clock.seconds += 901.0
    expired_ok = False
    reason = ""
    try:
        registry.authorize(
            tickets["no-budget"], child=bindings["no-budget"][0], channel=bindings["no-budget"][1]
        )  # type: ignore[arg-type]
    except SessionRefused as exc:
        expired_ok = True
        reason = str(getattr(exc, "reason", ""))
    case("N18-idle-expiry", expired_ok, f"idle-expired ticket refused reason={reason}")

    # --- Teardown ---
    with closing(sqlite3.connect(deploy / "authority.sqlite3")) as conn:
        tables = [
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        ]
        audit_tables = [t for t in tables if "audit" in t.lower()]
        audit_counts = {
            t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in audit_tables
        }
    info("S0-authority-audit", json.dumps({"tables": audit_tables, "counts": audit_counts}))
    logged_out = sum(1 for t in tickets.values() if registry.logout(t))
    registry.close()
    child_exit = None
    if ai_child is not None:
        ai_child.close()
        child_exit = ai_child.process.poll()
    shutil.rmtree(deploy)
    case(
        "TEARDOWN",
        not deploy.exists() and (ai_child is None or child_exit is not None),
        f"sessions_logged_out={logged_out} already_dead_by_refusal={len(tickets) - logged_out} "
        f"ai_child_exit={child_exit} deployment_removed={not deploy.exists()}",
    )

    failed = [c for c, ok, _ in RESULTS if not ok]
    print(json.dumps({"summary": {"total": len(RESULTS), "failed": failed}}))
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        raise SystemExit(2)
