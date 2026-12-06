"""Governed whole-set reads inside one exported Function call.

Every case uses real host authority, an exact read closure, a file-backed
SQLite driver and the public Function entry. Observers compare the direct
query and Function paths, live revocation, raw-input refusal, cancellation and
the boundary against mutation/Action rights.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from set_read_model import (
    Approval,
    ExpenseRequest,
    Finance,
    Inbox,
    Procurement,
    PurchaseOrder,
    Reviewable,
    Workflow,
)
from set_read_support import (
    CHANNEL,
    CHILD,
    EXPENSE_KEY,
    INBOX_KEY,
    MEMBERS,
    PURCHASE_KEY,
    SCOPE,
    TENANT,
    Fixture,
    build_fixture,
    default_deployment,
    grant,
    read_resources,
    revoke,
)

from codology import (
    DefinitionKey,
    ModuleDeclarations,
    Principal,
    Snapshot,
    bind_action,
    link,
    load,
    snapshot,
)
from codology.actions.binding import Deployment
from codology.actions.engine import ScopedEngineProvider, invoke
from codology.adapters.sqlite.set_read import (
    SetReadTableBinding,
    SQLiteSetReadBinding,
    SQLiteSetReadDriver,
)
from codology.adapters.value_codec import FieldCodec
from codology.declarations import Action, Function, Module
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.authority.session import SessionGrantSet
from codology.host.read.authority import HostFunctionGrant, HostReadAuthority
from codology.host.read.function_call import (
    BoundFunction,
    FunctionCallDenied,
    FunctionContext,
    FunctionContract,
    FunctionResult,
    bind_function,
    bind_function_contract,
    call_function,
)
from codology.host.read.function_set_read import (
    FunctionPageContract,
    FunctionSetPage,
    FunctionSetReadDenied,
    FunctionSetReads,
)
from codology.host.read.set_read_gate import SetReadHost
from codology.host.read.set_read_query import PinnedSetReadQuery
from codology.model.linking import LinkedDeclarations
from codology.model.read_manifest import PinnedReadManifest, pin_read_manifest
from codology.model.value_types import LogicalType
from codology.read.query import (
    Comparison,
    OrderBy,
    QueryPage,
    QueryRow,
    ReadGrant,
    VersionedRef,
)
from codology.read.set_read_contract import SetMemberBinding, SetReadDeployment, SetReadRequest

FUNCTION_KEY = DefinitionKey("approval.inbox_view", "1.0.0")
INVOKE_PERMISSION = "approval.inbox_view.invoke"
FUNCTION_PIN = "inbox-function-pin"
SET_PIN = "inbox-set-pin"
MARK_KEY = DefinitionKey("approval.mark", "1.0.0")
MARK_PERMISSION = "approval.mark.invoke"
PENDING = "PENDING_REVIEW"
ROW = tuple[str, str, str, str, str, str]
ROWS: tuple[ROW, ...] = (
    ("purchase_order", "PO-1", TENANT, SCOPE, PENDING, "2026-01-01T09:00:00Z"),
    ("expense_request", "EX-1", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
    ("purchase_order", "PO-2", TENANT, SCOPE, PENDING, "2026-01-01T09:06:00Z"),
)
PAGE_CONTRACT = FunctionPageContract(INBOX_KEY, ("status", "submitted_at"), MEMBERS, True)

_before_read: Callable[[FunctionContext], None] | None = None


def _request(cursor: str | None = None, *, limit: int = 2) -> SetReadRequest:
    return SetReadRequest(
        projection=("status", "submitted_at"),
        order=OrderBy("submitted_at", "asc"),
        predicate=Comparison("status", "==", PENDING),
        limit=limit,
        count_requested=True,
        cursor=cursor,
    )


class InboxView(Function):
    identity = FUNCTION_KEY.identity
    version = FUNCTION_KEY.version
    dependency = Inbox
    cursor: str
    result = FunctionSetPage
    permission = INVOKE_PERMISSION

    def handler(self, ctx: FunctionContext, cursor: str) -> FunctionSetPage:
        hook = _before_read
        if hook is not None:
            hook(ctx)
        return ctx.read_set(_request(cursor or None))


class InboxApi(Module):
    identity = "approval.api"
    version = "1.0.0"
    exports = (InboxView,)


class MarkInbox(Action):
    identity = MARK_KEY.identity
    version = MARK_KEY.version
    permission = MARK_PERMISSION

    def handler(self, ctx: object) -> None:
        raise AssertionError("an Action handler must not run under Function authority")


class MarkApi(Module):
    identity = "approval.mark_api"
    version = "1.0.0"
    exports = (MarkInbox,)


def _groups() -> tuple[ModuleDeclarations, ...]:
    return (
        *(
            ModuleDeclarations(module, definitions)
            for module, definitions in (
                (Workflow, (Reviewable,)),
                (Procurement, (PurchaseOrder,)),
                (Finance, (ExpenseRequest,)),
                (Approval, (Inbox,)),
            )
        ),
        ModuleDeclarations(InboxApi, (InboxView,)),
        ModuleDeclarations(MarkApi, (MarkInbox,)),
    )


class PinCatalog:
    """Trusted catalog with one exact Function pin and one Composition pin."""

    def __init__(self, function: PinnedReadManifest, inbox: PinnedReadManifest) -> None:
        self._manifests = {FUNCTION_PIN: function, SET_PIN: inbox}

    def find(self, reference: str) -> PinnedReadManifest | None:
        return self._manifests.get(reference)


class CountingProvider:
    """One admitted whole-set fetch port with a call count."""

    def __init__(self, inner: object) -> None:
        self._inner = inner
        self.calls = 0

    def fetch(self, request: object) -> QueryPage[object]:
        self.calls += 1
        return cast(QueryPage[object], self._inner.fetch(request))  # type: ignore[attr-defined]


class RevokeProvider:
    """Revoke one live member read after the first successful fetch."""

    def __init__(self, inner: CountingProvider, fixture: Fixture) -> None:
        self._inner = inner
        self._fixture = fixture
        self.revoked = False

    def fetch(self, request: object) -> QueryPage[object]:
        page = self._inner.fetch(request)
        if not self.revoked:
            self.revoked = True
            revoke(self._fixture.authority, "query", PURCHASE_KEY.identity, "read")
        return page


class RefusingProvider:
    """A provider refusal during a live page."""

    def fetch(self, request: object) -> QueryPage[object]:
        raise CodologyError(ErrorCode.UNAVAILABLE, ErrorPhase.READ)


class Observer:
    """Lifecycle sink for the Function set-read session."""

    def __init__(self) -> None:
        self.opened = 0
        self.closed: list[str] = []

    def session_opened(self, function: DefinitionKey) -> None:
        assert function == FUNCTION_KEY
        self.opened += 1

    def session_closed(self, function: DefinitionKey, outcome: str) -> None:
        assert function == FUNCTION_KEY
        self.closed.append(outcome)


@dataclass(slots=True)
class Case:
    fixture: Fixture
    linked: LinkedDeclarations
    published: Snapshot
    bound: BoundFunction
    contract: FunctionContract
    host: SetReadHost
    catalog: PinCatalog
    deployment: SetReadDeployment
    provider: CountingProvider
    query: PinnedSetReadQuery
    reads: FunctionSetReads
    database: Path
    connection: sqlite3.Connection
    observer: Observer

    def principal(self) -> Principal:
        principal = self.reads.principal(self.host.snapshot({}))
        assert principal is not None
        return principal

    def observe(self) -> tuple[object, ...]:
        with sqlite3.connect(self.database) as connection:
            return tuple(
                connection.execute(
                    "SELECT table_name, COUNT(*) FROM ("
                    "SELECT 'row' AS table_name FROM purchase_order UNION ALL "
                    "SELECT 'row' FROM expense_request UNION ALL "
                    "SELECT 'ledger' FROM ledger UNION ALL "
                    "SELECT 'outbox' FROM outbox) GROUP BY table_name ORDER BY table_name"
                ).fetchall()
            )


@contextmanager
def _case(tmp_path: Path, *, provider: CountingProvider | None = None) -> Generator[Case]:
    global _before_read
    fixture = build_fixture(tmp_path)
    grant(fixture.authority, "function", FUNCTION_KEY.identity, "invoke")
    linked = link(load(*_groups()))
    published = snapshot(linked)
    bound = bind_function(published, FUNCTION_KEY)
    text_codec = FieldCodec(
        "cursor", LogicalType.TEXT, lambda value: isinstance(value, str), True, False
    )
    contract = bind_function_contract(linked, bound, {"cursor": text_codec}, PAGE_CONTRACT)
    config = HostReadAuthority(
        read_resources(),
        (),
        (HostFunctionGrant(FUNCTION_KEY, INVOKE_PERMISSION, (SCOPE,)),),
    )
    host = SetReadHost.bind(
        config,
        fixture.registry_policy,
        fixture.ticket,
        child=CHILD,
        channel=CHANNEL,
    )
    catalog = PinCatalog(
        pin_read_manifest(linked, FUNCTION_KEY), pin_read_manifest(linked, INBOX_KEY)
    )
    deployment = default_deployment()
    database = tmp_path / "inbox.sqlite3"
    _create_database(database)
    connection = sqlite3.connect(database, isolation_level=None)
    binding = SQLiteSetReadBinding.seal(_tables(deployment), max_steps=1_000_000)
    driver = SQLiteSetReadDriver(database=database, connection=connection, binding=binding)
    actual_provider = provider if provider is not None else CountingProvider(driver)
    observer = Observer()
    reads = FunctionSetReads(
        host=host,
        function=FUNCTION_KEY,
        dependency=INBOX_KEY,
        permission=INVOKE_PERMISSION,
        function_reference=FUNCTION_PIN,
        set_reference=SET_PIN,
        catalog=catalog,
        deployments=linked,
        deployment=deployment,
        provider=actual_provider,
        page=PAGE_CONTRACT,
        observer=observer,
    )
    query = PinnedSetReadQuery(
        host=host,
        reference=SET_PIN,
        expected_root=INBOX_KEY,
        catalog=catalog,
        deployments=linked,
        deployment=deployment,
        provider=actual_provider,
    )
    _before_read = None
    try:
        yield Case(
            fixture,
            linked,
            published,
            bound,
            contract,
            host,
            catalog,
            deployment,
            actual_provider,
            query,
            reads,
            database,
            connection,
            observer,
        )
    finally:
        _before_read = None
        connection.close()


def _create_database(path: Path) -> None:
    with closing_connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE purchase_order (
                id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                tenant TEXT NOT NULL,
                scope TEXT NOT NULL,
                status_text TEXT NOT NULL,
                submitted_at TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT 'canary'
            );
            CREATE TABLE expense_request (
                id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                tenant TEXT NOT NULL,
                scope TEXT NOT NULL,
                status_text TEXT NOT NULL,
                submitted_at TEXT NOT NULL
            );
            CREATE TABLE ledger (id TEXT PRIMARY KEY);
            CREATE TABLE outbox (id TEXT PRIMARY KEY);
            """
        )
        for table, key, tenant, scope, status, instant in ROWS:
            connection.execute(
                f"INSERT INTO {table} "
                "(id, revision, tenant, scope, status_text, submitted_at) "
                "VALUES (?, 1, ?, ?, ?, ?)",
                (key, tenant, scope, status, instant),
            )
        connection.commit()


