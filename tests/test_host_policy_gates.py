"""Deterministic conformance of live host policy at each business and approval gate.

Every case uses the real authority store, the real session registry, the shipped
engine/provider path and the exact toolsets already served over the host RPC
channel. Hand-framed calls are used only for the deterministic refusal matrix;
the closing positive and revocation evidence is the real OMP turn in
``test_host_policy_gates_live.py``. Independent SQLite reads and a write observer
check that a refusal never runs a handler, commits a business write or leaks a
row, count, cursor, execution id or backend error.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from host_approval_support import (
    APPROVER,
    REQUESTER,
    SCOPE,
    TENANT,
    approver_toolset,
    decide,
    enter_pending,
    expect_refused,
    open_session,
    read_awaiting_state,
    read_pending,
    read_state,
    reply_body,
    request_resume,
    requester_toolset,
)
from host_approval_support import (
    provision as provision_break_glass,
)
from host_s9_support import (
    CHANNEL as ROUTE_CHANNEL,
)
from host_s9_support import (
    CHILD as ROUTE_CHILD,
)
from host_s9_support import (
    FUNCTION_KEY,
    ROUTE_MIDDLE_KEY,
    ROUTE_SOURCE_KEY,
    ROUTE_TARGET_KEY,
    ROUTE_TENANT,
)
from host_s9_support import (
    SCOPE as ROUTE_SCOPE,
)
from host_s9_support import (
    build as build_route_fixture,
)

from codology import EXECUTION_READ_PERMISSION, link, load
from codology.actions.binding import bind_action
from codology.actions.engine import HandlerCtx
from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.declarations import Action, CommitRequirement, Module, ObjectRef
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.session import (
    IDLE_TIMEOUT_SECONDS,
    HostSession,
    SessionGrantSet,
    SessionRegistry,
)
from codology.host.authority.store import AuthorityStore
from codology.host.business import (
    QUERY_TOOL_NAME,
    RESOLVE_TOOL_NAME,
    HostReadToolset,
    ReadResource,
)
from codology.host.invoke import INVOKE_TOOL_NAME, HostInvokeToolset, InvokeContract
from codology.host.read.function import FUNCTION_TOOL_NAME, HostFunctionToolset
from codology.host.records import RECORD_TOOL_NAME, HostRecordToolset, RecordContract
from codology.host.rpc import HostToolCall, ToolReply
from codology.model.linking import LinkedDeclarations
from codology.model.loading import ModuleDeclarations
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
    deployment,
    published_snapshot,
    sqlite_provider,
)
from examples.break_glass_access import database, wiring
from examples.procurement_finance import runtime

CHILD = "child-gates"
CHANNEL = "pipe-gates"
SUBJECT = "gates-requester"
OTHER_SUBJECT = "gates-tenant-b"
TENANT_A = "tenant-a"
TENANT_B = "tenant-b"
SCOPE_A = "team-1"
AMOUNT = 40_000
REQUEST_KEY_PROC = "gates-procurement-1"

HANDLER_COUNTS = {"root": 0, "child": 0}


class CountingApprove(Action):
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

    def handler(
        self,
        ctx: HandlerCtx,
        order: runtime.PurchaseOrder,
        budget: runtime.Budget,
        limit: runtime.BudgetLimit,
        reason: str,
        amount: MinorMoney,
    ) -> None:
        HANDLER_COUNTS["root"] += 1
        runtime.ApprovePurchaseOrder.handler(
            cast(runtime.ApprovePurchaseOrder, self), ctx, order, budget, limit, reason, amount
        )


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
        HANDLER_COUNTS["child"] += 1
        runtime.ReserveBudget.handler(
            cast(runtime.ReserveBudget, self), ctx, budget, limit, amount, expectedVersion
        )


class CountingProcurement(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (runtime.PurchaseOrder, CountingApprove)


class CountingFinance(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (runtime.Budget, runtime.BudgetLimit, CountingReserve)


@pytest.fixture(autouse=True)
def reset_counts() -> None:
    HANDLER_COUNTS["root"] = 0
    HANDLER_COUNTS["child"] = 0


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-policy-gates" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def linked() -> LinkedDeclarations:
    return link(
        load(
            ModuleDeclarations(CountingProcurement, (runtime.PurchaseOrder, CountingApprove)),
            ModuleDeclarations(
                CountingFinance, (runtime.Budget, runtime.BudgetLimit, CountingReserve)
            ),
        )
    )


def provision(root: Path) -> AuthorityStore:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        SUBJECT, SUBJECT + "@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_account(
        OTHER_SUBJECT, OTHER_SUBJECT + "@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_tenant(TENANT_A, "Tenant A", actor="operator")
    authority.create_tenant(TENANT_B, "Tenant B", actor="operator")
    authority.add_membership(SUBJECT, TENANT_A, actor="operator")
    authority.add_membership(OTHER_SUBJECT, TENANT_B, actor="operator")
    for operation, definition, action in (
        ("query", ORDER_KEY.identity, "read"),
        ("query", BUDGET_KEY.identity, "read"),
        ("invoke", APPROVE_KEY.identity, "approve"),
        ("invoke", RESERVE_KEY.identity, "reserve"),
        ("write", ORDER_KEY.identity, "status"),
        ("write", ORDER_KEY.identity, "approved_amount"),
        ("write", BUDGET_KEY.identity, "reserved"),
        ("query", LIMIT_KEY.identity, "read"),
        ("write", BUDGET_KEY.identity, "available_after_reservation"),
        ("write", BUDGET_KEY.identity, "available_source_key"),
        ("write", BUDGET_KEY.identity, "available_source_revision"),
        ("write", BUDGET_KEY.identity, "available_source_ceiling_minor"),
        ("write", BUDGET_KEY.identity, "available_reserved_after_minor"),
        ("record", APPROVE_KEY.identity, "approve"),
    ):
        authority.grant_permission(
            SUBJECT, TENANT_A, operation, definition, action, SCOPE_A, actor="operator"
        )
    authority.grant_permission(
        OTHER_SUBJECT, TENANT_B, "query", ORDER_KEY.identity, "read", SCOPE_A, actor="operator"
    )
    return authority


def resources() -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            ORDER_KEY,
            runtime.PurchaseOrder,
            (PermissionClaim(ORDER_KEY.identity, "read", READ_ORDER),),
            (SCOPE_A,),
            ("status", "approved_amount"),
            OrderBy("id"),
        ),
        ReadResource(
            BUDGET_KEY,
            runtime.Budget,
            (PermissionClaim(BUDGET_KEY.identity, "read", READ_BUDGET),),
            (SCOPE_A,),
            ("ceiling", "reserved"),
            OrderBy("id"),
        ),
        ReadResource(
            LIMIT_KEY,
            runtime.BudgetLimit,
            (PermissionClaim(LIMIT_KEY.identity, "read", READ_LIMIT),),
            (SCOPE_A,),
            ("budget_key", "ceiling"),
            OrderBy("id"),
        ),
    )


def contract(provider: SQLiteProvider) -> InvokeContract:
    return InvokeContract(
        action=APPROVE_KEY,
        order=ORDER_KEY,
        budget=BUDGET_KEY,
        limit=LIMIT_KEY,
        linked=linked(),
        bound=bind_action(published_snapshot(), deployment(), APPROVE_KEY),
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
        record_claim=PermissionClaim(APPROVE_KEY.identity, "approve", EXECUTION_READ_PERMISSION),
        scopes=(SCOPE_A,),
        currency="USD",
    )


@dataclass(slots=True)
class Gates:
    authority: AuthorityStore
    ticket: HostSession
    grants: SessionGrantSet
    read_tools: HostReadToolset
    invoke_tools: HostInvokeToolset
    record_tools: HostRecordToolset
    business: Path
    observed: list[WriteStatement]
    authority_path: Path

    def _call(self, tool: str, arguments: dict[str, object], call_id: str) -> ToolReply:
        call = HostToolCall(call_id, "toolu-" + call_id, tool, arguments)
        if tool in (QUERY_TOOL_NAME, RESOLVE_TOOL_NAME):
            return self.read_tools.dispatch(call, self.grants)
        if tool == INVOKE_TOOL_NAME:
            return self.invoke_tools.dispatch(call, self.grants)
        if tool == RECORD_TOOL_NAME:
            return self.record_tools.dispatch(call, self.grants)
        raise AssertionError("tool outside the declared allowlist")

    def query(self, definition: str, *, cursor: str | None = None) -> ToolReply:
        arguments: dict[str, object] = {"definition": definition, "limit": 10, "count": True}
        if cursor is not None:
            arguments["cursor"] = cursor
        return self._call(QUERY_TOOL_NAME, arguments, "call-query-" + definition)

    def resolve(self, definition: str, handle: str) -> ToolReply:
        return self._call(
            RESOLVE_TOOL_NAME, {"definition": definition, "handle": handle}, "call-resolve"
        )

    def invoke(self, order_handle: str, budget_handle: str) -> ToolReply:
        limit_reply = self.query("finance.budget_limit")
        limit_handle = ""
        if not limit_reply.is_error:
            parsed = json.loads(limit_reply.texts[0])
            rows = parsed["rows"]
            handle = rows[0]["handle"] if rows else ""
            limit_handle = handle if isinstance(handle, str) else ""
        return self._call(
            INVOKE_TOOL_NAME,
            {
                "order_handle": order_handle,
                "budget_handle": budget_handle,
                "limit_handle": limit_handle,
                "reason": "policy gate evidence",
                "amount_minor": AMOUNT,
                "request_key": REQUEST_KEY_PROC,
            },
            "call-invoke",
        )

    def record(self, request_key: str = REQUEST_KEY_PROC) -> ToolReply:
        return self._call(RECORD_TOOL_NAME, {"request_key": request_key}, "call-record")


def bind_gates(
    root: Path,
    *,
    subject: str = SUBJECT,
    tenant: str = TENANT_A,
    authority: AuthorityStore | None = None,
    business: Path | None = None,
    clock: Callable[[], float] | None = None,
) -> Gates:
    from conformance.fixtures import build_database

    authority = authority if authority is not None else provision(root)
    business = business if business is not None else build_database(root / "business.sqlite3")
    registry = (
        SessionRegistry(authority, clock=clock) if clock is not None else SessionRegistry(authority)
    )
    ticket = registry.open(LoginIdentity(subject, 1), tenant=tenant, child=CHILD, channel=CHANNEL)
    grants = registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    observed: list[WriteStatement] = []
    provider = sqlite_provider(business)
    provider.write_observer = observed.append
    read = HostReadToolset(provider, resources())
    invoke = HostInvokeToolset(read, contract(provider))
    record = HostRecordToolset(
        RecordContract(
            action=APPROVE_KEY,
            provider=provider,
            claim=PermissionClaim(APPROVE_KEY.identity, "approve", EXECUTION_READ_PERMISSION),
            scopes=(SCOPE_A,),
        )
    )
    for toolset in (read, invoke, record):
        toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return Gates(
        authority,
        ticket,
        grants,
        read,
        invoke,
        record,
        business,
        observed,
        root / "authority.sqlite3",
    )


def body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False, reply.texts
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def first_handle(reply: ToolReply) -> tuple[str, str | None]:
    page = body(reply)
    rows = cast(list[dict[str, object]], page["rows"])
    assert rows
    handle = rows[0]["handle"]
    assert isinstance(handle, str)
    cursor = page.get("next_cursor")
    return handle, cursor if isinstance(cursor, str) else None


def refused(reply: ToolReply, text: str) -> None:
    assert reply.is_error is True
    assert reply.texts == (text,)


def handles(gates: Gates) -> tuple[str, str]:
    order, _ = first_handle(gates.query(ORDER_KEY.identity))
    budget, _ = first_handle(gates.query(BUDGET_KEY.identity))
    return order, budget


def independent(
    business: Path,
) -> tuple[tuple[object, ...], tuple[object, ...], tuple[object, ...]]:
    with sqlite3.connect(business) as connection:
        order = connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = ? AND id = 'PO-1'",
            (TENANT_A,),
        ).fetchone()
        foreign = connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = 'tenant-b' AND id = 'PO-1'"
        ).fetchone()
        budget = connection.execute(
            "SELECT reserved, version FROM budgets WHERE tenant = ? AND id = 'B-1'", (TENANT_A,)
        ).fetchone()
        ledger = connection.execute("SELECT COUNT(*) FROM request_ledger").fetchone()
    assert order is not None and foreign is not None and budget is not None and ledger is not None
    return order, foreign, (budget[0], budget[1], ledger[0])


def revoke(
    gates: Gates,
    operation: str,
    definition: str,
    action: str,
    *,
    scope: str = SCOPE_A,
    tenant: str = TENANT_A,
    subject: str = SUBJECT,
) -> None:
    gates.authority.revoke_permission(
        subject, tenant, operation, definition, action, scope, actor="operator"
    )


def test_allow_chain_and_separate_record_under_live_policy(root: Path) -> None:
    gates = bind_gates(root)
    order_handle, cursor = first_handle(gates.query(ORDER_KEY.identity))
    next_page = gates.query(ORDER_KEY.identity, cursor=cursor) if cursor else None
    budget_handle, _ = first_handle(gates.query(BUDGET_KEY.identity))
    resolved = gates.resolve(ORDER_KEY.identity, order_handle)
    assert cast(dict[str, object], body(resolved)["row"])["key"] == "PO-1"
    invoked = body(gates.invoke(order_handle, budget_handle))
    assert invoked["status"] == "COMMITTED"
    recorded = body(gates.record())
    assert recorded["status"] == "COMMITTED"
    assert recorded["requester"] == SUBJECT and recorded["tenant"] == TENANT_A
    assert next_page is None or body(next_page)["count"] == 2
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (1, 1)
    assert len(gates.observed) == 2
    assert len({statement.transaction for statement in gates.observed}) == 1
    for statement in gates.observed:
        assert "tenant = ?" in statement.statement
        assert "scope IN (?)" in statement.statement
        assert "version = ?" in statement.statement
        assert TENANT_A in statement.parameters and SCOPE_A in statement.parameters
    assert independent(gates.business) == (
        ("APPROVED", AMOUNT, 2),
        ("PENDING_APPROVAL", None, 7),
        (AMOUNT, 2, 1),
    )
    # Record/reconcile is read-only: no new handler run, write or ledger row.
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (1, 1)
    assert len(gates.observed) == 2


def test_revoked_ref_and_cursor_refuse_after_source_revocation(root: Path) -> None:
    gates = bind_gates(root)
    order_handle, cursor = first_handle(gates.query(ORDER_KEY.identity))
    revoke(gates, "query", ORDER_KEY.identity, "read")
    if cursor is not None:
        refused(gates.query(ORDER_KEY.identity, cursor=cursor), "read refused")
    refused(gates.resolve(ORDER_KEY.identity, order_handle), "read refused")
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)
    assert gates.observed == []
    assert independent(gates.business)[0][0] == "PENDING_APPROVAL"


def test_revoked_invoke_claim_refuses_without_handler_or_write(root: Path) -> None:
    gates = bind_gates(root)
    order_handle, budget_handle = handles(gates)
    revoke(gates, "invoke", RESERVE_KEY.identity, "reserve")
    refused(gates.invoke(order_handle, budget_handle), "invoke refused")
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)
    assert gates.observed == []
    assert independent(gates.business)[2][2] == 0


def test_revoked_record_permission_leaks_no_execution_id(root: Path) -> None:
    gates = bind_gates(root)
    order_handle, budget_handle = handles(gates)
    assert body(gates.invoke(order_handle, budget_handle))["status"] == "COMMITTED"
    revoke(gates, "record", APPROVE_KEY.identity, "approve")
    reply = gates.record()
    refused(reply, "record refused")
    assert "execution_id" not in reply.texts[0]
    assert len(gates.observed) == 2
    assert independent(gates.business)[2][2] == 1


def test_wrong_scope_and_mismatched_grant_refuse_without_leak(root: Path) -> None:
    gates = bind_gates(root)
    order_handle, budget_handle = handles(gates)
    # The only remaining invoke grant is at a scope the host never selects.
    gates.authority.grant_permission(
        SUBJECT, TENANT_A, "invoke", APPROVE_KEY.identity, "approve", "team-2", actor="operator"
    )
    revoke(gates, "invoke", APPROVE_KEY.identity, "approve", scope=SCOPE_A)
    refused(gates.invoke(order_handle, budget_handle), "invoke refused")
    revoke(gates, "record", APPROVE_KEY.identity, "approve")
    refused(gates.record(), "record refused")
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)
    assert gates.observed == []
    assert independent(gates.business)[0][0] == "PENDING_APPROVAL"


def test_wrong_tenant_handle_and_read_grant_refuse_without_leak(root: Path) -> None:
    gates = bind_gates(root)
    order_handle, _ = first_handle(gates.query(ORDER_KEY.identity))
    other = bind_gates(
        root,
        subject=OTHER_SUBJECT,
        tenant=TENANT_B,
        authority=gates.authority,
        business=gates.business,
    )
    refused(other.resolve(ORDER_KEY.identity, order_handle), "read refused")
    assert other.observed == []
    assert independent(gates.business)[0][0] == "PENDING_APPROVAL"


def test_authority_unavailable_refuses_every_gate_without_stale_grant(root: Path) -> None:
    gates = bind_gates(root)
    order_handle, budget_handle = handles(gates)
    # The grant set already exists in the channel, but the authority source can
    # no longer establish permission; no cached grant may satisfy a gate.
    gates.authority_path.rename(gates.authority_path.with_suffix(".withdrawn"))
    refused(gates.query(ORDER_KEY.identity), "read refused")
    refused(gates.resolve(ORDER_KEY.identity, order_handle), "read refused")
    refused(gates.invoke(order_handle, budget_handle), "invoke refused")
    refused(gates.record(), "record refused")
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)
    assert gates.observed == []


def test_break_glass_source_revocation_blocks_callback_and_resume(root: Path) -> None:
    fixture = provision_break_glass(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    waiting = enter_pending(fixture, requester, request_tools)
    execution_id = cast(str, waiting["execution_id"])
    pending = read_pending(approval_tools, approver, execution_id)

    # Wrong intent is refused before any decision is recorded.
    expect_refused(
        decide(approval_tools, approver, execution_id, "forged-fingerprint"), "approval refused"
    )
    # Revoking the approver role at the source denies the correct callback too.
    fixture.authority.revoke_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    expect_refused(
        decide(approval_tools, approver, execution_id, cast(str, pending["intent_fingerprint"])),
        "approval refused",
    )
    assert database.count_rows(fixture.business, "approval_decisions") == 0
    assert read_state(fixture.business)[3:] == (0, 0, 0, 0, 0, 0)

    # With the role restored the decision commits, but a revoked requester
    # claim still blocks resume; no business commit or outbox may appear.
    fixture.authority.grant_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    approved = decide(
        approval_tools, approver, execution_id, cast(str, pending["intent_fingerprint"])
    )
    assert not approved.is_error
    fixture.authority.revoke_permission(
        REQUESTER, TENANT, "invoke", wiring.ROOT_KEY.identity, "approve", SCOPE, actor="operator"
    )
    expect_refused(request_resume(request_tools, requester, execution_id), "break-glass refused")
    assert read_state(fixture.business)[3:] == (0, 1, 1, 0, 0, 0)


def test_approver_loss_after_decision_blocks_resume(root: Path) -> None:
    fixture = provision_break_glass(root)
    requester = open_session(fixture, REQUESTER)
    approver = open_session(fixture, APPROVER, suffix="two")
    request_tools = requester_toolset(fixture, requester)
    approval_tools = approver_toolset(fixture, approver)
    waiting = enter_pending(fixture, requester, request_tools)
    execution_id = cast(str, waiting["execution_id"])
    pending = read_pending(approval_tools, approver, execution_id)
    approved = decide(
        approval_tools, approver, execution_id, cast(str, pending["intent_fingerprint"])
    )
    assert not approved.is_error
    assert read_state(fixture.business)[3:] == (0, 1, 1, 0, 0, 0)

    # The decision is durable, but the recorded approver then loses the role
    # at the source. Resume re-reads that live authority and terminates the
    # pinned execution without a business commit, outbox or resume outcome.
    fixture.authority.revoke_role(APPROVER, TENANT, wiring.APPROVAL_ROLE, SCOPE, actor="operator")
    result = reply_body(request_resume(request_tools, requester, execution_id))
    assert result["status"] in ("AWAITING_APPROVAL", "DENIED")
    assert result["execution_id"] == execution_id
    assert "committed" not in result
    assert read_awaiting_state(fixture.business) == (
        ("PENDING", 90, "ROUTINE", 1),
        ("NEW", 1),
        [("1.0.0", "AWAITING_APPROVAL", execution_id)],
        0,
        0,
        0,
    )
    assert read_state(fixture.business)[3:] == (0, 1, 1, 0, 0, 0)


def test_function_and_action_share_live_authority_source(root: Path) -> None:
    now = [10.0]

    def clock() -> float:
        return now[0]

    gates = bind_gates(root, clock=clock)
    function_root = root / "function"
    function_root.mkdir()
    function_fixture = build_route_fixture(function_root)
    route_definitions = (ROUTE_SOURCE_KEY, ROUTE_MIDDLE_KEY, ROUTE_TARGET_KEY)
    route_permissions = [
        ("function", FUNCTION_KEY.identity, "invoke"),
        *[("query", definition.identity, "read") for definition in route_definitions],
        *[("projection", definition.identity, "projection") for definition in route_definitions],
        ("projection", ROUTE_SOURCE_KEY.identity, "label"),
        ("projection", ROUTE_MIDDLE_KEY.identity, "label"),
        ("projection", ROUTE_TARGET_KEY.identity, "label"),
        ("projection", ROUTE_TARGET_KEY.identity, "rank"),
        ("predicate", ROUTE_TARGET_KEY.identity, "predicate"),
        ("order", ROUTE_TARGET_KEY.identity, "order"),
        ("order", ROUTE_TARGET_KEY.identity, "rank"),
        ("count", ROUTE_TARGET_KEY.identity, "count"),
        ("cursor", ROUTE_TARGET_KEY.identity, "cursor"),
        ("edge", ROUTE_SOURCE_KEY.identity, "children"),
        ("edge", ROUTE_MIDDLE_KEY.identity, "target"),
    ]
    gates.authority.create_tenant(ROUTE_TENANT, "Function tenant", actor="operator")
    gates.authority.add_membership(SUBJECT, ROUTE_TENANT, actor="operator")
    for operation, definition, action in route_permissions:
        gates.authority.grant_permission(
            SUBJECT, ROUTE_TENANT, operation, definition, action, ROUTE_SCOPE, actor="operator"
        )

    function_registry = SessionRegistry(gates.authority, clock=clock)
    function_ticket = function_registry.open(
        LoginIdentity(SUBJECT, 1),
        tenant=ROUTE_TENANT,
        child=ROUTE_CHILD,
        channel=ROUTE_CHANNEL,
    )
    function_grants = function_registry.authorize(
        function_ticket, child=ROUTE_CHILD, channel=ROUTE_CHANNEL
    )
    function_tools = HostFunctionToolset(function_fixture.function_contract)
    function_tools.bind(
        function_ticket,
        child=ROUTE_CHILD,
        channel=ROUTE_CHANNEL,
        policy=HostPolicyAuthority(function_registry),
    )
    function_call = HostToolCall(
        "call-function",
        "toolu-function",
        FUNCTION_TOOL_NAME,
        {"arguments": {}},
    )
    assert tuple(item.name for item in function_tools.definitions()) == (FUNCTION_TOOL_NAME,)
    order_handle, budget_handle = handles(gates)

    def call_function() -> ToolReply:
        return function_tools.dispatch(function_call, function_grants)

    assert body(call_function())["result"] == 6
    function_observed = function_fixture.observer.snapshot()
    assert body(gates.invoke(order_handle, budget_handle))["status"] == "COMMITTED"
    action_observed = list(gates.observed)
    root_handlers = HANDLER_COUNTS["root"]

    gates.authority.revoke_permission(
        SUBJECT,
        ROUTE_TENANT,
        "function",
        FUNCTION_KEY.identity,
        "invoke",
        ROUTE_SCOPE,
        actor="operator",
    )
    refused(call_function(), "function call refused")
    assert function_fixture.observer.snapshot() == function_observed
    gates.authority.grant_permission(
        SUBJECT,
        ROUTE_TENANT,
        "function",
        FUNCTION_KEY.identity,
        "invoke",
        ROUTE_SCOPE,
        actor="operator",
    )

    gates.authority.revoke_permission(
        SUBJECT,
        ROUTE_TENANT,
        "query",
        ROUTE_TARGET_KEY.identity,
        "read",
        ROUTE_SCOPE,
        actor="operator",
    )
    refused(call_function(), "function call refused")
    assert function_fixture.observer.snapshot() == function_observed
    gates.authority.grant_permission(
        SUBJECT,
        ROUTE_TENANT,
        "query",
        ROUTE_TARGET_KEY.identity,
        "read",
        ROUTE_SCOPE,
        actor="operator",
    )

    gates.authority.revoke_permission(
        SUBJECT, TENANT_A, "query", ORDER_KEY.identity, "read", SCOPE_A, actor="operator"
    )
    refused(gates.invoke(order_handle, budget_handle), "invoke refused")
    assert HANDLER_COUNTS["root"] == root_handlers
    assert gates.observed == action_observed
    gates.authority.grant_permission(
        SUBJECT, TENANT_A, "query", ORDER_KEY.identity, "read", SCOPE_A, actor="operator"
    )

    now[0] += IDLE_TIMEOUT_SECONDS + 1
    refused(call_function(), "function call refused")
    refused(gates.invoke(order_handle, budget_handle), "invoke refused")
    assert function_fixture.observer.snapshot() == function_observed
    assert HANDLER_COUNTS["root"] == root_handlers
    assert gates.observed == action_observed
