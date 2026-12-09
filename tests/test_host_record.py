"""Deterministic checks for the host record/reconcile gate on a bound session.

Hand-framed callbacks here exercise refusal logic and observer comparisons; the
closing evidence for allowed and ``UNKNOWN`` lookups is a real OMP turn in
``tests/test_host_record_live.py``.
"""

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
from codology.adapters.sqlite.provider import SQLiteProvider, WriteStatement
from codology.declarations import Action, CommitRequirement, Module, ObjectRef
from codology.host.authority.store import AuthorityStore
from codology.host.business import QUERY_TOOL_NAME, HostReadToolset, ReadResource
from codology.host.invoke import (
    INVOKE_TOOL_NAME,
    HostBusinessToolset,
    HostInvokeToolset,
    InvokeContract,
)
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.records import RECORD_TOOL_NAME, HostRecordToolset, RecordContract
from codology.host.rpc import HostToolCall, ToolReply
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.model.linking import LinkedDeclarations
from codology.model.loading import ModuleDeclarations
from codology.money import MinorMoney
from codology.read.query import OrderBy
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    APPROVE_PERMISSION,
    BUDGET_KEY,
    ORDER_KEY,
    READ_BUDGET,
    READ_ORDER,
    LIMIT_KEY,
    READ_LIMIT,
    RESERVE_KEY,
    RESERVE_PERMISSION,
    SCOPE,
    deployment,
    published_snapshot,
    sqlite_provider,
)
from examples.procurement_finance import runtime

CHILD = "child-record-1"
CHANNEL = "pipe-record-1"
TENANT_A = "tenant-a"
TENANT_B = "tenant-b"
SUBJECT_A = "record-requester"
SUBJECT_B = "record-other-requester"
SUBJECT_TB = "record-tenant-b"
AMOUNT = 40_000
REQUEST_KEY = "req-record-1"

_COUNTS = {"root": 0, "child": 0}

_FULL_GRANTS: tuple[tuple[str, str, str], ...] = (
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
_INVOKE_GRANTS = tuple(grant for grant in _FULL_GRANTS if grant[0] in {"invoke", "write"})
_RECORD_GRANT = ("record", APPROVE_KEY.identity, "approve")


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
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-record" / uuid4().hex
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


def invoke_contract(provider: SQLiteProvider) -> InvokeContract:
    return InvokeContract(
        action=APPROVE_KEY,
        order=ORDER_KEY,
        limit=LIMIT_KEY,
        budget=BUDGET_KEY,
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
        scopes=(SCOPE,),
        currency="USD",
    )


def record_contract(provider: SQLiteProvider) -> RecordContract:
    return RecordContract(
        action=APPROVE_KEY,
        provider=provider,
        claim=PermissionClaim(APPROVE_KEY.identity, "approve", EXECUTION_READ_PERMISSION),
        scopes=(SCOPE,),
    )


def provision(root: Path, grants: tuple[tuple[str, str, str], ...]) -> tuple[AuthorityStore, Path]:
    from conformance.fixtures import build_database

    business = build_database(root / "business.sqlite3")
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    for tenant, label in ((TENANT_A, "Tenant A"), (TENANT_B, "Tenant B")):
        authority.create_tenant(tenant, label, actor="operator")
    for subject, login, tenant in (
        (SUBJECT_A, "record-a@example.test", TENANT_A),
        (SUBJECT_B, "record-b@example.test", TENANT_A),
        (SUBJECT_TB, "record-tb@example.test", TENANT_B),
    ):
        authority.create_account(subject, login, actor="operator", credential_hash="hash")
        authority.add_membership(subject, tenant, actor="operator")
    for operation, definition, action in grants:
        authority.grant_permission(
            SUBJECT_A, TENANT_A, operation, definition, action, SCOPE, actor="operator"
        )
    return authority, business


@dataclass(slots=True)
class Bound:
    registry: SessionRegistry
    ticket: HostSession
    policy: HostPolicyAuthority
    business: Path
    observed: list[WriteStatement]
    invoke: HostBusinessToolset | None
    record: HostRecordToolset

    def grants(self) -> SessionGrantSet:
        return self.registry.authorize(self.ticket, child=CHILD, channel=CHANNEL)

    def reconcile(self, *, key: str = REQUEST_KEY, **extra: object) -> ToolReply:
        arguments: dict[str, object] = {"request_key": key, **extra}
        return self.record.dispatch(
            HostToolCall("call-record", "toolu-record", RECORD_TOOL_NAME, arguments),
            self.grants(),
        )


def bind(
    root: Path,
    business: Path,
    authority: AuthorityStore,
    subject: str,
    tenant: str,
    *,
    include_invoke: bool,
) -> Bound:
    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(subject, 1), tenant=tenant, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    observed: list[WriteStatement] = []
    provider = sqlite_provider(business)
    provider.write_observer = observed.append
    read = HostReadToolset(provider, resources())
    record = HostRecordToolset(record_contract(provider))
    record.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    invoke_toolset: HostBusinessToolset | None = None
    if include_invoke:
        invoke_toolset = HostBusinessToolset(
            read, HostInvokeToolset(read, invoke_contract(provider))
        )
        invoke_toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return Bound(registry, ticket, policy, business, observed, invoke_toolset, record)


def body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def refused(reply: ToolReply) -> None:
    assert reply.is_error is True
    assert reply.texts == ("record refused",)


def state(business: Path, *, key: str = "PO-1", tenant: str = TENANT_A) -> tuple[object, ...]:
    with sqlite3.connect(business) as connection:
        found = connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = ? AND id = ?",
            (tenant, key),
        ).fetchone()
    assert found is not None
    return found