@contextmanager
def closing_connect(path: Path) -> Generator[sqlite3.Connection]:
    connection = sqlite3.connect(path)
    try:
        yield connection
    finally:
        connection.close()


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


def _call(
    case: Case,
    cursor: str = "",
    *,
    reads: FunctionSetReads | None = None,
    principal: Principal | None = None,
) -> FunctionResult[FunctionSetPage]:
    result = call_function(
        published=case.published,
        bound=case.bound,
        linked=case.linked,
        principal=case.principal() if principal is None else principal,
        contract=case.contract,
        parameters={"cursor": cursor},
        set_reads=case.reads if reads is None else reads,
    )
    assert type(result.value) is FunctionSetPage
    return cast(FunctionResult[FunctionSetPage], result)


def _shape(page: FunctionSetPage) -> tuple[tuple[object, ...], ...]:
    return tuple(
        (
            row.definition.identity,
            row.definition.version,
            row.key,
            row.instance_version,
            tuple(sorted(row.values.items())),
        )
        for row in page.rows
    )


def test_function_set_page_uses_exact_dependency_and_typed_result(tmp_path: Path) -> None:
    with _case(tmp_path) as case:
        assert case.bound.dependencies == (INBOX_KEY,)
        result = _call(case)
        page = result.value
        assert isinstance(page, FunctionSetPage)
        assert page.dependency == INBOX_KEY
        assert tuple(row.key for row in page.rows) == ("PO-1", "EX-1")
        assert page.count == 3
        assert page.next_cursor
        assert result.provenance.definition == FUNCTION_KEY
        assert len(result.provenance.call_id) == 32
        assert case.observer.opened == 1 and case.observer.closed == ["completed"]


