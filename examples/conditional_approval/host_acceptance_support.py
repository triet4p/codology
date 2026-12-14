# Shared fixture and real-host tooling for the assembled acceptance entrypoint.
"""Noninteractive host acceptance over the real Procurement–Finance Action.

Run from the repository root with
``uv run python -m examples.conditional_approval.host_acceptance``.
This runner uses disposable file-backed SQLite and the actual host toolsets; it
never relays an outbox intent or claims external delivery.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from codology.actions.binding import SessionPlan
from codology.actions.ledger import EXECUTION_READ_PERMISSION
from codology.actions.ports import CommitOutcomeUnknown, UnitOfWork
from codology.adapters.sqlite.audit import recorder_for_provider
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit
from codology.adapters.sqlite.typed_provider import TypedProvider
from codology.adapters.value_codec import FieldCodec, StorageProfile, ValueCodec
from codology.declarations import Function, Module
from codology.host.approval import (
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
    ApprovalContract,
    HostApprovalToolset,
)
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.business import (
    QUERY_TOOL_NAME,
    HostReadToolset,
    ReadResource,
    ResolvableProvider,
)
from codology.host.invoke import (
    INVOKE_TOOL_NAME,
    HostBusinessToolset,
    HostInvokeToolset,
    InvokeContract,
)
from codology.host.read.authority import HostFunctionGrant, HostReadAuthority, HostReadResource
from codology.host.read.function import (
    FUNCTION_TOOL_NAME,
    HostFunctionReadContract,
    HostFunctionToolset,
)
from codology.host.read.function_call import FunctionContext, bind_function, bind_function_contract
from codology.host.records import RECORD_TOOL_NAME, HostRecordToolset, RecordContract
from codology.host.rpc import HostToolCall, ToolReply
from codology.host.workflow import HostActionWorkflowToolset, HostResumeToolset, ResumeContract
from codology.model.linking import link
from codology.model.loading import ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey, snapshot
from codology.model.value_types import LogicalType
from codology.read.function_read import FunctionReadProvider
from codology.read.mapping import ResourceBinding
from codology.read.query import OrderBy
from codology.read.schema import FieldSpec, LogicalSchema
from examples.conditional_approval import database, wiring
from examples.conditional_approval import declarations as d

TENANT = database.TENANT
SCOPE = database.SCOPE
REQUESTER = "procurement-requester"
APPROVER = "finance-approver"
FUNCTION_ONLY = "function-only"
NO_FIELD_WRITE = "no-field-write"
NO_DELEGATION = "no-delegation"
NO_BUDGET_READ = "no-budget-read"
WRONG_SCOPE = "wrong-scope"
CHILD = "acceptance-host-child"
CHANNEL = "acceptance-host-channel"
FUNCTION_KEY = DefinitionKey("procurement.finance_projection", "1.0.0")
FUNCTION_PERMISSION = "procurement.finance_projection.invoke"
ORDER_READ = "purchase_order.read"
BUDGET_READ = "budget.read"
APPROVAL_ACTION = "approve"
WRITE_PERMISSION = "field.write"


class AcceptanceFailure(RuntimeError):
    """One named acceptance assertion failed without exposing fixture data."""

    def __init__(self, case: str) -> None:
        super().__init__(case)
        self.case = case


class ProcurementFinanceProjection(Function):
    """A read-only Function over the exact order and budget dependencies."""

    identity = FUNCTION_KEY.identity
    version = FUNCTION_KEY.version
    permission = FUNCTION_PERMISSION
    reads = (d.PurchaseOrder, d.Budget)
    result = int

    def handler(self, ctx: FunctionContext) -> int:
        order = ctx.query(d.PurchaseOrder, order=OrderBy("status"), limit=10)
        budget = ctx.query(d.Budget, order=OrderBy("ceiling"), limit=10)
        if not order.rows or not budget.rows:
            return 0
        return cast(int, order.rows[0].values["amount"]) + cast(
            int, budget.rows[0].values["reserved"]
        )


class ProjectionModule(Module):
    identity = "acceptance.host_projection"
    version = "1.0.0"
    exports = (ProcurementFinanceProjection,)


@dataclass(frozen=True, slots=True)
class ObservedState:
    orders: tuple[tuple[object, ...], ...]
    budgets: tuple[tuple[object, ...], ...]
    ledger: tuple[tuple[object, ...], ...]
    decisions: tuple[tuple[object, ...], ...]
    audit: tuple[tuple[object, ...], ...]
    resume_outcomes: tuple[tuple[object, ...], ...]
    outbox: tuple[tuple[object, ...], ...]


class ProviderProbe:
    """Count real provider calls while delegating every operation unchanged."""

    def __init__(self, inner: object) -> None:
        self.inner = inner
        self.fetch_calls = 0
        self.resolve_calls = 0
        self.begin_calls = 0

    def __getattr__(self, name: str) -> object:
        return getattr(self.inner, name)

    def fetch(self, request: object) -> object:
        self.fetch_calls += 1
        return self.inner.fetch(request)  # type: ignore[attr-defined]

    def resolve(self, ref: object, grant: object) -> object:
        self.resolve_calls += 1
        return self.inner.resolve(ref, grant)  # type: ignore[attr-defined]

    def begin(self, plan: object) -> object:
        self.begin_calls += 1
        return self.inner.begin(plan)  # type: ignore[attr-defined]


class LostFastAckUnit:
    """Commit to real SQLite, then lose one acknowledgement."""

    def __init__(self, inner: object, owner: LostFastAckProvider) -> None:
        self._inner = inner
        self._owner = owner

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    def commit(self) -> None:
        self._inner.commit()  # type: ignore[attr-defined]
        if self._owner.armed:
            self._owner.armed = False
            raise CommitOutcomeUnknown("commit acknowledgement was lost")


class LostFastAckProvider(SQLiteProvider):
    """One-shot post-commit transport failure over the actual SQLite provider."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.armed = True
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]

    def begin(self, plan: SessionPlan) -> UnitOfWork:
        return cast(UnitOfWork, LostFastAckUnit(super().begin(plan), self))


