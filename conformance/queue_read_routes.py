"""Continuation, read-only Function and layout-consistency matrix cases."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from typing import cast

from codology.errors import ErrorCode, ErrorPhase
from codology.host.read.function_call import call_function
from codology.host.read.function_set_read import FunctionPageContract
from codology.read.set_read_compare import ExactStringComparator, UtcInstantComparator
from codology.read.set_read_contract import SetFieldBinding, SetReadDeployment
from conformance.queue_read_cases import author_snapshot, global_inbox, pin_inspect_evolution
from conformance.queue_read_evidence import (
    DOMAINS,
    capture_refusal,
    oracle_from_state,
    oracle_page,
    snapshot_state,
)
from conformance.queue_read_support import (
    EmptyCatalog,
    Entry,
    FailingProvider,
    check,
    delete_row,
    grant_lab_permission,
    insert_row,
    member_keys,
    restore_revision,
    revoke_lab_permission,
    sql_name,
    tokens,
    trace,
    typed_values,
)
from examples.domain_read.consumer import QueueConsumer
from examples.domain_read.request import PENDING, queue_request


def _no_fetch(fixture: Entry, before: Mapping[str, object]) -> None:
    after = trace(fixture.fixture)
    check(
        after["provider_calls"] == before["provider_calls"],
        f"a refusal reached the business provider: before={before} after={after}",
    )


def continuation_live(entry: Entry) -> tuple[object, object, str]:
    """Check opaque cursor integrity, live authority and keyset continuation."""
    fixture, spec = entry.fixture, entry.spec
    layout = fixture.layout
    first = fixture.read(queue_request())
    cursor = first.next_cursor
    check(cursor is not None, "the first page did not issue a cursor")
    assert cursor is not None
    forbidden = tokens(spec, layout)
    refusals: dict[str, object] = {}
    for label, index in (
        ("tampered_tail", min(10, len(cursor) - 2)),
        ("tampered_middle", len(cursor) // 2),
    ):
        token = cursor[:index] + ("A" if cursor[index] != "A" else "B") + cursor[index + 1 :]
        before = trace(fixture)
        refusal = capture_refusal(lambda token=token: fixture.read(queue_request(token)), forbidden)
        check(refusal.code == ErrorCode.UNAVAILABLE.value, "a tampered cursor did not fail closed")
        _no_fetch(entry, before)
        refusals[label] = refusal.to_dict()
    before = trace(fixture)
    reused = capture_refusal(lambda: fixture.read(queue_request(cursor, limit=1)), forbidden)
    check(reused.code == ErrorCode.UNAVAILABLE.value, "a cursor was reusable with another limit")
    _no_fetch(entry, before)
    refusals["reused_with_other_request"] = reused.to_dict()
    function_cursor = fixture.invoke().value.next_cursor
    check(
        function_cursor is not None and function_cursor != cursor,
        "Function and query cursors are not distinct",
    )
    before = trace(fixture)
    refusals["function_cursor_on_query"] = capture_refusal(
        lambda: fixture.read(queue_request(function_cursor)), forbidden
    ).to_dict()
    _no_fetch(entry, before)
    before = trace(fixture)
    refusals["query_cursor_on_function"] = capture_refusal(
        lambda: fixture.invoke(cursor), forbidden
    ).to_dict()
    _no_fetch(entry, before)
    drifted = fixture.deployment.members[0]
    changed = replace(
        drifted,
        fields={
            "status": SetFieldBinding("drifted_status", str, None, ExactStringComparator()),
            "submitted_at": SetFieldBinding(
                "drifted_instant", datetime, "utc", UtcInstantComparator()
            ),
        },
    )
    deployment = SetReadDeployment(
        fixture.deployment.contract, (changed, *fixture.deployment.members[1:])
    )
    before = trace(fixture)
    drift = capture_refusal(
        lambda: fixture.query_for(deployment=deployment).query(queue_request(cursor)), forbidden
    )
    check(drift.code == ErrorCode.UNSUPPORTED.value, "mapping drift was not refused as unsupported")
    _no_fetch(entry, before)
    refusals["mapping_drift"] = drift.to_dict()
    before = trace(fixture)
    missing = capture_refusal(
        lambda: fixture.query_for(catalog=EmptyCatalog()).query(queue_request(cursor)), forbidden
    )
    check(
        missing.code == ErrorCode.UNAVAILABLE.value, "a missing pin was not refused as unavailable"
    )
    _no_fetch(entry, before)
    refusals["missing_pin"] = missing.to_dict()
    target_member = cast(list[Mapping[str, object]], spec["members"])[0]
    target = cast(str, target_member["identity"])
    revoke_lab_permission(fixture, spec, entry.roles, "cursor", target, "cursor")
    before = trace(fixture)
    live = capture_refusal(lambda: fixture.read(queue_request(cursor)), forbidden)
    check(
        live.code == ErrorCode.DENIED.value and live.phase == ErrorPhase.PREFLIGHT.value,
        "revoked cursor permission was not refused live",
    )
    _no_fetch(entry, before)
    grant_lab_permission(fixture, spec, entry.roles, "cursor", target, "cursor")
    refusals["revoked_cursor_grant"] = live.to_dict()
    prefix = "PO" if fixture.spec.name == "procurement_finance" else "BR"
    added = (f"{prefix}-BEFORE", f"{prefix}-AFTER")
    check(bool(first.rows), "the first page had no position")
    last = first.rows[-1]
    position = (
        cast(datetime, last.values["submitted_at"]).strftime("%Y-%m-%dT%H:%M:%SZ"),
        last.definition.identity,
        last.definition.version,
        last.key,
    )
    try:
        insert_row(fixture, spec, layout, added[0], PENDING, "2026-01-01T08:30:00Z")
        insert_row(fixture, spec, layout, added[1], PENDING, "2026-01-01T09:07:00Z")
        live_state = snapshot_state(fixture.database, entry.document, fixture.spec.name, layout)
        expected = oracle_from_state(
            live_state,
            entry.document,
            fixture.spec.name,
            layout,
            PENDING,
            2,
            after=position,
        )
        page = fixture.read(queue_request(cursor))
        observed_keys = tuple(row.key for row in page.rows)
        check(
            observed_keys == expected["keys"],
            f"live-page continuation differs: expected {expected['keys']} observed {observed_keys}",
        )
        check(page.count == expected["count"], "live count was not recomputed")
        check(added[0] not in observed_keys, "an insert before the cursor position was not skipped")
        check(added[1] in observed_keys, "an insert after the cursor position was not visible")
    finally:
        for key in added:
            delete_row(fixture, spec, layout, key)
    check(
        snapshot_state(fixture.database, entry.document, fixture.spec.name, layout).signature
        == entry.state.signature,
        "live-data case did not restore its scratch rows",
    )
    expected_result = {
        "refusals": (
            "tampered_tail",
            "tampered_middle",
            "reused",
            "cross_route",
            "mapping_drift",
            "missing_pin",
            "revoked_grant",
        ),
        "live_keys": expected["keys"],
        "live_count": expected["count"],
    }
    observed_result = {
        "refusals": refusals,
        "live_keys": observed_keys,
        "live_count": page.count,
        "state_restored": True,
    }
    return (
        expected_result,
        observed_result,
        "cursor integrity, live grant, drift and live data vectors observed",
    )


def function_and_ref(entry: Entry) -> tuple[object, object, str]:
    """Check one logical page, distinct tokens, concrete refs and refusals."""
    fixture, spec = entry.fixture, entry.spec
    consumer = QueueConsumer(fixture)
    expected = oracle_page(spec, PENDING, 2)
    report = consumer.run(queue_request())
    check(report.direct.keys == expected["keys"], "the shared consumer disagrees with the oracle")
    check(
        report.direct.count == expected["count"],
        "the shared consumer count disagrees with the oracle",
    )
    check(
        report.direct == report.function,
        "direct query and Function produced different logical pages",
    )
    check(
        all(typed_values(value) for value in report.direct.values),
        "a Function page changed a projected type",
    )
    check(len(report.refs) == len(report.direct.keys), "not every concrete row produced a ref")
    for resolved, values, key in zip(
        report.refs, report.direct.values, report.direct.keys, strict=True
    ):
        check(
            resolved.key == key and resolved.values == values, "a ref does not name its source row"
        )
    direct_cursor = fixture.read(queue_request()).next_cursor
    function_cursor = fixture.invoke().value.next_cursor
    check(
        direct_cursor is not None and function_cursor is not None,
        "a route did not issue a continuation",
    )
    assert direct_cursor is not None and function_cursor is not None
    check(
        consumer.query(queue_request(direct_cursor)) == consumer.function(function_cursor),
        "continuation differs between query and Function",
    )
    forbidden = tokens(spec, fixture.layout)
    refusals: dict[str, object] = {}
    resolved = report.refs[0]
    other = next(key for key in member_keys(spec) if key != resolved.definition)
    refusals["wrong_target"] = capture_refusal(
        lambda: fixture.resolve(resolved.ref, other), forbidden
    ).to_dict()
    refusals["raw_claim"] = capture_refusal(
        lambda: fixture.resolve("raw-claim", resolved.definition), forbidden
    ).to_dict()
    layout_spec = cast(
        Mapping[str, object], cast(Mapping[str, object], spec["layouts"])[fixture.layout]
    )
    table = cast(
        Mapping[str, object],
        cast(Mapping[str, object], layout_spec["tables"])[resolved.definition.identity],
    )
    with closing(sqlite3.connect(fixture.database)) as connection:
        connection.execute(
            f"UPDATE {sql_name(table['table'])} SET {sql_name(table['revision'])} = "
            f"{sql_name(table['revision'])} + 1 WHERE {sql_name(table['key'])} = ?",
            (resolved.key,),
        )
        connection.commit()
    refusals["stale_ref"] = capture_refusal(
        lambda: fixture.resolve(resolved.ref, resolved.definition), forbidden
    ).to_dict()
    restore_revision(fixture, spec, fixture.layout, resolved.key)
    revoke_lab_permission(fixture, spec, entry.roles, "query", resolved.definition.identity, "read")
    refusals["revoked_ref"] = capture_refusal(
        lambda: fixture.resolve(resolved.ref, resolved.definition), forbidden
    ).to_dict()
    grant_lab_permission(fixture, spec, entry.roles, "query", resolved.definition.identity, "read")
    failing = type(fixture.reads)(
        host=fixture.host,
        function=fixture.function,
        dependency=fixture.composition,
        permission=f"{fixture.function.identity}.invoke",
        function_reference=cast(str, spec["function_pin"]),
        set_reference=cast(str, spec["composition_pin"]),
        catalog=fixture.catalog,
        deployments=fixture.linked,
        deployment=fixture.deployment,
        provider=FailingProvider(fixture),
        page=cast(FunctionPageContract, fixture.function_contract.result),
    )
    refusals["provider_failure"] = capture_refusal(
        lambda: call_function(
            published=fixture.published,
            bound=fixture.bound_function,
            linked=fixture.linked,
            principal=fixture.principal(),
            contract=fixture.function_contract,
            parameters={"cursor": ""},
            set_reads=failing,
        ),
        forbidden,
    ).to_dict()
    check(
        snapshot_state(
            fixture.database, entry.document, fixture.spec.name, fixture.layout
        ).signature
        == entry.state.signature,
        "Function case mutated durable state",
    )
    expected_result = {
        "keys": expected["keys"],
        "count": expected["count"],
        "refusals": ("wrong_target", "raw_claim", "stale_ref", "revoked_ref", "provider_failure"),
    }
    observed_result = {
        "keys": report.direct.keys,
        "count": report.direct.count,
        "direct_equals_function": report.direct == report.function,
        "distinct_tokens": direct_cursor != function_cursor,
        "refusals": refusals,
    }
    return (
        expected_result,
        observed_result,
        "shared consumer, two distinct tokens, concrete refs and five refusals observed",
    )


def two_domain_layout(
    entry: Entry, all_entries: Mapping[tuple[str, str], Entry]
) -> tuple[object, object, str]:
    """Check the same consumer over remapped layouts and another domain."""
    fixture, spec = entry.fixture, entry.spec
    consumer = QueueConsumer(fixture)
    report = consumer.run(queue_request())
    other_layout = "field_remap" if fixture.layout == "standard" else "standard"
    sibling = all_entries[(fixture.spec.name, other_layout)]
    sibling_report = QueueConsumer(sibling.fixture).run(queue_request())
    check(report.direct == sibling_report.direct, "a physical remap changed the logical page")
    check(report.function == sibling_report.function, "a physical remap changed the Function page")
    first_member = cast(list[Mapping[str, object]], spec["members"])[0]
    first = cast(str, first_member["identity"])
    original = cast(
        Mapping[str, object], cast(Mapping[str, object], spec["layouts"])[fixture.layout]
    )
    sibling_layouts = cast(Mapping[str, object], sibling.spec["layouts"])
    changed = cast(Mapping[str, object], sibling_layouts[other_layout])
    original_tables = cast(Mapping[str, object], original["tables"])
    changed_tables = cast(Mapping[str, object], changed["tables"])
    check(original_tables[first] != changed_tables[first], "layouts share physical names")
    other_domain = next(domain for domain in DOMAINS if domain != fixture.spec.name)
    peer = all_entries[(other_domain, fixture.layout)]
    peer_report = QueueConsumer(peer.fixture).run(queue_request())
    check(
        report.direct.count == peer_report.direct.count,
        "independent domains disagree on the filtered count",
    )
    check(
        report.direct.keys != peer_report.direct.keys, "independent domains reused the same key set"
    )
    check(
        all(
            value["status"] == PENDING
            for value in (*report.direct.values, *peer_report.direct.values)
        ),
        "independent domains disagree on queue meaning",
    )
    peer_cursor = peer.fixture.read(queue_request()).next_cursor
    check(peer_cursor is not None, "the other domain issued no cursor")
    assert peer_cursor is not None
    cross = capture_refusal(
        lambda: fixture.read(queue_request(peer_cursor)), tokens(spec, fixture.layout)
    )
    check(
        cross.code == ErrorCode.UNAVAILABLE.value,
        "a cross-domain token did not fail closed",
    )
    check(
        snapshot_state(
            fixture.database, entry.document, fixture.spec.name, fixture.layout
        ).signature
        == entry.state.signature,
        "layout case mutated durable state",
    )
    expected = {
        "domain": fixture.spec.name,
        "layout": fixture.layout,
        "keys": oracle_page(spec, PENDING, 2)["keys"],
        "count": oracle_page(spec, PENDING, 2)["count"],
        "remap_keeps_projection": True,
    }
    observed = {
        "keys": report.direct.keys,
        "count": report.direct.count,
        "query_equals_function": report.direct == report.function,
        "remap_keeps_projection": report.direct == sibling_report.direct,
        "peer_domain_count": peer_report.direct.count,
        "cross_domain_token": cross.to_dict(),
    }
    return (
        expected,
        observed,
        "same consumer, two physical layouts, two domains and cross-domain token refusal observed",
    )


def run_case(
    case: str, entry: Entry, all_entries: Mapping[tuple[str, str], Entry]
) -> tuple[object, object, str]:
    """Dispatch one named case on one built fixture."""
    if case == "author_snapshot":
        return author_snapshot(entry)
    if case == "pin_inspect_evolution":
        return pin_inspect_evolution(entry)
    if case == "global_inbox":
        return global_inbox(entry)
    if case == "continuation_live":
        return continuation_live(entry)
    if case == "function_and_ref":
        return function_and_ref(entry)
    if case == "two_domain_layout":
        return two_domain_layout(entry, all_entries)
    raise ValueError(f"unknown case {case!r}")


__all__ = ["continuation_live", "function_and_ref", "run_case", "two_domain_layout"]
