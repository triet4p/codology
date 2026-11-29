"""Public route budgets on the real file-backed SQLite traversal adapter."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from host_s9_support import CHANNEL, CHILD, build, open_session

from codology import LinkTraversalLimits
from codology.host_link_read import LINK_QUERY_TOOL_NAME, HostLinkReadToolset
from codology.host_rpc import HostToolCall
from conformance.link_routes import ROUTE_SOURCE_KEY, ROUTE_TARGET_KEY

REFUSED = "link read refused"


@pytest.mark.parametrize(
    "limits",
    (
        LinkTraversalLimits(2, 1, 16, 100_000, 10.0),
        LinkTraversalLimits(2, 64, 1, 100_000, 10.0),
        LinkTraversalLimits(1, 64, 16, 100_000, 10.0),
    ),
)
def test_public_route_budget_refuses_without_partial_rows(
    tmp_path: Path, limits: LinkTraversalLimits
) -> None:
    fixture = build(tmp_path)
    before = fixture.observer.snapshot()
    contract = replace(fixture.link_contract, limits=limits)
    session = open_session(fixture.authority)
    toolset = HostLinkReadToolset(contract)
    toolset.bind(session.ticket, child=CHILD, channel=CHANNEL, policy=session.policy)
    call = HostToolCall(
        "budget",
        "toolu-budget",
        LINK_QUERY_TOOL_NAME,
        {
            "source": ROUTE_SOURCE_KEY.identity,
            "links": ["children", "target"],
            "limit": 5,
            "count": True,
        },
    )
    reply = toolset.dispatch(call, session.grants)
    assert reply.is_error and reply.texts == (REFUSED,)
    assert "C-1" not in reply.texts[0] and "C-2" not in reply.texts[0]
    assert fixture.observer.snapshot() == before
    assert toolset.dispatch(call, session.grants).is_error
    assert ROUTE_TARGET_KEY.identity not in reply.texts[0]
