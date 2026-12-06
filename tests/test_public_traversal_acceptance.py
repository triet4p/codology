"""Public traversal acceptance on a real file-backed SQLite route adapter.

Every case drives ``HostLinkReadToolset.dispatch`` with a live host session.
The fixture declares an internal Link, an unexported target, a self-loop, two
navigable branches and an inverse direction that was never declared.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from threading import Event
from typing import Any, cast

import pytest
from host_link_negatives_support import (
    SOURCE,
    TARGET,
    Fixture,
    build,
    grant,
    open_other_tenant,
    revoke,
    snapshot,
)

from codology import DefinitionKey, LinkRouteDiscoveryLimits, LinkTraversalLimits
from codology.host_link_read import LINK_QUERY_TOOL_NAME
from codology.host.rpc import HostToolCall

REFUSED = "link read refused"


def _query(fixture: Fixture, arguments: dict[str, object]) -> tuple[bool, tuple[str, ...]]:
    call = HostToolCall("value-call", "toolu-value-call", LINK_QUERY_TOOL_NAME, arguments)
    reply = fixture.toolset.dispatch(call, fixture.grants)
    return reply.is_error, reply.texts


def _body(reply: tuple[bool, tuple[str, ...]]) -> dict[str, Any]:
    is_error, texts = reply
    assert is_error is False
    value: Any = json.loads(texts[0])  # noqa: ANN401 - decoded JSON test payload
    assert isinstance(value, dict)
    return cast(dict[str, Any], value)


def _explicit(
    *,
    source: DefinitionKey = SOURCE,
    links: list[str],
    limit: int = 10,
    count: bool = True,
) -> dict[str, object]:
    return {
        "source": source.identity,
        "links": links,
        "limit": limit,
        "count": count,
    }


def _discovery(*, target: DefinitionKey = TARGET, limit: int = 10) -> dict[str, object]:
    return {
        "source": SOURCE.identity,
        "target": target.identity,
        "limit": limit,
        "count": True,
    }


def test_public_route_explicit_discovered_ambiguity_and_retry(tmp_path: Path) -> None:
    fixture = build(tmp_path)
    before = snapshot(fixture.database)

    explicit = _body(_query(fixture, _explicit(links=["via_b", "to_target"])))
    assert [row["key"] for row in explicit["rows"]] == ["T-1"]
    assert explicit["count"] == 1

    ambiguous = _query(fixture, _discovery())
    assert ambiguous == (True, (REFUSED,))

    revoke(fixture.authority, "edge", SOURCE, "via_c")
    unique = _body(_query(fixture, _discovery()))
    assert [row["key"] for row in unique["rows"]] == ["T-1"]
    assert unique["count"] == 1

    grant(fixture.authority, "edge", SOURCE, "via_c")
    retry = _body(_query(fixture, _explicit(links=["via_c", "to_target"])))
    assert [row["key"] for row in retry["rows"]] == ["T-1"]
    assert snapshot(fixture.database) == before


@pytest.mark.parametrize(
    "arguments",
    (
        _explicit(links=["internal_direct"]),
        _explicit(links=["self_loop"]),
        _explicit(links=["via_private"]),
        _discovery(target=SOURCE),
        {
            "source": TARGET.identity,
            "target": SOURCE.identity,
            "limit": 10,
            "count": True,
        },
        {
            "source": SOURCE.identity,
            "target": "conformance.negative_private",
            "limit": 10,
            "count": True,
        },
        _explicit(links=["to_target"]),
    ),
)
def test_public_refusals_are_uniform_and_leak_nothing(
    tmp_path: Path, arguments: dict[str, object]
) -> None:
    fixture = build(tmp_path)
    before = snapshot(fixture.database)
    refused = _query(fixture, arguments)
    assert refused == (True, (REFUSED,))
    assert "T-1" not in refused[1][0]
    assert SOURCE.identity not in refused[1][0]
    assert snapshot(fixture.database) == before


def test_public_depth_time_and_cancel_bounds_never_return_partial_rows(tmp_path: Path) -> None:
    depth = build(
        tmp_path / "depth",
        limits=LinkTraversalLimits(1, 64, 16, 100_000, 10.0),
    )
    assert _query(depth, _explicit(links=["via_b", "to_target"])) == (True, (REFUSED,))

    expired = build(
        tmp_path / "time",
        limits=LinkTraversalLimits(2, 64, 16, 100_000, 1e-12),
    )
    assert _query(expired, _explicit(links=["via_b", "to_target"])) == (True, (REFUSED,))

    cancel = Event()
    cancel.set()
    cancelled = build(
        tmp_path / "cancel",
        limits=LinkTraversalLimits(2, 64, 16, 100_000, 10.0, cancel=cancel),
    )
    assert _query(cancelled, _explicit(links=["via_b", "to_target"])) == (True, (REFUSED,))

    discovery = build(
        tmp_path / "discovery",
        discovery_limits=LinkRouteDiscoveryLimits(1, 64, 100_000, 10.0),
    )
    assert _query(discovery, _discovery()) == (True, (REFUSED,))


def test_public_mapping_drift_refuses_as_missing_capability(tmp_path: Path) -> None:
    fixture = build(tmp_path)
    before = snapshot(fixture.database)
    with sqlite3.connect(fixture.database) as connection:
        connection.execute("ALTER TABLE sources RENAME COLUMN via_b_id TO via_b_id_moved")
        connection.commit()

    assert _query(fixture, _explicit(links=["via_b", "to_target"])) == (True, (REFUSED,))
    assert _query(fixture, _discovery()) == (True, (REFUSED,))
    with sqlite3.connect(fixture.database) as connection:
        columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(sources)").fetchall()
        }
    assert "via_b_id_moved" in columns and "via_b_id" not in columns
    assert snapshot(fixture.database) == before


def test_public_tenant_partition_does_not_expose_other_tenant_target(tmp_path: Path) -> None:
    fixture = build(tmp_path)
    other_toolset, other_grants = open_other_tenant(fixture)
    call = HostToolCall(
        "other",
        "toolu-other",
        LINK_QUERY_TOOL_NAME,
        _explicit(links=["via_b", "to_target"]),
    )
    reply = other_toolset.dispatch(call, other_grants)
    assert reply.is_error is False
    body = json.loads(reply.texts[0])
    assert body["count"] == 0 and body["rows"] == []

    own = _body(_query(fixture, _explicit(links=["via_b", "to_target"])))
    assert [row["key"] for row in own["rows"]] == ["T-1"]
    assert "T-9" not in json.dumps(body)
