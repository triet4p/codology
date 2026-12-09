"""Shared harness for one host path on two FIELD-mapped real backends.

The authority store, verifier-bound sessions, live policy, tool schemas,
declarations and handlers are identical for both cases. Only the provider,
physical binding and observer change: a file-backed SQLite fixture and a private
PostgreSQL schema, both using the renamed FIELD columns. No principal, grant,
callback or state is fabricated.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from codology import EXECUTION_READ_PERMISSION, link, load
from codology.actions.binding import Capability, bind_action
from codology.actions.engine import HandlerCtx
from codology.declarations import Action, CommitRequirement, Module, ObjectRef
from codology.host.authority.store import AuthorityStore
from codology.host.business import (
    QUERY_TOOL_NAME,
    RESOLVE_TOOL_NAME,
    HostReadToolset,
    ReadResource,
)
from codology.host.invoke import INVOKE_TOOL_NAME, HostInvokeToolset, InvokeContract
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.records import RECORD_TOOL_NAME, HostRecordToolset, RecordContract
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.model.linking import LinkedDeclarations
from codology.model.loading import ModuleDeclarations
from codology.money import MinorMoney
from codology.read.query import OrderBy
from conformance.commit_fault import CommitProbe
from conformance.field_fixture import (
    FIELD_LEDGER_TABLE,
    FIELD_MAPS,
    FieldObserver,
    build_field_database,
)
from conformance.fieldmap import FieldMappedProvider
from conformance.guarded_writes import WriteStatementLog
from conformance.postgres import (
    PostgresObserver,
    build_fixture,
    load_config,
    server_record,
)
from conformance.postgres_host import PostgresHostProvider
from conformance.postgres_unit import (
    SESSION as PG_SESSION,
)
from conformance.postgres_unit import (
    bound_postgres,
    postgres_deployment,
)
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
    published_snapshot,
    split_deployment,
)
from examples.atomic_approval.wiring import (
    SESSION as SQLITE_SESSION,
)
from examples.atomic_approval.wiring import (
    deployment as sqlite_deployment,
)
from examples.procurement_finance import runtime

SQLITE = "sqlite-field"
POSTGRES = "postgres-field"
BACKENDS = (SQLITE, POSTGRES)

CHILD = "cross-backend-child"
CHANNEL = "cross-backend-pipe"
SUBJECT = "cross-backend-requester"
OTHER_SUBJECT = "cross-backend-tenant-b"
TENANT_A = "tenant-a"
TENANT_B = "tenant-b"
SCOPE_A = "team-1"
AMOUNT = 40_000
REQUEST_KEY = "cross-backend-approve-1"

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


def reset_counts() -> None:
    HANDLER_COUNTS["root"] = 0
    HANDLER_COUNTS["child"] = 0


def linked() -> LinkedDeclarations:
    return link(
        load(
            ModuleDeclarations(CountingProcurement, (runtime.PurchaseOrder, CountingApprove)),
            ModuleDeclarations(
                CountingFinance, (runtime.Budget, runtime.BudgetLimit, CountingReserve)
            ),
        )
    )


def provision(root: Path, credential_hashes: Mapping[str, str] | None = None) -> AuthorityStore:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    for subject in (SUBJECT, OTHER_SUBJECT):
        cred = "hash" if credential_hashes is None else credential_hashes[subject]
        authority.create_account(
            subject, subject + "@example.test", actor="operator", credential_hash=cred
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


@dataclass(slots=True)
class Case:
    backend: str
    root: Path
    provider: FieldMappedProvider | PostgresHostProvider
    read: HostReadToolset
    invoke: HostInvokeToolset
    record: HostRecordToolset
    grants: SessionGrantSet
    ticket: HostSession
    registry: SessionRegistry
    authority: AuthorityStore
    policy: HostPolicyAuthority
    writes: WriteStatementLog
    observer: FieldObserver | PostgresObserver
    environment: Mapping[str, str]
    read_scoped: Callable[[str, str, str], Mapping[str, object]]

    def call(self, tool: str, arguments: dict[str, object], call_id: str) -> ToolReply:
        toolset = {
            QUERY_TOOL_NAME: self.read,
            RESOLVE_TOOL_NAME: self.read,
            INVOKE_TOOL_NAME: self.invoke,
            RECORD_TOOL_NAME: self.record,
        }[tool]
        return toolset.dispatch(
            HostToolCall(call_id, "toolu-" + call_id, tool, arguments), self.grants
        )

    def query(self, definition: str, *, cursor: str | None = None) -> ToolReply:
        args: dict[str, object] = {"definition": definition, "limit": 10, "count": True}
        if cursor is not None:
            args["cursor"] = cursor
        return self.call(QUERY_TOOL_NAME, args, "call-query-" + definition)

    def resolve(self, definition: str, handle: str) -> ToolReply:
        return self.call(
            RESOLVE_TOOL_NAME, {"definition": definition, "handle": handle}, "call-resolve"
        )

    def invoke_order(
        self, order_handle: str, budget_handle: str, request_key: str = REQUEST_KEY
    ) -> ToolReply:
        limit_handle, _ = first_handle(self.query("finance.budget_limit"))
        return self.call(
            INVOKE_TOOL_NAME,
            {
                "order_handle": order_handle,
                "budget_handle": budget_handle,
                "limit_handle": limit_handle or "",
                "reason": "cross-backend conformance",
                "amount_minor": AMOUNT,
                "request_key": request_key,
            },
            "call-invoke",
        )

    def record_execution(self, request_key: str = REQUEST_KEY) -> ToolReply:
        return self.call(RECORD_TOOL_NAME, {"request_key": request_key}, "call-record")

    def state(self) -> tuple[object, ...]:
        order = self.read_scoped("purchase_orders", "PO-1", TENANT_A)
        budget = self.read_scoped("budgets", "B-1", TENANT_A)
        other = self.read_scoped("purchase_orders", "PO-1", TENANT_B)
        return (
            order["status"],
            order["approved_amount"],
            order["version"],
            budget["reserved"],
            budget["version"],
            self.observer.count("request_ledger"),
            other["status"],
        )


class CrossBackendToolset:
    """The read/invoke/record surface registered with a real OMP child."""

    def __init__(self, case: Case) -> None:
        self._case = case
        self._definitions = (
            case.read.definitions() + case.invoke.definitions() + case.record.definitions()
        )

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        return self._definitions

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        for toolset in (self._case.read, self._case.invoke, self._case.record):
            toolset.bind(ticket, child=child, channel=channel, policy=policy)

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        if call.tool_name == INVOKE_TOOL_NAME:
            return self._case.invoke.dispatch(call, grants)
        if call.tool_name == RECORD_TOOL_NAME:
            return self._case.record.dispatch(call, grants)
        return self._case.read.dispatch(call, grants)

    def close(self) -> None:
        for toolset in (self._case.read, self._case.invoke, self._case.record):
            toolset.close()


def build_case(
    backend: str,
    root: Path,
    *,
    credential_hashes: Mapping[str, str] | None = None,
    bind: bool = True,
    session: str | None = None,
    capabilities: frozenset[Capability] | None = None,
    split: bool = False,
    read_only: bool = False,
    commit_probe: CommitProbe | None = None,
) -> Case:
    if backend not in BACKENDS:
        raise ValueError(f"unknown backend {backend!r}")
    root.mkdir(parents=True, exist_ok=True)
    case_id = Path("t14-" + uuid4().hex[:16])
    writes = WriteStatementLog()
    if backend == SQLITE:
        database = build_field_database(root / "business.sqlite3")
        provider = FieldMappedProvider(
            database=database,
            session=session or SQLITE_SESSION,
            maps=FIELD_MAPS,
            ledger_table=FIELD_LEDGER_TABLE,
            write_observer=writes.record,
        )
        observer: FieldObserver | PostgresObserver = FieldObserver(database)
        env: Mapping[str, str] = {
            "backend": SQLITE,
            "driver": "sqlite3",
            "python": __import__("platform").python_version(),
            "os": __import__("platform").platform(),
            "isolation": "file-backed transaction",
            "read_only": "enforced by live policy; no DB role",
        }
        deployment = (
            split_deployment()
            if split
            else (
                replace(
                    sqlite_deployment(),
                    providers=tuple(
                        replace(provider_spec, capabilities=capabilities)
                        for provider_spec in sqlite_deployment().providers
                    ),
                )
                if capabilities is not None
                else sqlite_deployment()
            )
        )
        bound = bind_action(published_snapshot(), deployment, APPROVE_KEY)
        pg = None

        def read_scoped(table: str, key: str, tenant: str) -> Mapping[str, object]:
            mapping = FIELD_MAPS[0] if table == "purchase_orders" else FIELD_MAPS[1]
            with closing(sqlite3.connect(database)) as connection:
                connection.row_factory = sqlite3.Row
                found = connection.execute(
                    f"SELECT * FROM {mapping.table} WHERE {mapping.key_column} = ? "
                    f"AND {mapping.tenant_column} = ?",
                    (key, tenant),
                ).fetchone()
            return mapping.declared_values(dict(found)) if found is not None else {}
    else:
        pg = load_config()
        info = build_fixture(pg, case_id)
        write_config = replace(pg, writer_dsn=pg.reader_dsn) if read_only else pg
        provider = PostgresHostProvider(
            config=write_config,
            case=case_id,
            session=session or PG_SESSION,
            statement_log=writes,
            commit_probe=commit_probe,
        )
        observer = PostgresObserver(pg, case_id)
        env = dict(server_record(pg))
        env["backend"] = POSTGRES
        env["read_only"] = "reader role: transaction_read_only=on"
        env["schema"] = info.schema
        bound = (
            bound_postgres()
            if capabilities is None
            else bind_action(
                published_snapshot(), postgres_deployment(capabilities=capabilities), APPROVE_KEY
            )
        )

        def read_scoped(table: str, key: str, tenant: str) -> Mapping[str, object]:
            mapping = FIELD_MAPS[0] if table == "purchase_orders" else FIELD_MAPS[1]
            raw = psycopg.connect(pg.observer_dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
            with closing(cast(psycopg.Connection[DictRow], raw)) as connection:
                connection.execute(
                    sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(info.schema))
                )
                found = connection.execute(
                    sql.SQL("SELECT * FROM {} WHERE {} = %s AND {} = %s").format(
                        sql.Identifier(mapping.table),
                        sql.Identifier(mapping.key_column),
                        sql.Identifier(mapping.tenant_column),
                    ),
                    (key, tenant),
                ).fetchone()
            return mapping.declared_values(found) if found is not None else {}

    authority = provision(root, credential_hashes)
    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(SUBJECT, 1), tenant=TENANT_A, child=CHILD, channel=CHANNEL)
    grants = registry.authorize(ticket, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    read = HostReadToolset(provider, resources())
    contract = InvokeContract(
        action=APPROVE_KEY,
        order=ORDER_KEY,
        budget=BUDGET_KEY,
        limit=LIMIT_KEY,
        linked=linked(),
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
        record_claim=PermissionClaim(APPROVE_KEY.identity, "approve", EXECUTION_READ_PERMISSION),
        scopes=(SCOPE_A,),
        currency="USD",
    )
    invoke = HostInvokeToolset(read, contract)
    record = HostRecordToolset(
        RecordContract(
            action=APPROVE_KEY,
            provider=provider,
            claim=PermissionClaim(APPROVE_KEY.identity, "approve", EXECUTION_READ_PERMISSION),
            scopes=(SCOPE_A,),
        )
    )
    if bind:
        for toolset in (read, invoke, record):
            toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return Case(
        backend,
        root,
        provider,
        read,
        invoke,
        record,
        grants,
        ticket,
        registry,
        authority,
        policy,
        writes,
        observer,
        env,
        read_scoped,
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


def revoke_query(case: Case) -> None:
    """Remove the order read grant at the authority source, live."""
    case.authority.revoke_permission(
        SUBJECT,
        TENANT_A,
        "query",
        ORDER_KEY.identity,
        "read",
        SCOPE_A,
        actor="operator",
    )