def test_direct_and_function_pages_agree_but_cursors_stay_bound(tmp_path: Path) -> None:
    with _case(tmp_path) as case:
        direct = case.query.query(_request())
        function = _call(case).value
        assert _shape(function) == _shape(
            FunctionSetPage(
                direct.rows,
                direct.count,
                direct.next_cursor,
                direct.admission,
                INBOX_KEY,
            )
        )
        assert function.count == direct.count == 3
        assert function.next_cursor != direct.next_cursor
        calls = case.provider.calls

        with pytest.raises(CodologyError) as refused:
            case.query.query(replace(_request(), cursor=function.next_cursor))
        assert refused.value.code is ErrorCode.UNAVAILABLE
        assert refused.value.phase is ErrorPhase.READ
        with pytest.raises(FunctionCallDenied):
            _call(case, cast(str, direct.next_cursor))
        assert case.provider.calls == calls

        second = _call(case, cast(str, function.next_cursor)).value
        assert tuple(row.key for row in second.rows) == ("PO-2",)
        assert second.count == 3 and second.next_cursor is None


def test_revoke_between_entry_and_read_refuses_without_partial_result(
    tmp_path: Path,
) -> None:
    with _case(tmp_path) as case:
        before = case.observe()
        principal = case.principal()
        calls = case.provider.calls

        def revoke_member(ctx: FunctionContext) -> None:
            revoke(case.fixture.authority, "query", PURCHASE_KEY.identity, "read")

        global _before_read
        _before_read = revoke_member
        with pytest.raises(FunctionCallDenied):
            _call(case)
        assert case.provider.calls == calls
        assert case.observe() == before
        assert case.observer.closed == ["error"]

        _before_read = None
        revoke(case.fixture.authority, "function", FUNCTION_KEY.identity, "invoke")
        with pytest.raises(FunctionCallDenied):
            _call(case, principal=principal)
        assert case.provider.calls == calls
        assert case.observe() == before

        grant(case.fixture.authority, "query", PURCHASE_KEY.identity, "read")
        grant(case.fixture.authority, "function", FUNCTION_KEY.identity, "invoke")
        first = _call(case).value
        revoke(case.fixture.authority, "function", FUNCTION_KEY.identity, "invoke")
        with pytest.raises(FunctionCallDenied):
            _call(case, cast(str, first.next_cursor), principal=principal)
        assert case.observe() == before