class LostResumeAckUnit(ResumeSQLiteUnit):
    """A real resume unit whose first committed acknowledgement is lost."""

    def __init__(self, *args: object) -> None:
        super().__init__(*args)  # type: ignore[arg-type]
        self.armed = True

    def commit(self) -> None:
        super().commit()
        if self.armed:
            self.armed = False
            raise CommitOutcomeUnknown("resume commit acknowledgement was lost")


class LostResumeAckProvider(ResumeSQLiteProvider):
    """Use the adapter's unit factory to inject one post-commit lost ACK."""

    def _new_unit(self, connection: sqlite3.Connection) -> ResumeSQLiteUnit:
        provider = self._provider
        return LostResumeAckUnit(
            connection,
            self.resources,
            provider.ledger_table,
            provider.decision_table,
            self.resume_table,
            provider.outbox_table,
            provider.effect_dedup,
        )


@dataclass(slots=True)
class Fixture:
    root: Path
    business: Path
    authority_path: Path
    layout: str


@dataclass(slots=True)
class RequesterHost:
    authority: AuthorityStore
    registry: SessionRegistry
    ticket: HostSession
    policy: HostPolicyAuthority
    workflow: HostActionWorkflowToolset
    function: HostFunctionToolset
    record: HostRecordToolset
    invoke: HostInvokeToolset
    provider: ProviderProbe
    raw_provider: SQLiteProvider
    resume_provider: ResumeSQLiteProvider

    def grants(self) -> SessionGrantSet:
        return self.registry.authorize(self.ticket, child=CHILD, channel=CHANNEL)

    def dispatch(self, tool: str, arguments: Mapping[str, object]) -> ToolReply:
        return self.workflow.dispatch(
            HostToolCall("acceptance-" + tool, "acceptance-use-" + tool, tool, dict(arguments)),
            self.grants(),
        )

    def close(self) -> None:
        self.workflow.close()
        self.function.close()
        self.record.close()


@dataclass(slots=True)
class ApproverHost:
    registry: SessionRegistry
    ticket: HostSession
    toolset: HostApprovalToolset

    def grants(self) -> SessionGrantSet:
        return self.registry.authorize(
            self.ticket, child="acceptance-approver-child", channel="acceptance-approver-channel"
        )

    def dispatch(self, tool: str, arguments: Mapping[str, object]) -> ToolReply:
        return self.toolset.dispatch(
            HostToolCall("acceptance-" + tool, "acceptance-use-" + tool, tool, dict(arguments)),
            self.grants(),
        )

    def close(self) -> None:
        self.toolset.close()


