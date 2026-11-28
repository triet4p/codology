"""Opt-in closing evidence: real OMP approval/outbox turns on both backends.

Run with ``CODOLOGY_CROSS_BACKEND_BG_LIVE=1 uv run pytest -q -s
tests/test_cross_backend_break_glass_live.py``. Synthetic credentials are
generated in-process and reach only the host verifier through the pinned OMP
launcher; no secret, DSN or raw frame is printed. Every tool reply below is a
genuine ``host_tool_call`` emitted by the model after a real host login.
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
from cross_backend_break_glass import (
    POSTGRES,
    SQLITE,
    BGCase,
    provision,
)
from host_approval_support import APPROVER, REQUESTER
from host_operator_support import FAST, ScriptedConsole

from codology.host_approval import DECIDE_TOOL_NAME, PENDING_TOOL_NAME
from codology.host_break_glass import INVOKE_TOOL_NAME, RESUME_TOOL_NAME
from codology.host_operator import OperatorSession, OperatorSessionRefused, OperatorSessionRequest
from codology.host_rpc import ServedCall
from examples.break_glass_access import wiring

BACKENDS = (SQLITE, POSTGRES)
REQUEST_KEY = "cross-bg-live-1"

pytestmark = pytest.mark.skipif(
    os.environ.get("CODOLOGY_CROSS_BACKEND_BG_LIVE") != "1",
    reason="real OMP approval turns and provider profile are opt-in",
)

REQUESTER_PASSWORD = secrets.token_urlsafe(24)
APPROVER_PASSWORD = secrets.token_urlsafe(24)
CREDENTIAL_HASHES = {
    REQUESTER: FAST.hash_password(REQUESTER_PASSWORD),
    APPROVER: FAST.hash_password(APPROVER_PASSWORD),
}

REQUEST_PROMPT = (
    "Use only the listed tools, one call at a time, waiting for each result. "
    'Call host_read_query with {"definition":"access_control.grant_request",'
    '"limit":10,"count":true}. Wait. Then call host_read_query with '
    '{"definition":"security_audit.session","limit":10,"count":true}. Wait. '
    "Then call host_break_glass_invoke with the AGR-1 handle as "
    '"request_handle", the AS-1 handle as "session_handle", '
    '"reason":"cross backend approval evidence" and '
    f'"request_key":"{REQUEST_KEY}". Wait for its result, then stop. '
    "Do not call any other tool."
)
APPROVE_PROMPT = (
    "Call host_approval_pending exactly once with the execution_id from the "
    "requester's result. Wait. Then call host_approval_decide exactly once with "
    "that execution_id, the exact intent_fingerprint from the pending result, "
    'decision "approve" and reason "security officer approved". Wait, then stop.'
)


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "cross-backend-bg-live" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    for name in ("workspace-request", "workspace-approve", "workspace-resume"):
        (path / name).mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def open_session(
    case: BGCase, root: Path, subject: str, password: str, workspace: str, toolset: object
) -> OperatorSession:
    session = OperatorSession(
        case.authority,
        ScriptedConsole(secrets=(password,)),
        root / ("guard-" + workspace + ".sqlite3"),
        clock=time.monotonic,
        password_profile=FAST,
        toolset=toolset,  # type: ignore[arg-type]
        call_timeout=120.0,
        dispatch_timeout=60.0,
    )
    receipt = session.open(
        OperatorSessionRequest(
            login_name=subject + "@example.test",
            tenant_id="tenant-a",
            workspace=root / workspace,
            provider_credentials="omp_profile",
        )
    )
    assert receipt.subject == subject and receipt.tenant == "tenant-a"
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


def request_and_approve(
    case: BGCase, root: Path, approve: bool
) -> tuple[str, str, str, str, tuple[object, ...]]:
    requester = open_session(
        case,
        root,
        REQUESTER,
        REQUESTER_PASSWORD,
        "workspace-request",
        unbound_requester(case),
    )
    try:
        requester.prompt(REQUEST_PROMPT)
        served = collect(requester, expected=1, name=INVOKE_TOOL_NAME)
        waiting = served_body(calls_for(served, INVOKE_TOOL_NAME)[0])
        assert waiting["status"] == "AWAITING_APPROVAL"
        execution_id = cast(str, waiting["execution_id"])
        request_call = calls_for(served, INVOKE_TOOL_NAME)[0].call.id
    finally:
        with contextlib.suppress(Exception):
            requester.close()

    approver = open_session(
        case,
        root,
        APPROVER,
        APPROVER_PASSWORD,
        "workspace-approve",
        unbound_approver(case),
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
        assert pending["execution_id"] == execution_id
        assert approved["decision"] == "APPROVE"
        approval_call = calls_for(served, DECIDE_TOOL_NAME)[0].call.id
        pending_call = calls_for(served, PENDING_TOOL_NAME)[0].call.id
        after_decision = cast(tuple[object, ...], case.state())
    finally:
        with contextlib.suppress(Exception):
            approver.close()
    return execution_id, request_call, approval_call, pending_call, after_decision


def unbound_requester(case: BGCase) -> object:
    from cross_backend_break_glass import unbound_requester_toolset

    return unbound_requester_toolset(case)


def unbound_approver(case: BGCase) -> object:
    from cross_backend_break_glass import unbound_approver_toolset

    return unbound_approver_toolset(case)


@pytest.mark.parametrize("backend", BACKENDS)
def test_live_approval_outbox_resume_commits(root: Path, backend: str) -> None:
    case = provision(root / backend, backend, CREDENTIAL_HASHES)
    execution_id, request_call, approval_call, pending_call, after_decision = request_and_approve(
        case, root, True
    )
    after_decision_counts = cast(tuple[int, ...], after_decision)
    assert after_decision_counts[4] >= 1 and after_decision_counts[3] == 0

    resume = open_session(
        case,
        root,
        REQUESTER,
        REQUESTER_PASSWORD,
        "workspace-resume",
        unbound_requester(case),
    )
    try:
        resume.prompt(
            "Call host_break_glass_resume exactly once with "
            + json.dumps({"execution_id": execution_id})
            + ". Wait for its result, then stop. Do not call any other tool."
        )
        served = collect(resume, expected=1, name=RESUME_TOOL_NAME)
        result = served_body(calls_for(served, RESUME_TOOL_NAME)[0])
        assert result["status"] == "COMMITTED"
        resume_call = calls_for(served, RESUME_TOOL_NAME)[0].call.id
        committed = cast(tuple[int, ...], case.state())
        assert committed[3] >= 1 and committed[6] >= 1

        if backend == SQLITE:
            assert committed[0] != after_decision[0] or committed[1] != after_decision[1]
        print(
            "LIVE_CROSS_BACKEND_APPROVAL "
            + json.dumps(
                {
                    "backend": backend,
                    "request_call": request_call,
                    "pending_call": pending_call,
                    "approval_call": approval_call,
                    "resume_call": resume_call,
                    "status": result["status"],
                    "outbox": committed[3],
                    "subject": REQUESTER,
                    "approver": APPROVER,
                    "tenant": "tenant-a",
                },
                sort_keys=True,
            )
        )
    finally:
        with contextlib.suppress(Exception):
            resume.close()


@pytest.mark.parametrize("backend", BACKENDS)
def test_live_approver_revocation_blocks_resume(root: Path, backend: str) -> None:
    case = provision(root / backend, backend, CREDENTIAL_HASHES)
    execution_id, request_call, approval_call, pending_call, after_decision = request_and_approve(
        case, root, True
    )
    case.authority.revoke_role(
        APPROVER, "tenant-a", wiring.APPROVAL_ROLE, "team-1", actor="operator"
    )

    resume = open_session(
        case,
        root,
        REQUESTER,
        REQUESTER_PASSWORD,
        "workspace-resume",
        unbound_requester(case),
    )
    try:
        resume.prompt(
            "Call host_break_glass_resume exactly once with "
            + json.dumps({"execution_id": execution_id})
            + ". Wait for its result, then stop. Do not call any other tool."
        )
        served = collect(resume, expected=1, name=RESUME_TOOL_NAME)
        item = calls_for(served, RESUME_TOOL_NAME)[0]
        if item.reply is not None and item.reply.is_error:
            assert item.reply.texts == ("break-glass refused",)
        else:
            result = served_body(item)
            assert result["status"] in ("AWAITING_APPROVAL", "DENIED")
            assert "committed" not in result
        assert cast(tuple[object, ...], case.state()) == after_decision
        print(
            "LIVE_CROSS_BACKEND_APPROVER_LOSS "
            + json.dumps(
                {
                    "backend": backend,
                    "request_call": request_call,
                    "approval_call": approval_call,
                    "resume_call": item.call.id,
                    "pending_call": pending_call,
                    "outbox": after_decision[3],
                    "subject": REQUESTER,
                    "approver": APPROVER,
                    "tenant": "tenant-a",
                },
                sort_keys=True,
            )
        )
    finally:
        with contextlib.suppress(Exception):
            resume.close()
