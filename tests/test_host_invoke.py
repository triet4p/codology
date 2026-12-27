"""Deterministic checks for the host invoke gate over a bound session channel."""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology import EXECUTION_READ_PERMISSION, link, load
from codology.actions.binding import bind_action
from codology.actions.engine import HandlerCtx
from codology.actions.ports import CommitOutcomeUnknown
from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.adapters.sqlite.provider import SQLiteProvider, SQLiteUnitOfWork
from codology.author.compiler_api import export_behavior_ir
from codology.declarations import Action, CommitRequirement, Module, ObjectRef, ObjectType
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.business import QUERY_TOOL_NAME, HostReadToolset, ReadResource
from codology.host.invoke import (
    INVOKE_TOOL_NAME,
    HostBusinessToolset,
    HostInvokeToolset,
    InvokeContract,
)
from codology.host.rpc import HostToolCall, ToolReply
from codology.model.behavior_ir import read_behavior_ir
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
    SCOPE,
    deployment,
    published_snapshot,
    sqlite_provider,
)
from examples.procurement_finance import runtime

CHILD = "child-invoke-1"
CHANNEL = "pipe-invoke-1"
TENANT_A = "tenant-a"
TENANT_B = "tenant-b"
SUBJECT_A = "invoke-requester"
AMOUNT = 40_000
REQUEST_KEY = "req-invoke-1"

_COUNTS = {"root": 0, "child": 0}


class CountingApprove(Action):
    """The shipped root action with an observation counter; no rule is replaced."""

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
        _COUNTS["root"] += 1
        runtime.ApprovePurchaseOrder.handler(
            cast(runtime.ApprovePurchaseOrder, self), ctx, order, budget, limit, reason, amount
        )


class CountingReserve(Action):
    """The shipped child action with an observation counter."""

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
    _COUNTS["root"] = 0
    _COUNTS["child"] = 0


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-invoke" / uuid4().hex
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


def _declared_reserve_permission_from_ir() -> str:
    class StaticBudget(ObjectType):
        identity = BUDGET_KEY.identity
        version = BUDGET_KEY.version
        reserved: int

    class StaticLimit(ObjectType):
        identity = LIMIT_KEY.identity
        version = LIMIT_KEY.version
        ceiling: int

    class StaticReserve(Action):
        identity = RESERVE_KEY.identity
        version = RESERVE_KEY.version
        budget: ObjectRef[StaticBudget]
        limit: ObjectRef[StaticLimit]
        amount: int
        expectedVersion: int
        reads = (StaticBudget, StaticLimit)
        writes = (StaticBudget,)
        calls = ()
        permission = RESERVE_PERMISSION
        commitRequirement = CommitRequirement.ATOMIC
        approval = None
        effects = ()

        def handler(
            self,
            ctx: HandlerCtx,
            budget: StaticBudget,
            limit: StaticLimit,
            amount: int,
            expectedVersion: int,
        ) -> None:
            raise AssertionError("Static permission metadata must not invoke an Action handler.")

    class StaticFinance(Module):
        identity = "finance"
        version = "1.0.0"
        exports = (StaticBudget, StaticLimit, StaticReserve)

    definitions = (StaticBudget, StaticLimit, StaticReserve)
    payload = export_behavior_ir(
        (ModuleDeclarations(StaticFinance, definitions),),
        (BUDGET_KEY,),
    )
    action = read_behavior_ir(payload).action(RESERVE_KEY.identity, RESERVE_KEY.version)
    assert action is not None
    return action.permission


def provision(root: Path) -> AuthorityStore:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        SUBJECT_A, SUBJECT_A + "@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_tenant(TENANT_A, "Tenant A", actor="operator")
    authority.add_membership(SUBJECT_A, TENANT_A, actor="operator")
    grants = (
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
    )
    for operation, definition, action in grants:
        authority.grant_permission(
            SUBJECT_A, TENANT_A, operation, definition, action, SCOPE, actor="operator"
        )
    return authority