def check(ok: bool, case: str) -> None:
    if not ok:
        raise AcceptanceFailure(case)


def reply_body(reply: ToolReply, case: str) -> dict[str, object]:
    check(not reply.is_error, case)
    try:
        value = json.loads(reply.texts[0])
    except (IndexError, json.JSONDecodeError) as exc:
        raise AcceptanceFailure(case) from exc
    check(isinstance(value, dict), case)
    return cast(dict[str, object], value)


def expect_refusal(reply: ToolReply, case: str, *canaries: str) -> None:
    check(reply.is_error, case)
    text = " ".join(reply.texts)
    check(bool(text), case)
    for canary in canaries:
        check(canary not in text, case)


def _grant(
    authority: AuthorityStore,
    subject: str,
    operation: str,
    definition: str,
    action: str,
    *,
    scope: str = SCOPE,
    tenant: str = TENANT,
) -> None:
    authority.grant_permission(
        subject, tenant, operation, definition, action, scope, actor="acceptance-operator"
    )


def _grant_function_read(
    authority: AuthorityStore,
    subject: str,
    definition: str,
    order_field: str,
    fields: tuple[str, ...],
    *,
    scope: str = SCOPE,
) -> None:
    identity = definition
    _grant(authority, subject, "projection", identity, "projection", scope=scope)
    for field in fields:
        _grant(authority, subject, "projection", identity, field, scope=scope)
    _grant(authority, subject, "order", identity, "order", scope=scope)
    _grant(authority, subject, "order", identity, order_field, scope=scope)
    _grant(authority, subject, "cursor", identity, "cursor", scope=scope)
    _grant(authority, subject, "predicate", identity, "predicate", scope=scope)


def _provision_authority(path: Path) -> None:
    authority = AuthorityStore(path)
    authority.initialize()
    authority.create_tenant(TENANT, "Tenant A", actor="acceptance-operator")
    authority.create_tenant(database.FOREIGN_TENANT, "Tenant B", actor="acceptance-operator")
    subjects = (
        REQUESTER,
        APPROVER,
        FUNCTION_ONLY,
        NO_FIELD_WRITE,
        NO_DELEGATION,
        NO_BUDGET_READ,
        WRONG_SCOPE,
        "tenant-b-requester",
    )
    for subject in subjects:
        authority.create_account(
            subject,
            subject + "@example.test",
            actor="acceptance-operator",
            credential_hash="fixture",
        )
        tenant = database.FOREIGN_TENANT if subject == "tenant-b-requester" else TENANT
        authority.add_membership(subject, tenant, actor="acceptance-operator")

    for subject in (REQUESTER, NO_FIELD_WRITE, NO_DELEGATION, NO_BUDGET_READ, WRONG_SCOPE):
        scope = "other-scope" if subject == WRONG_SCOPE else SCOPE
        for operation, definition, action in (
            ("query", d.ORDER, "read"),
            ("query", d.BUDGET, "read"),
            ("invoke", d.ROOT, APPROVAL_ACTION),
            ("invoke", d.RESERVE, "reserve"),
            ("record", d.ROOT, APPROVAL_ACTION),
        ):
            if subject == NO_DELEGATION and (operation, definition) == ("invoke", d.RESERVE):
                continue
            if subject == NO_BUDGET_READ and (operation, definition) == ("query", d.BUDGET):
                continue
            _grant(authority, subject, operation, definition, action, scope=scope)
        if subject != NO_FIELD_WRITE:
            _grant(authority, subject, "write", d.ORDER, "status", scope=scope)
            _grant(authority, subject, "write", d.BUDGET, "reserved", scope=scope)
        _grant(authority, subject, "function", FUNCTION_KEY.identity, "invoke", scope=scope)
        for definition, order_field, fields in (
            (d.ORDER, "status", ("status", "amount")),
            (d.BUDGET, "ceiling", ("ceiling", "reserved")),
        ):
            _grant_function_read(authority, subject, definition, order_field, fields, scope=scope)

    for definition, action in ((d.ORDER, "read"), (d.BUDGET, "read")):
        _grant(authority, FUNCTION_ONLY, "query", definition, action)
    _grant(authority, FUNCTION_ONLY, "function", FUNCTION_KEY.identity, "invoke")
    for definition, order_field, fields in (
        (d.ORDER, "status", ("status", "amount")),
        (d.BUDGET, "ceiling", ("ceiling", "reserved")),
    ):
        _grant_function_read(authority, FUNCTION_ONLY, definition, order_field, fields)

    for operation, definition, action in (("approval", d.ROOT, APPROVAL_ACTION),):
        _grant(authority, APPROVER, operation, definition, action)
    authority.grant_role(APPROVER, TENANT, d.APPROVAL_ROLE, SCOPE, actor="acceptance-operator")

    foreign = "tenant-b-requester"
    for operation, definition, action in (
        ("query", d.ORDER, "read"),
        ("query", d.BUDGET, "read"),
        ("invoke", d.ROOT, APPROVAL_ACTION),
        ("invoke", d.RESERVE, "reserve"),
        ("record", d.ROOT, APPROVAL_ACTION),
        ("write", d.ORDER, "status"),
        ("write", d.BUDGET, "reserved"),
    ):
        _grant(authority, foreign, operation, definition, action, tenant=database.FOREIGN_TENANT)


