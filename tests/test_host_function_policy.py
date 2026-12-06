"""Real host sessions drive Function call and dependency read policy."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from host_s9_support import (
    CHANNEL,
    CHILD,
    FUNCTION_KEY,
    SUBJECT,
    Fixture,
    LiveSession,
    build,
    grant,
    open_session,
    revoke,
)

from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.read.function import FUNCTION_TOOL_NAME, HostFunctionToolset
from codology.host.rpc import HostToolCall, ToolReply
from codology.read.query import QueryPage, QueryRequest, ReadGrant, VersionedRef
from conformance.link_routes import ROUTE_MIDDLE_KEY, ROUTE_SOURCE_KEY, ROUTE_TARGET_KEY


def _toolset(fixture: Fixture) -> tuple[HostFunctionToolset, LiveSession]:
    session = open_session(fixture.authority)
    toolset = HostFunctionToolset(fixture.function_contract)
    toolset.bind(session.ticket, child=CHILD, channel=CHANNEL, policy=session.policy)
    return toolset, session


def _call(
    toolset: HostFunctionToolset,
    session: LiveSession,
    arguments: dict[str, object] | None = None,
    *,
    call_id: str = "function-call",
) -> ToolReply:
    grants = session.grants
    call = HostToolCall(
        call_id,
        "toolu-" + call_id,
        FUNCTION_TOOL_NAME,
        {"arguments": arguments if arguments is not None else {}},
    )
    return toolset.dispatch(call, grants)


def _body(reply: ToolReply) -> dict[str, Any]:
    assert reply.is_error is False
    assert len(reply.texts) == 1
    value: Any = json.loads(reply.texts[0])  # noqa: ANN401 - decoded JSON test payload
    assert isinstance(value, dict)
    return cast(dict[str, Any], value)


def _empty_tenant_session(fixture: Fixture) -> LiveSession:
    fixture.authority.create_tenant("tenant-empty", "Empty tenant", actor="operator")
    fixture.authority.add_membership(SUBJECT, "tenant-empty", actor="operator")
    return open_session(fixture.authority, tenant="tenant-empty")


def test_function_call_uses_live_call_and_dependency_grants(tmp_path: Path) -> None:
    fixture = build(tmp_path)
    toolset, session = _toolset(fixture)
    before = fixture.observer.snapshot()

    body = _body(_call(toolset, session))
    assert body["function"] == FUNCTION_KEY.identity
    assert body["result"] == 6
    assert isinstance(body["call_id"], str) and body["call_id"]
    assert fixture.observer.snapshot() == before


def test_function_call_grant_and_dependency_revocations_fail_closed(tmp_path: Path) -> None:
    fixture = build(tmp_path)
    toolset, session = _toolset(fixture)
    before = fixture.observer.snapshot()

    revoke(fixture.authority, "function", FUNCTION_KEY.identity, "invoke")
    refused = _call(toolset, session)
    assert refused.is_error and refused.texts == ("function call refused",)
    assert "C-1" not in refused.texts[0] and "SECRET" not in refused.texts[0]

    grant(fixture.authority, "function", FUNCTION_KEY.identity, "invoke")
    revoke(fixture.authority, "query", ROUTE_MIDDLE_KEY.identity, "read")
    assert _call(toolset, session, call_id="missing-dependency").is_error

    grant(fixture.authority, "query", ROUTE_MIDDLE_KEY.identity, "read")
    revoke(fixture.authority, "edge", ROUTE_SOURCE_KEY.identity, "children")
    assert _call(toolset, session, call_id="missing-edge").is_error
    assert fixture.observer.snapshot() == before


class _RevokingProvider:
    """Delegate reads, then revoke the target grant after the first fetch."""

    def __init__(self, provider: SQLiteProvider, fixture: Fixture) -> None:
        self._provider = provider
        self._fixture = fixture
        self._revoked = False

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        page = self._provider.fetch(request)
        if not self._revoked:
            self._revoked = True
            revoke(self._fixture.authority, "query", ROUTE_TARGET_KEY.identity, "read")
        return page

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> object:
        return self._provider.resolve(ref, grant)

    def __getattr__(self, name: str) -> object:
        return getattr(self._provider, name)


def test_function_rechecks_live_authority_between_reads(tmp_path: Path) -> None:
    fixture = build(tmp_path)
    provider = _RevokingProvider(fixture.provider, fixture)
    contract = replace(fixture.function_contract, provider=provider)
    toolset = HostFunctionToolset(contract)
    session = open_session(fixture.authority)
    toolset.bind(session.ticket, child=CHILD, channel=CHANNEL, policy=session.policy)
    before = fixture.observer.snapshot()

    refused = _call(toolset, session, call_id="revoke-between-reads")
    assert refused.is_error
    assert fixture.observer.snapshot() == before


def test_spoofed_identity_wrong_tenant_and_unavailable_authority_fail_closed(
    tmp_path: Path,
) -> None:
    fixture = build(tmp_path)
    toolset, session = _toolset(fixture)
    before = fixture.observer.snapshot()

    assert _call(toolset, session, {"principal": SUBJECT}, call_id="spoof").is_error
    assert _call(toolset, session, {"tenant": "tenant-other"}, call_id="spoof-tenant").is_error

    empty = _empty_tenant_session(fixture)
    empty_toolset = HostFunctionToolset(fixture.function_contract)
    empty_toolset.bind(empty.ticket, child=CHILD, channel=CHANNEL, policy=empty.policy)
    assert _call(empty_toolset, empty, call_id="wrong-tenant").is_error

    fixture.authority_path.unlink()
    assert _call(toolset, session, call_id="unavailable").is_error
    assert fixture.observer.snapshot() == before
