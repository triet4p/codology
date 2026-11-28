"""Opt-in closing evidence: real OMP turns on both FIELD-mapped backends.

Run with ``CODOLOGY_CROSS_BACKEND_LIVE=1 uv run pytest -q -s
tests/test_cross_backend_conformance_live.py``. Skipped by default because it
needs the operator-approved OMP build, its authenticated provider profile and
model turns. Synthetic credentials are generated in-process and reach only the
host verifier; no secret, DSN or raw frame is printed.

Every tool reply below is a genuine ``host_tool_call`` emitted by the model after
a real host login. The authority source is revoked mid-turn in the refusal case.
Independent reads from a separate connection prove the committed state on each
backend. Hand-framed calls appear only in the deterministic companion module.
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
from cross_backend_support import (
    BACKENDS,
    HANDLER_COUNTS,
    SUBJECT,
    TENANT_A,
    Case,
    CrossBackendToolset,
    build_case,
    reset_counts,
)
from host_operator_support import FAST, ScriptedConsole

from codology.host_business import QUERY_TOOL_NAME, RESOLVE_TOOL_NAME
from codology.host_invoke import INVOKE_TOOL_NAME
from codology.host_operator import OperatorSession, OperatorSessionRefused, OperatorSessionRequest
from codology.host_records import RECORD_TOOL_NAME
from codology.host_rpc import ServedCall

LOGIN = SUBJECT + "@example.test"
PASSWORD: str = secrets.token_urlsafe(24)
REQUEST_KEY = "cross-backend-live-1"
SCOPE = "team-1"
BEFORE: tuple[object, ...] = ("PENDING_APPROVAL", None, 1, 0, 1, 0, "PENDING_APPROVAL")
AFTER: tuple[object, ...] = ("APPROVED", 40_000, 2, 40_000, 2, 1, "PENDING_APPROVAL")
pytestmark = pytest.mark.skipif(
    os.environ.get("CODOLOGY_CROSS_BACKEND_LIVE") != "1",
    reason="real OMP model turns and provider profile are opt-in",
)

CREDENTIAL_HASHES = {
    SUBJECT: FAST.hash_password(PASSWORD),
    "cross-backend-tenant-b": FAST.hash_password(secrets.token_urlsafe(24)),
}

CHAIN_PROMPT = (
    "Use only the listed tools, one call at a time, waiting for each result. "
    'Call host_read_query with {"definition":"procurement.purchase_order",'
    '"limit":10,"count":true}. Then call host_read_query with '
    '{"definition":"finance.budget","limit":10,"count":true}. Then call '
    'host_read_resolve with {"definition":"procurement.purchase_order",'
    '"handle":"<the handle of the purchase_order row whose key is PO-1>"}. '
    "Then call host_business_invoke with order_handle set to the same PO-1 "
    'handle, budget_handle set to the B-1 handle, reason "cross backend", '
    f'amount_minor 40000 and request_key "{REQUEST_KEY}". Then call '
    f'host_business_record with {{"request_key":"{REQUEST_KEY}"}}. '
    "Stop after the record call. Do not call any other tool."
)

REVOKE_PROMPT = (
    "Use only the listed tools, one call at a time, waiting for each result. "
    'Call host_read_query with {"definition":"procurement.purchase_order",'
    '"limit":10,"count":true}. Then call host_read_query with '
    '{"definition":"finance.budget","limit":10,"count":true}. Then call '
    "host_business_invoke with order_handle set to the PO-1 handle, "
    'budget_handle set to the B-1 handle, reason "revoked claim", '
    f'amount_minor 40000 and request_key "{REQUEST_KEY}-revoked". '
    "Stop after the invoke call. Do not call any other tool."
)


@pytest.fixture(autouse=True)
def _counts() -> None:
    reset_counts()


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "cross-backend-live" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    (path / "workspace").mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def open_case(backend: str, root: Path) -> tuple[Case, OperatorSession]:
    case = build_case(backend, root / backend, credential_hashes=CREDENTIAL_HASHES, bind=False)
    session = OperatorSession(
        case.authority,
        ScriptedConsole(secrets=(PASSWORD,)),
        root / ("guard-" + backend + ".sqlite3"),
        clock=time.monotonic,
        password_profile=FAST,
        toolset=CrossBackendToolset(case),  # type: ignore[arg-type]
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
    return case, session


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


@pytest.mark.parametrize("backend", BACKENDS)
def test_live_allow_chain_on_both_backends(root: Path, backend: str) -> None:
    case, session = open_case(backend, root)
    try:
        session.prompt(CHAIN_PROMPT)
        served = collect(session, expected=1, name=RECORD_TOOL_NAME)
        answered = {item.call.tool_name for item in served if item.outcome == "answered"}
        assert {
            QUERY_TOOL_NAME,
            RESOLVE_TOOL_NAME,
            INVOKE_TOOL_NAME,
            RECORD_TOOL_NAME,
        } <= answered
        invoked = served_body(calls_for(served, INVOKE_TOOL_NAME)[0])
        recorded = served_body(calls_for(served, RECORD_TOOL_NAME)[0])
        assert invoked["status"] == "COMMITTED"
        assert recorded["status"] == "COMMITTED"
        assert recorded["requester"] == SUBJECT and recorded["tenant"] == TENANT_A
        assert case.state() == AFTER
        assert len(case.writes.statements) == 2
        assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (1, 1)
        print(
            "LIVE_CROSS_BACKEND_ALLOW "
            + json.dumps(
                {
                    "backend": backend,
                    "query_calls": [item.call.id for item in calls_for(served, QUERY_TOOL_NAME)],
                    "resolve_call": calls_for(served, RESOLVE_TOOL_NAME)[0].call.id,
                    "invoke_call": calls_for(served, INVOKE_TOOL_NAME)[0].call.id,
                    "record_call": calls_for(served, RECORD_TOOL_NAME)[0].call.id,
                    "status": invoked["status"],
                    "schema": case.environment.get("schema", "sqlite-file"),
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


@pytest.mark.parametrize("backend", BACKENDS)
def test_live_source_revocation_blocks_invoke(root: Path, backend: str) -> None:
    case, session = open_case(backend, root)
    try:
        session.prompt(REVOKE_PROMPT)
        first = session.serve()
        assert first.call.tool_name == QUERY_TOOL_NAME
        assert first.reply is not None and not first.reply.is_error
        case.authority.revoke_permission(
            SUBJECT,
            TENANT_A,
            "invoke",
            "procurement.approve_purchase_order",
            "approve",
            SCOPE,
            actor="operator",
        )
        served = [first]
        for _ in range(10):
            try:
                served.append(session.serve())
            except OperatorSessionRefused as refused:
                if refused.detail == "timeout":
                    break
                raise
            if len(calls_for(served, INVOKE_TOOL_NAME)) >= 1:
                break
        attempts = calls_for(served, INVOKE_TOOL_NAME)
        assert attempts, served
        for item in attempts:
            assert item.reply is not None and item.reply.is_error
            assert item.reply.texts == ("invoke refused",)
        assert case.state() == BEFORE
        assert not case.writes.statements
        assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)
        print(
            "LIVE_CROSS_BACKEND_REVOKED "
            + json.dumps(
                {
                    "backend": backend,
                    "invoke_call": attempts[0].call.id,
                    "refusal": "invoke refused",
                    "schema": case.environment.get("schema", "sqlite-file"),
                    "subject": SUBJECT,
                    "tenant": TENANT_A,
                },
                sort_keys=True,
            )
        )
    finally:
        with contextlib.suppress(Exception):
            session.close()