def contract(provider: SQLiteProvider) -> InvokeContract:
    return InvokeContract(
        action=APPROVE_KEY,
        order=ORDER_KEY,
        budget=BUDGET_KEY,
        linked=linked(),
        limit=LIMIT_KEY,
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
        scopes=(SCOPE,),
        currency="USD",
    )


def resources() -> tuple[ReadResource, ...]:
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
            LIMIT_KEY,
            runtime.BudgetLimit,
            (PermissionClaim(LIMIT_KEY.identity, "read", READ_LIMIT),),
            (SCOPE,),
            ("budget_key", "ceiling"),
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
    )


@dataclass(slots=True)
class Session:
    registry: SessionRegistry
    authority: AuthorityStore
    ticket: HostSession
    toolset: HostBusinessToolset
    business: Path
    observed: list[WriteStatement]
    provider: SQLiteProvider

    def grants(self) -> SessionGrantSet:
        return self.registry.authorize(self.ticket, child=CHILD, channel=CHANNEL)

    def query(self, definition: str) -> ToolReply:
        return self.toolset.dispatch(
            HostToolCall(
                "call-query-" + definition,
                "toolu-query-" + definition,
                QUERY_TOOL_NAME,
                {"definition": definition, "limit": 10, "count": True},
            ),
            self.grants(),
        )

    def invoke(
        self,
        order_handle: str,
        budget_handle: str,
        *,
        request_key: str = REQUEST_KEY,
        amount_minor: int = AMOUNT,
        reason: str = "approved for the isolated case",
    ) -> ToolReply:
        limit_reply = self.query(LIMIT_KEY.identity)
        limit_handle = ""
        if not limit_reply.is_error:
            limit_body = body(limit_reply)
            limit_rows = cast(list[object], limit_body["rows"])
            handle = cast(dict[str, object], limit_rows[0])["handle"]
            assert isinstance(handle, str)
            limit_handle = handle
        return self.toolset.dispatch(
            HostToolCall(
                "call-invoke",
                "toolu-invoke",
                INVOKE_TOOL_NAME,
                {
                    "order_handle": order_handle,
                    "budget_handle": budget_handle,
                    "limit_handle": limit_handle,
                    "reason": reason,
                    "amount_minor": amount_minor,
                    "request_key": request_key,
                },
            ),
            self.grants(),
        )

    def handles(self) -> tuple[str, str]:
        order_body = body(self.query(ORDER_KEY.identity))
        rows = cast(list[object], order_body["rows"])
        first = cast(dict[str, object], rows[0])
        order_handle = first["handle"]
        assert isinstance(order_handle, str)
        budget_body = body(self.query(BUDGET_KEY.identity))
        budget_rows = cast(list[object], budget_body["rows"])
        budget_row = cast(dict[str, object], budget_rows[0])
        budget_handle = budget_row["handle"]
        assert isinstance(budget_handle, str)
        return order_handle, budget_handle


def bind_session(root: Path) -> Session:
    from conformance.fixtures import build_database

    authority = provision(root)
    business = build_database(root / "business.sqlite3")
    registry = SessionRegistry(authority)
    ticket = registry.open(
        LoginIdentity(SUBJECT_A, 1), tenant=TENANT_A, child=CHILD, channel=CHANNEL
    )
    policy = HostPolicyAuthority(registry)
    observed: list[WriteStatement] = []
    provider = sqlite_provider(business)
    provider.write_observer = observed.append
    read = HostReadToolset(provider, resources())
    toolset = HostBusinessToolset(read, HostInvokeToolset(read, contract(provider)))
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return Session(registry, authority, ticket, toolset, business, observed, provider)


def body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def refused(reply: ToolReply) -> None:
    assert reply.is_error is True
    assert reply.texts == ("invoke refused",)


def state(business: Path, *, key: str = "PO-1", tenant: str = TENANT_A) -> tuple[object, ...]:
    with sqlite3.connect(business) as connection:
        found = connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = ? AND id = ?",
            (tenant, key),
        ).fetchone()
    assert found is not None
    return found


