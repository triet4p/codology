"""Positive governed-traversal observations from one installed candidate.

This support module runs only inside a child of the non-editable candidate. It
drives the byte-pinned staged consumer through both governed read modes and
reports only logical keys, projections, revisions and redacted page metadata.
It owns no oracle, emits no cursor or handle bytes and names no physical
mapping; the parent freezes expectations and observes the database itself.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sqlite3
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Protocol, cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

from codology import DefinitionKey  # noqa: E402
from examples.governed_read import consumer, mapping, model, wiring  # noqa: E402
from examples.governed_read.model import DomainSpec  # noqa: E402

_MAX_PAGES = 12
_TENANT = mapping.TENANT
_SCOPE = mapping.SCOPE
_CANARY_TENANT = "tenant-canary"
_CANARY_SCOPE = "scope-canary"
_CANARY_LABEL = "canary-hidden"
_CANARY_ORDINAL = 9999


class _HostRow(Protocol):
    """The host reader row surface: key, revision, fields and opaque handle."""

    @property
    def key(self) -> str: ...

    @property
    def revision(self) -> int: ...

    @property
    def fields(self) -> Mapping[str, object]: ...

    @property
    def handle(self) -> str | None: ...


class _HostPage(Protocol):
    """The host reader page surface used for the revision cross-check."""

    @property
    def rows(self) -> Sequence[_HostRow]: ...

    @property
    def count(self) -> int | None: ...

    @property
    def next_cursor(self) -> str | None: ...


VECTORS = ("traversal",)


def _digest(document: object) -> str:
    payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _business_state(database: Path) -> str:
    """Digest committed business rows through a fresh, read-only connection."""
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' AND name != 'codology_host_key_registry' "
                "ORDER BY name"
            ).fetchall()
        ]
        state: dict[str, object] = {}
        for table in tables:
            cursor = connection.execute(f'SELECT * FROM "{table}" ORDER BY 1, 2, 3')
            columns = [str(item[0]) for item in cursor.description]
            state[table] = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
    return _digest(state)


def _inject_canaries(database: Path, spec: DomainSpec, layout: str) -> None:
    """Copy every real row to another tenant and another scope with hidden values.

    The copies share the logical keys of real rows so a leaked tenant/scope row
    would change a page's fields, count or order. Provisioning is lab-synthetic
    and happens after the host issued its keys, before any governed read.
    """
    bindings = mapping.bindings_for(spec, layout)
    copies: list[tuple[str, dict[str, object]]] = []
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        for binding in bindings:
            table = str(binding.table).replace('"', '""')
            cursor = connection.execute(
                f'SELECT * FROM "{table}" WHERE tenant = ? AND scope = ?', (_TENANT, _SCOPE)
            )
            columns = [str(item[0]) for item in cursor.description]
            for row in cursor.fetchall():
                real = dict(zip(columns, row, strict=True))
                for tenant_value, scope_value in (
                    (_CANARY_TENANT, _SCOPE),
                    (_TENANT, _CANARY_SCOPE),
                ):
                    values = dict(real)
                    values["tenant"] = tenant_value
                    values["scope"] = scope_value
                    if "label" in values:
                        values["label"] = _CANARY_LABEL
                    if "rank" in values:
                        values["rank"] = _CANARY_ORDINAL
                    if "capacity" in values:
                        values["capacity"] = _CANARY_ORDINAL
                    copies.append((table, values))
        for table, values in copies:
            names = ", ".join(f'"{name}"' for name in values)
            slots = ", ".join("?" for _ in values)
            connection.execute(
                f'INSERT OR IGNORE INTO "{table}" ({names}) VALUES ({slots})',
                tuple(values.values()),
            )
        connection.commit()


def _row_view(row: consumer.ReadRow, host_row: _HostRow) -> dict[str, object]:
    """Join the consumer's visible row with the host row's revision only."""
    return {
        "key": str(row.key),
        "fields": dict(row.fields),
        "revision": int(host_row.revision),
        "has_handle": bool(row.handle),
    }


def _page_view(
    page: consumer.LinkPage, host_page: _HostPage
) -> tuple[dict[str, object], str | None]:
    host_rows = host_page.rows
    assert len(page.rows) == len(host_rows)
    assert tuple(row.key for row in page.rows) == tuple(row.key for row in host_rows)
    assert [dict(row.fields) for row in page.rows] == [dict(row.fields) for row in host_rows]
    assert page.count == host_page.count
    assert (page.next_cursor is None) == (host_page.next_cursor is None)
    view: dict[str, object] = {
        "rows": [
            _row_view(row, host_row) for row, host_row in zip(page.rows, host_rows, strict=True)
        ],
        "count": page.count,
        "has_cursor": page.next_cursor is not None,
    }
    return view, page.next_cursor


def _sweep(fetch: Callable[[str | None], tuple[consumer.LinkPage, _HostPage]]) -> dict[str, object]:
    """Follow one mode's own issued cursors until the set legitimately ends."""
    pages: list[dict[str, object]] = []
    cursor: str | None = None
    for _ in range(_MAX_PAGES):
        page, host_page = fetch(cursor)
        view, cursor = _page_view(page, host_page)
        pages.append(view)
        if cursor is None:
            return {"pages": pages, "end_reached": True}
    raise AssertionError("a governed page sequence did not reach the end of the set")


