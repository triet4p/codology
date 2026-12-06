"""Opt-in live proof: a real OMP model turn invokes and replays through the host.

Run with ``CODOLOGY_HOST_INVOKE_LIVE=1 uv run pytest -q -s
tests/test_host_invoke_live.py``. The test is skipped by default because it
needs the operator-approved OMP build, its authenticated provider profile and a
model turn. The profile is used only through the existing launcher mechanism;
no provider value is read, copied or printed. The synthetic host credential is
generated in-process and reaches only the host verifier.

Only non-secret correlation, row keys, revisions, counts and execution ids are
printed. No handle, cursor, credential or provider value enters the output.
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

from codology import EXECUTION_READ_PERMISSION
from codology.adapters.sqlite.provider import WriteStatement
from codology.host.authority.store import AuthorityStore
from codology.host.business import QUERY_TOOL_NAME, HostReadToolset, ReadResource
from codology.host.invoke import (
    INVOKE_TOOL_NAME,
    HostBusinessToolset,
    HostInvokeToolset,
    InvokeContract,
)
from codology.host.operator import OperatorSession, OperatorSessionRefused, OperatorSessionRequest
from codology.host.authority.policy import PermissionClaim
from codology.host.rpc import ServedCall
from codology.read.query import OrderBy
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    APPROVE_PERMISSION,
    BUDGET_KEY,
    ORDER_KEY,
    READ_BUDGET,
    READ_ORDER,
    RESERVE_KEY,
    RESERVE_PERMISSION,
    bound_approval,
    linked_graph,
    sqlite_provider,
)
from examples.procurement_finance import runtime

LOGIN = "invoke-live@example.test"
SUBJECT = "live-invoke-subject"
TENANT = "tenant-a"
SCOPE = "team-1"
PASSWORD: str = secrets.token_urlsafe(24)
AMOUNT = 40_000
REQUEST_KEY = "live-invoke-1"

_PROMPT = (
    "Call the host_read_query tool exactly once with "
    '{"definition":"procurement.purchase_order","limit":10,"count":true}. '
    "Wait for its result. Then call host_read_query exactly once with "
    '{"definition":"finance.budget","limit":10,"count":true}. Wait for its result. '
    "Then call host_business_invoke exactly once, using the handle of the row "
    'whose key is "PO-1" from the first query as "order_handle", the handle of '
    'the row whose key is "B-1" from the second query as "budget_handle", '
    '"reason":"live invoke evidence", "amount_minor":40000 and '
    '"request_key":"live-invoke-1". Wait for its result. Then call '
    "host_business_invoke exactly once more with the identical arguments, "
    "including both of the same handles and the same request key. Call them "
    "one at a time, do not call any other tool, and stop after the second invoke."
)

pytestmark = pytest.mark.skipif(
    os.environ.get("CODOLOGY_HOST_INVOKE_LIVE") != "1",
    reason="real OMP model turn and provider profile are opt-in",
)


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-invoke-live" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    (path / "workspace").mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def resources() -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            ORDER_KEY,
            runtime.PurchaseOrder,
            (PermissionClaim(ORDER_KEY.identity, "read", READ_ORDER),),
            (SCOPE,),
            ("status", "approved_amount"),
            OrderBy("id"),
        ),
        ReadResource(
            BUDGET_KEY,
            runtime.Budget,
            (PermissionClaim(BUDGET_KEY.identity, "read", READ_BUDGET),),
            (SCOPE,),
            ("ceiling", "reserved"),
            OrderBy("id"),
        ),
    )


def contract(provider: object) -> InvokeContract:
    return InvokeContract(
        action=APPROVE_KEY,
        order=ORDER_KEY,
        budget=BUDGET_KEY,
        linked=linked_graph(),
        bound=bound_approval(),
        provider=provider,  # type: ignore[arg-type]
        claims=(
            PermissionClaim(APPROVE_KEY.identity, "approve", APPROVE_PERMISSION),
            PermissionClaim(RESERVE_KEY.identity, "reserve", RESERVE_PERMISSION),
        ),
        read_claims={
            ORDER_KEY: PermissionClaim(ORDER_KEY.identity, "read", READ_ORDER),
            BUDGET_KEY: PermissionClaim(BUDGET_KEY.identity, "read", READ_BUDGET),
        },
        write_claims={
            ORDER_KEY: (
                PermissionClaim(ORDER_KEY.identity, "status", "field.write"),
                PermissionClaim(ORDER_KEY.identity, "approved_amount", "field.write"),
            ),
            BUDGET_KEY: (
                PermissionClaim(BUDGET_KEY.identity, "reserved", "field.write"),
            ),
        },
        record_claim=PermissionClaim(APPROVE_KEY.identity, "approve", EXECUTION_READ_PERMISSION),
        scopes=(SCOPE,),
        currency="USD",
    )


def provision(root: Path) -> tuple[AuthorityStore, Path]:
    from conformance.fixtures import build_database

    business = build_database(root / "business.sqlite3")
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        SUBJECT, LOGIN, actor="operator", credential_hash=FAST.hash_password(PASSWORD)
    )
    authority.create_tenant(TENANT, "Tenant A", actor="operator")
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    for operation, definition, action in (
        ("query", ORDER_KEY.identity, "read"),
        ("query", BUDGET_KEY.identity, "read"),
        ("invoke", APPROVE_KEY.identity, "approve"),
        ("invoke", RESERVE_KEY.identity, "reserve"),
        ("write", ORDER_KEY.identity, "status"),
        ("write", ORDER_KEY.identity, "approved_amount"),
        ("write", BUDGET_KEY.identity, "reserved"),
        ("record", APPROVE_KEY.identity, "approve"),
    ):
        authority.grant_permission(
            SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
        )
    return authority, business


def answered(served: list[ServedCall], tool_name: str) -> list[ServedCall]:
    return [
        item
        for item in served
        if item.call.tool_name == tool_name
        and item.outcome == "answered"
        and item.reply is not None
        and not item.reply.is_error
    ]


def collect(session: OperatorSession) -> list[ServedCall]:
    served: list[ServedCall] = []
    for _ in range(10):
        try:
            served.append(session.serve())
        except OperatorSessionRefused as refused:
            if refused.detail == "timeout":
                break
            raise
        if len(answered(served, INVOKE_TOOL_NAME)) >= 2:
            break
    return served


def accepted_body(item: ServedCall) -> dict[str, object]:
    assert item.reply is not None
    body = cast(dict[str, object], json.loads(item.reply.texts[0]))
    assert isinstance(body, dict)
    return body


def independent(path: Path) -> tuple[tuple[object, ...], tuple[object, ...], tuple[object, ...]]:
    with sqlite3.connect(path) as connection:
        order = connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = ? AND scope = ? AND id = 'PO-1'",
            (TENANT, SCOPE),
        ).fetchone()
        foreign = connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = 'tenant-b' AND id = 'PO-1'"
        ).fetchone()
        budget = connection.execute(
            "SELECT reserved, version FROM budgets WHERE tenant = ? AND scope = ? AND id = 'B-1'",
            (TENANT, SCOPE),
        ).fetchone()
        ledger = connection.execute("SELECT COUNT(*) FROM request_ledger").fetchone()
    assert order is not None and foreign is not None and budget is not None and ledger is not None
    return order, foreign, (budget[0], budget[1], ledger[0])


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


def test_real_omp_model_turn_invokes_and_replays(root: Path) -> None:
    authority, business = provision(root)
    observed: list[WriteStatement] = []
    provider = sqlite_provider(business)
    provider.write_observer = observed.append
    read = HostReadToolset(provider, resources())
    toolset = HostBusinessToolset(read, HostInvokeToolset(read, contract(provider)))
    console = ScriptedConsole(secrets=(PASSWORD,))
    session = OperatorSession(
        authority,
        console,
        root / "guard.sqlite3",
        clock=time.monotonic,
        password_profile=FAST,
        toolset=toolset,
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
        assert set(receipt.registered_tools) == {
            QUERY_TOOL_NAME,
            "host_read_resolve",
            INVOKE_TOOL_NAME,
        }
        assert console.secrets == []

        session.prompt(_PROMPT)
        served = collect(session)
        queries = answered(served, QUERY_TOOL_NAME)
        invokes = answered(served, INVOKE_TOOL_NAME)
        assert len(invokes) == 2, descriptions(served)
        assert len(queries) >= 2, descriptions(served)

        order_query = next(
            (
                item
                for item in queries
                if len(accepted_body(item).get("rows", [])) == 2  # type: ignore[arg-type]
            ),
            None,
        )
        budget_query = next(
            (
                item
                for item in queries
                if len(accepted_body(item).get("rows", [])) == 1  # type: ignore[arg-type]
            ),
            None,
        )
        assert order_query is not None and budget_query is not None, descriptions(served)
        first_invoke, replay = invokes[0], invokes[1]
        order_body = accepted_body(order_query)
        budget_body = accepted_body(budget_query)
        invoke_body = accepted_body(first_invoke)
        replay_body = accepted_body(replay)

        assert invoke_body["status"] == "COMMITTED"
        assert invoke_body["deduplicated"] is False
        assert invoke_body["request_key"] == REQUEST_KEY
        assert RESERVE_KEY.identity in cast(list[object], invoke_body["children"])
        committed = invoke_body["committed"]
        assert isinstance(committed, list)
        resources_written: set[object] = set()
        for item in cast(list[object], committed):
            resources_written.add(cast(dict[str, object], item)["resource"])
        assert resources_written == {ORDER_KEY.identity, BUDGET_KEY.identity}
        assert order_body["count"] == 2 and budget_body["count"] == 1
        assert replay_body["deduplicated"] is True
        assert replay_body["execution_id"] == invoke_body["execution_id"]

        order_state, foreign_state, budget_state = independent(business)
        assert order_state == ("APPROVED", AMOUNT, 2)
        assert foreign_state == ("PENDING_APPROVAL", None, 7)
        assert budget_state == (AMOUNT, 2, 1)
        assert len(observed) == 2
        assert len({statement.transaction for statement in observed}) == 1
        for statement in observed:
            assert "tenant = ?" in statement.statement
            assert "scope IN (?)" in statement.statement
            assert "version = ?" in statement.statement
            assert TENANT in statement.parameters and SCOPE in statement.parameters

        print(
            "LIVE_INVOKE "
            + json.dumps(
                {
                    "order_query_call": order_query.call.id,
                    "budget_query_call": budget_query.call.id,
                    "invoke_call": first_invoke.call.id,
                    "invoke_tool_call": first_invoke.call.tool_call_id,
                    "replay_call": replay.call.id,
                    "replay_tool_call": replay.call.tool_call_id,
                    "status": invoke_body["status"],
                    "replay_deduplicated": replay_body["deduplicated"],
                    "execution_id": invoke_body["execution_id"],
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