def test_undeclared_dependency_and_raw_request_refuse_before_provider(
    tmp_path: Path,
) -> None:
    with _case(tmp_path) as case:
        before = case.observe()
        calls = case.provider.calls
        wrong = FunctionSetReads(
            host=case.host,
            function=FUNCTION_KEY,
            dependency=DefinitionKey("approval.other_inbox", "1.0.0"),
            permission=INVOKE_PERMISSION,
            function_reference=FUNCTION_PIN,
            set_reference=SET_PIN,
            catalog=case.catalog,
            deployments=case.linked,
            deployment=case.deployment,
            provider=case.provider,
            page=replace(PAGE_CONTRACT, definition=DefinitionKey("approval.other_inbox", "1.0.0")),
        )
        with pytest.raises(FunctionCallDenied):
            _call(case, reads=wrong)
        assert case.provider.calls == calls
        assert case.observer.opened == 0

        refusals: list[Exception] = []

        def probe(ctx: FunctionContext) -> None:
            try:
                ctx.read_set({"projection": ("status",)})
            except Exception as exc:
                refusals.append(exc)

        global _before_read
        _before_read = probe
        result = _call(case)
        assert isinstance(result.value, FunctionSetPage)
        assert len(refusals) == 1
        assert isinstance(refusals[0], FunctionSetReadDenied)
        assert "PENDING_REVIEW" not in str(refusals[0])
        assert case.observe() == before


def test_provider_refusal_and_cancellation_leave_no_result(tmp_path: Path) -> None:
    with _case(tmp_path) as case:
        before = case.observe()
        with pytest.raises(FunctionCallDenied):
            call_function(
                published=case.published,
                bound=case.bound,
                linked=case.linked,
                principal=case.principal(),
                contract=case.contract,
                parameters={"cursor": ""},
                set_reads=replace_case_provider(case, RefusingProvider()),
            )
        assert case.observe() == before

        def cancel(ctx: FunctionContext) -> None:
            raise KeyboardInterrupt

        global _before_read
        _before_read = cancel
        with pytest.raises(KeyboardInterrupt):
            _call(case)
        assert case.observer.closed == ["error", "cancelled"]
        assert case.observe() == before


def replace_case_provider(case: Case, provider: RefusingProvider) -> FunctionSetReads:
    return FunctionSetReads(
        host=case.host,
        function=FUNCTION_KEY,
        dependency=INBOX_KEY,
        permission=INVOKE_PERMISSION,
        function_reference=FUNCTION_PIN,
        set_reference=SET_PIN,
        catalog=case.catalog,
        deployments=case.linked,
        deployment=case.deployment,
        provider=provider,
        page=PAGE_CONTRACT,
        observer=case.observer,
    )


