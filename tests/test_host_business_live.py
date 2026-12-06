"""Opt-in live proof: a real OMP model turn reads through the host toolset.

Run with ``CODOLOGY_HOST_BUSINESS_LIVE=1 uv run pytest -q -s
tests/test_host_business_live.py``. The test is skipped by default because it
needs the operator-approved OMP build, its authenticated provider profile and a
model turn. The profile is used only through the existing launcher mechanism;
no provider value is read, copied or printed. The synthetic host credential is
generated in-process and only reaches the verifier.

Only non-secret correlation, row keys, revisions and counts are printed.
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
from uuid import uuid4

import pytest
from host_operator_support import FAST, ScriptedConsole

from codology.host.authority.store import AuthorityStore
from codology.host.business import (
    QUERY_TOOL_NAME,
    RESOLVE_TOOL_NAME,
    HostReadToolset,
    ReadResource,
)
from codology.host.operator import (
    OperatorSession,
    OperatorSessionRefused,
    OperatorSessionRequest,
)
from codology.host.authority.policy import PermissionClaim
from codology.host.rpc import HostToolCall, ServedCall
from codology.host.authority.session import SessionGrantSet
from codology.read.query import OrderBy
from examples.atomic_approval.wiring import (
    ORDER_KEY,
    READ_ORDER,
    sqlite_provider,
)
from examples.procurement_finance.runtime import PurchaseOrder

LOGIN = "business-live@example.test"
SUBJECT = "live-business-subject"
TENANT = "tenant-a"
SCOPE = "team-1"
PASSWORD: str = secrets.token_urlsafe(24)

PROMPT = (
    "Call the host_read_query tool exactly once with "
    '{"definition":"procurement.purchase_order","limit":10,"count":true}. '
    "Wait for its result, then call the host_read_resolve tool exactly once with "
    '{"definition":"procurement.purchase_order","handle":<the handle returned by the query>}. '
    "Call them one at a time, do not call any other tool and stop when the resolve returns."
)

pytestmark = pytest.mark.skipif(
    os.environ.get("CODOLOGY_HOST_BUSINESS_LIVE") != "1",
    reason="real OMP model turn and provider profile are opt-in",
)


def resources() -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            ORDER_KEY,
            PurchaseOrder,
            (PermissionClaim("procurement.purchase_order", "read", READ_ORDER),),
            (SCOPE,),
            ("status", "approved_amount"),
            OrderBy("id"),
        ),
    )


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-business-live" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    (path / "workspace").mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_real_omp_model_turn_reads_the_bound_tenant(root: Path) -> None:
    from conformance.fixtures import build_database

    business = build_database(root / "business.sqlite3")
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        SUBJECT,
        LOGIN,
        actor="operator",
        credential_hash=FAST.hash_password(PASSWORD),
    )
    authority.create_tenant(TENANT, "Tenant A", actor="operator")
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    authority.grant_permission(
        SUBJECT,
        TENANT,
        "query",
        ORDER_KEY.identity,
        "read",
        SCOPE,
        actor="operator",
    )

    toolset = HostReadToolset(sqlite_provider(business), resources())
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
        assert set(receipt.registered_tools) == {QUERY_TOOL_NAME, RESOLVE_TOOL_NAME}
        assert console.secrets == []

        session.prompt(PROMPT)
        served: list[ServedCall] = []
        for _ in range(6):
            try:
                served.append(session.serve())
            except OperatorSessionRefused as refused:
                if refused.detail == "timeout":
                    break
                raise
            if any(
                item.call.tool_name == RESOLVE_TOOL_NAME and item.outcome == "answered"
                for item in served
            ):
                break

        accepted = [
            item
            for item in served
            if item.outcome == "answered" and item.reply is not None and not item.reply.is_error
        ]
        query = next((item for item in accepted if item.call.tool_name == QUERY_TOOL_NAME), None)
        resolve = next(
            (item for item in accepted if item.call.tool_name == RESOLVE_TOOL_NAME), None
        )
        assert query is not None, descriptions(served)
        assert resolve is not None, descriptions(served)
        assert query.reply is not None and resolve.reply is not None

        query_body = json.loads(query.reply.texts[0])
        assert query_body["count"] == 2
        assert [row["key"] for row in query_body["rows"]] == ["PO-1", "PO-2"]
        for row in query_body["rows"]:
            assert set(row["fields"]) == {"status", "approved_amount"}
            assert isinstance(row["handle"], str) and row["handle"].startswith("href_")
        assert query_body["next_cursor"] is None

        resolve_body = json.loads(resolve.reply.texts[0])
        resolved = resolve_body["row"]
        assert resolved["key"] in {"PO-1", "PO-2"}
        independent = independent_row(business, cast_key(resolved["key"]))
        assert resolved["revision"] == independent[1]
        assert resolved["fields"] == {
            "status": independent[2],
            "approved_amount": independent[3],
        }

        print(
            "LIVE_READ "
            + json.dumps(
                {
                    "query_call": query.call.id,
                    "query_tool_call": query.call.tool_call_id,
                    "query_keys": [row["key"] for row in query_body["rows"]],
                    "query_count": query_body["count"],
                    "resolve_call": resolve.call.id,
                    "resolve_tool_call": resolve.call.tool_call_id,
                    "resolved_key": resolved["key"],
                    "resolved_revision": resolved["revision"],
                    "subject": receipt.subject,
                    "tenant": receipt.tenant,
                    "provider_credentials": receipt.provider_credential_channel,
                },
                sort_keys=True,
            )
        )

        stale_handle = query_body["rows"][0]["handle"]
        assert isinstance(stale_handle, str)
        closed = session.close()
        assert closed.child_closed is True
        refused = toolset.dispatch(
            HostToolCall(
                "call-after-close",
                "toolu-after-close",
                RESOLVE_TOOL_NAME,
                {"definition": ORDER_KEY.identity, "handle": stale_handle},
            ),
            SessionGrantSet(SUBJECT, TENANT, 1, (), ()),
        )
        assert refused.is_error
        assert refused.texts == ("read refused",)
    finally:
        with contextlib.suppress(Exception):
            session.close()


def cast_key(value: object) -> str:
    assert isinstance(value, str)
    return value


def independent_row(path: Path, key: str) -> tuple[object, ...]:
    with sqlite3.connect(path) as connection:
        found = connection.execute(
            "SELECT id, version, status, approved_amount FROM purchase_orders "
            "WHERE tenant = ? AND scope = ? AND id = ?",
            (TENANT, SCOPE, key),
        ).fetchone()
    assert found is not None
    return found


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
