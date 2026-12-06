"""Two independent domains on one governed consumer path.

Every case uses real host authority, exact read closures, file-backed SQLite
drivers, a shared Python consumer and a separate observation connection. The
fixture manifest is the only oracle; the consumer has no domain branch.
"""

from __future__ import annotations

import shutil
from collections.abc import Generator
from dataclasses import replace
from datetime import datetime
from itertools import product
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology import link, load
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.read.function_call import FunctionCallDenied
from codology.model.linking import InvalidComposition
from codology.model.read_manifest import PinnedReadManifest, pin_read_manifest
from codology.read.query import QueryPage
from codology.read.set_read_compare import (
    ExactStringComparator,
    UtcInstantComparator,
    require_utc_instant,
)
from codology.read.set_read_contract import AdmittedSetRead, SetFieldBinding, SetReadDeployment
from examples.domain_read import declarations
from examples.domain_read.consumer import QueueConsumer
from examples.domain_read.fixture import QueueFixture, queue_fixture
from examples.domain_read.manifest import TableSpec
from examples.domain_read.request import PENDING, queue_request

ROOT = Path(__file__).resolve().parents[1] / ".tmp" / "domain-read"
DOMAIN_LAYOUTS = tuple(product(("procurement_finance", "library"), ("standard", "field_remap")))


@pytest.fixture(params=DOMAIN_LAYOUTS, ids=["-".join(pair) for pair in DOMAIN_LAYOUTS])
def case(request: pytest.FixtureRequest) -> Generator[QueueFixture]:
    domain, layout = cast(tuple[str, str], request.param)
    root = ROOT / uuid4().hex
    try:
        with queue_fixture(domain, layout, root) as built:
            yield built
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _table(fixture: QueueFixture, identity: str) -> TableSpec:
    return fixture.spec.layouts[fixture.layout].tables[identity]


def test_shared_consumer_agrees_on_query_function_and_concrete_refs(
    case: QueueFixture,
) -> None:
    before = case.observe()
    consumer = QueueConsumer(case)
    report = consumer.run(queue_request())
    expected = case.spec.expected

    assert report.direct.keys == expected.first_page
    assert report.direct.count == expected.count
    assert report.direct.has_cursor
    assert report.function == report.direct
    for values, resolved in zip(report.direct.values, report.refs, strict=True):
        assert resolved.values == values
        assert type(values["status"]) is str
        assert require_utc_instant(values["submitted_at"]) == values["submitted_at"]
        assert "note" not in values
        assert resolved.definition in case.member_keys

    direct_cursor = case.read(queue_request()).next_cursor
    function_cursor = case.invoke().value.next_cursor
    assert direct_cursor is not None and function_cursor is not None
    assert direct_cursor != function_cursor
    second = consumer.query(queue_request(direct_cursor))
    assert second.keys == expected.second_page
    assert second.count == expected.count
    assert consumer.function(function_cursor) == second
    assert case.observer.opened == 3
    assert case.observer.closed == ["completed", "completed", "completed"]
    assert case.observe() == before


def test_same_instant_ties_use_exact_type_then_key_order(case: QueueFixture) -> None:
    expected = case.spec.expected
    page = QueueConsumer(case).query(queue_request(status=expected.tie_status))
    assert page.keys == expected.tie_page
    assert page.count == expected.tie_count
    instants = tuple(row["submitted_at"] for row in page.values)
    assert len(set(instants)) == 1
    assert all(require_utc_instant(instant) == instant for instant in instants)
    assert case.spec.shape_rows[0].key not in page.keys
    assert expected.first_page[0] not in page.keys


def test_membership_is_declared_not_inferred_from_shape(case: QueueFixture) -> None:
    published = pin_read_manifest(case.linked, case.composition)
    assert frozenset(entry.key for entry in published.members) == frozenset(case.member_keys)
    twin = declarations.SHAPE_TWINS[case.spec.name]
    assert twin not in case.member_keys
    with pytest.raises(InvalidComposition):
        link(load(*declarations.shape_twin_groups(case.spec.name)))

    seen: set[str] = set()
    for status in (PENDING, case.spec.expected.tie_status):
        seen.update(QueueConsumer(case).query(queue_request(status=status, limit=20)).keys)
    assert case.spec.shape_rows[0].key not in seen
    assert len(seen) == case.spec.expected.count + case.spec.expected.tie_count


@pytest.mark.parametrize(
    ("operation", "action"),
    [
        ("query", "read"),
        ("projection", "status"),
        ("predicate", "status"),
        ("order", "submitted_at"),
        ("count", "count"),
    ],
)
def test_denied_operation_refuses_before_provider_and_handler(
    case: QueueFixture, operation: str, action: str
) -> None:
    principal = case.principal()
    before = case.observe()
    case.revoke(operation, case.member_keys[0].identity, action)

    with pytest.raises(CodologyError) as direct:
        case.read(queue_request())
    assert direct.value.code is ErrorCode.DENIED
    assert direct.value.phase is ErrorPhase.PREFLIGHT

    with pytest.raises(FunctionCallDenied):
        case.invoke(principal=principal)
    assert case.provider_calls == 0
    assert "completed" not in case.observer.closed
    assert case.observe() == before


def test_continuations_refuse_tamper_reuse_and_live_revocation(case: QueueFixture) -> None:
    first = case.read(queue_request())
    cursor = first.next_cursor
    assert cursor is not None
    function_cursor = case.invoke().value.next_cursor
    assert function_cursor is not None
    calls = case.provider_calls

    tampered = cursor[:-1] + ("A" if cursor[-1] != "A" else "B")
    for rejected in (
        lambda: case.read(queue_request(tampered)),
        lambda: case.read(queue_request(cursor, limit=1)),
        lambda: case.read(queue_request(function_cursor)),
        lambda: case.invoke(cursor),
    ):
        with pytest.raises((CodologyError, FunctionCallDenied)):
            rejected()
    assert case.provider_calls == calls

    case.revoke("cursor", case.member_keys[0].identity, "cursor")
    with pytest.raises(CodologyError) as refused:
        case.read(queue_request(cursor))
    assert refused.value.code is ErrorCode.DENIED
    assert refused.value.phase is ErrorPhase.PREFLIGHT
    assert case.provider_calls == calls


