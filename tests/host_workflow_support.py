"""File-backed host fixture for Procurement–Finance approval workflow tests."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from codology import EXECUTION_READ_PERMISSION, link, load, snapshot
from codology.actions.binding import bind_action
from codology.actions.engine import HandlerCtx
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit
from codology.declarations import Action, Approval, CommitRequirement, Module, ObjectRef, Param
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
from codology.host.business import QUERY_TOOL_NAME, HostReadToolset, ReadResource
from codology.host.invoke import HostBusinessToolset, HostInvokeToolset, InvokeContract
from codology.host.rpc import HostToolCall, ToolReply
from codology.host.workflow import (
    RESUME_TOOL_NAME,
    HostActionWorkflowToolset,
    HostResumeToolset,
    ResumeContract,
)
from codology.model.linking import LinkedDeclarations
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey
from codology.money import MinorMoney
from codology.read.query import OrderBy
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    APPROVE_PERMISSION,
    BUDGET_KEY,
    LIMIT_KEY,
    ORDER_KEY,
    READ_BUDGET,
    READ_LIMIT,
    READ_ORDER,
    RESERVE_KEY,
    RESERVE_PERMISSION,
    SCOPE,
    deployment,
    sqlite_provider,
)
from examples.procurement_finance import runtime

NEXT_APPROVE_KEY = DefinitionKey(APPROVE_KEY.identity, "2.0.0")
SUBJECT = "procurement-requester"
APPROVER = "finance-approver"
CHILD = "procurement-child"
CHANNEL = "procurement-channel"
REQUEST_KEY = "procurement-approval-1"
AMOUNT = 40_000
_COUNTS = {"root": 0, "child": 0}
_reserve_hook: Callable[[int], None] | None = None


class WaitingApprove(Action):
    """The existing Procurement handler with a declared approval condition."""

    identity = APPROVE_KEY.identity
    version = APPROVE_KEY.version
    order: ObjectRef[runtime.PurchaseOrder]
    budget: ObjectRef[runtime.Budget]
    limit: ObjectRef[runtime.BudgetLimit]
    reason: str
    amount: MinorMoney
    reads = (runtime.PurchaseOrder, runtime.Budget, runtime.BudgetLimit)
    writes = (runtime.PurchaseOrder,)
    calls = (RESERVE_KEY.identity,)
    permission = APPROVE_PERMISSION
    commitRequirement = CommitRequirement.ATOMIC
    approval = Approval.conditional(
        when=Param("reason") != "",
        role="finance_director",
        self_approval=False,
    )

    def handler(
        self,
        ctx: HandlerCtx,
        order: runtime.PurchaseOrder,
        budget: runtime.Budget,
        limit: runtime.BudgetLimit,
        reason: str,
        amount: MinorMoney,
    ) -> None:
        _COUNTS["root"] += 1
        runtime.ApprovePurchaseOrder.handler(
            cast(runtime.ApprovePurchaseOrder, self), ctx, order, budget, limit, reason, amount
        )


class WaitingApproveNext(WaitingApprove):
    identity = NEXT_APPROVE_KEY.identity
    version = NEXT_APPROVE_KEY.version
    order: ObjectRef[runtime.PurchaseOrder]
    budget: ObjectRef[runtime.Budget]
    limit: ObjectRef[runtime.BudgetLimit]
    reason: str
    amount: MinorMoney

    def handler(
        self,
        ctx: HandlerCtx,
        order: runtime.PurchaseOrder,
        budget: runtime.Budget,
        limit: runtime.BudgetLimit,
        reason: str,
        amount: MinorMoney,
    ) -> None:
        WaitingApprove.handler(self, ctx, order, budget, limit, reason, amount)


class CountingReserve(Action):
    identity = RESERVE_KEY.identity
    version = RESERVE_KEY.version
    budget: ObjectRef[runtime.Budget]
    limit: ObjectRef[runtime.BudgetLimit]
    amount: MinorMoney
    expectedVersion: int
    reads = (runtime.Budget, runtime.BudgetLimit)
    writes = (runtime.Budget,)
    permission = RESERVE_PERMISSION

    def handler(
        self,
        ctx: HandlerCtx,
        budget: runtime.Budget,
        limit: runtime.BudgetLimit,
        amount: MinorMoney,
        expectedVersion: int,
    ) -> None:
        _COUNTS["child"] += 1
        runtime.ReserveBudget.handler(
            cast(runtime.ReserveBudget, self), ctx, budget, limit, amount, expectedVersion
        )
        if _reserve_hook is not None:
            _reserve_hook(_COUNTS["child"])


class Procurement(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (runtime.PurchaseOrder, WaitingApprove)


class ProcurementNext(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (runtime.PurchaseOrder, WaitingApproveNext)


class Finance(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (runtime.Budget, runtime.BudgetLimit, CountingReserve)


@dataclass(slots=True)
class Requester:
    registry: SessionRegistry
    authority: AuthorityStore
    ticket: HostSession
    toolset: HostActionWorkflowToolset
    business: Path
    provider: SQLiteProvider
    invoke_toolset: HostInvokeToolset
    resume_provider: ResumeSQLiteProvider

    def grants(self) -> SessionGrantSet:
        return self.registry.authorize(self.ticket, child=CHILD, channel=CHANNEL)

    def dispatch(self, tool: str, arguments: dict[str, object]) -> ToolReply:
        return self.toolset.dispatch(
            HostToolCall("call-" + tool, "toolu-" + tool, tool, arguments), self.grants()
        )

    def handles(self) -> tuple[str, str]:
        order = _body(
            self.dispatch(
                QUERY_TOOL_NAME,
                {"definition": ORDER_KEY.identity, "limit": 10, "count": True},
            )
        )["rows"]
        budget = _body(
            self.dispatch(
                QUERY_TOOL_NAME,
                {"definition": BUDGET_KEY.identity, "limit": 10, "count": True},
            )
        )["rows"]
        order_handle = cast(dict[str, object], cast(list[object], order)[0])["handle"]
        budget_handle = cast(dict[str, object], cast(list[object], budget)[0])["handle"]
        assert isinstance(order_handle, str) and isinstance(budget_handle, str)
        return order_handle, budget_handle

    def limit_handle(self) -> str:
        rows = _body(
            self.dispatch(
                QUERY_TOOL_NAME,
                {"definition": LIMIT_KEY.identity, "limit": 10, "count": True},
            )
        )["rows"]
        handle = cast(dict[str, object], cast(list[object], rows)[0])["handle"]
        assert isinstance(handle, str)
        return handle


def _graph(*, next_default: bool = False) -> LinkedDeclarations:
    procurement = ProcurementNext if next_default else Procurement
    root_action = WaitingApproveNext if next_default else WaitingApprove
    return link(
        load(
            ModuleDeclarations(procurement, (runtime.PurchaseOrder, root_action)),
            ModuleDeclarations(Finance, (runtime.Budget, runtime.BudgetLimit, CountingReserve)),
        )
    )


def _contract(provider: SQLiteProvider, *, next_default: bool = False) -> InvokeContract:
    current = NEXT_APPROVE_KEY if next_default else APPROVE_KEY
    graph = _graph(next_default=next_default)
    bound = bind_action(snapshot(graph), deployment(), current)
    return InvokeContract(
        action=current,
        order=ORDER_KEY,
        budget=BUDGET_KEY,
        limit=LIMIT_KEY,
        linked=graph,
        bound=bound,
        provider=provider,
        claims=(
            PermissionClaim(APPROVE_KEY.identity, "approve", APPROVE_PERMISSION),
            PermissionClaim(RESERVE_KEY.identity, "reserve", RESERVE_PERMISSION),
        ),
        read_claims={
            ORDER_KEY: PermissionClaim(ORDER_KEY.identity, "read", READ_ORDER),
            BUDGET_KEY: PermissionClaim(BUDGET_KEY.identity, "read", READ_BUDGET),
            LIMIT_KEY: PermissionClaim(LIMIT_KEY.identity, "read", READ_LIMIT),
        },
        write_claims={
            ORDER_KEY: (
                PermissionClaim(ORDER_KEY.identity, "status", "field.write"),
                PermissionClaim(ORDER_KEY.identity, "approved_amount", "field.write"),
            ),
            BUDGET_KEY: (
                PermissionClaim(BUDGET_KEY.identity, "reserved", "field.write"),
                PermissionClaim(BUDGET_KEY.identity, "available_after_reservation", "field.write"),
                PermissionClaim(BUDGET_KEY.identity, "available_source_key", "field.write"),
                PermissionClaim(BUDGET_KEY.identity, "available_source_revision", "field.write"),
                PermissionClaim(
                    BUDGET_KEY.identity, "available_source_ceiling_minor", "field.write"
                ),
                PermissionClaim(
                    BUDGET_KEY.identity, "available_reserved_after_minor", "field.write"
                ),
            ),
        },
        currency="USD",
        record_claim=PermissionClaim(APPROVE_KEY.identity, "approve", EXECUTION_READ_PERMISSION),
        scopes=(SCOPE,),
    )


def _resources() -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            ORDER_KEY,
            runtime.PurchaseOrder,
            (PermissionClaim(ORDER_KEY.identity, "read", READ_ORDER),),
            (SCOPE,),
            ("status", "approved_amount"),
            OrderBy("id"),
        ),
        ReadResource(
            BUDGET_KEY,
            runtime.Budget,
            (PermissionClaim(BUDGET_KEY.identity, "read", READ_BUDGET),),
            (SCOPE,),
            ("ceiling", "reserved"),
            OrderBy("id"),
        ),
        ReadResource(
            LIMIT_KEY,
            runtime.BudgetLimit,
            (PermissionClaim(LIMIT_KEY.identity, "read", READ_LIMIT),),
            (SCOPE,),
            ("budget_key", "ceiling"),
            OrderBy("id"),
        ),
    )


def _authority(root: Path) -> AuthorityStore:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_tenant("tenant-a", "Tenant A", actor="operator")
    for subject in (SUBJECT, APPROVER):
        authority.create_account(
            subject, subject + "@example.test", actor="operator", credential_hash="hash"
        )
        authority.add_membership(subject, "tenant-a", actor="operator")
    authority.grant_permission(
        APPROVER,
        "tenant-a",
        "approval",
        APPROVE_KEY.identity,
        "approve",
        SCOPE,
        actor="operator",
    )
    authority.grant_role(APPROVER, "tenant-a", "finance_director", SCOPE, actor="operator")
    for operation, definition, action in (
        ("query", ORDER_KEY.identity, "read"),
        ("query", BUDGET_KEY.identity, "read"),
        ("invoke", APPROVE_KEY.identity, "approve"),
        ("query", LIMIT_KEY.identity, "read"),
        ("write", BUDGET_KEY.identity, "available_after_reservation"),
        ("write", BUDGET_KEY.identity, "available_source_key"),
        ("write", BUDGET_KEY.identity, "available_source_revision"),
        ("write", BUDGET_KEY.identity, "available_source_ceiling_minor"),
        ("write", BUDGET_KEY.identity, "available_reserved_after_minor"),
        ("invoke", RESERVE_KEY.identity, "reserve"),
        ("write", ORDER_KEY.identity, "status"),
        ("write", ORDER_KEY.identity, "approved_amount"),
        ("write", BUDGET_KEY.identity, "reserved"),
        ("record", APPROVE_KEY.identity, "approve"),
    ):
        authority.grant_permission(
            SUBJECT, "tenant-a", operation, definition, action, SCOPE, actor="operator"
        )
    return authority


def _create_approval_schema(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE approval_decisions (
                callback_key TEXT PRIMARY KEY,
                execution_id TEXT NOT NULL,
                approval_id TEXT NOT NULL,
                decision TEXT NOT NULL,
                intent_fingerprint TEXT NOT NULL,
                reason TEXT NOT NULL,
                principal TEXT NOT NULL,
                approval TEXT NOT NULL,
                authority_revision TEXT,
                recorded_at TEXT NOT NULL
            );
            CREATE TABLE approval_audit (
                attempt_id TEXT PRIMARY KEY,
                callback_key TEXT NOT NULL,
                execution_id TEXT NOT NULL,
                principal TEXT NOT NULL,
                code TEXT NOT NULL,
                detail TEXT,
                decision TEXT,
                intent_fingerprint TEXT,
                recorded_at TEXT NOT NULL
            );
            CREATE TABLE approval_resume_outcomes (
                callback_key TEXT PRIMARY KEY,
                execution_id TEXT NOT NULL,
                outcome TEXT NOT NULL,
                detail TEXT,
                recorded_at TEXT NOT NULL
            );
            """
        )


