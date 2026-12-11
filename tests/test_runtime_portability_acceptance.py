"""Cross-backend acceptance: same declarations and public calls on SQLite/PostgreSQL.

The SQLite hosts use the published example wiring; the PostgreSQL host reuses
the same declarations, Function handler and consumer against an isolated real
server schema. A missing endpoint fails loudly through ``load_config``; no
SQLite substitute or fake provider is used for the server claim.
"""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest
from psycopg import sql

from codology import OrderBy, UnsupportedSecureQuery, aggregate
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.session import SessionGrantSet
from codology.host.authority.store import AuthorityStore
from codology.host.read.authority import HostReadSnapshot
from codology.host.read.link import LINK_QUERY_TOOL_NAME, HostLinkReadToolset
from codology.host.rpc import HostToolCall
from codology.read.link_plan import plan_link_route
from codology.read.query import QueryRequest, SecureQueryProvider
from conformance.governed_read_postgres import (
    OTHER_TENANT,
    PostgresHost,
    provision_tenant,
    sqlite_snapshot,
)
from conformance.governed_read_postgres import (
    build as build_postgres,
)
from conformance.postgres import PostgresConfig, load_config
from examples.governed_read import model, wiring
from examples.governed_read.consumer import GovernedReadConsumer, RouteUnavailable, run
from examples.governed_read.mapping import SCOPE, TENANT, bindings_for
from examples.governed_read.wiring import CHANNEL, CHILD, SUBJECT

REFUSED = "the requested read is not available."


@pytest.fixture(scope="module")
def config() -> PostgresConfig:
    return load_config()


@pytest.fixture
def postgres(tmp_path: Path, config: PostgresConfig) -> PostgresHost:
    return build_postgres(tmp_path / "postgres", config)


def _snapshot(host: wiring.ExampleHost) -> HostReadSnapshot:
    return host.read_authority.snapshot(
        host.policy,
        host.session,
        child=CHILD,
        channel=CHANNEL,
        declared={},
        boundary=PrincipalBoundary(host.policy),
    )


def _sqlite_provider(host: wiring.ExampleHost) -> SQLiteProvider:
    return SQLiteProvider(host.database, model.SESSION, bindings_for(model.LIBRARY, host.layout))


def _aggregate_count(host: wiring.ExampleHost, provider: SecureQueryProvider) -> int:
    snapshot = _snapshot(host)
    grant = snapshot.read_grant(model.BOOK)
    policy = snapshot.query_policy(model.BOOK)
    principal = snapshot.principal((model.BOOK,))
    assert grant is not None and policy is not None and principal is not None
    return aggregate(
        provider=provider,
        principal=principal,
        grant=grant,
        from_=model.BOOK,
        target=model.Book,
        order=OrderBy("rank"),
        operation="count",
        policy=policy,
    )


def _query(
    toolset: HostLinkReadToolset,
    grants: SessionGrantSet,
    arguments: dict[str, object],
) -> tuple[bool, tuple[str, ...]]:
    call = HostToolCall("value-call", "toolu-value-call", LINK_QUERY_TOOL_NAME, arguments)
    reply = toolset.dispatch(call, grants)
    return reply.is_error, reply.texts


def _body(reply: tuple[bool, tuple[str, ...]]) -> dict[str, Any]:
    is_error, texts = reply
    assert is_error is False
    value: Any = json.loads(texts[0])  # noqa: ANN401 - decoded JSON test payload
    assert isinstance(value, dict)
    return cast(dict[str, Any], value)


def _grant(authority: AuthorityStore, operation: str, definition: str, action: str) -> None:
    authority.grant_permission(
        SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
    )


def _revoke(authority: AuthorityStore, operation: str, definition: str, action: str) -> None:
    authority.revoke_permission(
        SUBJECT, TENANT, operation, definition, action, SCOPE, actor="operator"
    )


