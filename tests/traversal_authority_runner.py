"""Live-authority refusals for one installed governed Link traversal candidate.

This support module runs only inside a child of the non-editable candidate. It
is host-side lab code: the consumer still receives only its issued reader. Each
vector gets an isolated SQLite fixture, one first page with a real cursor and
handle, one host-side grant revocation, and one continuation or resolution call
through the same reader. A fresh read-only parent observer owns the oracle; the
report carries only redacted booleans, counts, keys, projections and digests.
"""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import sys
from collections.abc import Callable, Generator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from typing import cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

from key_lifecycle_support import lifecycle_registry  # noqa: E402
from traversal_result_runner import _business_state, _inject_canaries  # noqa: E402  # pyright: ignore[reportPrivateUsage]

from codology import DefinitionKey  # noqa: E402
from codology.read.typed_object import KeyEntry  # noqa: E402
from examples.governed_read import consumer, mapping, model, wiring  # noqa: E402
from examples.governed_read.model import DomainSpec  # noqa: E402

VECTORS = (
    "source_read",
    "middle_read",
    "target_read",
    "edge_source",
    "edge_middle",
    "order_field",
    "cursor",
    "optional_field",
    "handle_edge",
    "handle_middle",
    "handle_optional_field",
    "handle_other_session",
    "handle_other_tenant",
)
_REFUSAL = "the requested read is not available."
_OTHER_TENANT = "tenant-other"
_EXTRA_KEYS = ("POOL-2", "B-PO-2", "PO-2")
_MODES = ("explicit", "discovered")


def _read_page(
    spec: DomainSpec,
    reader: consumer.GovernedReadConsumer,
    mode: str,
    cursor: str | None = None,
) -> consumer.LinkPage:
    if mode == "explicit":
        return reader.read(spec.source, links=spec.links, limit=1, count=True, cursor=cursor)
    if mode == "discovered":
        return reader.read(spec.source, target=spec.target, limit=1, count=True, cursor=cursor)
    raise ValueError("unknown read mode")


def _grant_for(vector: str, spec: DomainSpec) -> tuple[str, str, str] | None:
    """One exact host grant tuple to revoke, or None for a binding-only vector."""
    optional = next(name for name in spec.projection[spec.target.identity] if name != spec.order)
    grants: dict[str, tuple[str, str, str]] = {
        "source_read": ("query", spec.source.identity, "read"),
        "middle_read": ("query", spec.middle.identity, "read"),
        "target_read": ("query", spec.target.identity, "read"),
        "edge_source": ("edge", spec.source.identity, spec.links[0]),
        "edge_middle": ("edge", spec.middle.identity, spec.links[1]),
        "order_field": ("order", spec.target.identity, spec.order),
        "cursor": ("cursor", spec.target.identity, "cursor"),
        "optional_field": ("projection", spec.target.identity, optional),
        "handle_edge": ("edge", spec.middle.identity, spec.links[1]),
        "handle_middle": ("query", spec.middle.identity, "read"),
        "handle_optional_field": ("projection", spec.target.identity, optional),
    }
    return grants.get(vector)


def _grant_present(host: wiring.ExampleHost, grant: tuple[str, str, str]) -> bool:
    live = host.authority.authority_for(wiring.SUBJECT, mapping.TENANT)
    if live is None:
        return False
    operation, definition, action = grant
    return any(
        item.operation == operation
        and item.definition == definition
        and item.action == action
        and item.scope == mapping.SCOPE
        for item in live.permissions
    )