class _ResumeSQLiteProviderHook(ResumeSQLiteProvider):
    def __init__(self, provider: SQLiteProvider, before_resume_unit: Callable[[], None]) -> None:
        super().__init__(provider)
        self._before_resume_unit = before_resume_unit

    def _new_unit(self, connection: sqlite3.Connection) -> ResumeSQLiteUnit:
        unit = super()._new_unit(connection)
        self._before_resume_unit()
        return unit


def open_requester(
    root: Path,
    *,
    authority: AuthorityStore | None = None,
    business: Path | None = None,
    next_default: bool = False,
    resume_unit_hook: Callable[[], None] | None = None,
) -> Requester:
    from conformance.fixtures import build_database

    authority_store = authority if authority is not None else _authority(root)
    if business is None:
        business_path = build_database(root / "business.sqlite3")
        _create_approval_schema(business_path)
    else:
        business_path = business
    registry = SessionRegistry(authority_store)
    ticket = registry.open(
        LoginIdentity(SUBJECT, 1), tenant="tenant-a", child=CHILD, channel=CHANNEL
    )
    policy = HostPolicyAuthority(registry)
    provider = sqlite_provider(business_path)
    read = HostReadToolset(provider, _resources())
    invoke = HostInvokeToolset(read, _contract(provider, next_default=next_default))
    business_tools = HostBusinessToolset(read, invoke)
    resume_provider = (
        ResumeSQLiteProvider(provider)
        if resume_unit_hook is None
        else _ResumeSQLiteProviderHook(provider, resume_unit_hook)
    )
    pinned_graph = _graph()
    pinned_bound = bind_action(snapshot(pinned_graph), deployment(), APPROVE_KEY)
    revisions = (pinned_graph,)
    bindings = {APPROVE_KEY: pinned_bound}
    if next_default:
        revisions = (pinned_graph, invoke.contract.linked)
        bindings[NEXT_APPROVE_KEY] = invoke.contract.bound
    resume = HostResumeToolset(
        ResumeContract(
            invoke,
            resume_provider,
            authority_store,
            approval_action="approve",
            revisions=revisions,
            bindings=bindings,
        )
    )
    toolset = HostActionWorkflowToolset(business_tools, resume)
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return Requester(
        registry,
        authority_store,
        ticket,
        toolset,
        business_path,
        provider,
        invoke,
        resume_provider,
    )


