"""Positive read-matrix observations from one pinned installed inbox child.

This support module runs only inside a child of the non-editable candidate. It
uses the byte-pinned staged application and the independently pinned T02 host
catalog, and reports logical pages, counts and concrete handoff projections.
The parent process owns the oracle, the read-only SQLite observer and every
expected result; this module never imports a checker or derives an expected
answer from the values it observes.
"""

from __future__ import annotations

import json
import platform
import sqlite3
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import cast

from inbox_read_closure_inputs import bind, linked_graph, load

from codology import read_manifest_digest
from codology.host.read.set_read_handoff import ResolvedHandoff
from codology.model.read_manifest import resolve_read_closure
from examples.domain_read import declarations
from examples.domain_read.consumer import ConsumerPage, QueueConsumer
from examples.domain_read.fixture import build
from examples.domain_read.request import queue_request

_MAX_PAGES = 20


def _instant(value: object) -> str:
    return cast(datetime, value).strftime("%Y-%m-%dT%H:%M:%SZ")


def _view(page: ConsumerPage) -> dict[str, object]:
    """Report only the logical projection; never a cursor or physical name."""
    return {
        "keys": list(page.keys),
        "definitions": [list(item) for item in page.definitions],
        "values": [
            {"status": value["status"], "submitted_at": _instant(value["submitted_at"])}
            for value in page.values
        ],
        "count": page.count,
        "has_cursor": page.has_cursor,
    }


def _handoff(resolved: ResolvedHandoff) -> dict[str, object]:
    return {
        "definition": [resolved.definition.identity, resolved.definition.version],
        "key": resolved.key,
        "revision": resolved.revision,
        "status": resolved.values["status"],
        "submitted_at": _instant(resolved.values["submitted_at"]),
    }


def _sweep(
    fetch: Callable[[str | None], tuple[tuple[str, ...], int | None, str | None]],
) -> dict[str, object]:
    """Follow one route's own opaque tokens until the set legitimately ends."""
    pages: list[dict[str, object]] = []
    cursor: str | None = None
    for _ in range(_MAX_PAGES):
        keys, count, cursor = fetch(cursor)
        pages.append({"keys": list(keys), "count": count, "has_cursor": cursor is not None})
        if cursor is None:
            return {"pages": pages, "end_reached": True}
    raise AssertionError("a page sequence did not reach the end of the set")


def run_case(trusted_path: Path, workspace: Path, domain: str, layout: str) -> dict[str, object]:
    """Run the shared staged consumer over one domain/layout combination."""
    trusted = load(trusted_path)
    pins = trusted.entries[domain]
    deployments = (linked_graph(domain),)
    fixture = build(domain, layout, workspace / f"{domain}-{layout}")
    try:
        bound = bind(fixture, trusted.catalog(), deployments)
        consumer = QueueConsumer(bound)
        report = consumer.run(queue_request())

        def direct(cursor: str | None) -> tuple[tuple[str, ...], int | None, str | None]:
            page = bound.read(queue_request(cursor))
            return tuple(row.key for row in page.rows), page.count, page.next_cursor

        def function(cursor: str | None) -> tuple[tuple[str, ...], int | None, str | None]:
            page = bound.invoke(cursor or "").value
            return tuple(row.key for row in page.rows), page.count, page.next_cursor

        direct_cursor = direct(None)[2]
        function_cursor = function(None)[2]
        direct_sequence = _sweep(direct)
        function_sequence = _sweep(function)
        tie = consumer.query(queue_request(status="APPROVED", limit=20))
        closure = resolve_read_closure(
            pins["composition"].reference, bound.composition, trusted.catalog(), deployments
        )
        package = Path(cast(str, sys.modules["codology"].__file__)).resolve()
        app = Path(declarations.__file__).resolve()
        stage = Path(sys.argv[1]).resolve()
        return {
            "domain": domain,
            "layout": layout,
            "group": "matrix_positive",
            "first_direct": _view(report.direct),
            "first_function": _view(report.function),
            "tie": _view(tie),
            "continuation_direct": (
                _view(consumer.query(queue_request(direct_cursor)))
                if direct_cursor is not None
                else None
            ),
            "continuation_function": (
                _view(consumer.function(function_cursor)) if function_cursor is not None else None
            ),
            "direct_sequence": direct_sequence,
            "function_sequence": function_sequence,
            "refs": [_handoff(item) for item in report.refs],
            "distinct_tokens": (
                direct_cursor is not None
                and function_cursor is not None
                and direct_cursor != function_cursor
            ),
            "closure": {
                "root": str(closure.manifest.root.key),
                "members": [str(item.key) for item in closure.manifest.members],
                "composition_digest": read_manifest_digest(closure.manifest),
                "function_digest": pins["function"].manifest_digest,
            },
            "trusted_digests": {role: pin.manifest_digest for role, pin in pins.items()},
            "provider_calls": fixture.provider.calls,
            "handler_sessions": fixture.observer.opened,
            "session_outcomes": list(fixture.observer.closed),
            "origins": {
                "package_from_site_packages": "site-packages" in package.parts,
                "app_from_stage": stage in app.parents,
            },
            "environment": {
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
            },
        }
    finally:
        fixture.close()


def main(argv: Sequence[str] | None = None) -> int:
    """Print one redacted observation for a named domain/layout combination."""
    args = list(sys.argv[1:] if argv is None else argv)
    trusted_path, workspace, domain, layout = args
    observation = run_case(Path(trusted_path), Path(workspace), domain, layout)
    print(json.dumps(observation, sort_keys=True, default=str))
    return 0