def _add_canaries(path: Path, layout: str) -> None:
    with closing(sqlite3.connect(path)) as connection:
        if layout == "standard":
            connection.execute(
                "INSERT INTO purchase_orders "
                "(id, tenant, scope, status, amount, created_at, version) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("PO-SCOPE-CANARY", TENANT, "scope-canary", "CANARY_SCOPE_SENTINEL", 11, 3, 1),
            )
        else:
            connection.execute(
                "INSERT INTO procurement_orders "
                "(order_key, tenant_code, scope_code, state, face_value, created_at, revision_no) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("PO-SCOPE-CANARY", TENANT, "scope-canary", "CANARY_SCOPE_SENTINEL", 11, 3, 1),
            )
        connection.commit()


def make_fixture(root: Path, name: str, *, amount: int, layout: str) -> Fixture:
    case_root = root / name
    case_root.mkdir(parents=True, exist_ok=True)
    path = database.build_database(case_root / "business.sqlite3", amount=amount)
    if layout == "field_remap":
        with closing(sqlite3.connect(path)) as connection:
            for statement in (
                "ALTER TABLE purchase_orders RENAME TO procurement_orders",
                "ALTER TABLE procurement_orders RENAME COLUMN id TO order_key",
                "ALTER TABLE procurement_orders RENAME COLUMN tenant TO tenant_code",
                "ALTER TABLE procurement_orders RENAME COLUMN scope TO scope_code",
                "ALTER TABLE procurement_orders RENAME COLUMN status TO state",
                "ALTER TABLE procurement_orders RENAME COLUMN amount TO face_value",
                "ALTER TABLE procurement_orders RENAME COLUMN version TO revision_no",
                "ALTER TABLE budgets RENAME TO finance_budgets",
                "ALTER TABLE finance_budgets RENAME COLUMN id TO budget_key",
                "ALTER TABLE finance_budgets RENAME COLUMN tenant TO tenant_code",
                "ALTER TABLE finance_budgets RENAME COLUMN scope TO scope_code",
                "ALTER TABLE finance_budgets RENAME COLUMN ceiling TO cap_value",
                "ALTER TABLE finance_budgets RENAME COLUMN reserved TO reserved_value",
                "ALTER TABLE finance_budgets RENAME COLUMN version TO revision_no",
            ):
                connection.execute(statement)
            connection.commit()
    elif layout != "standard":
        raise ValueError("unknown layout")
    _add_canaries(path, layout)
    authority_path = case_root / "authority.sqlite3"
    _provision_authority(authority_path)
    return Fixture(case_root, path, authority_path, layout)