def _inject_extra_target(
    host: wiring.ExampleHost, spec: DomainSpec, layout: str, tenant: str
) -> None:
    """Give the one-target finance fixture a second authorized target row.

    Without it no first page can issue a cursor, so the cursor vector would be
    vacuous on that domain. The added rows are real authorized chain members;
    unrelated tenants/scopes still receive only hidden canary copies.
    """
    tables = mapping._procurement_finance_tables(layout)  # pyright: ignore[reportPrivateUsage]
    links = mapping._procurement_finance_links(layout)  # pyright: ignore[reportPrivateUsage]
    pool, budget, order = tables["pool"], tables["budget"], tables["order"]
    with closing(sqlite3.connect(host.database)) as connection:
        connection.execute(
            f"INSERT INTO {pool} (id, tenant, scope, label, capacity, version) "
            "VALUES (?, ?, ?, ?, ?, 1)",
            (_EXTRA_KEYS[0], tenant, mapping.SCOPE, "secondary-fund", 1100),
        )
        connection.execute(
            f"INSERT INTO {budget} "
            f"(id, tenant, scope, ceiling, reserved, {links['pool']}, version) "
            "VALUES (?, ?, ?, ?, ?, ?, 1)",
            (_EXTRA_KEYS[1], tenant, mapping.SCOPE, 700, 60, _EXTRA_KEYS[0]),
        )
        connection.execute(
            f"INSERT INTO {order} "
            f"(id, tenant, scope, status, {links['budget']}, version) "
            "VALUES (?, ?, ?, ?, ?, 1)",
            (_EXTRA_KEYS[2], tenant, mapping.SCOPE, "PENDING_APPROVAL", _EXTRA_KEYS[1]),
        )
        connection.commit()
    for definition, key in (
        (spec.target, _EXTRA_KEYS[0]),
        (spec.middle, _EXTRA_KEYS[1]),
        (spec.source, _EXTRA_KEYS[2]),
    ):
        lifecycle_registry(host.key_registry).issue(KeyEntry(definition, tenant, key))


def _build(
    root: Path, spec: DomainSpec, layout: str, *, tenant: str = mapping.TENANT
) -> wiring.ExampleHost:
    host = wiring.build(root, spec, layout=layout, tenant=tenant)
    if spec is model.PROCUREMENT_FINANCE and tenant == mapping.TENANT:
        _inject_extra_target(host, spec, layout, tenant)
    _inject_canaries(host.database, spec, layout)
    return host


@contextmanager
def _business_fetches(spec: DomainSpec, layout: str) -> Generator[dict[str, int]]:
    """Count SELECTs on mapped business tables, excluding schema metadata.

    A denial must reach no business row. The patch is host-side instrumentation
    only: it calls the original connector and restores it in the same process.
    """
    tables = tuple(str(binding.table).lower() for binding in mapping.bindings_for(spec, layout))
    counter: dict[str, int] = {"rows": 0}
    original: Callable[..., sqlite3.Connection] = sqlite3.connect

    def traced(*arguments: object, **keywords: object) -> sqlite3.Connection:
        connection = original(*arguments, **keywords)

        def trace(sql: str) -> None:
            lowered = sql.lower()
            if "sqlite_master" in lowered or "select" not in lowered:
                return
            if any(
                f'"{table}"' in lowered or f" {table} " in lowered or f" {table}." in lowered
                for table in tables
            ):
                counter["rows"] += 1

        connection.set_trace_callback(trace)
        return connection

    sqlite3.connect = traced  # type: ignore[assignment]
    try:
        yield counter
    finally:
        sqlite3.connect = original  # type: ignore[assignment]


def _first_page(
    spec: DomainSpec, reader: consumer.GovernedReadConsumer, mode: str
) -> tuple[dict[str, object], str, str]:
    page = _read_page(spec, reader, mode)
    if page.next_cursor is None or not page.rows or not page.rows[0].handle:
        raise AssertionError("a governed first page must issue both cursor and handle")
    view: dict[str, object] = {
        "keys": [row.key for row in page.rows],
        "fields": [dict(row.fields) for row in page.rows],
        "count": page.count,
        "has_cursor": True,
        "has_handle": True,
    }
    return view, page.next_cursor, page.rows[0].handle