def ledger_rows(business: Path) -> list[tuple[object, ...]]:
    with sqlite3.connect(business) as connection:
        return connection.execute(
            "SELECT tenant, principal, action, request_key, status FROM request_ledger"
        ).fetchall()


def seed_execution(bound: Bound) -> str:
    """Commit a real execution through the shipped invoke tool; no frame is forged."""
    assert bound.invoke is not None
    assert bound.registry.authorize(bound.ticket, child=CHILD, channel=CHANNEL).subject == SUBJECT_A
    order_reply = bound.invoke.dispatch(
        HostToolCall(
            "call-q-order",
            "toolu-q-order",
            QUERY_TOOL_NAME,
            {"definition": ORDER_KEY.identity, "limit": 10, "count": True},
        ),
        bound.grants(),
    )
    budget_reply = bound.invoke.dispatch(
        HostToolCall(
            "call-q-budget",
            "toolu-q-budget",
            QUERY_TOOL_NAME,
            {"definition": BUDGET_KEY.identity, "limit": 10, "count": True},
        ),
        bound.grants(),
    )
    limit_reply = bound.invoke.dispatch(
        HostToolCall(
            "call-q-limit",
            "toolu-q-limit",
            QUERY_TOOL_NAME,
            {"definition": LIMIT_KEY.identity, "limit": 10, "count": True},
        ),
        bound.grants(),
    )
    order_rows = cast(list[object], body(order_reply)["rows"])
    budget_rows = cast(list[object], body(budget_reply)["rows"])
    order_handle = cast(dict[str, object], order_rows[0])["handle"]
    budget_handle = cast(dict[str, object], budget_rows[0])["handle"]
    assert isinstance(order_handle, str) and isinstance(budget_handle, str)
    limit_rows = cast(list[object], body(limit_reply)["rows"])
    limit_handle = cast(dict[str, object], limit_rows[0])["handle"]
    assert isinstance(limit_handle, str)
    invoke_reply = bound.invoke.dispatch(
        HostToolCall(
            "call-invoke",
            "toolu-invoke",
            INVOKE_TOOL_NAME,
            {
                "order_handle": order_handle,
                "budget_handle": budget_handle,
                "limit_handle": limit_handle,
                "reason": "isolated record evidence",
                "amount_minor": AMOUNT,
                "request_key": REQUEST_KEY,
            },
        ),
        bound.grants(),
    )
    result = body(invoke_reply)
    assert result["status"] == "COMMITTED"
    execution_id = result["execution_id"]
    assert isinstance(execution_id, str)
    return execution_id


def revoke(authority: AuthorityStore, operation: str, definition: str, action: str) -> None:
    authority.revoke_permission(
        SUBJECT_A, TENANT_A, operation, definition, action, SCOPE, actor="operator"
    )


