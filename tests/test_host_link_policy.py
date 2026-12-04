"""Real host sessions drive field, edge, target, page and ref policy."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from host_s9_support import (
    CHANNEL,
    CHILD,
    FUNCTION_KEY,
    SUBJECT,
    TENANT,
    Fixture,
    LiveSession,
    build,
    grant,
    open_session,
    revoke,
)

from codology.host_link_read import (
    LINK_QUERY_TOOL_NAME,
    LINK_RESOLVE_TOOL_NAME,
    HostLinkReadToolset,
)
from codology.host_rpc import HostToolCall, ToolReply
from conformance.link_routes import (
    ROUTE_MIDDLE_KEY,
    ROUTE_SOURCE_KEY,
    ROUTE_TARGET_KEY,
)


def _toolset(fixture: Fixture) -> tuple[HostLinkReadToolset, LiveSession]:
    session = open_session(fixture.authority)
    toolset = HostLinkReadToolset(fixture.link_contract)
    toolset.bind(session.ticket, child=CHILD, channel=CHANNEL, policy=session.policy)
    return toolset, session


def _query(
    toolset: HostLinkReadToolset,
    session: LiveSession,
    arguments: dict[str, object],
    *,
    call_id: str = "link-call",
) -> ToolReply:
    grants = session.grants
    call = HostToolCall(call_id, "toolu-" + call_id, LINK_QUERY_TOOL_NAME, arguments)
    return toolset.dispatch(call, grants)


def _resolve(
    toolset: HostLinkReadToolset, session: LiveSession, definition: str, handle: str
) -> ToolReply:
    grants = session.grants
    call = HostToolCall(
        "link-resolve",
        "toolu-link-resolve",
        LINK_RESOLVE_TOOL_NAME,
        {"definition": definition, "handle": handle},
    )
    return toolset.dispatch(call, grants)


def _body(reply: ToolReply) -> dict[str, Any]:
    assert reply.is_error is False
    assert len(reply.texts) == 1
    value: Any = json.loads(reply.texts[0])  # noqa: ANN401 - decoded JSON test payload
    assert isinstance(value, dict)
    return cast(dict[str, Any], value)


def _explicit(
    *,
    source: str = ROUTE_SOURCE_KEY.identity,
    links: list[str] | None = None,
    limit: int = 5,
    count: bool = True,
    cursor: str | None = None,
) -> dict[str, object]:
    arguments: dict[str, object] = {
        "source": source,
        "links": links if links is not None else ["children", "target"],
        "limit": limit,
        "count": count,
    }
    if cursor is not None:
        arguments["cursor"] = cursor
    return arguments


def _discovery(
    *,
    source: str = ROUTE_SOURCE_KEY.identity,
    target: str = ROUTE_TARGET_KEY.identity,
    limit: int = 5,
    count: bool = True,
    cursor: str | None = None,
) -> dict[str, object]:
    arguments: dict[str, object] = {
        "source": source,
        "target": target,
        "limit": limit,
        "count": count,
    }
    if cursor is not None:
        arguments["cursor"] = cursor
    return arguments


def _empty_tenant_session(fixture: Fixture) -> LiveSession:
    fixture.authority.create_tenant("tenant-empty", "Empty tenant", actor="operator")
    fixture.authority.add_membership(SUBJECT, "tenant-empty", actor="operator")
    return open_session(fixture.authority, tenant="tenant-empty")


def test_explicit_and_discovered_routes_return_authorized_targets_and_refs(
    tmp_path: Path,
) -> None:
    fixture = build(tmp_path)
    toolset, session = _toolset(fixture)
    before = fixture.observer.snapshot()

    explicit = _body(_query(toolset, session, _explicit(), call_id="explicit"))
    discovered = _body(_query(toolset, session, _discovery(), call_id="discovery"))

    for page in (explicit, discovered):
        assert page["count"] == 2
        rows = cast(list[dict[str, Any]], page["rows"])
        assert [row["key"] for row in rows] == ["C-2", "C-1"]
        assert [row["fields"]["rank"] for row in rows] == [1, 2]
        assert all(row["fields"]["label"] for row in rows)
    assert fixture.observer.snapshot() == before

    first = explicit["rows"][0]
    resolved = _body(_resolve(toolset, session, ROUTE_TARGET_KEY.identity, first["handle"]))
    assert resolved == {
        "definition": ROUTE_TARGET_KEY.identity,
        "key": "C-2",
        "revision": 1,
        "fields": {"label": first["fields"]["label"], "rank": 1},
    }
    assert "handle" not in resolved


def test_field_operation_and_projection_grants_are_live(tmp_path: Path) -> None:
    fixture = build(tmp_path)
    toolset, session = _toolset(fixture)

    revoke(fixture.authority, "projection", ROUTE_TARGET_KEY.identity, "rank")
    refused = _query(toolset, session, _explicit())
    assert refused.is_error and refused.texts == ("link read refused",)
    assert "C-1" not in refused.texts[0] and "second-target" not in refused.texts[0]

    grant(fixture.authority, "projection", ROUTE_TARGET_KEY.identity, "rank")
    revoke(fixture.authority, "order", ROUTE_TARGET_KEY.identity, "rank")
    refused_order = _query(toolset, session, _explicit())
    assert refused_order.is_error

    grant(fixture.authority, "order", ROUTE_TARGET_KEY.identity, "rank")
    revoke(fixture.authority, "count", ROUTE_TARGET_KEY.identity, "count")
    without_count = _body(_query(toolset, session, _explicit(count=False)))
    assert without_count["count"] is None
    assert _query(toolset, session, _explicit(count=True)).is_error

    grant(fixture.authority, "count", ROUTE_TARGET_KEY.identity, "count")
    revoke(fixture.authority, "projection", ROUTE_TARGET_KEY.identity, "label")
    hidden = _body(_query(toolset, session, _explicit()))
    assert all("label" not in row["fields"] for row in hidden["rows"])
    assert [row["fields"]["rank"] for row in hidden["rows"]] == [1, 2]


def test_page_reauthorizes_source_intermediate_and_cursor_authority(
    tmp_path: Path,
) -> None:
    fixture = build(tmp_path)
    toolset, session = _toolset(fixture)
    before = fixture.observer.snapshot()
    first = _body(_query(toolset, session, _explicit(limit=1), call_id="page-1"))
    cursor = first["next_cursor"]
    assert isinstance(cursor, str)

    revoke(fixture.authority, "query", ROUTE_SOURCE_KEY.identity, "read")
    source_refused = _query(
        toolset, session, _explicit(limit=1, cursor=cursor), call_id="page-source"
    )
    assert source_refused.is_error
    assert "C-2" not in source_refused.texts[0]
    assert _query(toolset, session, _discovery(), call_id="discovery-source").is_error

    grant(fixture.authority, "query", ROUTE_SOURCE_KEY.identity, "read")
    revoke(fixture.authority, "query", ROUTE_MIDDLE_KEY.identity, "read")
    middle_refused = _query(
        toolset, session, _explicit(limit=1, cursor=cursor), call_id="page-middle"
    )
    assert middle_refused.is_error
    assert _query(toolset, session, _discovery(), call_id="discovery-middle").is_error

    grant(fixture.authority, "query", ROUTE_MIDDLE_KEY.identity, "read")
    revoke(fixture.authority, "cursor", ROUTE_TARGET_KEY.identity, "cursor")
    cursor_refused = _query(
        toolset, session, _explicit(limit=1, cursor=cursor), call_id="page-cursor"
    )
    assert cursor_refused.is_error
    assert fixture.observer.snapshot() == before


def test_edge_and_target_revocation_close_both_modes_and_direct_resolve(tmp_path: Path) -> None:
    fixture = build(tmp_path)
    toolset, session = _toolset(fixture)
    before = fixture.observer.snapshot()
    first = _body(_query(toolset, session, _explicit(limit=1), call_id="handle-page"))
    discovered = _body(_query(toolset, session, _discovery(limit=1), call_id="handle-discovery"))
    handles = (first["rows"][0]["handle"], discovered["rows"][0]["handle"])

    revoke(fixture.authority, "edge", ROUTE_SOURCE_KEY.identity, "children")
    assert _query(toolset, session, _explicit(), call_id="edge-explicit").is_error
    assert _query(toolset, session, _discovery(), call_id="edge-discovery").is_error
    for handle in handles:
        assert _resolve(toolset, session, ROUTE_TARGET_KEY.identity, handle).is_error

    grant(fixture.authority, "edge", ROUTE_SOURCE_KEY.identity, "children")
    revoke(fixture.authority, "query", ROUTE_TARGET_KEY.identity, "read")
    assert _resolve(toolset, session, ROUTE_TARGET_KEY.identity, handles[0]).is_error
    assert _query(toolset, session, _explicit(), call_id="target-explicit").is_error
    assert _query(toolset, session, _discovery(), call_id="target-discovery").is_error
    assert fixture.observer.snapshot() == before


def test_resolve_reapplies_the_current_field_policy(tmp_path: Path) -> None:
    fixture = build(tmp_path)
    toolset, session = _toolset(fixture)
    first = _body(_query(toolset, session, _explicit(limit=1), call_id="policy-page"))
    handle = first["rows"][0]["handle"]

    revoke(fixture.authority, "projection", ROUTE_TARGET_KEY.identity, "rank")
    resolved = _body(_resolve(toolset, session, ROUTE_TARGET_KEY.identity, handle))
    assert resolved["fields"] == {"label": first["rows"][0]["fields"]["label"]}


def test_spoofed_identity_wrong_tenant_and_unavailable_authority_fail_closed(
    tmp_path: Path,
) -> None:
    fixture = build(tmp_path)
    toolset, session = _toolset(fixture)
    before = fixture.observer.snapshot()

    spoofed = dict(_explicit())
    spoofed["principal"] = SUBJECT
    assert _query(toolset, session, spoofed, call_id="spoof").is_error
    spoofed_tenant = dict(_explicit())
    spoofed_tenant["tenant"] = TENANT
    assert _query(toolset, session, spoofed_tenant, call_id="spoof-tenant").is_error

    empty = _empty_tenant_session(fixture)
    empty_toolset = HostLinkReadToolset(fixture.link_contract)
    empty_toolset.bind(empty.ticket, child=CHILD, channel=CHANNEL, policy=empty.policy)
    assert _query(empty_toolset, empty, _explicit(), call_id="wrong-tenant").is_error

    fixture.authority_path.unlink()
    assert _query(toolset, session, _explicit(), call_id="unavailable").is_error
    assert fixture.observer.snapshot() == before


def test_function_grant_does_not_enable_a_link_route(tmp_path: Path) -> None:
    fixture = build(tmp_path)
    toolset, session = _toolset(fixture)
    revoke(fixture.authority, "function", FUNCTION_KEY.identity, "invoke")
    page = _body(_query(toolset, session, _discovery(), call_id="after-function-revoke"))
    assert page["count"] == 2
    revoke(fixture.authority, "edge", ROUTE_MIDDLE_KEY.identity, "target")
    assert _query(toolset, session, _discovery(), call_id="after-edge-revoke").is_error