def _field_codecs(path: Path) -> tuple[ValueCodec, ...]:
    order_schema = LogicalSchema(
        wiring.ORDER_KEY,
        d.PurchaseOrder,
        {
            "status": FieldSpec(lambda value: type(value) is str),
            "amount": FieldSpec(lambda value: type(value) is int),
        },
    )
    budget_schema = LogicalSchema(
        wiring.BUDGET_KEY,
        d.Budget,
        {
            "ceiling": FieldSpec(lambda value: type(value) is int),
            "reserved": FieldSpec(lambda value: type(value) is int),
        },
    )
    order = ValueCodec.bind(
        order_schema,
        types={"status": LogicalType.TEXT, "amount": LogicalType.INTEGER},
        columns={"status": "state", "amount": "face_value"},
        table="procurement_orders",
        storage=StorageProfile.SQLITE,
    )
    budget = ValueCodec.bind(
        budget_schema,
        types={"ceiling": LogicalType.INTEGER, "reserved": LogicalType.INTEGER},
        columns={"ceiling": "cap_value", "reserved": "reserved_value"},
        table="finance_budgets",
        storage=StorageProfile.SQLITE,
    )
    return order, budget


def make_raw_provider(fixture: Fixture, *, lost_fast_ack: bool = False) -> SQLiteProvider:
    if fixture.layout == "standard":
        if lost_fast_ack:
            return LostFastAckProvider(
                fixture.business,
                wiring.SESSION,
                (
                    ResourceBinding(
                        d.ORDER,
                        "1.0.0",
                        "purchase_orders",
                        ("status", "amount"),
                        tenant_column="tenant",
                        scope_column="scope",
                    ),
                    ResourceBinding(
                        d.BUDGET,
                        "1.0.0",
                        "budgets",
                        ("ceiling", "reserved"),
                        tenant_column="tenant",
                        scope_column="scope",
                    ),
                ),
                effect_dedup=wiring.SESSION,
            )
        return wiring.sqlite_provider(fixture.business)
    return SQLiteProvider(
        fixture.business,
        wiring.SESSION,
        (
            ResourceBinding(
                d.ORDER,
                "1.0.0",
                "procurement_orders",
                ("state", "face_value"),
                key_column="order_key",
                version_column="revision_no",
                tenant_column="tenant_code",
                scope_column="scope_code",
            ),
            ResourceBinding(
                d.BUDGET,
                "1.0.0",
                "finance_budgets",
                ("cap_value", "reserved_value"),
                key_column="budget_key",
                version_column="revision_no",
                tenant_column="tenant_code",
                scope_column="scope_code",
            ),
        ),
        effect_dedup=wiring.SESSION,
    )


def _provider(fixture: Fixture, raw: SQLiteProvider) -> object:
    if fixture.layout == "standard":
        return raw
    return TypedProvider(raw, _field_codecs(fixture.business), database=fixture.business)


def _read_resources() -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            wiring.ORDER_KEY,
            d.PurchaseOrder,
            (PermissionClaim(d.ORDER, "read", ORDER_READ),),
            (SCOPE,),
            ("status", "amount"),
            OrderBy("status"),
        ),
        ReadResource(
            wiring.BUDGET_KEY,
            d.Budget,
            (PermissionClaim(d.BUDGET, "read", BUDGET_READ),),
            (SCOPE,),
            ("ceiling", "reserved"),
            OrderBy("ceiling"),
        ),
    )


def _function_graph():
    return link(
        load(
            ModuleDeclarations(
                d.Procurement,
                (
                    d.PurchaseOrder,
                    d.ApprovePurchaseOrder,
                    d.OrderApprovedPayload,
                    d.NotifyWarehouse,
                ),
            ),
            ModuleDeclarations(d.Finance, (d.Budget, d.ReserveBudget)),
            ModuleDeclarations(ProjectionModule, (ProcurementFinanceProjection,)),
        )
    )


def _function_contract(provider: object) -> HostFunctionReadContract:
    graph = _function_graph()
    published = snapshot(graph)
    bound = bind_function(published, FUNCTION_KEY)
    result_codec = FieldCodec(
        "result", LogicalType.INTEGER, lambda value: type(value) is int, True, False
    )
    contract = bind_function_contract(graph, bound, {}, result_codec, storage=StorageProfile.SQLITE)
    authority = HostReadAuthority(
        (
            HostReadResource(
                wiring.ORDER_KEY,
                ORDER_READ,
                (SCOPE,),
                frozenset({"projection", "predicate", "order", "cursor"}),
                {"projection": ("status", "amount"), "order": ("status",)},
            ),
            HostReadResource(
                wiring.BUDGET_KEY,
                BUDGET_READ,
                (SCOPE,),
                frozenset({"projection", "predicate", "order", "cursor"}),
                {"projection": ("ceiling", "reserved"), "order": ("ceiling",)},
            ),
        ),
        (),
        (HostFunctionGrant(FUNCTION_KEY, FUNCTION_PERMISSION, (SCOPE,)),),
    )
    return HostFunctionReadContract(
        published,
        graph,
        bound,
        contract,
        authority,
        cast(FunctionReadProvider, provider),
        audit_recorder=recorder_for_provider(provider),
    )