def _mode(
    spec: DomainSpec,
    host: wiring.ExampleHost,
    reader: consumer.GovernedReadConsumer,
    *,
    links: Sequence[str] | None,
    target: DefinitionKey | None,
) -> dict[str, object]:
    def fetch(cursor: str | None) -> tuple[consumer.LinkPage, _HostPage]:
        page = reader.read(
            spec.source, links=links, target=target, limit=1, count=True, cursor=cursor
        )
        host_page = cast(
            _HostPage,
            host.reader.read(
                spec.source, links=links, target=target, limit=1, count=True, cursor=cursor
            ),
        )
        return page, host_page

    first_page, first_host_page = fetch(None)
    first, first_cursor = _page_view(first_page, first_host_page)
    first_rows = cast(Sequence[Mapping[str, object]], first["rows"])
    assert first_rows and first_rows[0]["has_handle"] is True
    sequence = _sweep(fetch)
    if first_cursor is None:
        assert cast(Sequence[dict[str, object]], sequence["pages"])[0] == first

    unchecked = reader.read(
        spec.source, links=links, target=target, limit=20, count=False, cursor=None
    )
    host_unchecked = cast(
        _HostPage,
        host.reader.read(
            spec.source, links=links, target=target, limit=20, count=False, cursor=None
        ),
    )
    assert unchecked.count is None and host_unchecked.count is None
    assert tuple(row.key for row in unchecked.rows) == tuple(row.key for row in host_unchecked.rows)
    unchecked_view = {
        "keys": [row.key for row in unchecked.rows],
        "count": unchecked.count,
        "has_cursor": unchecked.next_cursor is not None,
    }

    raw_handle = first_page.rows[0].handle
    resolved = reader.resolve(spec.target, raw_handle)
    host_resolved = host.reader.resolve(spec.target, raw_handle)
    assert resolved.key == host_resolved.key
    assert dict(resolved.fields) == dict(host_resolved.fields)
    resolution = {
        "key": resolved.key,
        "fields": dict(resolved.fields),
        "revision": int(host_resolved.revision),
    }
    return {
        "first": first,
        "sequence": sequence,
        "count_false": unchecked_view,
        "resolution": resolution,
    }


def probe(spec: DomainSpec, layout: str, vector: str, root: Path) -> dict[str, object]:
    """Run one positive traversal observation in the installed candidate."""
    if vector not in VECTORS:
        raise ValueError("unknown traversal result vector")
    host = wiring.build(root / "host", spec, layout=layout)
    _inject_canaries(host.database, spec, layout)
    before = _business_state(host.database)
    reader = consumer.GovernedReadConsumer(host)
    explicit = _mode(spec, host, reader, links=spec.links, target=None)
    discovered = _mode(spec, host, reader, links=None, target=spec.target)
    after = _business_state(host.database)
    package = Path(cast(str, sys.modules["codology"].__file__)).resolve()
    app = Path(wiring.__file__).resolve()
    stage = _APP
    return {
        "domain": spec.name,
        "layout": layout,
        "vector": vector,
        "modes": {"explicit": explicit, "discovered": discovered},
        "state_before": before,
        "state_after": after,
        "origin": {
            "package_from_site_packages": "site-packages" in package.parts,
            "app_from_stage": stage in app.parents,
        },
        "environment": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", choices=tuple(model.DOMAINS), required=True)
    parser.add_argument("--layout", choices=("primary", "remapped"), required=True)
    parser.add_argument("--vector", choices=VECTORS, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    arguments = parser.parse_args()
    report = probe(
        model.DOMAINS[arguments.domain], arguments.layout, arguments.vector, arguments.root
    )
    arguments.report.parent.mkdir(parents=True, exist_ok=True)
    arguments.report.write_text(
        json.dumps(report, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
