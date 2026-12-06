"""Pinned whole-set query and integrity-scoped continuation.

Every case builds a real host authority snapshot and an exact read closure. The
positive lane runs the real SQLite driver on a file-backed database; refusal
cases use a provider spy to prove the continuation is rejected before business
fetch. Independent variants change grants, policy, members, the Interface,
closure, mapping, capabilities and query shape.
"""

from __future__ import annotations

import base64
import sqlite3
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from json import dumps, loads
from pathlib import Path
from typing import cast

import pytest
from set_read_model import PurchaseOrder, Reviewable, Workflow
from set_read_support import (
    ALL_CAPABILITIES,
    CHANNEL,
    CHILD,
    CONTRACT_KEY,
    EXPENSE_KEY,
    INBOX_KEY,
    MEMBERS,
    PIN_REFERENCE,
    PURCHASE_KEY,
    SCOPE,
    TENANT,
    TEXT_COMPARATOR,
    Fixture,
    SpyProvider,
    build_fixture,
    default_deployment,
    default_fields,
    default_request,
    grant,
    make_binding,
    open_other_tenant,
    open_stranger,
    revoke,
)

from codology.adapters.sqlite.set_read import (
    SetReadTableBinding,
    SQLiteSetReadBinding,
    SQLiteSetReadDriver,
)
from codology.declarations import (
    Composition,
    Field,
    Interface,
    Module,
    ObjectType,
)
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.read.authority import HostReadAuthority, HostReadResource
from codology.model.linking import LinkedDeclarations, link
from codology.model.loading import ModuleDeclarations, load
from codology.model.read_manifest import (
    PinnedReadManifest,
    pin_read_manifest,
)
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    OrderBy,
    QueryPage,
    QueryRow,
    issue_provenance,
)
from codology.read.set_read_contract import (
    SetBounds,
    SetFieldBinding,
    SetMemberBinding,
    SetReadCapability,
    SetReadDeployment,
    SetReadProvider,
    SetReadRequest,
)
from codology.host.read.set_read_gate import SetReadHost
from codology.host.read.set_read_query import PinnedSetReadQuery