def _invoke_contract(
    provider: object, action_key: DefinitionKey, graph: object, bound: object
) -> InvokeContract:
    return InvokeContract(
        action=action_key,
        order=wiring.ORDER_KEY,
        budget=wiring.BUDGET_KEY,
        linked=graph,  # type: ignore[arg-type]
        bound=bound,  # type: ignore[arg-type]
        provider=provider,  # type: ignore[arg-type]
        claims=(
            PermissionClaim(d.ROOT, APPROVAL_ACTION, d.APPROVE_PERMISSION),
            PermissionClaim(d.RESERVE, "reserve", d.RESERVE_PERMISSION),
        ),
        read_claims={
            wiring.ORDER_KEY: PermissionClaim(d.ORDER, "read", ORDER_READ),
            wiring.BUDGET_KEY: PermissionClaim(d.BUDGET, "read", BUDGET_READ),
        },
        write_claims={
            wiring.ORDER_KEY: (PermissionClaim(d.ORDER, "status", WRITE_PERMISSION),),
            wiring.BUDGET_KEY: (PermissionClaim(d.BUDGET, "reserved", WRITE_PERMISSION),),
        },
        record_claim=PermissionClaim(d.ROOT, APPROVAL_ACTION, EXECUTION_READ_PERMISSION),
        scopes=(SCOPE,),
        currency="USD",
        amount_parameter=None,
        audit_recorder=recorder_for_provider(provider),
    )


def make_requester(
    fixture: Fixture,
    *,
    subject: str = REQUESTER,
    tenant: str = TENANT,
    default_next: bool = False,
    provider_override: SQLiteProvider | None = None,
    resume_override: ResumeSQLiteProvider | None = None,
    pin_mode: str = "complete",
    clock: Callable[[], float] | None = None,
) -> RequesterHost:
    authority = AuthorityStore(fixture.authority_path)
    registry = (
        SessionRegistry(authority) if clock is None else SessionRegistry(authority, clock=clock)
    )
    ticket = registry.open(LoginIdentity(subject, 1), tenant=tenant, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    raw = provider_override if provider_override is not None else make_raw_provider(fixture)
    engine_provider = ProviderProbe(_provider(fixture, raw))
    read = HostReadToolset(cast(ResolvableProvider, engine_provider), _read_resources())

    current = wiring.newer_default_graph() if default_next else wiring.current_graph()
    action_key = wiring.ROOT_NEXT_KEY if default_next else wiring.ROOT_KEY
    bound_current = wiring.bound_next(current) if default_next else wiring.bound_root(current)
    invoke = HostInvokeToolset(
        read, _invoke_contract(engine_provider, action_key, current, bound_current)
    )
    business = HostBusinessToolset(read, invoke)

    pinned_graph = wiring.current_graph()
    newer_graph = wiring.newer_default_graph()
    pinned_bound = wiring.bound_root(pinned_graph)
    newer_bound = wiring.bound_next(newer_graph)
    if pin_mode == "missing":
        revisions = (newer_graph,)
        bindings = {wiring.ROOT_NEXT_KEY: newer_bound}
    elif pin_mode == "complete":
        revisions = (pinned_graph, newer_graph)
        bindings = {wiring.ROOT_KEY: pinned_bound, wiring.ROOT_NEXT_KEY: newer_bound}
    else:
        raise ValueError("unknown pin mode")

    resume_provider = resume_override or ResumeSQLiteProvider(raw)
    resume = HostResumeToolset(
        ResumeContract(
            invoke,
            resume_provider,
            authority,
            approval_action=APPROVAL_ACTION,
            revisions=revisions,
            bindings=bindings,
        )
    )
    workflow = HostActionWorkflowToolset(business, resume)
    workflow.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)

    function = HostFunctionToolset(_function_contract(engine_provider))
    function.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    record = HostRecordToolset(
        RecordContract(
            action=action_key,
            provider=resume_provider,
            claim=PermissionClaim(d.ROOT, APPROVAL_ACTION, EXECUTION_READ_PERMISSION),
            audit_recorder=recorder_for_provider(resume_provider),
            scopes=(SCOPE,),
        )
    )
    record.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return RequesterHost(
        authority,
        registry,
        ticket,
        policy,
        workflow,
        function,
        record,
        invoke,
        engine_provider,
        raw,
        resume_provider,
    )


