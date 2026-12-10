"""Compatibility reads on the field-remapped pair after forward migration.

One staged queue file per domain is migrated forward with the host
migration machinery, expanded with the breaking member table and the
additive canary, then read through exact contract pins. The unmodified
baseline consumer walks both pages by cursor, matches the read-only
Function, and resolves concrete refs; baseline-issued cursor/ref inputs
presented to the additive or breaking pin refuse before any provider
work, and a breaking pin without the new member's grant refuses whole.
An independent read-only observer pins canonical and ledger/audit/outbox
rows across every refusal.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology import DefinitionKey
from codology.errors import CodologyError
from codology.host.read.function_call import FunctionCallDenied
from examples.domain_read.consumer import QueueConsumer
from examples.domain_read.fixture import QueueFixture
from examples.domain_read.request import queue_request
from examples.inbox_contract import extended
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

LAYOUT = "field_remap"
DOMAINS = ("procurement_finance", "library")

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

ADDITIVE_ANCHOR: dict[str, DefinitionKey] = {
    "procurement_finance": extended.PO,
    "library": extended.BR,
}

_Cases: list[dict[str, object]] = []


@pytest.fixture(autouse=True, scope="session")
def _write_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_PAIR_READS_REPORT")
    if report_path:
        payload = {
            "mapping_revision": TO_VERSION,
            "scope": {
                "layout": LAYOUT,
                "domains": list(DOMAINS),
                "standard_integrated_circuit": "not_evaluated",
            },
            "cases": _Cases,
        }
        Path(report_path).write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


@pytest.fixture
def tmp_path(request: pytest.FixtureRequest) -> Iterator[Path]:
    root = Path(".tmp") / "pair-compatibility-reads" / f"{request.node.name}-{uuid4().hex[:8]}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _consumer(fixture: ContractFixture) -> QueueConsumer:
    return QueueConsumer(cast(QueueFixture, cast(object, fixture)))


def _walk(
    fixture: ContractFixture, *, limit: int = 2
) -> tuple[list[tuple[str, str, str]], list[int | None]]:
    seen: list[tuple[str, str, str]] = []
    counts: list[int | None] = []
    cursor: str | None = None
    for _ in range(10):
        page = fixture.read(queue_request(cursor, limit=limit))
        seen.extend((row.key, row.definition.identity, row.definition.version) for row in page.rows)
        counts.append(page.count)
        cursor = page.next_cursor
        if cursor is None:
            return seen, counts
    raise AssertionError("pagination did not terminate")


def _refusal(fixture: ContractFixture, call: Callable[[], object]) -> tuple[str, int, int]:
    provider_before, exact_before = fixture.provider_calls, fixture.exact_calls
    with pytest.raises((CodologyError, FunctionCallDenied)) as caught:
        call()
    code = getattr(caught.value, "code", type(caught.value).__name__)
    return (
        str(code),
        fixture.provider_calls - provider_before,
        fixture.exact_calls - exact_before,
    )


def _record(case: str, domain: str, **extra: object) -> None:
    _Cases.append({"case": case, "domain": domain, "layout": LAYOUT, "verdict": "PASS", **extra})


def test_field_pair_reads_traversal_resolve_and_refusals(tmp_path: Path) -> None:
    """Baseline consumer journey and bind-wrong refusals on one migrated file."""
    for domain in DOMAINS:
        cell = tmp_path / domain
        source = build_baseline_database(cell / "source.sqlite3", domain, LAYOUT)
        staged = stage_copy(source, cell / "staged.sqlite3")
        before = observe(staged, domain, LAYOUT)
        report = assess(
            domain,
            LAYOUT,
            source=source,
            staged=staged,
            rollback_point=cell / "rollback.sqlite3",
            scratch_root=cell / "scratch",
        )
        assert report["ready"] is True, report
        assert report["default_after"] == "baseline"
        provision_breaking_member(staged, domain, LAYOUT)
        seed_additive_canary(staged, domain, LAYOUT)
        migrated = observe(staged, domain, LAYOUT)
        assert migrated.canonical == before.canonical
        assert migrated.adjunct_rows == before.adjunct_rows
        assert migrated.marker is not None and migrated.marker[0] == TO_VERSION

        fixtures: list[ContractFixture] = []
        try:
            baseline = build_read_fixture(domain, LAYOUT, "baseline", cell / "fx-baseline", staged)
            additive = build_read_fixture(domain, LAYOUT, "additive", cell / "fx-additive", staged)
            breaking = build_read_fixture(domain, LAYOUT, "breaking", cell / "fx-breaking", staged)
            fixtures.extend((baseline, additive, breaking))

            # Traversal: cursor walk over the unmodified baseline pin sees
            # exactly the baseline set, count stable on every page.
            baseline_expected = EXPECTED[domain]["baseline"]
            seen, counts = _walk(baseline)
            assert seen == list(baseline_expected)
            assert counts == [len(baseline_expected)] * 2

            # Function parity plus explicit exact resolve of every ref on
            # the first page, field by field.
            consumer_report = _consumer(baseline).run(queue_request())
            assert consumer_report.direct.keys == consumer_report.function.keys
            assert consumer_report.direct.definitions == consumer_report.function.definitions
            assert consumer_report.direct.values == consumer_report.function.values
            assert consumer_report.direct.count == consumer_report.function.count
            materialized = baseline.materialize(queue_request())
            assert [item.ref.key for item in materialized.objects] == list(
                consumer_report.direct.keys
            )
            resolved_keys: list[str] = []
            for item in materialized.objects:
                resolved = baseline.resolve(item.ref, item.definition)
                assert resolved.key == item.ref.key
                assert resolved.definition.identity == item.definition.identity
                assert resolved.definition.version == item.definition.version
                fields = dict(resolved.values)
                assert fields["status"] == "PENDING_REVIEW"
                assert set(fields) == {"status", "submitted_at"}
                resolved_keys.append(resolved.key)
            _record(
                "baseline_traversal_function_resolve",
                domain,
                expected_keys=[key for key, _i, _v in baseline_expected],
                walked_keys=[key for key, _i, _v in seen],
                page_counts=counts,
                resolved_keys=resolved_keys,
                function_parity=True,
            )

            # Additive pin: same consumer journey, anchor at the new
            # version, additive field never in the baseline projection.
            additive_expected = EXPECTED[domain]["additive"]
            additive_seen, additive_counts = _walk(additive)
            assert additive_seen == list(additive_expected)
            assert additive_counts == [len(additive_expected)] * 2
            additive_report = _consumer(additive).run(queue_request())
            assert additive_report.direct.keys == additive_report.function.keys
            assert additive_report.direct.count == len(additive_expected)
            for row_page in (baseline.read(queue_request(limit=10)),):
                assert all(set(row.values) == {"status", "submitted_at"} for row in row_page.rows)
            _record(
                "additive_consumer_journey",
                domain,
                expected_keys=[key for key, _i, _v in additive_expected],
                walked_keys=[key for key, _i, _v in additive_seen],
                page_counts=additive_counts,
            )

            # Baseline-issued cursor and ref refuse on both B2-only pins
            # before provider/exact work; fresh reads stay correct after.
            first = baseline.read(queue_request())
            held_cursor = first.next_cursor
            assert held_cursor is not None
            issued = baseline.materialize(queue_request()).objects[0]
            assert issued.definition.version == "1.0.0"
            state_before = observe(staged, domain, LAYOUT).digest
            refusals: dict[str, dict[str, object]] = {}
            for name, other in (("additive", additive), ("breaking", breaking)):
                cursor_code, cursor_p, cursor_e = _refusal(
                    other, lambda bound=other, cursor=held_cursor: bound.read(queue_request(cursor))
                )
                anchor_new = ADDITIVE_ANCHOR[domain]
                ref_code, ref_p, ref_e = _refusal(
                    other,
                    lambda bound=other, expected=anchor_new, ref=issued.ref: bound.resolve(
                        ref, expected
                    ),
                )
                assert (cursor_p, cursor_e, ref_p, ref_e) == (0, 0, 0, 0)
                fresh = other.read(queue_request())
                assert fresh.count == len(EXPECTED[domain][name])
                refusals[name] = {
                    "cursor_code": cursor_code,
                    "ref_code": ref_code,
                    "cursor_provider_delta": cursor_p,
                    "cursor_exact_delta": cursor_e,
                    "ref_provider_delta": ref_p,
                    "ref_exact_delta": ref_e,
                    "fresh_count": fresh.count,
                }
            assert observe(staged, domain, LAYOUT).digest == state_before
            _record("b1_inputs_refused_on_b2_pins", domain, refusals=refusals, state_unchanged=True)

            # Breaking visibility with grant, then refusal without the new
            # member's grant: whole operation, no partial count/page.
            breaking_expected = EXPECTED[domain]["breaking"]
            breaking_seen, breaking_counts = _walk(breaking)
            assert breaking_seen == list(breaking_expected)
            assert breaking_counts == [len(breaking_expected)] * 3
            denied = build_read_fixture(
                domain,
                LAYOUT,
                "breaking",
                cell / "fx-breaking-denied",
                staged,
                grant_new_member=False,
            )
            fixtures.append(denied)
            denied_before = observe(staged, domain, LAYOUT).digest
            denied_code, denied_p, denied_e = _refusal(
                denied, lambda bound=denied: bound.read(queue_request())
            )
            assert (denied_p, denied_e) == (0, 0)
            assert observe(staged, domain, LAYOUT).digest == denied_before
            _record(
                "breaking_walk_and_no_grant_refusal",
                domain,
                walked_keys=[key for key, _i, _v in breaking_seen],
                page_counts=breaking_counts,
                denied_code=denied_code,
                denied_provider_delta=denied_p,
                denied_exact_delta=denied_e,
                state_unchanged=True,
            )

            # Re-walk after every refusal: nothing was rewound or dropped.
            again, again_counts = _walk(baseline)
            assert again == list(baseline_expected)
            assert again_counts == counts
            after = observe(staged, domain, LAYOUT)
            assert after.canonical == before.canonical
            assert after.adjunct_rows == before.adjunct_rows
            assert after.marker is not None and after.marker[0] == TO_VERSION
            assert observe(source, domain, LAYOUT).digest == before.digest
            _record(
                "post_refusal_rewalk_no_rewind",
                domain,
                walked_keys=[key for key, _i, _v in again],
                source_digest_unchanged=True,
            )
        finally:
            for fixture in fixtures:
                fixture.close()


__all__: list[str] = []