def test_mapping_drift_and_missing_pin_refuse_before_provider(case: QueueFixture) -> None:
    before = case.observe()
    drifted = replace(
        case.deployment.members[0],
        fields={
            "status": SetFieldBinding("drifted_status", str, None, ExactStringComparator()),
            "submitted_at": SetFieldBinding(
                "drifted_instant", datetime, "utc", UtcInstantComparator()
            ),
        },
    )
    deployment = SetReadDeployment(
        case.deployment.contract, (drifted, *case.deployment.members[1:])
    )
    with pytest.raises(CodologyError) as drift:
        case.query_for(deployment=deployment).query(queue_request())
    assert drift.value.code is ErrorCode.UNSUPPORTED
    assert drift.value.phase is ErrorPhase.PREFLIGHT

    class EmptyCatalog:
        def find(self, reference: str) -> PinnedReadManifest | None:
            return None

    with pytest.raises(CodologyError) as missing:
        case.query_for(catalog=EmptyCatalog()).query(queue_request())
    assert missing.value.code is ErrorCode.UNAVAILABLE
    assert missing.value.phase is ErrorPhase.PREFLIGHT
    assert case.provider_calls == 0
    assert case.observe() == before


def test_refs_are_concrete_live_and_never_retarget(case: QueueFixture) -> None:
    report = QueueConsumer(case).run(queue_request())
    resolved = report.refs[0]
    other = next(key for key in case.member_keys if key != resolved.definition)
    assert resolved.definition in case.member_keys
    assert resolved.revision == 1
    assert resolved.values == report.direct.values[0]

    with pytest.raises(CodologyError) as wrong_target:
        case.resolve(resolved.ref, other)
    assert wrong_target.value.code is ErrorCode.DENIED
    with pytest.raises(CodologyError):
        case.resolve("raw-claim", resolved.definition)

    table = _table(case, resolved.definition.identity)
    case.bump_revision(table, resolved.key)
    before = case.observe()
    with pytest.raises(CodologyError) as stale:
        case.resolve(resolved.ref, resolved.definition)
    assert stale.value.code is ErrorCode.CONFLICT
    assert stale.value.phase is ErrorPhase.READ

    case.revoke("query", resolved.definition.identity, "read")
    with pytest.raises(CodologyError) as revoked:
        case.resolve(resolved.ref, resolved.definition)
    assert revoked.value.code is ErrorCode.DENIED
    assert case.observe() == before


def test_provider_failure_never_returns_partial_page(case: QueueFixture) -> None:
    first = case.read(queue_request())
    assert first.next_cursor is not None

    class FailingProvider:
        def fetch(self, request: AdmittedSetRead) -> QueryPage[object]:
            case.provider.fetch(request)
            raise CodologyError(ErrorCode.UNAVAILABLE, ErrorPhase.READ)

    before = case.observe()
    with pytest.raises(CodologyError) as failure:
        case.query_for(provider=FailingProvider()).query(queue_request(first.next_cursor))
    assert failure.value.code is ErrorCode.UNAVAILABLE
    assert failure.value.phase is ErrorPhase.READ
    assert case.observe() == before


@pytest.mark.parametrize("domain", ("procurement_finance", "library"))
def test_field_remap_changes_physical_names_not_the_logical_projection(domain: str) -> None:
    roots = (ROOT / uuid4().hex, ROOT / uuid4().hex)
    try:
        with (
            queue_fixture(domain, "standard", roots[0]) as standard,
            queue_fixture(domain, "field_remap", roots[1]) as remapped,
        ):
            first = QueueConsumer(standard).run(queue_request())
            second = QueueConsumer(remapped).run(queue_request())
            assert first.direct == second.direct
            assert first.function == second.function
            assert tuple(item.values for item in first.refs) == tuple(
                item.values for item in second.refs
            )
            identity = standard.member_keys[0].identity
            original = _table(standard, identity)
            changed = _table(remapped, identity)
            assert original.table != changed.table
            assert original.status != changed.status
            assert original.submitted_at != changed.submitted_at
            assert (
                standard.deployment.members[0].revision != remapped.deployment.members[0].revision
            )
    finally:
        for root in roots:
            shutil.rmtree(root, ignore_errors=True)


def test_continuations_and_function_tokens_do_not_cross_domains() -> None:
    roots = (ROOT / uuid4().hex, ROOT / uuid4().hex)
    try:
        with (
            queue_fixture("procurement_finance", "standard", roots[0]) as finance,
            queue_fixture("library", "standard", roots[1]) as library,
        ):
            finance_cursor = finance.read(queue_request()).next_cursor
            library_cursor = library.read(queue_request()).next_cursor
            finance_function = finance.invoke().value.next_cursor
            library_function = library.invoke().value.next_cursor
            assert finance_cursor is not None and library_cursor is not None
            assert finance_function is not None and library_function is not None
            with pytest.raises(CodologyError):
                finance.read(queue_request(library_cursor))
            with pytest.raises(CodologyError):
                library.read(queue_request(finance_cursor))
            with pytest.raises(FunctionCallDenied):
                finance.invoke(library_function)
            with pytest.raises(FunctionCallDenied):
                library.invoke(finance_function)
    finally:
        for root in roots:
            shutil.rmtree(root, ignore_errors=True)