def budget_state(business: Path) -> tuple[object, ...]:
    with sqlite3.connect(business) as connection:
        found = connection.execute(
            "SELECT reserved, version FROM budgets WHERE tenant = ? AND id = 'B-1'",
            (TENANT_A,),
        ).fetchone()
    assert found is not None
    return found


def ledger_rows(business: Path) -> list[tuple[object, ...]]:
    with sqlite3.connect(business) as connection:
        return connection.execute(
            "SELECT tenant, principal, action, request_key, status FROM request_ledger"
        ).fetchall()


def _outbox_rows(business: Path) -> list[tuple[object, ...]]:
    with sqlite3.connect(business) as connection:
        table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'outbox'"
        ).fetchone()
        if table is None:
            return []
        return connection.execute(
            "SELECT id, dedup_id, payload, status FROM outbox ORDER BY id"
        ).fetchall()


def test_invoke_commits_cross_module_writes_with_ledger_and_guards(root: Path) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    result = body(session.invoke(order_handle, budget_handle))
    assert result["status"] == "COMMITTED"
    assert result["deduplicated"] is False
    assert result["request_key"] == REQUEST_KEY
    children = result["children"]
    assert isinstance(children, list) and RESERVE_KEY.identity in children
    committed = result["committed"]
    assert isinstance(committed, list)
    resources_written: set[object] = set()
    for item in cast(list[object], committed):
        resources_written.add(cast(dict[str, object], item)["resource"])
    assert resources_written == {ORDER_KEY.identity, BUDGET_KEY.identity}

    assert state(session.business) == ("APPROVED", AMOUNT, 2)
    assert budget_state(session.business) == (AMOUNT, 2)
    assert state(session.business, key="PO-1", tenant=TENANT_B) == ("PENDING_APPROVAL", None, 7)
    assert len(ledger_rows(session.business)) == 1
    assert _COUNTS == {"root": 1, "child": 1}

    assert len(session.observed) == 2
    transactions: set[str] = set()
    for statement in session.observed:
        transactions.add(statement.transaction)
        assert "tenant = ?" in statement.statement
        assert "scope IN (?)" in statement.statement
        assert "version = ?" in statement.statement
        assert "id = ?" in statement.statement
        assert TENANT_A in statement.parameters
        assert SCOPE in statement.parameters
    assert len(transactions) == 1


def test_replay_returns_stored_execution_without_running_handlers(root: Path) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    first = body(session.invoke(order_handle, budget_handle))
    after_first = (state(session.business), budget_state(session.business))
    counts_after_first = dict(_COUNTS)
    second = body(session.invoke(order_handle, budget_handle))
    assert second["execution_id"] == first["execution_id"]
    assert second["deduplicated"] is True
    assert second["committed"] == first["committed"]
    assert (state(session.business), budget_state(session.business)) == after_first
    assert counts_after_first == _COUNTS
    assert len(session.observed) == 2
    assert len(ledger_rows(session.business)) == 1


def test_changed_intent_under_the_same_key_is_denied_without_writes(root: Path) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    body(session.invoke(order_handle, budget_handle))
    refused(session.invoke(order_handle, budget_handle, amount_minor=AMOUNT + 1))
    assert state(session.business) == ("APPROVED", AMOUNT, 2)
    assert budget_state(session.business) == (AMOUNT, 2)
    assert _COUNTS == {"root": 1, "child": 1}
    assert len(ledger_rows(session.business)) == 1


def test_missing_child_claim_refuses_before_any_handler(root: Path) -> None:
    assert _declared_reserve_permission_from_ir() == RESERVE_PERMISSION
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    before = (state(session.business), budget_state(session.business))
    session.authority.revoke_permission(
        SUBJECT_A, TENANT_A, "invoke", RESERVE_KEY.identity, "reserve", SCOPE, actor="operator"
    )
    refused(session.invoke(order_handle, budget_handle))
    assert _COUNTS == {"root": 0, "child": 0}
    assert (state(session.business), budget_state(session.business)) == before
    assert session.observed == []
    assert ledger_rows(session.business) == []
    assert _outbox_rows(session.business) == []