def test_function_permission_does_not_grant_action_or_mutation(tmp_path: Path) -> None:
    with _case(tmp_path) as case:
        before = case.observe()

        def inspect(ctx: FunctionContext) -> None:
            for forbidden in (
                "write",
                "invoke_action",
                "provider",
                "connection",
                "grant",
                "emit",
                "commit",
                "rollback",
                "uow",
                "sql",
            ):
                assert not hasattr(ctx, forbidden)

        global _before_read
        _before_read = inspect
        assert isinstance(_call(case).value, FunctionSetPage)

        linked = link(load(*_groups()))
        action_bound = bind_action(snapshot(linked), Deployment((), ()), MARK_KEY)
        outcome = invoke(
            linked=linked,
            action=MARK_KEY,
            bound=action_bound,
            provider=cast(ScopedEngineProvider, RefusingProvider()),
            principal=case.principal(),
            grants={},
            parameters={},
        )
        assert outcome.attempt.code == "DENIED"
        assert case.observe() == before


def test_concrete_rows_and_continuation_survive_live_data_changes(tmp_path: Path) -> None:
    with _case(tmp_path) as case:
        first = _call(case).value
        with sqlite3.connect(case.database) as connection:
            connection.execute(
                "INSERT INTO purchase_order "
                "(id, revision, tenant, scope, status_text, submitted_at) "
                "VALUES ('PO-0', 1, ?, ?, ?, ?)",
                (TENANT, SCOPE, PENDING, "2026-01-01T08:59:00Z"),
            )
            connection.commit()
        second = _call(case, cast(str, first.next_cursor)).value
        assert tuple(row.key for row in second.rows) == ("PO-2",)
        assert tuple(row.definition for row in first.rows) == (PURCHASE_KEY, EXPENSE_KEY)
        assert first.rows[0].instance_version == 1
        assert first.rows[0].values["status"] == PENDING
        assert isinstance(first.rows[0].values["submitted_at"], datetime)
        assert first.rows[0].values["submitted_at"].tzinfo is UTC


class ToolProvider:
    """Read port for the host tool; the Function handler only pages the set."""

    def __init__(self, inner: CountingProvider) -> None:
        self._inner = inner

    def fetch(self, request: object) -> QueryPage[object]:
        return self._inner.fetch(request)

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        raise AssertionError("the whole-set handler must not resolve refs directly")


def _grants(case: Case) -> SessionGrantSet:
    live = case.host.snapshot({}).live
    return SessionGrantSet(
        live.subject,
        live.tenant,
        live.membership_incarnation,
        live.roles,
        live.permissions,
    )


def test_host_function_tool_returns_validated_typed_page_and_refuses_revoke(
    tmp_path: Path,
) -> None:
    from json import loads

    from codology.host.read.function import (
        FUNCTION_TOOL_NAME,
        HostFunctionReadContract,
        HostFunctionToolset,
    )
    from codology.host.rpc import HostToolCall

    with _case(tmp_path) as case:
        contract = HostFunctionReadContract(
            published=case.published,
            linked=case.linked,
            bound=case.bound,
            contract=case.contract,
            authority=case.reads.authority,
            provider=ToolProvider(case.provider),
            set_reads=case.reads,
        )
        toolset = HostFunctionToolset(contract)
        toolset.bind(
            case.fixture.ticket,
            child=CHILD,
            channel=CHANNEL,
            policy=case.fixture.registry_policy,
        )
        call = HostToolCall(
            "host-function-set-page",
            "toolu-host-function-set-page",
            FUNCTION_TOOL_NAME,
            {"arguments": {"cursor": ""}},
        )
        reply = toolset.dispatch(call, _grants(case))
        assert reply.is_error is False
        body = loads(reply.texts[0])
        assert body["function"] == FUNCTION_KEY.identity
        assert body["result"]["dependency"] == [INBOX_KEY.identity, INBOX_KEY.version]
        assert [row["key"] for row in body["result"]["rows"]] == ["PO-1", "EX-1"]
        assert body["result"]["count"] == 3
        assert body["result"]["next_cursor"]
        assert len(body["call_id"]) == 32
        assert case.observer.closed == ["completed"]

        calls = case.provider.calls
        revoke(case.fixture.authority, "function", FUNCTION_KEY.identity, "invoke")
        refused = toolset.dispatch(call, _grants(case))
        assert refused.is_error and refused.texts == ("function call refused",)
        assert case.provider.calls == calls
