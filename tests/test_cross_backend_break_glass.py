"""Approval/outbox through the same host gates on both FIELD backends.

Pending, a separately authenticated approver, resume, replay and source
revocation are driven through the shipped break-glass toolsets bound to the
same authority, verifier and live policy. Only the resume provider and physical
fixture differ (SQLite FIELD vs PostgreSQL FIELD). State is read independently
after every step; hand-framed calls here are deterministic unit checks, with the
closing real-OMP turns in the companion live module.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest
from cross_backend_break_glass import (
    SQLITE,
    BGCase,
    approver_toolset,
    open_session,
    provision,
    requester_toolset,
)
from host_approval_support import APPROVER, REQUESTER

from codology.host_approval import DECIDE_TOOL_NAME, PENDING_TOOL_NAME
from codology.host_break_glass import INVOKE_TOOL_NAME, RESUME_TOOL_NAME
from codology.host_business import QUERY_TOOL_NAME
from codology.host_rpc import HostToolCall, ToolReply
from examples.break_glass_access import wiring

BACKENDS = (SQLITE, "postgres-field")
REQUEST_KEY = "cross-bg-1"


def call(
    toolset: object, grants: object, tool: str, arguments: dict[str, object], call_id: str
) -> ToolReply:
    return cast(object, toolset).dispatch(  # type: ignore[attr-defined]
        HostToolCall(call_id, "toolu-" + call_id, tool, arguments),
        grants,  # type: ignore[arg-type]
    )


def body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False, reply.texts
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def handles(case: BGCase, requester: object) -> tuple[str, str]:
    grants = cast(object, requester.grants)  # type: ignore[attr-defined]
    toolset = cast(object, requester.toolset)  # type: ignore[attr-defined]
    grant = body(
        call(
            toolset,
            grants,
            QUERY_TOOL_NAME,
            {"definition": wiring.GRANT_KEY.identity, "limit": 10, "count": True},
            "q-grant",
        )
    )
    audit = body(
        call(
            toolset,
            grants,
            QUERY_TOOL_NAME,
            {"definition": wiring.AUDIT_KEY.identity, "limit": 10, "count": True},
            "q-audit",
        )
    )
    grow = cast(dict[str, object], cast(list[object], grant["rows"])[0])
    arow = cast(dict[str, object], cast(list[object], audit["rows"])[0])
    return cast(str, grow["handle"]), cast(str, arow["handle"])


def pending(case: BGCase, requester: object) -> dict[str, object]:
    request_handle, session_handle = handles(case, requester)
    reply = call(
        cast(object, requester.toolset),  # type: ignore[attr-defined]
        cast(object, requester.grants),  # type: ignore[attr-defined]
        INVOKE_TOOL_NAME,
        {
            "request_handle": request_handle,
            "session_handle": session_handle,
            "reason": "cross-backend approval evidence",
            "request_key": REQUEST_KEY,
        },
        "invoke-pending",
    )
    result = body(reply)
    assert result["status"] == "AWAITING_APPROVAL"
    return result


@pytest.mark.parametrize("backend", BACKENDS)
def test_pending_decide_resume_commits_outbox(tmp_path: Path, backend: str) -> None:
    case = provision(tmp_path / backend, backend)
    rsession = open_session(case, REQUESTER, "requester")
    asession = open_session(case, APPROVER, "approver")
    rtools = requester_toolset(case, rsession, "requester")
    atools = approver_toolset(case, asession, "approver")
    requester = type("R", (), {"grants": rsession.grants, "toolset": rtools})

    parked = pending(case, requester)
    execution_id = cast(str, parked["execution_id"])
    waiting = case.state()
    pending_body = body(
        call(
            atools,
            asession.grants,
            PENDING_TOOL_NAME,
            {"execution_id": execution_id},
            "read-pending",
        )
    )
    assert pending_body["execution_id"] == execution_id
    fingerprint = cast(str, pending_body["intent_fingerprint"])

    decided = call(
        atools,
        asession.grants,
        DECIDE_TOOL_NAME,
        {
            "execution_id": execution_id,
            "intent_fingerprint": fingerprint,
            "decision": "approve",
            "reason": "security officer approved",
        },
        "decide",
    )
    assert body(decided)["decision"] == "APPROVE"
    after_decision = case.state()

    resumed = body(
        call(rtools, rsession.grants, RESUME_TOOL_NAME, {"execution_id": execution_id}, "resume")
    )
    assert resumed["status"] == "COMMITTED"
    committed = case.state()
    assert committed != after_decision
    assert committed != waiting

    replay = body(
        call(
            rtools,
            rsession.grants,
            RESUME_TOOL_NAME,
            {"execution_id": execution_id},
            "resume-replay",
        )
    )
    assert replay.get("replayed") is True or replay.get("status") == "COMMITTED"
    assert case.state() == committed
    assert case.environment["backend"] == backend


@pytest.mark.parametrize("backend", BACKENDS)
def test_source_revocation_of_approver_blocks_resume(tmp_path: Path, backend: str) -> None:
    case = provision(tmp_path / backend, backend)
    rsession = open_session(case, REQUESTER, "requester")
    asession = open_session(case, APPROVER, "approver")
    rtools = requester_toolset(case, rsession, "requester")
    atools = approver_toolset(case, asession, "approver")
    requester = type("R", (), {"grants": rsession.grants, "toolset": rtools})

    parked = pending(case, requester)
    execution_id = cast(str, parked["execution_id"])
    pending_body = body(
        call(
            atools,
            asession.grants,
            PENDING_TOOL_NAME,
            {"execution_id": execution_id},
            "read-pending",
        )
    )
    fingerprint = cast(str, pending_body["intent_fingerprint"])
    call(
        atools,
        asession.grants,
        DECIDE_TOOL_NAME,
        {
            "execution_id": execution_id,
            "intent_fingerprint": fingerprint,
            "decision": "approve",
            "reason": "security officer approved",
        },
        "decide",
    )
    after_decision = case.state()
    case.authority.revoke_role(
        APPROVER, "tenant-a", wiring.APPROVAL_ROLE, "team-1", actor="operator"
    )
    reply = call(
        rtools, rsession.grants, RESUME_TOOL_NAME, {"execution_id": execution_id}, "resume-revoked"
    )
    assert reply.is_error is True or body(reply).get("status") in ("AWAITING_APPROVAL", "DENIED")
    assert case.state() == after_decision