def open_approver(
    authority: AuthorityStore, provider: ResumeSQLiteProvider
) -> tuple[HostApprovalToolset, SessionGrantSet]:
    registry = SessionRegistry(authority)
    child = "finance-approver-child"
    channel = "finance-approver-channel"
    ticket = registry.open(
        LoginIdentity(APPROVER, 1), tenant="tenant-a", child=child, channel=channel
    )
    toolset = HostApprovalToolset(
        ApprovalContract(
            action=APPROVE_KEY,
            action_name="approve",
            provider=provider,
            scopes=(SCOPE,),
        )
    )
    toolset.bind(ticket, child=child, channel=channel, policy=HostPolicyAuthority(registry))
    return toolset, registry.authorize(ticket, child=child, channel=channel)


def _body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False, reply.texts
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def rows(path: Path, statement: str) -> list[tuple[object, ...]]:
    with sqlite3.connect(path) as connection:
        return connection.execute(statement).fetchall()


def order_state(path: Path) -> tuple[object, ...]:
    return rows(
        path,
        "SELECT status, approved_amount, version FROM purchase_orders "
        "WHERE tenant = 'tenant-a' AND id = 'PO-1'",
    )[0]


def budget_state(path: Path) -> tuple[object, ...]:
    return rows(
        path,
        "SELECT reserved, version FROM budgets WHERE tenant = 'tenant-a' AND id = 'B-1'",
    )[0]


