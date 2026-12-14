"""Opt-in live proof: real OMP model turns reconcile execution records.

Run with ``CODOLOGY_HOST_RECORD_LIVE=1 uv run pytest -q -s
tests/test_host_record_live.py``. The test is skipped by default because it
needs the operator-approved OMP build, its authenticated provider profile and a
model turn. The profile is used only through the existing launcher mechanism;
no provider value is read, copied or printed. The synthetic host credential is
generated in-process and reaches only the host verifier.

The stored execution is committed through the real engine before the turn. The
closing evidence is the genuine ``host_business_record`` callback emitted by
the model after host login, not a hand-framed frame. Only non-secret
correlation, keys, revisions, counts, status and execution ids are printed.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from host_operator_support import FAST, ScriptedConsole

from codology import EXECUTION_READ_PERMISSION, Comparison, OrderBy, Principal, ReadGrant, query
from codology.actions.engine import invoke
from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.host.authority.policy import PermissionClaim
from codology.host.authority.store import AuthorityStore
from codology.host.operator import OperatorSession, OperatorSessionRefused, OperatorSessionRequest
from codology.host.records import RECORD_TOOL_NAME, HostRecordToolset, RecordContract
from codology.host.rpc import ServedCall
from codology.money import MinorMoney
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    APPROVE_PERMISSION,
    BUDGET_KEY,
    ORDER_KEY,
    READ_BUDGET,
    READ_ORDER,
    RESERVE_KEY,
    RESERVE_PERMISSION,
    SCOPE,
    bound_approval,
    linked_graph,
    sqlite_provider,
)
from examples.procurement_finance import runtime

LOGIN = "record-live@example.test"
SUBJECT = "live-record-subject"
TENANT = "tenant-a"
PASSWORD: str = secrets.token_urlsafe(24)
AMOUNT = 40_000
REQUEST_KEY = "live-record-1"
MISSING_KEY = "live-record-absent"

_FULL_PERMISSIONS = frozenset(
    {READ_ORDER, READ_BUDGET, APPROVE_PERMISSION, RESERVE_PERMISSION, EXECUTION_READ_PERMISSION}
)

_ALLOW_PROMPT = (
    "Call the host_business_record tool exactly once with "
    '{"request_key":"live-record-1"}. Wait for its result. Then call '
    "host_business_record exactly once more with "
    '{"request_key":"live-record-absent"}. Wait for its result. '
    "Call these one at a time, do not call any other tool, and stop after the "
    "second record call."
)

_DENY_PROMPT = (
    "Call the host_business_record tool exactly once with "
    '{"request_key":"live-record-1"}. Wait for its result, then stop. '
    "Do not call any other tool."
)

pytestmark = pytest.mark.skipif(
    os.environ.get("CODOLOGY_HOST_RECORD_LIVE") != "1",
    reason="real OMP model turn and provider profile are opt-in",
)


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-record-live" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    (path / "workspace").mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def provision(root: Path, *, record_grant: bool) -> tuple[AuthorityStore, Path]:
    from conformance.fixtures import build_database

    business = build_database(root / "business.sqlite3")
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_tenant(TENANT, "Tenant A", actor="operator")
    authority.create_account(
        SUBJECT, LOGIN, actor="operator", credential_hash=FAST.hash_password(PASSWORD)
    )
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    if record_grant:
        authority.grant_permission(
            SUBJECT, TENANT, "record", APPROVE_KEY.identity, "approve", SCOPE, actor="operator"
        )
    return authority, business


def seed_execution(business: Path) -> str:
    """Commit one real execution; no handler is mocked and no frame is forged."""
    principal = Principal(SUBJECT, TENANT, _FULL_PERMISSIONS)
    provider = sqlite_provider(business)
    grants = {
        ORDER_KEY: ReadGrant(SUBJECT, ORDER_KEY, TENANT, (SCOPE,), READ_ORDER),
        BUDGET_KEY: ReadGrant(SUBJECT, BUDGET_KEY, TENANT, (SCOPE,), READ_BUDGET),
    }
    order_page = query(
        provider=provider,
        principal=principal,
        grant=grants[ORDER_KEY],
        from_=ORDER_KEY,
        target=runtime.PurchaseOrder,
        order=OrderBy("created_at"),
        predicate=Comparison("status", "==", "PENDING_APPROVAL"),
        limit=1,
    )
    budget_page = query(
        provider=provider,
        principal=principal,
        grant=grants[BUDGET_KEY],
        from_=BUDGET_KEY,
        target=runtime.Budget,
        order=OrderBy("id"),
        predicate=None,
        limit=1,
    )
    assert len(order_page.rows) == 1 and len(budget_page.rows) == 1
    result = invoke(
        linked=linked_graph(),
        action=APPROVE_KEY,
        bound=bound_approval(),
        provider=provider,
        principal=principal,
        grants=grants,
        parameters={
            "order": order_page.rows[0].as_ref(),
            "budget": budget_page.rows[0].as_ref(),
            "reason": "live reconciliation evidence",
            "amount": MinorMoney("USD", AMOUNT),
        },
        request_key=REQUEST_KEY,
    )
    assert result.attempt.code == "COMMITTED" and result.execution is not None
    return result.execution.execution_id


def toolset(business: Path, observed: list[WriteStatement]) -> HostRecordToolset:
    provider = sqlite_provider(business)
    provider.write_observer = observed.append
    return HostRecordToolset(
        RecordContract(
            action=APPROVE_KEY,
            provider=provider,
            claim=PermissionClaim(APPROVE_KEY.identity, "approve", EXECUTION_READ_PERMISSION),
            scopes=(SCOPE,),
        )
    )


def calls_for(served: list[ServedCall]) -> list[ServedCall]:
    return [item for item in served if item.call.tool_name == RECORD_TOOL_NAME]


def collect(session: OperatorSession, *, expected: int) -> list[ServedCall]:
    served: list[ServedCall] = []
    for _ in range(10):
        try:
            served.append(session.serve())
        except OperatorSessionRefused as refused:
            if refused.detail == "timeout":
                break
            raise
        if len(calls_for(served)) >= expected:
            break
    return served


def accepted_body(item: ServedCall) -> dict[str, object]:
    assert item.reply is not None
    body = cast(dict[str, object], json.loads(item.reply.texts[0]))
    assert isinstance(body, dict)
    return body


def independent(path: Path) -> tuple[tuple[object, ...], int]:
    with sqlite3.connect(path) as connection:
        order = connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = ? AND scope = ? AND id = 'PO-1'",
            (TENANT, SCOPE),
        ).fetchone()
        ledger = connection.execute("SELECT COUNT(*) FROM request_ledger").fetchone()
    assert order is not None and ledger is not None
    return order, int(ledger[0])


def descriptions(served: list[ServedCall]) -> str:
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


def test_real_omp_turn_reconciles_and_returns_unknown(root: Path) -> None:
    authority, business = provision(root, record_grant=True)
    execution_id = seed_execution(business)
    observed: list[WriteStatement] = []
    session = OperatorSession(
        authority,
        ScriptedConsole(secrets=(PASSWORD,)),
        root / "guard.sqlite3",
        clock=time.monotonic,
        password_profile=FAST,
        toolset=toolset(business, observed),
        call_timeout=120.0,
        dispatch_timeout=60.0,
    )
    try:
        receipt = session.open(
            OperatorSessionRequest(
                login_name=LOGIN,
                tenant_id=TENANT,
                workspace=root / "workspace",
                provider_credentials="omp_profile",
            )
        )
        assert receipt.subject == SUBJECT
        assert receipt.tenant == TENANT
        assert receipt.provider_credential_channel == "omp_profile"
        assert set(receipt.registered_tools) == {RECORD_TOOL_NAME}

        session.prompt(_ALLOW_PROMPT)
        served = collect(session, expected=2)
        records = calls_for(served)
        assert len(records) == 2, descriptions(served)
        assert all(
            item.outcome == "answered" and item.reply is not None and not item.reply.is_error
            for item in records
        ), descriptions(served)
        found = next(
            (item for item in records if accepted_body(item).get("request_key") == REQUEST_KEY),
            None,
        )
        missing = next(
            (item for item in records if accepted_body(item).get("request_key") == MISSING_KEY),
            None,
        )
        assert found is not None and missing is not None, descriptions(served)
        found_body = accepted_body(found)
        missing_body = accepted_body(missing)

        assert found_body["status"] == "COMMITTED"
        assert found_body["execution_id"] == execution_id
        assert found_body["requester"] == SUBJECT
        assert found_body["tenant"] == TENANT
        assert found_body["action"] == APPROVE_KEY.identity
        committed = cast(list[object], found_body["committed"])
        assert {cast(dict[str, object], item)["key"] for item in committed} == {"PO-1", "B-1"}
        assert RESERVE_KEY.identity in cast(list[object], found_body["children"])
        assert missing_body["status"] == "UNKNOWN"
        assert "execution_id" not in missing_body

        assert independent(business) == (("APPROVED", AMOUNT, 2), 1)
        assert observed == []
        print(
            "LIVE_RECORD "
            + json.dumps(
                {
                    "found_call": found.call.id,
                    "found_tool_call": found.call.tool_call_id,
                    "missing_call": missing.call.id,
                    "missing_tool_call": missing.call.tool_call_id,
                    "found_status": found_body["status"],
                    "missing_status": missing_body["status"],
                    "execution_id": found_body["execution_id"],
                    "committed_keys": [item["key"] for item in committed],  # type: ignore[index]
                    "subject": receipt.subject,
                    "tenant": receipt.tenant,
                    "provider_credentials": receipt.provider_credential_channel,
                },
                sort_keys=True,
            )
        )
    finally:
        with contextlib.suppress(Exception):
            session.close()


def test_real_omp_turn_refuses_after_record_revocation(root: Path) -> None:
    authority, business = provision(root, record_grant=True)
    execution_id = seed_execution(business)
    observed: list[WriteStatement] = []
    console = ScriptedConsole(secrets=(PASSWORD,))
    session = OperatorSession(
        authority,
        console,
        root / "guard.sqlite3",
        clock=time.monotonic,
        password_profile=FAST,
        toolset=toolset(business, observed),
        call_timeout=120.0,
        dispatch_timeout=60.0,
    )
    try:
        receipt = session.open(
            OperatorSessionRequest(
                login_name=LOGIN,
                tenant_id=TENANT,
                workspace=root / "workspace",
                provider_credentials="omp_profile",
            )
        )
        assert set(receipt.registered_tools) == {RECORD_TOOL_NAME}
        authority.revoke_permission(
            SUBJECT, TENANT, "record", APPROVE_KEY.identity, "approve", SCOPE, actor="operator"
        )
        session.prompt(_DENY_PROMPT)
        served = collect(session, expected=1)
        records = calls_for(served)
        assert len(records) == 1, descriptions(served)
        item = records[0]
        assert item.outcome == "answered" and item.reply is not None
        assert item.reply.is_error and item.reply.texts == ("record refused",)
        assert execution_id not in item.reply.texts[0]
        assert independent(business) == (("APPROVED", AMOUNT, 2), 1)
        assert observed == []
        print(
            "LIVE_RECORD_REFUSED "
            + json.dumps(
                {
                    "call": item.call.id,
                    "tool_call": item.call.tool_call_id,
                    "outcome": item.outcome,
                    "error": item.reply.is_error,
                    "subject": receipt.subject,
                    "tenant": receipt.tenant,
                },
                sort_keys=True,
            )
        )
    finally:
        with contextlib.suppress(Exception):
            session.close()