def make_approver(
    fixture: Fixture,
    provider: ResumeSQLiteProvider,
    *,
    subject: str = APPROVER,
    tenant: str = TENANT,
) -> ApproverHost:
    authority = AuthorityStore(fixture.authority_path)
    registry = SessionRegistry(authority)
    child = "acceptance-approver-child"
    channel = "acceptance-approver-channel"
    ticket = registry.open(LoginIdentity(subject, 1), tenant=tenant, child=child, channel=channel)
    toolset = HostApprovalToolset(
        ApprovalContract(
            action=wiring.ROOT_KEY,
            action_name=APPROVAL_ACTION,
            provider=provider,
            scopes=(SCOPE,),
            audit_recorder=recorder_for_provider(provider),
        )
    )
    toolset.bind(ticket, child=child, channel=channel, policy=HostPolicyAuthority(registry))
    return ApproverHost(registry, ticket, toolset)


def call_function(host: RequesterHost) -> dict[str, object]:
    return reply_body(
        host.function.dispatch(
            HostToolCall(
                "acceptance-function",
                "acceptance-function-use",
                FUNCTION_TOOL_NAME,
                {"arguments": {}},
            ),
            host.grants(),
        ),
        "function_call",
    )


def handle_keys(host: RequesterHost) -> tuple[str, str]:
    order = reply_body(
        host.dispatch(QUERY_TOOL_NAME, {"definition": d.ORDER, "limit": 10, "count": True}),
        "read_order",
    )
    budget = reply_body(
        host.dispatch(QUERY_TOOL_NAME, {"definition": d.BUDGET, "limit": 10, "count": True}),
        "read_budget",
    )
    order_rows = cast(list[object], order["rows"])
    budget_rows = cast(list[object], budget["rows"])
    visible_order = next(
        cast(dict[str, object], row)
        for row in order_rows
        if cast(dict[str, object], row)["key"] == "PO-1"
    )
    visible_budget = next(
        cast(dict[str, object], row)
        for row in budget_rows
        if cast(dict[str, object], row)["key"] == "B-1"
    )
    return cast(str, visible_order["handle"]), cast(str, visible_budget["handle"])


def invoke_host(
    host: RequesterHost, order: str, budget: str, request_key: str
) -> dict[str, object]:
    return reply_body(
        host.dispatch(
            INVOKE_TOOL_NAME,
            {
                "order_handle": order,
                "budget_handle": budget,
                "reason": "budget approval requested",
                "request_key": request_key,
            },
        ),
        "action_invoke",
    )


def approve_execution(fixture: Fixture, provider: ResumeSQLiteProvider, execution_id: str) -> None:
    approver = make_approver(fixture, provider)
    try:
        pending = reply_body(
            approver.dispatch(PENDING_TOOL_NAME, {"execution_id": execution_id}),
            "approval_pending",
        )
        decision = reply_body(
            approver.dispatch(
                DECIDE_TOOL_NAME,
                {
                    "execution_id": execution_id,
                    "intent_fingerprint": pending["intent_fingerprint"],
                    "decision": "approve",
                    "reason": "finance confirmed budget",
                },
            ),
            "approval_decision",
        )
        check(decision.get("decision") == "APPROVE", "approval_decision")
    finally:
        approver.close()


def record_reply(host: RequesterHost, request_key: str) -> dict[str, object]:
    return reply_body(
        host.record.dispatch(
            HostToolCall(
                "acceptance-record",
                "acceptance-record-use",
                RECORD_TOOL_NAME,
                {"request_key": request_key},
            ),
            host.grants(),
        ),
        "record_reconcile",
    )