def test_same_declarations_and_public_calls_match_on_sqlite_and_postgres(
    tmp_path: Path, postgres: PostgresHost
) -> None:
    primary = wiring.build(tmp_path / "primary", model.LIBRARY)
    remapped = wiring.build(tmp_path / "remapped", model.LIBRARY, layout="remapped")
    primary_before = sqlite_snapshot(primary.database)
    remapped_before = sqlite_snapshot(remapped.database)
    postgres_before = postgres.observer.snapshot()

    primary_report = run(primary)
    remapped_report = run(remapped)
    postgres_report = run(postgres.host)

    def keys_and_fields(report: object) -> list[tuple[str, dict[str, object]]]:
        return [
            (row.key, dict(row.fields))  # type: ignore[attr-defined]
            for row in report.explicit.rows  # type: ignore[attr-defined]
        ]

    assert keys_and_fields(primary_report) == [
        ("B-2", {"label": "manual", "rank": 1}),
        ("B-1", {"label": "atlas", "rank": 2}),
    ]
    assert keys_and_fields(postgres_report) == keys_and_fields(primary_report)
    assert keys_and_fields(remapped_report) == [
        ("B-2", {"label": "manual-v2", "rank": 4}),
        ("B-1", {"label": "atlas-v2", "rank": 5}),
    ]
    assert [row.key for row in postgres_report.discovered.rows] == [
        row.key for row in primary_report.explicit.rows
    ]
    assert primary_report.explicit.count == postgres_report.explicit.count == 2
    assert primary_report.explicit.count == primary_report.discovered.count
    assert dict(postgres_report.resolved.fields) == dict(primary_report.resolved.fields)
    assert postgres_report.function is not None and primary_report.function is not None
    assert postgres_report.function.result == primary_report.function.result == 9
    assert remapped_report.function is not None and remapped_report.function.result == 21
    assert (
        dict(postgres_report.ambiguity)
        == dict(primary_report.ambiguity)
        == {
            "declared": True,
            "discovery": "refused",
            "retry": ("B-3",),
        }
    )
    assert (
        dict(postgres_report.no_path)
        == dict(primary_report.no_path)
        == {
            "result": "refused",
            "detail": REFUSED,
        }
    )
    assert "B-9" not in {row.key for row in postgres_report.explicit.rows}
    assert "M-9" not in {row.key for row in postgres_report.explicit.rows}

    assert sqlite_snapshot(primary.database) == primary_before
    assert sqlite_snapshot(remapped.database) == remapped_before
    assert postgres.observer.snapshot() == postgres_before


def test_read_count_and_aggregate_are_the_authorized_set_on_both_backends(
    tmp_path: Path, postgres: PostgresHost
) -> None:
    primary = wiring.build(tmp_path / "primary-aggregate", model.LIBRARY)

    assert _aggregate_count(primary, _sqlite_provider(primary)) == 3
    assert _aggregate_count(postgres.host, postgres.provider) == 3

    snapshot = _snapshot(primary)
    grant = snapshot.read_grant(model.BOOK)
    policy = snapshot.query_policy(model.BOOK)
    principal = snapshot.principal((model.BOOK,))
    assert grant is not None and policy is not None and principal is not None
    with pytest.raises(UnsupportedSecureQuery):
        aggregate(
            provider=_sqlite_provider(primary),
            principal=principal,
            grant=grant,
            from_=model.BOOK,
            target=model.Book,
            order=OrderBy("rank"),
            operation="sum",
            policy=policy,
        )


def test_postgres_pages_count_and_revoke_between_reads(
    postgres: PostgresHost,
) -> None:
    consumer = GovernedReadConsumer(postgres.host)
    before = postgres.observer.snapshot()
    authority = postgres.host.authority

    first = consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=1)
    cursor = first.next_cursor
    assert [row.key for row in first.rows] == ["B-2"]
    assert first.count == 2 and cursor is not None
    second = consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=1, cursor=cursor)
    assert [row.key for row in second.rows] == ["B-1"]
    assert second.count == 2

    _revoke(authority, "query", model.MEMBER.identity, "read")
    with pytest.raises(RouteUnavailable) as source_refusal:
        consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=1, cursor=cursor)
    assert str(source_refusal.value) == REFUSED
    with pytest.raises(RouteUnavailable):
        consumer.read(model.MEMBER, target=model.BOOK)

    _grant(authority, "query", model.MEMBER.identity, "read")
    _revoke(authority, "query", model.LOAN.identity, "read")
    with pytest.raises(RouteUnavailable) as middle_refusal:
        consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=1, cursor=cursor)
    assert str(middle_refusal.value) == REFUSED
    with pytest.raises(RouteUnavailable):
        consumer.read(model.MEMBER, target=model.BOOK)

    _grant(authority, "query", model.LOAN.identity, "read")
    _revoke(authority, "cursor", model.BOOK.identity, "cursor")
    with pytest.raises(RouteUnavailable):
        consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=1, cursor=cursor)
    _grant(authority, "cursor", model.BOOK.identity, "cursor")
    assert postgres.observer.snapshot() == before