def _observe_vector(
    *,
    spec: DomainSpec,
    layout: str,
    host: wiring.ExampleHost,
    root: Path,
    vector: str,
    mode: str,
    call: Callable[[], object],
) -> dict[str, object]:
    before = _business_state(host.database)
    grant = _grant_for(vector, spec)
    present = True if grant is None else _grant_present(host, grant)
    if grant is not None:
        operation, definition, action = grant
        host.authority.revoke_permission(
            wiring.SUBJECT,
            mapping.TENANT,
            operation,
            definition,
            action,
            mapping.SCOPE,
            actor="operator",
        )
    absent = grant is None or not _grant_present(host, grant)
    with _business_fetches(spec, layout) as counter:
        try:
            outcome = call()
            if isinstance(outcome, consumer.LinkPage):
                observed: dict[str, object] = {
                    "refused": False,
                    "rows": [{"key": row.key, "fields": dict(row.fields)} for row in outcome.rows],
                    "count": outcome.count,
                    "has_cursor": outcome.next_cursor is not None,
                }
            elif isinstance(outcome, consumer.ResolvedRow):
                observed = {
                    "refused": False,
                    "key": outcome.key,
                    "fields": dict(outcome.fields),
                    "rows": None,
                    "count": None,
                    "has_cursor": None,
                }
            else:
                raise AssertionError("unexpected governed read outcome")
        except consumer.RouteUnavailable as refusal:
            observed = {
                "refused": True,
                "refusal": str(refusal),
                "rows": None,
                "count": None,
                "has_cursor": None,
            }
    after = _business_state(host.database)
    return {
        "vector": vector,
        "mode": mode,
        "grant_present_before": present,
        "grant_absent_after": absent,
        "business_fetches": counter["rows"],
        "observed": observed,
        "state_before": before,
        "state_after": after,
        "fixture": root.name,
    }


def _continuation(
    spec: DomainSpec, reader: consumer.GovernedReadConsumer, mode: str, cursor: str
) -> Callable[[], object]:
    def call() -> object:
        return _read_page(spec, reader, mode, cursor)

    return call


def _resolve_call(
    reader: consumer.GovernedReadConsumer, definition: DefinitionKey, handle: str
) -> Callable[[], object]:
    def call() -> object:
        return reader.resolve(definition, handle)

    return call


def probe(spec: DomainSpec, layout: str, vectors: Sequence[str], root: Path) -> dict[str, object]:
    """Run the selected authority vectors in one isolated installed child."""
    if set(vectors) - set(VECTORS):
        raise ValueError("unknown authority vector")
    modes: dict[str, object] = {}
    for mode in _MODES:
        observations: list[dict[str, object]] = []
        for vector in vectors:
            fixture = root / f"{mode}-{vector}"
            host = _build(fixture, spec, layout)
            reader = consumer.GovernedReadConsumer(host)
            baseline, cursor, handle = _first_page(spec, reader, mode)
            if vector == "handle_other_session":
                other = wiring.build(fixture, spec, layout=layout, create=False)
                call: Callable[[], object] = _resolve_call(
                    consumer.GovernedReadConsumer(other), spec.target, handle
                )
            elif vector == "handle_other_tenant":
                other = _build(root / f"{mode}-{vector}-other", spec, layout, tenant=_OTHER_TENANT)
                call = _resolve_call(consumer.GovernedReadConsumer(other), spec.target, handle)
            elif vector.startswith("handle_"):
                call = _resolve_call(reader, spec.target, handle)
            else:
                call = _continuation(spec, reader, mode, cursor)
            observation = _observe_vector(
                spec=spec,
                layout=layout,
                host=host,
                root=fixture,
                vector=vector,
                mode=mode,
                call=call,
            )
            observation["baseline"] = baseline
            observations.append(observation)
        modes[mode] = observations
    package = Path(cast(str, sys.modules["codology"].__file__)).resolve()
    app = Path(wiring.__file__).resolve()
    return {
        "domain": spec.name,
        "layout": layout,
        "vectors": list(vectors),
        "modes": modes,
        "origin": {
            "package_from_site_packages": "site-packages" in package.parts,
            "app_from_stage": _APP in app.parents,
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
    parser.add_argument("--vector", choices=("all", *VECTORS), default="all")
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    arguments = parser.parse_args()
    selected = list(VECTORS) if arguments.vector == "all" else [arguments.vector]
    report = probe(model.DOMAINS[arguments.domain], arguments.layout, selected, arguments.root)
    arguments.report.parent.mkdir(parents=True, exist_ok=True)
    arguments.report.write_text(
        json.dumps(report, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
