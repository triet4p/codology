"""The published governed-read example runs unchanged across domains and mappings."""

from __future__ import annotations

from pathlib import Path

from examples.governed_read import model, wiring
from examples.governed_read.consumer import GovernedReadConsumer, RouteUnavailable, run
from examples.governed_read.mapping import TENANT, observe
from examples.governed_read.wiring import SUBJECT


def test_example_flow_returns_the_same_authorized_set_in_both_route_modes(
    tmp_path: Path,
) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    before = observe(host.database)

    report = run(host)

    assert [row.key for row in report.explicit.rows] == ["B-2", "B-1"]
    assert [row.key for row in report.discovered.rows] == [row.key for row in report.explicit.rows]
    assert report.explicit.count == report.discovered.count == 2
    assert report.explicit.rows[0].fields == {"label": "manual", "rank": 1}
    assert report.resolved.fields == report.explicit.rows[0].fields
    assert report.function is not None
    assert (report.function.function, report.function.result) == (
        "guide.library_summary",
        9,
    )
    after = observe(host.database)
    assert after.pop("business_audit", 0) == before.pop("business_audit", 0) + 1
    assert after == before


def test_ambiguity_is_refused_then_retried_explicitly_and_no_path_is_safe(
    tmp_path: Path,
) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    before = observe(host.database)

    report = run(host)

    assert dict(report.ambiguity) == {
        "declared": True,
        "discovery": "refused",
        "retry": ("B-3",),
    }
    assert dict(report.no_path) == {
        "result": "refused",
        "detail": "the requested read is not available.",
    }
    after = observe(host.database)
    assert after.pop("business_audit", 0) == before.pop("business_audit", 0) + 1
    assert after == before

    consumer = GovernedReadConsumer(host)
    assert [row.key for row in consumer.read(model.MEMBER, target=model.BOOK).rows] == [
        "B-2",
        "B-1",
    ]


def test_explicit_route_pages_from_a_live_cursor(tmp_path: Path) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    consumer = GovernedReadConsumer(host)

    first = consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=1)
    second = consumer.read(
        model.MEMBER,
        links=model.LIBRARY.links,
        limit=1,
        cursor=first.next_cursor,
    )

    assert [row.key for row in first.rows] == ["B-2"]
    assert [row.key for row in second.rows] == ["B-1"]
    assert first.count == second.count == 2


def test_remapped_tables_and_changed_values_need_no_consumer_change(
    tmp_path: Path,
) -> None:
    primary = wiring.build(tmp_path, model.LIBRARY, layout="primary")
    remapped = wiring.build(tmp_path, model.LIBRARY, layout="remapped")

    before = run(primary)
    after = run(remapped)

    assert [row.key for row in before.explicit.rows] == [row.key for row in after.explicit.rows]
    assert [row.key for row in before.discovered.rows] == [row.key for row in after.discovered.rows]
    assert before.ambiguity == after.ambiguity
    assert before.no_path == after.no_path
    assert before.explicit.rows[0].fields == {"label": "manual", "rank": 1}
    assert after.explicit.rows[0].fields == {"label": "manual-v2", "rank": 4}
    assert after.resolved.fields == after.explicit.rows[0].fields
    assert after.function is not None and after.function.result == 21
    assert observe(primary.database) != observe(remapped.database)


def test_second_domain_runs_the_same_consumer_without_po_or_budget(
    tmp_path: Path,
) -> None:
    host = wiring.build(tmp_path, model.CLINIC)
    before = observe(host.database)

    report = run(host)

    assert report.domain == "clinic"
    assert [row.key for row in report.explicit.rows] == ["F-1", "F-2"]
    assert [row.key for row in report.discovered.rows] == [row.key for row in report.explicit.rows]
    assert report.resolved.fields == {"label": "finding-one", "rank": 1}
    assert dict(report.ambiguity) == {"declared": False}
    assert report.function is None
    assert observe(host.database) == before


def test_inspect_shows_only_allowlisted_tools_and_bounds(tmp_path: Path) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)

    info = GovernedReadConsumer(host).inspect()
    tools = {tool.name: tool.arguments for tool in info.tools}

    assert set(tools) == {"host_link_query", "host_link_resolve", "host_function_call"}
    assert set(tools["host_link_query"]) == {
        "count",
        "cursor",
        "limit",
        "links",
        "source",
        "target",
    }
    assert dict(info.limits) == {
        "max_limit": 50,
        "max_links": 16,
        "handle_ttl_seconds": 600.0,
        "max_depth": 4,
        "max_rows": 16,
        "discovery_max_depth": 4,
    }
    rendered = str(info).lower()
    assert "sqlite" not in rendered and "grant" not in rendered and "tenant" not in rendered


def test_consumer_changes_neither_live_grants_nor_committed_state(tmp_path: Path) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    authority = host.authority.authority_for(SUBJECT, TENANT)
    assert authority is not None
    grants_before = authority.permissions

    run(host)

    after = host.authority.authority_for(SUBJECT, TENANT)
    assert after is not None
    assert after.permissions == grants_before
    try:
        GovernedReadConsumer(host).read(model.MEMBER, target=model.MEMBER)
    except RouteUnavailable:
        pass
    else:
        raise AssertionError("a route with no declared path must be refused")
    assert observe(host.database)["lib_books"] == 3