def test_postgres_capability_refusals_are_real(
    postgres: PostgresHost, config: PostgresConfig
) -> None:
    snapshot = _snapshot(postgres.host)
    grant = snapshot.read_grant(model.MEMBER)
    assert grant is not None
    legacy = QueryRequest(
        definition=model.MEMBER,
        grant=grant,
        predicate=None,
        order=OrderBy("label"),
        after=None,
        limit=1,
        count_requested=False,
        traverse="loans",
        cursor_scope="value-legacy",
    )
    with pytest.raises(UnsupportedSecureQuery):
        postgres.provider.fetch(legacy)

    consumer = GovernedReadConsumer(postgres.host)
    schema = postgres.schema
    edges = tuple(
        edge
        for name in model.LIBRARY.links
        for edge in postgres.graph.outgoing(
            model.MEMBER if name == model.LIBRARY.links[0] else model.LOAN
        )
        if edge.name == name
    )
    plan = plan_link_route(
        postgres.graph,
        model.MEMBER,
        edges,
        authority=snapshot,
        capabilities=postgres.adapter,
        max_hops=2,
    )
    with closing(psycopg.connect(config.writer_dsn)) as connection:
        connection.autocommit = True
        connection.execute(
            sql.SQL("ALTER TABLE {}.book_record_v2 ADD COLUMN extra TEXT").format(
                sql.Identifier(schema)
            )
        )
    try:
        with pytest.raises(RouteUnavailable):
            consumer.read(model.MEMBER, links=model.LIBRARY.links)
        with pytest.raises(RouteUnavailable):
            consumer.read(model.MEMBER, target=model.BOOK)
        assert postgres.adapter.supports_route(plan) is False
    finally:
        with closing(psycopg.connect(config.writer_dsn)) as connection:
            connection.autocommit = True
            connection.execute(
                sql.SQL("ALTER TABLE {}.book_record_v2 DROP COLUMN extra").format(
                    sql.Identifier(schema)
                )
            )


def test_postgres_tenant_partition_excludes_other_tenant_rows(
    postgres: PostgresHost,
) -> None:
    provision_tenant(postgres.host.authority, OTHER_TENANT)
    ticket = postgres.host.registry.open(
        LoginIdentity(SUBJECT, 1), tenant=OTHER_TENANT, child=CHILD, channel=CHANNEL
    )
    grants = postgres.host.registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(postgres.host.registry)
    toolset = HostLinkReadToolset(postgres.link_contract)
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)

    other = _body(
        _query(
            toolset,
            grants,
            {
                "source": model.MEMBER.identity,
                "links": list(model.LIBRARY.links),
                "limit": 10,
                "count": True,
            },
        )
    )
    assert [row["key"] for row in other["rows"]] == ["B-9"]
    assert other["rows"][0]["fields"] == {"label": "other-tenant-book", "rank": 9}
    assert other["count"] == 1

    tenant_a = GovernedReadConsumer(postgres.host)
    page = tenant_a.read(model.MEMBER, links=model.LIBRARY.links)
    assert {row.key for row in page.rows} == {"B-1", "B-2"}
    assert page.count == 2


def test_cardinality_optionality_and_consistency_hold_on_both_backends(
    tmp_path: Path, postgres: PostgresHost
) -> None:
    primary = wiring.build(tmp_path / "primary-cardinality", model.LIBRARY)
    before_primary = sqlite_snapshot(primary.database)
    before_postgres = postgres.observer.snapshot()

    for host, observer in (
        (primary, lambda: sqlite_snapshot(primary.database)),
        (postgres.host, postgres.observer.snapshot),
    ):
        consumer = GovernedReadConsumer(host)
        page = consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=1)
        assert [row.key for row in page.rows] == ["B-2"]
        assert page.count == 2
        cursor = page.next_cursor
        assert cursor is not None
        rest = consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=1, cursor=cursor)
        assert [row.key for row in rest.rows] == ["B-1"]
        assert rest.count == 2
        discovered = consumer.read(model.MEMBER, target=model.BOOK)
        assert [row.key for row in discovered.rows] == ["B-2", "B-1"]
        assert discovered.count == 2
        assert observer() == (before_primary if host is primary else before_postgres)

    assert sqlite_snapshot(primary.database) == before_primary
    assert postgres.observer.snapshot() == before_postgres
