"""Real host and independent SQLite checks for the Action approval workflow."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.rpc import HostToolCall, ToolReply
from codology.host.workflow import HostResumeToolset, ResumeContract
from examples.atomic_approval.wiring import ORDER_KEY
from host_workflow_support import (
    AMOUNT,
    APPROVE_KEY,
    DECIDE_TOOL_NAME,
    NEXT_APPROVE_KEY,
    PENDING_TOOL_NAME,
    REQUEST_KEY,
    RESUME_TOOL_NAME,
    SCOPE,
    SUBJECT,
    Requester,
    budget_state,
    handler_counts,
    ledger_state,
    open_approver,
    open_requester,
    order_state,
    outbox_state,
    reset_handler_counts,
)


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-workflow" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def _prepare_approved_wait(root: Path) -> tuple[Requester, str]:
    requester = open_requester(root)
    order_handle, budget_handle = requester.handles()
    invoked = _body(
        requester.dispatch(
            INVOKE_TOOL_NAME,
            {
                "order_handle": order_handle,
                "budget_handle": budget_handle,
                "limit_handle": requester.limit_handle(),
                "reason": "finance review required",
                "amount_minor": AMOUNT,
                "request_key": REQUEST_KEY,
            },
        )
    )
    assert invoked["status"] == "AWAITING_APPROVAL"
    execution_id = invoked["execution_id"]
    assert isinstance(execution_id, str)
    assert order_state(requester.business) == ("PENDING_APPROVAL", None, 1)
    assert budget_state(requester.business) == (0, 1)
    assert outbox_state(requester.business) == []

    approver, approver_grants = open_approver(
        requester.authority, requester.resume_provider
    )
    pending = _body(
        approver.dispatch(
            HostToolCall(
                "call-pending",
                "toolu-pending",
                PENDING_TOOL_NAME,
                {"execution_id": execution_id},
            ),
            approver_grants,
        )
    )
    fingerprint = pending["intent_fingerprint"]
    assert isinstance(fingerprint, str)
    decision = _body(
        approver.dispatch(
            HostToolCall(
                "call-decision",
                "toolu-decision",
                DECIDE_TOOL_NAME,
                {
                    "execution_id": execution_id,
                    "intent_fingerprint": fingerprint,
                    "decision": "approve",
                    "reason": "budget confirmed",
                },
            ),
            approver_grants,
        )
    )
    assert decision["decision"] == "APPROVE"
    approver.close()
    requester.toolset.close()
    return requester, execution_id


def _resume(requester: Requester, execution_id: str) -> dict[str, object]:
    reply = requester.dispatch(
        RESUME_TOOL_NAME, {"execution_id": execution_id}
    )
    return _body(reply)


def test_host_workflow_resumes_exact_pinned_action_after_reopen_and_default_change(
    root: Path,
) -> None:
    reset_handler_counts()
    requester, execution_id = _prepare_approved_wait(root)
    reopened = open_requester(
        root,
        authority=requester.authority,
        business=requester.business,
        next_default=True,
    )

    assert _resume(reopened, execution_id) == {
        "execution_id": execution_id,
        "status": "COMMITTED",
    }
    assert order_state(reopened.business) == ("APPROVED", AMOUNT, 2)
    assert budget_state(reopened.business) == (AMOUNT, 2)
    assert ledger_state(reopened.business) == [
        ("tenant-a", SUBJECT, APPROVE_KEY.identity, REQUEST_KEY, "COMMITTED")
    ]
    assert outbox_state(reopened.business) == []
    assert handler_counts() == {"root": 2, "child": 2}
    reopened.toolset.close()


def test_host_resume_without_the_stored_action_pin_refuses_before_handlers(
    root: Path,
) -> None:
    reset_handler_counts()
    requester, execution_id = _prepare_approved_wait(root)
    reopened = open_requester(
        root,
        authority=requester.authority,
        business=requester.business,
        next_default=True,
    )
    current = reopened.invoke_toolset.contract
    resume = HostResumeToolset(
        ResumeContract(
            reopened.invoke_toolset,
            reopened.resume_provider,
            reopened.authority,
            approval_action="approve",
            revisions=(current.linked,),
            bindings={NEXT_APPROVE_KEY: current.bound},
        )
    )

    refused = resume.dispatch(
        HostToolCall(
            "call-resume-missing-pin",
            "toolu-resume-missing-pin",
            RESUME_TOOL_NAME,
            {"execution_id": execution_id},
        ),
        reopened.grants(),
    )

    assert refused.is_error is True
    assert refused.texts == ("resume refused",)
    assert order_state(reopened.business) == ("PENDING_APPROVAL", None, 1)
    assert budget_state(reopened.business) == (0, 1)
    assert handler_counts() == {"root": 1, "child": 1}
    reopened.toolset.close()


def test_host_resume_field_revocation_after_planning_rolls_back_all_writes(
    root: Path,
) -> None:
    reset_handler_counts()
    requester, execution_id = _prepare_approved_wait(root)
    seen = 0

    def revoke_after_plan() -> None:
        nonlocal seen
        seen += 1
        requester.authority.revoke_permission(
            SUBJECT,
            "tenant-a",
            "write",
            ORDER_KEY.identity,
            "status",
            SCOPE,
            actor="operator",
        )

    reopened = open_requester(
        root,
        authority=requester.authority,
        business=requester.business,
        resume_unit_hook=revoke_after_plan,
    )
    before = (
        order_state(reopened.business),
        budget_state(reopened.business),
        ledger_state(reopened.business),
        outbox_state(reopened.business),
    )
    result = _resume(reopened, execution_id)

    assert result == {"execution_id": execution_id, "status": "DENIED"}
    assert (
        order_state(reopened.business),
        budget_state(reopened.business),
        ledger_state(reopened.business),
        outbox_state(reopened.business),
    ) == before
    assert before[0] == ("PENDING_APPROVAL", None, 1)
    assert before[1] == (0, 1)
    assert before[2] == [
        ("tenant-a", SUBJECT, APPROVE_KEY.identity, REQUEST_KEY, "AWAITING_APPROVAL")
    ]
    assert seen == 1
    assert handler_counts() == {"root": 2, "child": 2}
    reopened.toolset.close()