def test_missing_read_grant_refuses_before_any_handler(root: Path) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    session.authority.revoke_permission(
        SUBJECT_A, TENANT_A, "query", BUDGET_KEY.identity, "read", SCOPE, actor="operator"
    )
    refused(session.invoke(order_handle, budget_handle))
    assert _COUNTS == {"root": 0, "child": 0}
    assert state(session.business) == ("PENDING_APPROVAL", None, 1)
    assert session.observed == []


def test_replay_without_display_grant_leaks_no_result(root: Path) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    body(session.invoke(order_handle, budget_handle))
    session.authority.revoke_permission(
        SUBJECT_A, TENANT_A, "record", APPROVE_KEY.identity, "approve", SCOPE, actor="operator"
    )
    replay = session.invoke(order_handle, budget_handle)
    refused(replay)
    assert "execution_id" not in replay.texts[0]
    assert _COUNTS == {"root": 1, "child": 1}
    assert len(ledger_rows(session.business)) == 1


def test_wrong_scope_and_self_declared_authority_are_refused(root: Path) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    args = {
        "order_handle": order_handle,
        "budget_handle": budget_handle,
        "reason": "approved",
        "amount_minor": AMOUNT,
        "request_key": REQUEST_KEY,
    }
    self_declared = session.toolset.dispatch(
        HostToolCall("call-self", "toolu-self", INVOKE_TOOL_NAME, {**args, "tenant": TENANT_B}),
        session.grants(),
    )
    refused(self_declared)
    session.authority.revoke_permission(
        SUBJECT_A, TENANT_A, "invoke", APPROVE_KEY.identity, "approve", SCOPE, actor="operator"
    )
    session.authority.grant_permission(
        SUBJECT_A,
        TENANT_A,
        "invoke",
        APPROVE_KEY.identity,
        "approve",
        "team-2",
        actor="operator",
    )
    refused(session.invoke(order_handle, budget_handle))
    assert _COUNTS == {"root": 0, "child": 0}
    assert ledger_rows(session.business) == []


def test_stale_ref_and_forged_handle_never_write(root: Path) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    with sqlite3.connect(session.business) as connection:
        connection.execute(
            "UPDATE purchase_orders SET version = version + 1 WHERE tenant = ? AND id = 'PO-1'",
            (TENANT_A,),
        )
    refused(session.invoke(order_handle, budget_handle))
    assert _COUNTS == {"root": 0, "child": 0}
    assert state(session.business) == ("PENDING_APPROVAL", None, 2)
    assert ledger_rows(session.business) == []

    refused(session.invoke("href_forged", budget_handle))
    assert _COUNTS == {"root": 0, "child": 0}
    assert ledger_rows(session.business) == []


def test_missing_live_field_write_grant_refuses_without_mutation(root: Path) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    before = (state(session.business), budget_state(session.business))
    session.authority.revoke_permission(
        SUBJECT_A,
        TENANT_A,
        "write",
        ORDER_KEY.identity,
        "approved_amount",
        SCOPE,
        actor="operator",
    )

    refused(session.invoke(order_handle, budget_handle))

    assert _COUNTS == {"root": 1, "child": 1}
    assert (state(session.business), budget_state(session.business)) == before
    assert session.observed == []
    assert ledger_rows(session.business) == []


@pytest.mark.parametrize(
    ("operation", "definition", "action"),
    (
        ("invoke", APPROVE_KEY.identity, "approve"),
        ("query", BUDGET_KEY.identity, "read"),
        ("write", ORDER_KEY.identity, "approved_amount"),
    ),
)
def test_revocation_after_planning_rolls_back_the_full_unit(
    root: Path, operation: str, definition: str, action: str
) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    before = (
        state(session.business),
        budget_state(session.business),
        ledger_rows(session.business),
        _outbox_rows(session.business),
    )

    def observe(statement: WriteStatement) -> None:
        session.observed.append(statement)
        if len(session.observed) == 2:
            session.authority.revoke_permission(
                SUBJECT_A,
                TENANT_A,
                operation,
                definition,
                action,
                SCOPE,
                actor="operator",
            )

    session.provider.write_observer = observe
    reply = session.invoke(order_handle, budget_handle)

    refused(reply)
    assert state(session.business) == before[0]
    assert budget_state(session.business) == before[1]
    assert ledger_rows(session.business) == before[2] == []
    assert _outbox_rows(session.business) == before[3] == []
    assert len(session.observed) == 2
    assert all(
        secret not in " ".join(reply.texts) for secret in ("PO-1", TENANT_A, "approved_amount")
    )


