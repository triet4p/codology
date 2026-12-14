"""Unmodified baseline consumer reads on migrated queue databases.

Each domain/layout cell builds a baseline database, migrates one staged
copy forward, then provisions the breaking member table and the additive
canary note as read-lane fixtures. The shared baseline consumer (one
generic page shape, no domain branch) runs against the exact baseline pin
on the migrated schema, the additive pin, and the breaking pin. Expected
orders below are pinned literals; a raw-SQL recomputation over the staged
file is the independent oracle. Refusal cases prove provider and exact
reader calls stay at zero and the observed state does not move.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology import DefinitionKey
from codology.errors import CodologyError
from codology.host.read.function_call import FunctionCallDenied
from codology.read.typed_object import KeyEntry
from examples.domain_read.consumer import QueueConsumer
from examples.domain_read.fixture import QueueFixture
from examples.domain_read.manifest import load_manifest
from examples.domain_read.request import queue_request
from examples.governed_read import model as governed_model
from examples.governed_read import wiring as governed_wiring
from examples.governed_read.consumer import GovernedReadConsumer, RouteUnavailable
from examples.governed_read.mapping import TENANT as GOVERNED_TENANT
from examples.inbox_contract import baseline, extended
from examples.inbox_contract import contract as descriptor
from examples.inbox_contract.breaking_member import (
    provision_breaking_member,
    seed_additive_canary,
)
from examples.inbox_contract.migration import (
    TO_VERSION,
    assess,
    build_baseline_database,
    stage_copy,
)
from examples.inbox_contract.observer import observe
from examples.inbox_contract.read_fixture import ContractFixture, build_read_fixture

DOMAINS = ("procurement_finance", "library")
LAYOUTS = ("standard", "field_remap")

_Cases: list[dict[str, object]] = []

# Pinned expected pending orders: (key, identity, version) per contract pin.
EXPECTED: dict[str, dict[str, tuple[tuple[str, str, str], ...]]] = {
    "procurement_finance": {
        "baseline": (
            ("PO-1", "procurement_fixture.purchase_order", "1.0.0"),
            ("EX-1", "finance_fixture.expense_request", "1.0.0"),
            ("PO-2", "procurement_fixture.purchase_order", "1.0.0"),
        ),
        "additive": (
            ("PO-1", "procurement_fixture.purchase_order", "1.1.0"),
            ("EX-1", "finance_fixture.expense_request", "1.0.0"),
            ("PO-2", "procurement_fixture.purchase_order", "1.1.0"),
        ),
        "breaking": (
            ("PO-1", "procurement_fixture.purchase_order", "1.1.0"),
            ("SI-1", "finance_fixture.supplier_invoice", "1.0.0"),
            ("EX-1", "finance_fixture.expense_request", "1.0.0"),
            ("PO-2", "procurement_fixture.purchase_order", "1.1.0"),
            ("SI-2", "finance_fixture.supplier_invoice", "1.0.0"),
        ),
    },
    "library": {
        "baseline": (
            ("BR-1", "library_fixture.book_reservation", "1.0.0"),
            ("BR-2", "library_fixture.book_reservation", "1.0.0"),
            ("ILL-1", "library_fixture.interlibrary_loan", "1.0.0"),
        ),
        "additive": (
            ("BR-1", "library_fixture.book_reservation", "1.1.0"),
            ("BR-2", "library_fixture.book_reservation", "1.1.0"),
            ("ILL-1", "library_fixture.interlibrary_loan", "1.0.0"),
        ),
        "breaking": (
            ("BR-1", "library_fixture.book_reservation", "1.1.0"),
            ("BA-1", "library_fixture.book_acquisition_request", "1.0.0"),
            ("BR-2", "library_fixture.book_reservation", "1.1.0"),
            ("ILL-1", "library_fixture.interlibrary_loan", "1.0.0"),
            ("BA-2", "library_fixture.book_acquisition_request", "1.0.0"),
        ),
    },
}

RETIRE_KEY: dict[str, tuple[DefinitionKey, str]] = {
    "procurement_finance": (baseline.PO, "PO-2"),
    "library": (baseline.ILL, "ILL-1"),
}

CANARY: dict[str, tuple[str, str, DefinitionKey, str]] = {
    "procurement_finance": ("PO-1", "canary-review-note", extended.PO, "PO-2"),
    "library": ("BR-1", "canary-hold-note", extended.BR, "BR-2"),
}

PENDING_AT: dict[str, dict[str, str]] = {
    "procurement_finance": {
        "PO-1": "2026-01-01T09:00:00Z",
        "EX-1": "2026-01-01T09:05:00Z",
        "PO-2": "2026-01-01T09:05:00Z",
        "SI-1": "2026-01-01T09:02:00Z",
        "SI-2": "2026-01-01T09:07:00Z",
    },
    "library": {
        "BR-1": "2026-01-01T09:00:00Z",
        "BR-2": "2026-01-01T09:05:00Z",
        "ILL-1": "2026-01-01T09:05:00Z",
        "BA-1": "2026-01-01T09:02:00Z",
        "BA-2": "2026-01-01T09:07:00Z",
    },
}


@pytest.fixture(autouse=True, scope="session")
def _write_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_INBOX_READ_REPORT")
    if report_path:
        payload = {"mapping_revision": TO_VERSION, "cases": _Cases}
        Path(report_path).write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


@pytest.fixture
def tmp_path(request: pytest.FixtureRequest) -> Iterator[Path]:
    root = Path(".tmp") / "inbox-contract-read" / f"{request.node.name}-{uuid4().hex[:8]}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _record(case: str, domain: str, layout: str, **extra: object) -> None:
    _Cases.append({"case": case, "domain": domain, "layout": layout, **extra})


def _migrated(
    root: Path, domain: str, layout: str, *, provision: bool = True
) -> tuple[Path, dict[str, object]]:
    cell = root / f"{domain}-{layout}"
    source = build_baseline_database(cell / "source.sqlite3", domain, layout)
    staged = stage_copy(source, cell / "staged.sqlite3")
    report = assess(
        domain,
        layout,
        source=source,
        staged=staged,
        rollback_point=cell / "rollback.sqlite3",
        scratch_root=cell / "scratch",
    )
    assert report["ready"] is True, report
    if provision:
        provision_breaking_member(staged, domain, layout)
        seed_additive_canary(staged, domain, layout)
    return staged, report


def _raw_pending_order(
    database: Path, domain: str, layout: str, members: Sequence[DefinitionKey]
) -> list[tuple[str, str]]:
    """Recompute the authorized pending order straight from the file."""
    spec = load_manifest().domain(domain)
    raw: list[tuple[str, str, str]] = []
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA query_only = ON")
        for member in members:
            binding = descriptor.BINDINGS["extended"][domain][layout][member.identity]
            rows = connection.execute(
                f'SELECT "{binding["key"]}", "{binding["status"]}", '
                f'"{binding["submitted_at"]}" FROM "{binding["table"]}" '
                f'WHERE "{binding["tenant"]}" = ? AND "{binding["scope"]}" = ?',
                (spec.tenant, spec.scope),
            ).fetchall()
            for key, status, submitted in rows:
                if status == "PENDING_REVIEW":
                    raw.append((str(submitted), member.identity, str(key)))
    raw.sort()
    return [(identity, key) for _at, identity, key in raw]


def _collect(fixture: ContractFixture, *, limit: int = 2) -> list[tuple[str, str, str]]:
    seen: list[tuple[str, str, str]] = []
    cursor: str | None = None
    for _ in range(10):
        page = fixture.read(queue_request(cursor, limit=limit))
        for row in page.rows:
            seen.append((row.key, row.definition.identity, row.definition.version))
        cursor = page.next_cursor
        if cursor is None:
            return seen
    raise AssertionError("pagination did not terminate")


def _refusal(fixture: ContractFixture, call: Callable[[], object]) -> tuple[str, int, int]:
    provider_before, exact_before = fixture.provider_calls, fixture.exact_calls
    with pytest.raises((CodologyError, FunctionCallDenied)) as caught:
        call()
    delta = (fixture.provider_calls - provider_before, fixture.exact_calls - exact_before)
    code = getattr(caught.value, "code", type(caught.value).__name__)
    return str(code), delta[0], delta[1]


def _consumer(fixture: ContractFixture) -> QueueConsumer:
    return QueueConsumer(cast(QueueFixture, cast(object, fixture)))


def _check_values(
    fixture: ContractFixture, domain: str, expected: tuple[tuple[str, str, str], ...]
) -> None:
    page = fixture.read(queue_request(limit=10))
    assert [(r.key, r.definition.identity, r.definition.version) for r in page.rows] == list(
        expected
    )
    for row in page.rows:
        assert set(row.values) == {"status", "submitted_at"}
        assert row.values["status"] == "PENDING_REVIEW"
        instant = cast(datetime, row.values["submitted_at"])
        assert instant.tzinfo is not None and instant.utcoffset() == UTC.utcoffset(None)
        assert instant.strftime("%Y-%m-%dT%H:%M:%SZ") == PENDING_AT[domain][row.key]
    assert page.count == len(expected)
    assert page.next_cursor is None


@pytest.mark.parametrize(("domain", "layout"), [(d, x) for d in DOMAINS for x in LAYOUTS])
def test_b1_consumer_unmodified_on_migrated_schema(
    tmp_path: Path, domain: str, layout: str
) -> None:
    """B1 consumer journey is byte-identical on baseline and additive pins."""
    database, assess_report = _migrated(tmp_path, domain, layout)
    baseline_expected = EXPECTED[domain]["baseline"]
    oracle = _raw_pending_order(
        database,
        domain,
        layout,
        (baseline.PO, baseline.EX)
        if domain == "procurement_finance"
        else (baseline.BR, baseline.ILL),
    )
    assert oracle == [(identity, key) for key, identity, _v in baseline_expected]

    for contract in ("baseline", "additive"):
        fixture = build_read_fixture(
            domain, layout, contract, tmp_path / f"fx-{contract}", database
        )
        try:
            expected = EXPECTED[domain][contract]
            report = _consumer(fixture).run(queue_request())
            assert report.direct.keys == tuple(key for key, _i, _v in expected[:2])
            assert report.direct.definitions == tuple((i, v) for _k, i, v in expected[:2])
            assert report.direct.count == len(expected)
            assert report.direct.has_cursor is True
            assert report.function.keys == report.direct.keys
            assert report.function.definitions == report.direct.definitions
            assert report.function.values == report.direct.values
            assert report.function.count == report.direct.count
            assert [ref.key for ref in report.refs] == list(report.direct.keys)
            assert [(r.definition.identity, r.definition.version) for r in report.refs] == list(
                report.direct.definitions
            )
            _check_values(fixture, domain, expected)
            first = fixture.read(queue_request())
            second = fixture.read(queue_request(first.next_cursor))
            assert [(r.key, r.definition.identity) for r in second.rows] == [
                (expected[2][0], expected[2][1])
            ]
            assert second.count == len(expected)
            assert second.next_cursor is None
            _record(
                f"b1_consumer.{contract}",
                domain,
                layout,
                expected_keys=[key for key, _i, _v in expected],
                observed_keys=list(report.direct.keys),
                count=report.direct.count,
                verdict="PASS",
                assess_ready=assess_report["ready"],
            )
        finally:
            fixture.close()

    # The additive field is observable only through an explicit extended
    # exact read on the additive pin, never through the baseline shape.
    canary_key, canary_note, anchor, other_key = CANARY[domain]
    additive = build_read_fixture(domain, layout, "additive", tmp_path / "fx-canary", database)
    try:
        binding = descriptor.BINDINGS["extended"][domain][layout][anchor.identity]
        extra = cast(dict[str, str], binding["extra"])
        note_column = next(iter(extra.values()))
        fields = (
            cast(str, binding["status"]),
            cast(str, binding["submitted_at"]),
            note_column,
        )
        spec = load_manifest().domain(domain)
        row = additive.read_exact(
            anchor, canary_key, tenant=spec.tenant, scope=spec.scope, fields=fields
        )
        assert row is not None
        assert row.values[note_column] == canary_note
        other = additive.read_exact(
            anchor, other_key, tenant=spec.tenant, scope=spec.scope, fields=fields
        )
        assert other is not None and other.values[note_column] is None
        _record(
            f"additive_canary.{layout}",
            domain,
            layout,
            canary_key=canary_key,
            observed_note=row.values[note_column],
            verdict="PASS",
        )
    finally:
        additive.close()


@pytest.mark.parametrize(("domain", "layout"), [(d, x) for d in DOMAINS for x in LAYOUTS])
def test_breaking_membership_requires_member_grant(
    tmp_path: Path, domain: str, layout: str
) -> None:
    """The new member is visible only under the breaking pin with its grant."""
    database, _report = _migrated(tmp_path, domain, layout)
    expected = EXPECTED[domain]["breaking"]
    breaking = build_read_fixture(domain, layout, "breaking", tmp_path / "fx-breaking", database)
    try:
        report = _consumer(breaking).run(queue_request())
        assert report.direct.keys == tuple(key for key, _i, _v in expected[:2])
        assert report.direct.count == len(expected)
        assert _collect(breaking) == list(expected)
        _check_values(breaking, domain, expected)
        assert [ref.key for ref in report.refs] == list(report.direct.keys)
        # Live lineage: removing the new member's grant refuses the whole
        # operation, Function included, before any provider fetch.
        new_member = breaking.member_keys[-1]
        principal = breaking.principal()
        page = breaking.read(queue_request())
        breaking.revoke_permission("query", new_member, "read")
        code, provider_delta, exact_delta = _refusal(
            breaking, lambda: breaking.read(queue_request())
        )
        assert provider_delta == 0 and exact_delta == 0
        function_code, function_provider, function_exact = _refusal(
            breaking, lambda: breaking.invoke("", principal=principal)
        )
        assert function_provider == 0 and function_exact == 0
        held_cursor = page.next_cursor
        assert held_cursor is not None
        cursor_code, cursor_provider, _ce = _refusal(
            breaking, lambda: breaking.read(queue_request(held_cursor))
        )
        assert cursor_provider == 0
        _record(
            "breaking_grant_revoked",
            domain,
            layout,
            expected_keys=[key for key, _i, _v in expected],
            direct_refusal=code,
            function_refusal=function_code,
            cursor_refusal=cursor_code,
            provider_delta=provider_delta,
            verdict="PASS",
        )
    finally:
        breaking.close()

    denied = build_read_fixture(
        domain,
        layout,
        "breaking",
        tmp_path / "fx-breaking-denied",
        database,
        grant_new_member=False,
    )
    try:
        before = observe(database, domain, layout).digest
        code, provider_delta, exact_delta = _refusal(denied, lambda: denied.read(queue_request()))
        assert provider_delta == 0 and exact_delta == 0
        assert observe(database, domain, layout).digest == before
        baseline_view = build_read_fixture(
            domain, layout, "baseline", tmp_path / "fx-baseline-same-db", database
        )
        try:
            assert _collect(baseline_view) == list(EXPECTED[domain]["baseline"])
            assert baseline_view.read(queue_request()).count == len(EXPECTED[domain]["baseline"])
        finally:
            baseline_view.close()
        _record(
            "breaking_without_member_grant",
            domain,
            layout,
            refusal=code,
            provider_delta=provider_delta,
            state_unchanged=True,
            verdict="PASS",
        )
    finally:
        denied.close()


@pytest.mark.parametrize(("domain", "layout"), [(d, x) for d in DOMAINS for x in LAYOUTS])
def test_b1_cursor_and_ref_refused_on_b2_only_contracts(
    tmp_path: Path, domain: str, layout: str
) -> None:
    """B1-issued cursor/ref never impersonate the additive or breaking pin."""
    database, _report = _migrated(tmp_path, domain, layout)
    base = build_read_fixture(domain, layout, "baseline", tmp_path / "fx-base", database)
    try:
        first = base.read(queue_request())
        cursor = first.next_cursor
        assert cursor is not None
        issued = base.materialize(queue_request()).objects[0]
        anchor10 = issued.definition
        assert (anchor10.identity, anchor10.version)[1] == "1.0.0"
        second = base.read(queue_request(cursor))
        assert [row.key for row in second.rows] == [EXPECTED[domain]["baseline"][2][0]]
        others = {
            contract: build_read_fixture(
                domain, layout, contract, tmp_path / f"fx-{contract}", database
            )
            for contract in ("additive", "breaking")
        }
        try:
            state_before = observe(database, domain, layout).digest
            results: dict[str, dict[str, object]] = {}
            for contract, other in others.items():
                anchor_new = next(
                    member for member in other.member_keys if member.identity == anchor10.identity
                )
                cursor_code, cursor_p, cursor_e = _refusal(
                    other, lambda bound=other: bound.read(queue_request(cursor))
                )
                ref_code, ref_p, ref_e = _refusal(
                    other,
                    lambda bound=other, expected=anchor_new: bound.resolve(issued.ref, expected),
                )
                assert cursor_p == cursor_e == ref_p == ref_e == 0
                fresh = other.read(queue_request())
                assert fresh.count == len(EXPECTED[domain][contract])
                results[contract] = {
                    "cursor": cursor_code,
                    "ref": ref_code,
                    "fresh_count": fresh.count,
                }
            assert observe(database, domain, layout).digest == state_before
        finally:
            for other in others.values():
                other.close()
        _record(
            "b1_inputs_on_b2_only",
            domain,
            layout,
            results=results,
            state_unchanged=True,
            verdict="PASS",
        )
    finally:
        base.close()


@pytest.mark.parametrize(("domain", "layout"), [(d, x) for d in DOMAINS for x in LAYOUTS])
def test_retirement_mid_pagination_and_function_revoke(
    tmp_path: Path, domain: str, layout: str
) -> None:
    """Retiring the next pending row empties its page slot, cursor intact."""
    database, _report = _migrated(tmp_path, domain, layout)
    fixture = build_read_fixture(domain, layout, "baseline", tmp_path / "fx-retire", database)
    try:
        spec = load_manifest().domain(domain)
        first = fixture.read(queue_request())
        cursor = first.next_cursor
        assert cursor is not None and first.count == 3
        full = fixture.materialize(queue_request(limit=3))
        issued = {item.ref.key: item for item in full.objects}  # type: ignore[attr-defined]
        retire_definition, retire_key = RETIRE_KEY[domain]
        fixture.retire_member(retire_definition, retire_key, spec.tenant)
        continuation = fixture.read(queue_request(cursor))
        assert continuation.rows == ()
        assert continuation.count == 2
        assert continuation.next_cursor is None
        fresh = fixture.read(queue_request())
        assert [row.key for row in fresh.rows] == [
            EXPECTED[domain]["baseline"][0][0],
            EXPECTED[domain]["baseline"][1][0],
        ]
        assert fresh.count == 2
        retired_item = issued[retire_key]
        _code, provider_delta, exact_delta = _refusal(
            fixture, lambda: fixture.resolve(retired_item.ref, retired_item.definition)
        )
        assert provider_delta == 0
        active_key = EXPECTED[domain]["baseline"][0][0]
        active_item = issued[active_key]
        resolved = fixture.resolve(active_item.ref, active_item.definition)
        assert resolved.key == active_key
        principal = fixture.principal()
        fixture.revoke_permission("function", fixture.function, "invoke")
        fn_code, fn_provider, _fe = _refusal(
            fixture, lambda: fixture.invoke("", principal=principal)
        )
        assert fn_provider == 0
        assert [row.key for row in fixture.read(queue_request()).rows] == [
            EXPECTED[domain]["baseline"][0][0],
            EXPECTED[domain]["baseline"][1][0],
        ]
        _record(
            "retirement_mid_pagination",
            domain,
            layout,
            retired_key=retire_key,
            continuation_count=continuation.count,
            fresh_count=fresh.count,
            function_refusal=fn_code,
            retired_ref_exact_delta=exact_delta,
            verdict="PASS",
        )
    finally:
        fixture.close()


@pytest.mark.parametrize(("domain", "layout"), [(d, x) for d in DOMAINS for x in LAYOUTS])
def test_b1_cursor_continues_after_breaking_provision(
    tmp_path: Path, domain: str, layout: str
) -> None:
    """Adding the breaking table does not move the baseline mapping."""
    database, _report = _migrated(tmp_path, domain, layout, provision=False)
    before = build_read_fixture(domain, layout, "baseline", tmp_path / "fx-before", database)
    try:
        first = before.read(queue_request())
        cursor = first.next_cursor
        assert cursor is not None and first.count == 3
    finally:
        before.close()
    provision = provision_breaking_member(database, domain, layout)
    after = build_read_fixture(domain, layout, "baseline", tmp_path / "fx-after", database)
    try:
        second = after.read(queue_request(cursor))
        assert [row.key for row in second.rows] == [EXPECTED[domain]["baseline"][2][0]]
        assert second.count == 3 and second.next_cursor is None
        assert _collect(after) == list(EXPECTED[domain]["baseline"])
        _record(
            "cursor_across_breaking_provision",
            domain,
            layout,
            provisioned_table=provision["table"],
            mapping_revision=provision["mapping_revision"],
            verdict="PASS",
        )
    finally:
        after.close()


@pytest.mark.parametrize(("domain", "layout"), [(d, x) for d in DOMAINS for x in LAYOUTS])
def test_cursor_issued_before_migration_refused_after(
    tmp_path: Path, domain: str, layout: str
) -> None:
    """A cursor issued under mapping v1 does not continue after migration."""
    cell = tmp_path / f"v1v2-{domain}-{layout}"
    source = build_baseline_database(cell / "source.sqlite3", domain, layout)
    v1_database = stage_copy(source, cell / "v1.sqlite3")
    v1_fixture = build_read_fixture(domain, layout, "baseline", cell / "fx-v1", v1_database)
    try:
        first = v1_fixture.read(queue_request())
        v1_cursor = first.next_cursor
        assert v1_cursor is not None and first.count == 3
        assert [row.key for row in first.rows] == [
            EXPECTED[domain]["baseline"][0][0],
            EXPECTED[domain]["baseline"][1][0],
        ]
    finally:
        v1_fixture.close()
    staged = stage_copy(source, cell / "staged.sqlite3")
    report = assess(
        domain,
        layout,
        source=source,
        staged=staged,
        rollback_point=cell / "rollback.sqlite3",
        scratch_root=cell / "scratch",
    )
    assert report["ready"] is True, report
    assert report["mapping_revision"] == {"from": "inbox-mapping-v1", "to": TO_VERSION}

    # Control: the same cursor still continues on a rebuilt fixture over
    # the same v1 database, so the refusal below is the migration era
    # change, not a rebuild.
    control = build_read_fixture(domain, layout, "baseline", cell / "fx-v1-control", v1_database)
    try:
        continued = control.read(queue_request(v1_cursor))
        assert [row.key for row in continued.rows] == [EXPECTED[domain]["baseline"][2][0]]
    finally:
        control.close()

    migrated = build_read_fixture(domain, layout, "baseline", cell / "fx-v2", staged)
    try:
        state_before = observe(staged, domain, layout).digest
        code, provider_delta, exact_delta = _refusal(
            migrated, lambda bound=migrated: bound.read(queue_request(v1_cursor))
        )
        assert code == "UNAVAILABLE"
        assert provider_delta == 0 and exact_delta == 0
        assert observe(staged, domain, layout).digest == state_before
        fresh_first = migrated.read(queue_request())
        assert [row.key for row in fresh_first.rows] == [
            EXPECTED[domain]["baseline"][0][0],
            EXPECTED[domain]["baseline"][1][0],
        ]
        assert fresh_first.count == 3 and fresh_first.next_cursor is not None
        fresh_second = migrated.read(queue_request(fresh_first.next_cursor))
        assert [row.key for row in fresh_second.rows] == [EXPECTED[domain]["baseline"][2][0]]
        assert fresh_second.next_cursor is None
        _record(
            "cursor_v1_after_migration_refused",
            domain,
            layout,
            refusal=code,
            provider_delta=provider_delta,
            exact_delta=exact_delta,
            control_same_v1_continued=True,
            state_unchanged=True,
            verdict="PASS",
        )
    finally:
        migrated.close()


def test_governed_link_route_resolve_and_retirement(tmp_path: Path) -> None:
    """Explicit Library Link route, concrete resolve, retirement active-set."""
    host = governed_wiring.build(tmp_path / "governed", governed_model.LIBRARY)
    consumer = GovernedReadConsumer(host)

    def oracle() -> list[str]:
        """Books reachable through non-retired loans, in route order."""
        with closing(sqlite3.connect(host.database)) as connection:
            rows = connection.execute(
                "SELECT DISTINCT b.id FROM lib_loans l "
                "JOIN lib_books b ON b.tenant = l.tenant AND b.id = l.book_id "
                "LEFT JOIN codology_host_key_registry r "
                "ON r.definition_identity = ? AND r.tenant = l.tenant "
                "AND r.canonical_key = l.id AND r.state != 'active' "
                "WHERE l.tenant = ? AND l.status = 'LENT' AND r.canonical_key IS NULL "
                "ORDER BY b.rank, b.id",
                (governed_model.LOAN.identity, GOVERNED_TENANT),
            ).fetchall()
        return [str(row[0]) for row in rows]

    expected_before = oracle()
    assert expected_before == ["B-2", "B-1"]
    page = consumer.read(governed_model.MEMBER, links=governed_model.LIBRARY.links, count=True)
    assert [row.key for row in page.rows] == expected_before
    assert page.count == 2
    first = page.rows[0]
    resolved_before = consumer.resolve(governed_model.BOOK, first.handle)
    assert (resolved_before.key, dict(resolved_before.fields)) == (
        "B-2",
        {"label": "manual", "rank": 1},
    )

    # Retire the sole loan reaching B-2; the route must drop exactly B-2.
    host.lifecycle_registry.retire(KeyEntry(governed_model.LOAN, GOVERNED_TENANT, "L-3"), 1)
    expected_after = oracle()
    assert expected_after == ["B-1"]
    after = consumer.read(governed_model.MEMBER, links=governed_model.LIBRARY.links, count=True)
    assert [row.key for row in after.rows] == expected_after
    assert after.count == 1
    with pytest.raises(RouteUnavailable):
        consumer.resolve(governed_model.BOOK, first.handle)
    remaining = consumer.resolve(governed_model.BOOK, after.rows[0].handle)
    assert (remaining.key, dict(remaining.fields)) == ("B-1", {"label": "atlas", "rank": 2})
    _record(
        "governed_link_route_retirement",
        "library",
        "primary",
        expected_before=expected_before,
        expected_after=expected_after,
        retired_loan="L-3",
        verdict="PASS",
    )


__all__: list[str] = []