def test_record_reconciles_stored_execution_without_invoke_authority(root: Path) -> None:
    authority, business = provision(root, _FULL_GRANTS)
    writer = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=True)
    execution_id = seed_execution(writer)
    assert _COUNTS == {"root": 1, "child": 1}

    for operation, definition, action in _INVOKE_GRANTS:
        revoke(authority, operation, definition, action)
    reader = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=False)
    result = body(reader.reconcile())
    assert result["status"] == "COMMITTED"
    assert result["execution_id"] == execution_id
    assert result["request_key"] == REQUEST_KEY
    assert result["action"] == APPROVE_KEY.identity
    assert result["requester"] == SUBJECT_A
    assert result["tenant"] == TENANT_A
    assert result["replayed"] is True
    committed = cast(list[object], result["committed"])
    assert {cast(dict[str, object], item)["key"] for item in committed} == {"PO-1", "B-1"}
    assert RESERVE_KEY.identity in cast(list[object], result["children"])

    assert state(business) == ("APPROVED", AMOUNT, 2)
    assert ledger_rows(business) == [
        (TENANT_A, SUBJECT_A, APPROVE_KEY.identity, REQUEST_KEY, "COMMITTED")
    ]
    assert _COUNTS == {"root": 1, "child": 1}
    assert reader.observed == []


def test_unknown_key_runs_no_handler_and_infers_no_rollback(root: Path) -> None:
    authority, business = provision(root, (_RECORD_GRANT,))
    reader = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=False)
    result = body(reader.reconcile(key="never-committed"))
    assert result == {"status": "UNKNOWN", "request_key": "never-committed"}
    assert "execution_id" not in result
    assert state(business) == ("PENDING_APPROVAL", None, 1)
    assert ledger_rows(business) == []
    assert _COUNTS == {"root": 0, "child": 0}
    assert reader.observed == []


def test_invoke_only_principal_cannot_read_record(root: Path) -> None:
    authority, business = provision(root, _FULL_GRANTS)
    writer = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=True)
    seed_execution(writer)
    revoke(authority, *_RECORD_GRANT)

    reader = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=False)
    reply = reader.reconcile()
    refused(reply)
    assert "execution_id" not in reply.texts[0]
    assert ledger_rows(business) == [
        (TENANT_A, SUBJECT_A, APPROVE_KEY.identity, REQUEST_KEY, "COMMITTED")
    ]
    assert _COUNTS == {"root": 1, "child": 1}


def test_revoked_record_permission_leaks_no_result(root: Path) -> None:
    authority, business = provision(root, _FULL_GRANTS)
    writer = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=True)
    execution_id = seed_execution(writer)
    revoke(authority, *_RECORD_GRANT)

    reader = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=False)
    reply = reader.reconcile()
    refused(reply)
    assert execution_id not in reply.texts[0]
    assert _COUNTS == {"root": 1, "child": 1}


def test_wrong_scope_and_self_declared_tenant_are_refused(root: Path) -> None:
    authority, business = provision(root, _FULL_GRANTS)
    writer = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=True)
    seed_execution(writer)

    self_declared = writer.reconcile(tenant=TENANT_B)
    refused(self_declared)
    revoke(authority, *_RECORD_GRANT)
    authority.grant_permission(
        SUBJECT_A, TENANT_A, "record", APPROVE_KEY.identity, "approve", "team-2", actor="operator"
    )
    reader = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=False)
    refused(reader.reconcile())
    assert _COUNTS == {"root": 1, "child": 1}


def test_other_requester_and_other_tenant_cannot_read_the_record(root: Path) -> None:
    authority, business = provision(root, _FULL_GRANTS)
    writer = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=True)
    execution_id = seed_execution(writer)

    for subject, tenant in ((SUBJECT_B, TENANT_A), (SUBJECT_TB, TENANT_B)):
        authority.grant_permission(
            subject, tenant, "record", APPROVE_KEY.identity, "approve", SCOPE, actor="operator"
        )
        reader = bind(root, business, authority, subject, tenant, include_invoke=False)
        result = body(reader.reconcile())
        assert result["status"] == "UNKNOWN"
        assert execution_id not in json.dumps(result)
        assert reader.observed == []


def test_closed_session_cannot_reconcile(root: Path) -> None:
    authority, business = provision(root, (_RECORD_GRANT,))
    reader = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=False)
    reader.record.close()
    refused(reader.reconcile())
    assert ledger_rows(business) == []


def test_tool_surface_is_exactly_the_declared_allowlist(root: Path) -> None:
    authority, business = provision(root, (_RECORD_GRANT,))
    reader = bind(root, business, authority, SUBJECT_A, TENANT_A, include_invoke=False)
    definitions = reader.record.definitions()
    assert tuple(definition.name for definition in definitions) == (RECORD_TOOL_NAME,)
    schema = definitions[0].parameters
    assert schema["required"] == ["request_key"]
    assert schema["additionalProperties"] is False
    assert set(cast(dict[str, object], schema["properties"])) == {"request_key"}