def test_unavailable_authority_after_planning_rolls_back_the_full_unit(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    before = (
        state(session.business),
        budget_state(session.business),
        ledger_rows(session.business),
        _outbox_rows(session.business),
    )

    def unavailable(subject: str, tenant: str) -> None:
        raise sqlite3.OperationalError("authority store unavailable")

    def observe(statement: WriteStatement) -> None:
        session.observed.append(statement)
        if len(session.observed) == 2:
            monkeypatch.setattr(session.authority, "authority_for", unavailable)

    session.provider.write_observer = observe
    reply = session.invoke(order_handle, budget_handle)

    refused(reply)
    assert state(session.business) == before[0]
    assert budget_state(session.business) == before[1]
    assert ledger_rows(session.business) == before[2] == []
    assert _outbox_rows(session.business) == before[3] == []
    assert len(session.observed) == 2
    assert all(
        secret not in " ".join(reply.texts) for secret in ("PO-1", TENANT_A, "approved_amount")
    )


def test_closed_session_cannot_invoke(root: Path) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    session.toolset.close()
    refused(session.invoke(order_handle, budget_handle))
    assert _COUNTS == {"root": 0, "child": 0}
    assert ledger_rows(session.business) == []


def test_tool_surface_is_exactly_the_declared_allowlist(root: Path) -> None:
    session = bind_session(root)
    names = tuple(definition.name for definition in session.toolset.definitions())
    assert names == (QUERY_TOOL_NAME, "host_read_resolve", INVOKE_TOOL_NAME)
    invoke_definition = session.toolset.definitions()[-1]
    assert invoke_definition.parameters["additionalProperties"] is False


def test_lost_commit_ack_returns_unknown_then_replays_exact_intent(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    original_commit = SQLiteUnitOfWork.commit

    def commit_without_ack(unit: SQLiteUnitOfWork) -> None:
        original_commit(unit)
        raise CommitOutcomeUnknown("simulated lost acknowledgment")

    monkeypatch.setattr(SQLiteUnitOfWork, "commit", commit_without_ack)
    unknown = body(session.invoke(order_handle, budget_handle))
    assert unknown == {"status": "UNKNOWN", "request_key": REQUEST_KEY}
    assert state(session.business) == ("APPROVED", AMOUNT, 2)
    assert budget_state(session.business) == (AMOUNT, 2)
    assert len(ledger_rows(session.business)) == 1
    assert _COUNTS == {"root": 1, "child": 1}
    with sqlite3.connect(session.business) as connection:
        stored_id = connection.execute(
            "SELECT execution_id FROM request_ledger WHERE tenant = ? AND principal = ? "
            "AND action = ? AND request_key = ?",
            (TENANT_A, SUBJECT_A, APPROVE_KEY.identity, REQUEST_KEY),
        ).fetchone()
    assert stored_id is not None and isinstance(stored_id[0], str)

    monkeypatch.setattr(SQLiteUnitOfWork, "commit", original_commit)
    replay = body(session.invoke(order_handle, budget_handle))
    assert replay["status"] == "COMMITTED"
    assert replay["request_key"] == REQUEST_KEY
    assert replay["execution_id"] == stored_id[0]
    assert replay["deduplicated"] is True
    assert state(session.business) == ("APPROVED", AMOUNT, 2)
    assert budget_state(session.business) == (AMOUNT, 2)
    assert len(ledger_rows(session.business)) == 1
    assert _COUNTS == {"root": 1, "child": 1}