def ledger_state(path: Path) -> list[tuple[object, ...]]:
    return rows(
        path,
        "SELECT tenant, principal, action, request_key, status FROM request_ledger "
        "ORDER BY request_key",
    )


def outbox_state(path: Path) -> list[tuple[object, ...]]:
    table = rows(
        path,
        "SELECT name FROM sqlite_master WHERE type='table' AND name='outbox'",
    )
    return (
        []
        if not table
        else rows(
            path,
            "SELECT id, dedup_id, payload, status FROM outbox ORDER BY id",
        )
    )


def handler_counts() -> dict[str, int]:
    return dict(_COUNTS)


def reset_handler_counts() -> None:
    global _reserve_hook
    _COUNTS.update(root=0, child=0)
    _reserve_hook = None


def set_reserve_hook(hook: Callable[[int], None] | None) -> None:
    """Install a hook fired after the reserve child registers its plan."""
    global _reserve_hook
    _reserve_hook = hook


__all__ = [
    "AMOUNT",
    "APPROVE_KEY",
    "APPROVER",
    "CHILD",
    "DECIDE_TOOL_NAME",
    "NEXT_APPROVE_KEY",
    "PENDING_TOOL_NAME",
    "REQUEST_KEY",
    "RESUME_TOOL_NAME",
    "SCOPE",
    "SUBJECT",
    "Requester",
    "budget_state",
    "handler_counts",
    "open_approver",
    "open_requester",
    "order_state",
    "outbox_state",
    "reset_handler_counts",
    "rows",
    "ledger_state",
]
