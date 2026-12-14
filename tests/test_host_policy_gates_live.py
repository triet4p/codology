"""Opt-in live conformance: real OMP turns exercise policy at every host gate.

Run with ``CODOLOGY_HOST_POLICY_GATES_LIVE=1 uv run pytest -q -s
tests/test_host_policy_gates_live.py``. Skipped by default because it needs the
operator-approved OMP build, its authenticated provider profile and model turns.
The profile is used only through the existing launcher; no provider value is
read, copied or printed. Synthetic credentials are generated in-process and
reach only the host verifier.

The positive chain, source revocations and wrong-scope cases below are driven by
genuine ``host_tool_call`` frames emitted by a model after a real host login.
Hand-framed calls appear only in the deterministic companion module. Independent
SQLite reads and a write observer prove what committed. Only non-secret
correlation, keys, revisions, counts and statuses are printed.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import time
from collections.abc import Iterator
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from host_operator_support import FAST, ScriptedConsole
from host_policy_gates_live_support import (
    APPROVER as _BG_APPROVER,
)
from host_policy_gates_live_support import (
    APPROVER_LOGIN as _BG_APPROVER_LOGIN,
)
from host_policy_gates_live_support import (
    APPROVER_PASSWORD as _BG_APPROVER_PASSWORD,
)
from host_policy_gates_live_support import (
    REQUEST_PROMPT as _REQUEST_PROMPT,
)
from host_policy_gates_live_support import (
    REQUESTER as _BG_REQUESTER,
)
from host_policy_gates_live_support import (
    REQUESTER_LOGIN as _BG_REQUESTER_LOGIN,
)
from host_policy_gates_live_support import (
    REQUESTER_PASSWORD as _BG_REQUESTER_PASSWORD,
)
from host_policy_gates_live_support import (
    SCOPE as _BG_SCOPE,
)
from host_policy_gates_live_support import (
    TENANT as _BG_TENANT,
)
from host_policy_gates_live_support import (
    open_session as _bg_open,
)
from host_policy_gates_live_support import (
    provision as _bg_provision,
)
from host_policy_gates_live_support import (
    requester_toolset as _bg_requester_toolset,
)
from host_policy_gates_live_support import (
    state as _bg_state,
)
from test_host_policy_gates import (
    AMOUNT,
    HANDLER_COUNTS,
    REQUEST_KEY_PROC,
    SUBJECT,
    TENANT_A,
    contract,
    independent,
    resources,
)

from codology import EXECUTION_READ_PERMISSION
from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.adapters.sqlite.resume import ResumeSQLiteProvider
from codology.host.approval import (
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
    ApprovalContract,
    HostApprovalToolset,
)
from codology.host.authority.policy import PermissionClaim
from codology.host.authority.session import SessionGrantSet
from codology.host.authority.store import AuthorityStore
from codology.host.break_glass import (
    INVOKE_TOOL_NAME as BG_INVOKE_TOOL_NAME,
)
from codology.host.break_glass import (
    RESUME_TOOL_NAME,
    BreakGlassSurface,
)
from codology.host.business import QUERY_TOOL_NAME, RESOLVE_TOOL_NAME, HostReadToolset
from codology.host.invoke import INVOKE_TOOL_NAME, HostInvokeToolset
from codology.host.operator import OperatorSession, OperatorSessionRefused, OperatorSessionRequest
from codology.host.records import RECORD_TOOL_NAME, HostRecordToolset, RecordContract
from codology.host.rpc import HostToolDefinition, ServedCall, ToolReply
from examples.atomic_approval.wiring import APPROVE_KEY, ORDER_KEY, sqlite_provider
from examples.break_glass_access import wiring

LOGIN = "policy-gates-live@example.test"
PASSWORD: str = secrets.token_urlsafe(24)
SCOPE = "team-1"


pytestmark = pytest.mark.skipif(
    os.environ.get("CODOLOGY_HOST_POLICY_GATES_LIVE") != "1",
    reason="real OMP model turns and provider profile are opt-in",
)


@pytest.fixture(autouse=True)
def reset_counts() -> None:
    HANDLER_COUNTS["root"] = 0
    HANDLER_COUNTS["child"] = 0


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-policy-gates-live" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    for name in ("workspace", "workspace-requester", "workspace-approver", "workspace-resume"):
        (path / name).mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def live_provision(root: Path) -> AuthorityStore:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        SUBJECT, LOGIN, actor="operator", credential_hash=FAST.hash_password(PASSWORD)
    )
    authority.create_tenant(TENANT_A, "Tenant A", actor="operator")
    authority.add_membership(SUBJECT, TENANT_A, actor="operator")
    for operation, definition, action in (
        ("query", ORDER_KEY.identity, "read"),
        ("query", "finance.budget", "read"),
        ("invoke", APPROVE_KEY.identity, "approve"),
        ("invoke", "finance.reserve_budget", "reserve"),
        ("record", APPROVE_KEY.identity, "approve"),
    ):
        authority.grant_permission(
            SUBJECT, TENANT_A, operation, definition, action, SCOPE, actor="operator"
        )
    return authority


class CombinedBusinessToolset:
    """Read, invoke and record gates registered on one bound session channel."""

    def __init__(
        self, read: HostReadToolset, invoke: HostInvokeToolset, record: HostRecordToolset
    ) -> None:
        definitions = read.definitions() + invoke.definitions() + record.definitions()
        if len({definition.name for definition in definitions}) != len(definitions):
            raise ValueError("tool names must be distinct across the business surface")
        self._read = read
        self._invoke = invoke
        self._record = record
        self._definitions = definitions

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        return self._definitions

    def bind(self, ticket: object, *, child: str, channel: str, policy: object) -> None:
        for toolset in (self._read, self._invoke, self._record):
            toolset.bind(ticket, child=child, channel=channel, policy=policy)  # type: ignore[arg-type]

    def dispatch(self, call: object, grants: SessionGrantSet) -> ToolReply:
        from codology.host.rpc import HostToolCall

        if not isinstance(call, HostToolCall):
            raise TypeError("a host tool call is required")
        if call.tool_name == INVOKE_TOOL_NAME:
            return self._invoke.dispatch(call, grants)
        if call.tool_name == RECORD_TOOL_NAME:
            return self._record.dispatch(call, grants)
        return self._read.dispatch(call, grants)

    def close(self) -> None:
        for toolset in (self._read, self._invoke, self._record):
            toolset.close()


def business_toolset(business: Path, observed: list[WriteStatement]) -> CombinedBusinessToolset:
    provider = sqlite_provider(business)
    provider.write_observer = observed.append
    read = HostReadToolset(provider, resources())
    invoke = HostInvokeToolset(read, contract(provider))
    record = HostRecordToolset(
        RecordContract(
            action=APPROVE_KEY,
            provider=provider,
            claim=PermissionClaim(APPROVE_KEY.identity, "approve", EXECUTION_READ_PERMISSION),
            scopes=(SCOPE,),
        )
    )
    return CombinedBusinessToolset(read, invoke, record)


def open_business(
    authority: AuthorityStore, root: Path, toolset: CombinedBusinessToolset
) -> OperatorSession:
    session = OperatorSession(
        authority,
        ScriptedConsole(secrets=(PASSWORD,)),
        root / "guard-business.sqlite3",
        clock=time.monotonic,
        password_profile=FAST,
        toolset=toolset,  # type: ignore[arg-type]
        call_timeout=120.0,
        dispatch_timeout=60.0,
    )
    receipt = session.open(
        OperatorSessionRequest(
            login_name=LOGIN,
            tenant_id=TENANT_A,
            workspace=root / "workspace",
            provider_credentials="omp_profile",
        )
    )
    assert receipt.subject == SUBJECT and receipt.tenant == TENANT_A
    assert receipt.provider_credential_channel == "omp_profile"
    return session


def calls_for(served: list[ServedCall], name: str) -> list[ServedCall]:
    return [item for item in served if item.call.tool_name == name]


def served_body(item: ServedCall) -> dict[str, object]:
    assert item.reply is not None and not item.reply.is_error, item.reply
    parsed = json.loads(item.reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def collect(session: OperatorSession, *, expected: int, name: str) -> list[ServedCall]:
    served: list[ServedCall] = []
    for _ in range(14):
        try:
            served.append(session.serve())
        except OperatorSessionRefused as refused:
            if refused.detail == "timeout":
                break
            raise
        if len(calls_for(served, name)) >= expected:
            break
    return served


def described(served: list[ServedCall]) -> str:
    return json.dumps(
        [
            {
                "tool": item.call.tool_name,
                "outcome": item.outcome,
                "error": None if item.reply is None else item.reply.is_error,
            }
            for item in served
        ],
        sort_keys=True,
    )


_CHAIN_PROMPT = (
    "Use only the listed tools, one call at a time, waiting for each result. "
    'Call host_read_query with {"definition":"procurement.purchase_order",'
    '"limit":10,"count":true}. Then call host_read_query with '
    '{"definition":"finance.budget","limit":10,"count":true}. Then call '
    'host_read_resolve with {"definition":"procurement.purchase_order",'
    '"handle":"<the handle of the purchase_order row whose key is PO-1>"}. '
    "Then call host_business_invoke with order_handle set to the same PO-1 "
    'handle, budget_handle set to the B-1 handle, reason "policy chain", '
    f'amount_minor {AMOUNT} and request_key "{REQUEST_KEY_PROC}". Then call '
    'host_business_record with {"request_key":"' + REQUEST_KEY_PROC + '"}. '
    "Stop after the record call. Do not call any other tool."
)


def test_live_allow_chain_query_ref_invoke_and_record(root: Path) -> None:
    from conformance.fixtures import build_database

    authority = live_provision(root)
    business = build_database(root / "business.sqlite3")
    observed: list[WriteStatement] = []
    session = open_business(authority, root, business_toolset(business, observed))
    try:
        session.prompt(_CHAIN_PROMPT)
        served = collect(session, expected=1, name=RECORD_TOOL_NAME)
        answered = {item.call.tool_name for item in served if item.outcome == "answered"}
        assert {
            QUERY_TOOL_NAME,
            RESOLVE_TOOL_NAME,
            INVOKE_TOOL_NAME,
            RECORD_TOOL_NAME,
        } <= answered, described(served)
        invokes = calls_for(served, INVOKE_TOOL_NAME)
        records = calls_for(served, RECORD_TOOL_NAME)
        assert invokes and records, described(served)
        invoked = served_body(invokes[0])
        recorded = served_body(records[0])
        assert invoked["status"] == "COMMITTED"
        assert recorded["status"] == "COMMITTED"
        assert recorded["requester"] == SUBJECT and recorded["tenant"] == TENANT_A
        assert independent(business) == (
            ("APPROVED", AMOUNT, 2),
            ("PENDING_APPROVAL", None, 7),
            (AMOUNT, 2, 1),
        )
        assert len(observed) == 2
        assert len({statement.transaction for statement in observed}) == 1
        assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (1, 1)
        print(
            "LIVE_GATES_ALLOW "
            + json.dumps(
                {
                    "query_calls": [item.call.id for item in calls_for(served, QUERY_TOOL_NAME)],
                    "resolve_call": calls_for(served, RESOLVE_TOOL_NAME)[0].call.id,
                    "invoke_call": invokes[0].call.id,
                    "record_call": records[0].call.id,
                    "status": invoked["status"],
                    "subject": SUBJECT,
                    "tenant": TENANT_A,
                    "provider_credentials": "omp_profile",
                },
                sort_keys=True,
            )
        )
    finally:
        with contextlib.suppress(Exception):
            session.close()


_REVOKE_READ_PROMPT = (
    "Use only the listed tools, one call at a time, waiting for each result. "
    'Call host_read_query with {"definition":"procurement.purchase_order",'
    '"limit":1,"count":true}. Then call host_read_resolve with '
    '{"definition":"procurement.purchase_order","handle":"<the handle from the query>"}. '
    "Then call host_read_query with "
    '{"definition":"procurement.purchase_order","limit":1,"count":true,'
    '"cursor":"<the next_cursor from the query>"}. Stop after that call.'
)


def test_live_revoked_ref_and_cursor_refuse_without_leak(root: Path) -> None:
    from conformance.fixtures import build_database

    authority = live_provision(root)
    business = build_database(root / "business.sqlite3")
    observed: list[WriteStatement] = []
    session = open_business(authority, root, business_toolset(business, observed))
    try:
        session.prompt(_REVOKE_READ_PROMPT)
        first = session.serve()
        assert first.call.tool_name == QUERY_TOOL_NAME, described([first])
        assert first.reply is not None and not first.reply.is_error
        authority.revoke_permission(
            SUBJECT, TENANT_A, "query", ORDER_KEY.identity, "read", SCOPE, actor="operator"
        )
        served = [first]
        for _ in range(8):
            try:
                served.append(session.serve())
            except OperatorSessionRefused as refused:
                if refused.detail == "timeout":
                    break
                raise
            if (
                len(calls_for(served, RESOLVE_TOOL_NAME)) >= 1
                and len(calls_for(served, QUERY_TOOL_NAME)) >= 2
            ):
                break
        resolve_calls = calls_for(served, RESOLVE_TOOL_NAME)
        paged = [
            item for item in calls_for(served, QUERY_TOOL_NAME) if "cursor" in item.call.arguments
        ]
        assert resolve_calls and paged, described(served)
        for item in resolve_calls + paged:
            assert item.reply is not None and item.reply.is_error
            assert item.reply.texts == ("read refused",)
            assert "PO-1" not in item.reply.texts[0]
        assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)
        assert observed == []
        assert independent(business)[0][0] == "PENDING_APPROVAL"
        print(
            "LIVE_GATES_REVOKED_READ "
            + json.dumps(
                {
                    "resolve_call": resolve_calls[0].call.id,
                    "paged_call": paged[0].call.id,
                    "refusal": "read refused",
                    "subject": SUBJECT,
                    "tenant": TENANT_A,
                },
                sort_keys=True,
            )
        )
    finally:
        with contextlib.suppress(Exception):
            session.close()


_REVOKE_INVOKE_PROMPT = (
    "Use only the listed tools, one call at a time, waiting for each result. "
    'Call host_read_query with {"definition":"procurement.purchase_order",'
    '"limit":10,"count":true}. Then call host_read_query with '
    '{"definition":"finance.budget","limit":10,"count":true}. Then call '
    "host_business_invoke with order_handle set to the PO-1 handle, "
    'budget_handle set to the B-1 handle, reason "revoked claim", '
    f'amount_minor {AMOUNT} and request_key "{REQUEST_KEY_PROC}-revoked". '
    "Stop after the invoke call. Do not call any other tool."
)


def test_live_revoked_invoke_claim_refuses_without_write(root: Path) -> None:
    from conformance.fixtures import build_database

    authority = live_provision(root)
    business = build_database(root / "business.sqlite3")
    observed: list[WriteStatement] = []
    session = open_business(authority, root, business_toolset(business, observed))
    try:
        session.prompt(_REVOKE_INVOKE_PROMPT)
        served: list[ServedCall] = []
        revoked = False
        for _ in range(10):
            try:
                served.append(session.serve())
            except OperatorSessionRefused as refused:
                if refused.detail == "timeout":
                    break
                raise
            if not revoked and len(calls_for(served, QUERY_TOOL_NAME)) >= 2:
                authority.revoke_permission(
                    SUBJECT,
                    TENANT_A,
                    "invoke",
                    "finance.reserve_budget",
                    "reserve",
                    SCOPE,
                    actor="operator",
                )
                revoked = True
            if calls_for(served, INVOKE_TOOL_NAME):
                break
        invokes = calls_for(served, INVOKE_TOOL_NAME)
        assert invokes, described(served)
        item = invokes[0]
        assert item.reply is not None and item.reply.is_error
        assert item.reply.texts == ("invoke refused",)
        assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)
        assert observed == []
        assert independent(business)[2][2] == 0
        print(
            "LIVE_GATES_REVOKED_INVOKE "
            + json.dumps(
                {
                    "invoke_call": item.call.id,
                    "refusal": "invoke refused",
                    "subject": SUBJECT,
                    "tenant": TENANT_A,
                },
                sort_keys=True,
            )
        )
    finally:
        with contextlib.suppress(Exception):
            session.close()


_RECORD_PROMPT = (
    'Call host_business_record exactly once with {"request_key":"'
    + REQUEST_KEY_PROC
    + '"}. Wait for its result, then stop. Do not call any other tool.'
)


def test_live_revoked_record_key_refuses_without_execution_id(root: Path) -> None:
    from conformance.fixtures import build_database

    authority = live_provision(root)
    business = build_database(root / "business.sqlite3")
    observed: list[WriteStatement] = []
    session = open_business(authority, root, business_toolset(business, observed))
    try:
        authority.revoke_permission(
            SUBJECT, TENANT_A, "record", APPROVE_KEY.identity, "approve", SCOPE, actor="operator"
        )
        session.prompt(_RECORD_PROMPT)
        served = collect(session, expected=1, name=RECORD_TOOL_NAME)
        records = calls_for(served, RECORD_TOOL_NAME)
        assert records, described(served)
        item = records[0]
        assert item.reply is not None and item.reply.is_error
        assert item.reply.texts == ("record refused",)
        assert REQUEST_KEY_PROC not in item.reply.texts[0]
        assert observed == [] and (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)
        assert independent(business)[2][2] == 0
        print(
            "LIVE_GATES_REVOKED_RECORD "
            + json.dumps(
                {
                    "record_call": item.call.id,
                    "refusal": "record refused",
                    "subject": SUBJECT,
                    "tenant": TENANT_A,
                },
                sort_keys=True,
            )
        )
    finally:
        with contextlib.suppress(Exception):
            session.close()


def _bg_request_and_approve(
    authority: AuthorityStore,
    root: Path,
    surface: BreakGlassSurface,
    provider: ResumeSQLiteProvider,
    business: Path,
) -> tuple[str, str, str]:
    """Two genuine OMP turns: requester parks, separate approver decides."""
    requester = _bg_open(
        authority,
        root,
        login=_BG_REQUESTER_LOGIN,
        password=_BG_REQUESTER_PASSWORD,
        workspace="workspace-requester",
        toolset=_bg_requester_toolset(surface, authority, provider),
    )
    try:
        requester.prompt(_REQUEST_PROMPT)
        served = collect(requester, expected=1, name=BG_INVOKE_TOOL_NAME)
        waiting = served_body(calls_for(served, BG_INVOKE_TOOL_NAME)[0])
        assert waiting["status"] == "AWAITING_APPROVAL", described(served)
        execution_id = cast(str, waiting["execution_id"])
        request_call = calls_for(served, BG_INVOKE_TOOL_NAME)[0].call.id
        requester.close()
    finally:
        with contextlib.suppress(Exception):
            requester.close()

    approver = _bg_open(
        authority,
        root,
        login=_BG_APPROVER_LOGIN,
        password=_BG_APPROVER_PASSWORD,
        workspace="workspace-approver",
        toolset=HostApprovalToolset(
            ApprovalContract(
                action=wiring.ROOT_KEY,
                action_name="approve",
                provider=provider,
                scopes=(_BG_SCOPE,),
            )
        ),
    )
    try:
        approver.prompt(
            "Call host_approval_pending exactly once with "
            + json.dumps({"execution_id": execution_id})
            + ". Wait for its result. Then call host_approval_decide exactly once with "
            "the same execution_id, the exact intent_fingerprint from the pending result, "
            'decision "approve" and reason "security officer approved". Wait, then stop.'
        )
        served = collect(approver, expected=1, name=DECIDE_TOOL_NAME)
        pending = served_body(calls_for(served, PENDING_TOOL_NAME)[0])
        approved = served_body(calls_for(served, DECIDE_TOOL_NAME)[0])
        assert approved["status"] == "AWAITING_APPROVAL", described(served)
        assert approved["decision"] == "APPROVE"
        assert pending["requester"] == _BG_REQUESTER
        approval_call = calls_for(served, DECIDE_TOOL_NAME)[0].call.id
        assert _bg_state(business)[3:] == (0, 1, 1, 0, 0, 0)
        approver.close()
    finally:
        with contextlib.suppress(Exception):
            approver.close()
    return execution_id, request_call, approval_call


def _bg_resume(
    authority: AuthorityStore,
    root: Path,
    surface: BreakGlassSurface,
    provider: ResumeSQLiteProvider,
) -> OperatorSession:
    return _bg_open(
        authority,
        root,
        login=_BG_REQUESTER_LOGIN,
        password=_BG_REQUESTER_PASSWORD,
        workspace="workspace-resume",
        toolset=_bg_requester_toolset(surface, authority, provider),
    )


def test_live_break_glass_resume_refused_after_source_revocation(root: Path) -> None:
    authority, business, surface, provider = _bg_provision(root)
    execution_id, request_call, approval_call = _bg_request_and_approve(
        authority, root, surface, provider, business
    )
    authority.revoke_permission(
        _BG_REQUESTER,
        _BG_TENANT,
        "invoke",
        wiring.ROOT_KEY.identity,
        "approve",
        _BG_SCOPE,
        actor="operator",
    )
    resume = _bg_resume(authority, root, surface, provider)
    try:
        resume.prompt(
            "Call host_break_glass_resume exactly once with "
            + json.dumps({"execution_id": execution_id})
            + ". Wait for its result, then stop. Do not call any other tool."
        )
        served = collect(resume, expected=1, name=RESUME_TOOL_NAME)
        item = calls_for(served, RESUME_TOOL_NAME)[0]
        assert item.reply is not None and item.reply.is_error
        assert item.reply.texts == ("break-glass refused",)
        assert execution_id not in item.reply.texts[0]
        assert _bg_state(business)[3:] == (0, 1, 1, 0, 0, 0)
        print(
            "LIVE_GATES_REVOKED_RESUME "
            + json.dumps(
                {
                    "request_call": request_call,
                    "approval_call": approval_call,
                    "resume_call": item.call.id,
                    "refusal": "break-glass refused",
                    "requester": _BG_REQUESTER,
                    "approver": _BG_APPROVER,
                    "tenant": _BG_TENANT,
                },
                sort_keys=True,
            )
        )
    finally:
        with contextlib.suppress(Exception):
            resume.close()


def test_live_approver_loss_after_decision_blocks_resume(root: Path) -> None:
    authority, business, surface, provider = _bg_provision(root)
    execution_id, request_call, approval_call = _bg_request_and_approve(
        authority, root, surface, provider, business
    )
    # The approver's declared role is withdrawn at the source after the
    # decision is durable; resume must re-read it through the genuine gate.
    authority.revoke_role(
        _BG_APPROVER, _BG_TENANT, wiring.APPROVAL_ROLE, _BG_SCOPE, actor="operator"
    )
    resume = _bg_resume(authority, root, surface, provider)
    try:
        resume.prompt(
            "Call host_break_glass_resume exactly once with "
            + json.dumps({"execution_id": execution_id})
            + ". Wait for its result, then stop. Do not call any other tool."
        )
        served = collect(resume, expected=1, name=RESUME_TOOL_NAME)
        item = calls_for(served, RESUME_TOOL_NAME)[0]
        result = served_body(item)
        assert result["status"] in ("AWAITING_APPROVAL", "DENIED"), described(served)
        assert result["execution_id"] == execution_id
        assert "committed" not in result
        state = _bg_state(business)
        assert state[0] == ("PENDING", 90, "ROUTINE", 1)
        assert state[1] == ("NEW", 1)
        assert state[2] == [("1.0.0", "AWAITING_APPROVAL", execution_id)]
        assert state[3:] == (0, 1, 1, 0, 0, 0)
        print(
            "LIVE_GATES_APPROVER_LOSS "
            + json.dumps(
                {
                    "request_call": request_call,
                    "approval_call": approval_call,
                    "resume_call": item.call.id,
                    "status": result["status"],
                    "decisions": state[4],
                    "audit": state[5],
                    "outbox": state[3],
                    "resume_outcomes": state[6],
                    "requester": _BG_REQUESTER,
                    "approver": _BG_APPROVER,
                    "tenant": _BG_TENANT,
                },
                sort_keys=True,
            )
        )
    finally:
        with contextlib.suppress(Exception):
            resume.close()