PENDING = "PENDING_REVIEW"
ROW = tuple[str, str, str, str, str, str]
ROWS: tuple[ROW, ...] = (
    ("purchase_order", "PO-1", TENANT, SCOPE, PENDING, "2026-01-01T09:00:00Z"),
    ("expense_request", "EX-1", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
    ("purchase_order", "PO-2", TENANT, SCOPE, PENDING, "2026-01-01T09:06:00Z"),
)
NARROW_REFERENCE = "inbox-narrow-pin"
WIDE_REFERENCE = "inbox-wide-pin"
NARROW_INBOX_KEY = DefinitionKey("approval.inbox", "2.0.0")
WIDE_INBOX_KEY = DefinitionKey("approval.inbox", "3.0.0")
WIDE_CONTRACT_KEY = DefinitionKey("workflow.reviewable", "2.0.0")
WIDE_MEMBER_KEY = DefinitionKey("procurement.purchase_order", "2.0.0")
STATUS = Field(str, required=True, nullable=False)
SUBMITTED_AT = Field(datetime, required=True, nullable=False, unit="utc")


class ReviewableWide(Interface):
    identity = "workflow.reviewable"
    version = "2.0.0"
    status = STATUS
    submitted_at = SUBMITTED_AT
    priority = Field(str, required=True, nullable=False)


class WorkflowWide(Module):
    identity = "workflow_wide"
    version = "1.0.0"
    exports = (ReviewableWide,)


class PurchaseOrderWide(ObjectType):
    identity = "procurement.purchase_order"
    version = "2.0.0"
    keyType = "PO"
    implements = (ReviewableWide,)
    status = STATUS
    submitted_at = SUBMITTED_AT
    priority = Field(str, required=True, nullable=False)


class ProcurementWide(Module):
    identity = "procurement_wide"
    version = "1.0.0"
    exports = (PurchaseOrderWide,)


class InboxWide(Composition):
    identity = "approval.inbox"
    version = "3.0.0"
    contract = ReviewableWide
    members = (PurchaseOrderWide,)


class ApprovalWide(Module):
    identity = "approval_wide"
    version = "1.0.0"
    exports = (InboxWide,)


class InboxNarrow(Composition):
    identity = "approval.inbox"
    version = "2.0.0"
    contract = Reviewable
    members = (PurchaseOrder,)


class ApprovalNarrow(Module):
    identity = "approval_narrow"
    version = "1.0.0"
    exports = (InboxNarrow,)


class ProcurementNarrow(Module):
    identity = "procurement_narrow"
    version = "1.0.0"
    exports = (PurchaseOrder,)


class PinCatalog:
    """A mutable trusted catalog used to model retention and pin swap."""

    def __init__(self, manifests: Mapping[str, PinnedReadManifest | None]) -> None:
        self.manifests = dict(manifests)

    def find(self, reference: str) -> PinnedReadManifest | None:
        return self.manifests.get(reference)


class CountingProvider:
    """Count every provider access; a cursor refusal must leave it unchanged."""

    def __init__(self, inner: SetReadProvider) -> None:
        self.inner = inner
        self.calls = 0

    def fetch(self, request: object) -> QueryPage[object]:
        self.calls += 1
        return self.inner.fetch(cast(object, request))  # type: ignore[arg-type]


def _host_for(
    fixture: Fixture,
    definitions: Sequence[DefinitionKey] = MEMBERS,
    *,
    policy: Mapping[str, tuple[str, ...]] | None = None,
) -> SetReadHost:
    fields = (
        policy
        if policy is not None
        else {
            "projection": ("status", "submitted_at"),
            "predicate": ("status", "submitted_at"),
            "order": ("submitted_at",),
        }
    )
    resources = tuple(
        HostReadResource(
            definition,
            f"{definition.identity}.read",
            (SCOPE,),
            frozenset({"projection", "predicate", "order", "count", "cursor"}),
            fields,
        )
        for definition in definitions
    )
    return SetReadHost.bind(
        HostReadAuthority(resources, ()),
        fixture.registry_policy,
        fixture.ticket,
        child=CHILD,
        channel=CHANNEL,
    )


def _pinned(
    fixture: Fixture,
    deployment: SetReadDeployment,
    provider: object,
    *,
    host: SetReadHost | None = None,
    reference: str = PIN_REFERENCE,
    root: DefinitionKey = INBOX_KEY,
    catalog: PinCatalog | None = None,
    deployments: LinkedDeclarations | Sequence[LinkedDeclarations] | None = None,
) -> PinnedSetReadQuery:
    actual_catalog = PinCatalog({reference: fixture.manifest}) if catalog is None else catalog
    return PinnedSetReadQuery(
        host=fixture.host if host is None else host,
        reference=reference,
        expected_root=root,
        catalog=actual_catalog,
        deployments=fixture.linked if deployments is None else deployments,
        deployment=deployment,
        provider=cast(object, provider),  # type: ignore[arg-type]
    )


def _row(
    definition: DefinitionKey = PURCHASE_KEY,
    key: str = "PO-1",
    revision: int = 1,
) -> QueryRow[object]:
    seal = issue_provenance(TENANT, (SCOPE,))
    return QueryRow.issue(
        definition,
        key,
        revision,
        {
            "status": PENDING,
            "submitted_at": datetime(2026, 1, 1, 9, 0, tzinfo=UTC),
        },
        provenance=seal,
    )


def _page(
    rows: Sequence[QueryRow[object]],
    count: int | None,
    cursor: str | None,
) -> QueryPage[object]:
    return QueryPage(tuple(rows), count, cursor)


def _refused(
    call: Callable[[], object],
    *,
    code: ErrorCode = ErrorCode.UNAVAILABLE,
    phase: ErrorPhase = ErrorPhase.READ,
) -> CodologyError:
    with pytest.raises(CodologyError) as caught:
        call()
    refusal = caught.value
    assert refusal.code is code
    assert refusal.phase is phase
    return refusal


def _plain_request(
    *, limit: int = 1, count_requested: bool = True, cursor: str | None = None
) -> SetReadRequest:
    return SetReadRequest(
        projection=("status", "submitted_at"),
        order=OrderBy("submitted_at", "asc"),
        predicate=None,
        limit=limit,
        count_requested=count_requested,
        cursor=cursor,
    )


def _create_database(path: Path, rows: Sequence[ROW] = ROWS) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE purchase_order (
                id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                tenant TEXT NOT NULL,
                scope TEXT NOT NULL,
                status_text TEXT NOT NULL,
                submitted_at TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT 'extra-field',
                PRIMARY KEY (tenant, id)
            );
            CREATE TABLE expense_request (
                id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                tenant TEXT NOT NULL,
                scope TEXT NOT NULL,
                status_text TEXT NOT NULL,
                submitted_at TEXT NOT NULL,
                PRIMARY KEY (tenant, id)
            );
            CREATE TABLE ledger (id TEXT PRIMARY KEY);
            CREATE TABLE outbox (id TEXT PRIMARY KEY);
            """
        )
        for table, key, tenant, scope, status, instant in rows:
            connection.execute(
                f"INSERT INTO {table} "
                "(id, revision, tenant, scope, status_text, submitted_at) "
                "VALUES (?, 1, ?, ?, ?, ?)",
                (key, tenant, scope, status, instant),
            )
        connection.commit()


def _tables(deployment: SetReadDeployment) -> tuple[SetReadTableBinding, ...]:
    return (
        SetReadTableBinding.seal(
            definition=PURCHASE_KEY,
            member_binding=cast(SetMemberBinding, deployment.member(PURCHASE_KEY)),
            table="purchase_order",
            key_column="id",
            version_column="revision",
            tenant_column="tenant",
            scope_column="scope",
        ),
        SetReadTableBinding.seal(
            definition=EXPENSE_KEY,
            member_binding=cast(SetMemberBinding, deployment.member(EXPENSE_KEY)),
            table="expense_request",
            key_column="id",
            version_column="revision",
            tenant_column="tenant",
            scope_column="scope",
        ),
    )


@dataclass(slots=True)
class Case:
    fixture: Fixture
    deployment: SetReadDeployment
    database: Path
    connection: sqlite3.Connection
    provider: CountingProvider
    query: PinnedSetReadQuery


@contextmanager
def _case(tmp_path: Path, rows: Sequence[ROW] = ROWS) -> Generator[Case]:
    fixture = build_fixture(tmp_path)
    deployment = default_deployment()
    database = tmp_path / "inbox.sqlite3"
    _create_database(database, rows)
    connection = sqlite3.connect(database, isolation_level=None)
    binding = SQLiteSetReadBinding.seal(_tables(deployment), max_steps=1_000_000)
    driver = SQLiteSetReadDriver(database=database, connection=connection, binding=binding)
    provider = CountingProvider(driver)
    try:
        yield Case(
            fixture,
            deployment,
            database,
            connection,
            provider,
            _pinned(fixture, deployment, provider),
        )
    finally:
        connection.close()


def _narrow() -> tuple[LinkedDeclarations, PinnedReadManifest]:
    linked = link(
        load(
            ModuleDeclarations(Workflow, (Reviewable,)),
            ModuleDeclarations(ProcurementNarrow, (PurchaseOrder,)),
            ModuleDeclarations(ApprovalNarrow, (InboxNarrow,)),
        )
    )
    return linked, pin_read_manifest(linked, NARROW_INBOX_KEY)


def _wide() -> tuple[LinkedDeclarations, PinnedReadManifest]:
    linked = link(
        load(
            ModuleDeclarations(WorkflowWide, (ReviewableWide,)),
            ModuleDeclarations(ProcurementWide, (PurchaseOrderWide,)),
            ModuleDeclarations(ApprovalWide, (InboxWide,)),
        )
    )
    return linked, pin_read_manifest(linked, WIDE_INBOX_KEY)


def _wide_deployment() -> SetReadDeployment:
    fields = default_fields()
    fields["priority"] = SetFieldBinding("priority_text", str, None, TEXT_COMPARATOR)
    binding = SetMemberBinding.seal(
        definition=WIDE_MEMBER_KEY,
        contract=WIDE_CONTRACT_KEY,
        fields=fields,
        bounds=SetBounds(50),
        capabilities=tuple(sorted(ALL_CAPABILITIES, key=lambda item: item.value)),
    )
    return SetReadDeployment(WIDE_CONTRACT_KEY, (binding,))


def test_pinned_query_pages_first_to_last_with_one_scope(tmp_path: Path) -> None:
    with _case(tmp_path) as case:
        first = case.query.query(default_request(limit=2, count_requested=True))
        assert tuple(row.key for row in first.rows) == ("PO-1", "EX-1")
        assert first.count == 3
        assert first.next_cursor
        assert first.admission

        second = case.query.query(
            default_request(limit=2, count_requested=True, cursor=first.next_cursor)
        )
        assert tuple(row.key for row in second.rows) == ("PO-2",)
        assert second.count == 3
        assert second.next_cursor is None
        assert second.admission == first.admission


def test_continuation_rejects_tamper_and_position_before_fetch(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    provider = SpyProvider([_page((_row(),), 1, "inner-position")])
    query = _pinned(fixture, fixture.deployment, provider)
    first = query.query(default_request(limit=1, count_requested=True))
    assert first.next_cursor
    assert provider.calls == 1

    cursor = first.next_cursor
    tampered = cursor[:-2] + ("AA" if cursor[-2:] != "AA" else "BB")
    _refused(lambda: query.query(default_request(limit=1, count_requested=True, cursor=tampered)))

    envelope = cast(
        list[object],
        loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))),
    )
    payload = cast(list[object], envelope[0])
    payload[2] = "mutated-position"
    moved = (
        base64.urlsafe_b64encode(
            dumps([payload, envelope[1]], separators=(",", ":")).encode("utf-8")
        )
        .decode("ascii")
        .rstrip("=")
    )
    _refused(lambda: query.query(default_request(limit=1, count_requested=True, cursor=moved)))
    assert provider.calls == 1


def test_continuation_rejects_different_query_shape_before_fetch(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    provider = SpyProvider([_page((_row(),), 1, "inner-position")])
    query = _pinned(fixture, fixture.deployment, provider)
    first = query.query(default_request(limit=1, count_requested=True))
    assert first.next_cursor
    cursor = first.next_cursor

    variants = (
        default_request(limit=2, count_requested=True, cursor=cursor),
        default_request(limit=1, count_requested=False, cursor=cursor),
        default_request(projection=("status",), limit=1, count_requested=True, cursor=cursor),
        SetReadRequest(
            projection=("status", "submitted_at"),
            order=OrderBy("submitted_at", "asc"),
            predicate=None,
            limit=1,
            count_requested=True,
            cursor=cursor,
        ),
    )
    for variant in variants:
        _refused(lambda variant=variant: query.query(variant))
    assert provider.calls == 1


def test_continuation_rejects_order_shape_change_with_live_permission(
    tmp_path: Path,
) -> None:
    fixture = build_fixture(tmp_path)
    for definition in MEMBERS:
        grant(fixture.authority, "order", definition.identity, "status")
    policy = {
        "projection": ("status", "submitted_at"),
        "predicate": ("status", "submitted_at"),
        "order": ("submitted_at", "status"),
    }
    host = _host_for(fixture, policy=policy)
    provider = SpyProvider([_page((_row(),), 1, "inner-position")])
    query = _pinned(fixture, fixture.deployment, provider, host=host)
    first = query.query(default_request(limit=1, count_requested=True))
    assert first.next_cursor
    changed = default_request(limit=1, count_requested=True, cursor=first.next_cursor)
    changed = SetReadRequest(
        projection=changed.projection,
        order=OrderBy("status", "asc"),
        predicate=changed.predicate,
        limit=changed.limit,
        count_requested=changed.count_requested,
        cursor=changed.cursor,
    )
    _refused(lambda: query.query(changed))
    assert provider.calls == 1


def test_continuation_rejects_other_host_authority_before_fetch(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    provider = SpyProvider([_page((_row(),), 1, "inner-position")])
    query = _pinned(fixture, fixture.deployment, provider)
    first = query.query(default_request(limit=1, count_requested=True))
    assert first.next_cursor
    continuation = default_request(limit=1, count_requested=True, cursor=first.next_cursor)
    for ticket in (open_stranger(fixture), open_other_tenant(fixture)):
        other = _pinned(
            fixture,
            fixture.deployment,
            SpyProvider(),
            host=fixture.host_for(ticket=ticket),
        )
        _refused(
            lambda other=other: other.query(continuation),
            code=ErrorCode.DENIED,
            phase=ErrorPhase.PREFLIGHT,
        )
    assert provider.calls == 1


def test_continuation_rejects_changed_live_grant_before_fetch(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    provider = SpyProvider([_page((_row(),), 1, "inner-position")])
    query = _pinned(fixture, fixture.deployment, provider)
    first = query.query(_plain_request())
    assert first.next_cursor

    revoke(fixture.authority, "predicate", PURCHASE_KEY.identity, "status")
    changed = _pinned(
        fixture,
        fixture.deployment,
        SpyProvider([_page((_row(),), 1, None)]),
    )
    assert changed.query(_plain_request()).count == 1
    _refused(lambda: changed.query(_plain_request(cursor=first.next_cursor)))
    assert provider.calls == 1


def test_continuation_rejects_changed_policy_before_fetch(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    for definition in MEMBERS:
        grant(fixture.authority, "projection", definition.identity, "note")
    policy = {
        "projection": ("status", "submitted_at", "note"),
        "predicate": ("status", "submitted_at"),
        "order": ("submitted_at",),
    }
    provider = SpyProvider([_page((_row(),), 1, "inner-position")])
    query = _pinned(fixture, fixture.deployment, provider)
    first = query.query(_plain_request())
    assert first.next_cursor
    changed = _pinned(
        fixture,
        fixture.deployment,
        SpyProvider([_page((_row(),), 1, None)]),
        host=_host_for(fixture, policy=policy),
    )
    assert changed.query(_plain_request()).count == 1
    _refused(lambda: changed.query(_plain_request(cursor=first.next_cursor)))
    assert provider.calls == 1


def test_continuation_rejects_mapping_and_capability_change_before_fetch(
    tmp_path: Path,
) -> None:
    fixture = build_fixture(tmp_path)
    provider = SpyProvider([_page((_row(),), 1, "inner-position")])
    query = _pinned(fixture, fixture.deployment, provider)
    first = query.query(_plain_request())
    assert first.next_cursor
    continuation = _plain_request(cursor=first.next_cursor)

    fields = default_fields()
    mapped = SetReadDeployment(
        CONTRACT_KEY,
        (
            make_binding(
                PURCHASE_KEY,
                fields={
                    "status": SetFieldBinding("status_other", str, None, TEXT_COMPARATOR),
                    "submitted_at": fields["submitted_at"],
                },
            ),
            make_binding(EXPENSE_KEY),
        ),
    )
    mapping_query = _pinned(fixture, mapped, SpyProvider([_page((_row(),), 1, None)]))
    assert mapping_query.query(_plain_request()).count == 1
    _refused(lambda: mapping_query.query(continuation))

    reduced = ALL_CAPABILITIES - {SetReadCapability.PREDICATE}
    capability_query = _pinned(
        fixture,
        SetReadDeployment(
            CONTRACT_KEY,
            (
                make_binding(PURCHASE_KEY, capabilities=reduced),
                make_binding(EXPENSE_KEY, capabilities=reduced),
            ),
        ),
        SpyProvider([_page((_row(),), 1, None)]),
    )
    assert capability_query.query(_plain_request()).count == 1
    _refused(lambda: capability_query.query(continuation))
    assert provider.calls == 1


def test_continuation_rejects_member_and_interface_change_before_fetch(
    tmp_path: Path,
) -> None:
    fixture = build_fixture(tmp_path)
    provider = SpyProvider([_page((_row(),), 1, "inner-position")])
    query = _pinned(fixture, fixture.deployment, provider)
    first = query.query(default_request(limit=1, count_requested=True))
    assert first.next_cursor
    continuation = default_request(limit=1, count_requested=True, cursor=first.next_cursor)

    narrow_linked, narrow_manifest = _narrow()
    narrow_deployment = SetReadDeployment(
        CONTRACT_KEY,
        (cast(SetMemberBinding, fixture.deployment.member(PURCHASE_KEY)),),
    )
    narrow = _pinned(
        fixture,
        narrow_deployment,
        SpyProvider([_page((_row(),), 1, None)]),
        reference=NARROW_REFERENCE,
        root=NARROW_INBOX_KEY,
        catalog=PinCatalog({NARROW_REFERENCE: narrow_manifest}),
        deployments=narrow_linked,
    )
    assert narrow.query(default_request(limit=1, count_requested=True)).count == 1
    _refused(lambda: narrow.query(continuation))

    wide_linked, wide_manifest = _wide()
    wide = _pinned(
        fixture,
        _wide_deployment(),
        SpyProvider([_page((_row(WIDE_MEMBER_KEY),), 1, None)]),
        host=_host_for(fixture, (WIDE_MEMBER_KEY,)),
        reference=WIDE_REFERENCE,
        root=WIDE_INBOX_KEY,
        catalog=PinCatalog({WIDE_REFERENCE: wide_manifest}),
        deployments=wide_linked,
    )
    assert wide.query(default_request(limit=1, count_requested=True)).count == 1
    _refused(lambda: wide.query(continuation))
    assert provider.calls == 1


def test_retained_old_pin_keeps_old_set_and_missing_closure_has_no_latest(
    tmp_path: Path,
) -> None:
    with _case(tmp_path) as case:
        narrow_linked, narrow_manifest = _narrow()
        catalog = PinCatalog(
            {
                PIN_REFERENCE: case.fixture.manifest,
                NARROW_REFERENCE: narrow_manifest,
            }
        )
        old = _pinned(
            case.fixture,
            case.deployment,
            case.provider,
            catalog=catalog,
        )
        first = old.query(default_request(limit=2, count_requested=True))
        assert first.next_cursor
        second = old.query(default_request(limit=2, count_requested=True, cursor=first.next_cursor))
        assert tuple(row.key for row in second.rows) == ("PO-2",)
        assert second.count == 3
        narrow = _pinned(
            case.fixture,
            SetReadDeployment(
                CONTRACT_KEY,
                (cast(SetMemberBinding, case.fixture.deployment.member(PURCHASE_KEY)),),
            ),
            SpyProvider(),
            reference=NARROW_REFERENCE,
            root=NARROW_INBOX_KEY,
            catalog=catalog,
            deployments=narrow_linked,
        )
        _refused(
            lambda: narrow.query(
                default_request(limit=2, count_requested=True, cursor=first.next_cursor)
            )
        )
        calls = case.provider.calls
        catalog.manifests[PIN_REFERENCE] = None
        _refused(
            lambda: old.query(default_request(limit=2, count_requested=True)),
            phase=ErrorPhase.PREFLIGHT,
        )
        assert case.provider.calls == calls


def test_live_data_changes_adjust_later_page_and_count(tmp_path: Path) -> None:
    with _case(tmp_path) as case:
        first = case.query.query(default_request(limit=2, count_requested=True))
        assert first.next_cursor
        with closing(sqlite3.connect(case.database)) as writer:
            writer.execute(
                "INSERT INTO purchase_order "
                "(id, revision, tenant, scope, status_text, submitted_at) "
                "VALUES ('PO-EARLY', 1, ?, ?, ?, '2026-01-01T08:30:00Z')",
                (TENANT, SCOPE, PENDING),
            )
            writer.execute(
                "INSERT INTO purchase_order "
                "(id, revision, tenant, scope, status_text, submitted_at) "
                "VALUES ('PO-LATE', 1, ?, ?, ?, '2026-01-01T09:10:00Z')",
                (TENANT, SCOPE, PENDING),
            )
            writer.execute("DELETE FROM purchase_order WHERE id = 'PO-2'")
            writer.commit()

        second = case.query.query(
            default_request(limit=2, count_requested=True, cursor=first.next_cursor)
        )
        assert tuple(row.key for row in second.rows) == ("PO-LATE",)
        assert second.count == 4
        assert second.next_cursor is None


def test_live_order_update_may_repeat_a_row(tmp_path: Path) -> None:
    with _case(tmp_path) as case:
        first = case.query.query(default_request(limit=2, count_requested=True))
        assert first.next_cursor
        with closing(sqlite3.connect(case.database)) as writer:
            writer.execute(
                "UPDATE expense_request SET submitted_at = '2026-01-01T09:20:00Z' WHERE id = 'EX-1'"
            )
            writer.commit()
        second = case.query.query(
            default_request(limit=2, count_requested=True, cursor=first.next_cursor)
        )
        assert tuple(row.key for row in second.rows) == ("PO-2", "EX-1")
        assert second.count == 3
        assert second.next_cursor is None


def test_incomplete_provider_result_never_returns_a_partial_page(
    tmp_path: Path,
) -> None:
    fixture = build_fixture(tmp_path)
    row = _row()
    invalid_pages = (
        _page((row,), None, None),
        _page((row, row), 2, None),
    )
    for page in invalid_pages:
        query = _pinned(fixture, fixture.deployment, SpyProvider([page]))
        request = default_request(limit=1, count_requested=True)
        _refused(lambda query=query, request=request: query.query(request))
    partial = _pinned(fixture, fixture.deployment, SpyProvider([_page((row,), 1, "next-position")]))
    _refused(lambda: partial.query(default_request(limit=2, count_requested=True)))

    count_leak = _pinned(fixture, fixture.deployment, SpyProvider([_page((), 0, None)]))
    _refused(lambda: count_leak.query(default_request(limit=1, count_requested=False)))

    class FailingProvider:
        def fetch(self, _request: object) -> QueryPage[object]:
            raise RuntimeError("provider failure")

    failing = _pinned(fixture, fixture.deployment, FailingProvider())
    _refused(lambda: failing.query(default_request(limit=1, count_requested=True)))
