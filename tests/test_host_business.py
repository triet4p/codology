"""Tests for the host business read tools over a session-bound RPC channel."""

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
from host_operator_support import (
    FAST,
    LOGIN_NAME,
    PASSWORD,
    TENANT,
    FakeClock,
    ScriptedConsole,
    bootstrap,
    install_fakes,
)

from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.business import (
    QUERY_TOOL_NAME,
    RESOLVE_TOOL_NAME,
    HostReadToolset,
    ReadResource,
)
from codology.host.operator import (
    OperatorSession,
    OperatorSessionRefused,
    OperatorSessionRequest,
)
from codology.host.rpc import HostToolCall, HostToolDefinition, ServedCall, ToolReply
from codology.read.query import OrderBy
from examples.atomic_approval.wiring import (
    BUDGET_KEY,
    ORDER_KEY,
    READ_BUDGET,
    READ_ORDER,
    sqlite_provider,
)
from examples.procurement_finance.runtime import Budget, PurchaseOrder

CHILD = "child-1"
CHANNEL = "pipe-1"
SUBJECT_A = "subject-a"
SUBJECT_B = "subject-b"
TENANT_A = "tenant-a"
TENANT_B = "tenant-b"
SCOPE_A = "team-1"
SCOPE_B = "team-2"


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-business" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def provision(root: Path) -> AuthorityStore:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        SUBJECT_A, "a@example.test", actor="operator", credential_hash="hash-a"
    )
    authority.create_account(
        SUBJECT_B, "b@example.test", actor="operator", credential_hash="hash-b"
    )
    authority.create_tenant(TENANT_A, "Tenant A", actor="operator")
    authority.create_tenant(TENANT_B, "Tenant B", actor="operator")
    authority.add_membership(SUBJECT_A, TENANT_A, actor="operator")
    authority.add_membership(SUBJECT_B, TENANT_B, actor="operator")
    for subject, tenant, scope in (
        (SUBJECT_A, TENANT_A, SCOPE_A),
        (SUBJECT_B, TENANT_B, SCOPE_B),
    ):
        for definition, action in (
            ("procurement.purchase_order", "read"),
            ("finance.budget", "read"),
        ):
            authority.grant_permission(
                subject, tenant, "query", definition, action, scope, actor="operator"
            )
    return authority


def fixture_files(root: Path) -> Path:
    from conformance.fixtures import build_database

    return build_database(root / "business.sqlite3")


def resources(scope: str) -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            ORDER_KEY,
            PurchaseOrder,
            (PermissionClaim("procurement.purchase_order", "read", READ_ORDER),),
            (scope,),
            ("status", "approved_amount"),
            OrderBy("id"),
        ),
        ReadResource(
            BUDGET_KEY,
            Budget,
            (PermissionClaim("finance.budget", "read", READ_BUDGET),),
            (scope,),
            ("ceiling", "reserved"),
            OrderBy("id"),
        ),
    )


@dataclass
class Bound:
    registry: SessionRegistry
    ticket: HostSession
    toolset: HostReadToolset

    def grants(self) -> SessionGrantSet:
        return self.registry.authorize(self.ticket, child=CHILD, channel=CHANNEL)

    def query(self, arguments: dict[str, object], *, call_id: str = "call-1") -> ToolReply:
        return self.toolset.dispatch(
            HostToolCall(call_id, "toolu-" + call_id, QUERY_TOOL_NAME, arguments),
            self.grants(),
        )

    def resolve(self, arguments: dict[str, object], *, call_id: str = "call-2") -> ToolReply:
        return self.toolset.dispatch(
            HostToolCall(call_id, "toolu-" + call_id, RESOLVE_TOOL_NAME, arguments),
            self.grants(),
        )


def bind(
    authority: AuthorityStore,
    *,
    subject: str,
    tenant: str,
    scope: str,
    business: Path,
    clock: Callable[[], float] | None = None,
) -> Bound:
    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(subject, 1), tenant=tenant, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    provider = sqlite_provider(business)
    toolset = (
        HostReadToolset(provider, resources(scope))
        if clock is None
        else HostReadToolset(provider, resources(scope), clock=clock)
    )
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return Bound(registry, ticket, toolset)


def payload(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False
    assert len(reply.texts) == 1
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def rows(reply: ToolReply) -> list[dict[str, object]]:
    parsed = payload(reply)
    raw = parsed["rows"]
    assert isinstance(raw, list)
    return cast(list[dict[str, object]], raw)


def independent_orders(path: Path, tenant: str, scope: str) -> list[tuple[object, ...]]:
    with sqlite3.connect(path) as connection:
        return cast(
            list[tuple[object, ...]],
            connection.execute(
                "SELECT id, status, approved_amount, version FROM purchase_orders "
                "WHERE tenant = ? AND scope = ? ORDER BY id",
                (tenant, scope),
            ).fetchall(),
        )


def test_query_returns_projection_and_opaque_handles_only(root: Path) -> None:
    authority = provision(root)
    business = fixture_files(root)
    bound = bind(authority, subject=SUBJECT_A, tenant=TENANT_A, scope=SCOPE_A, business=business)

    reply = bound.query({"definition": ORDER_KEY.identity, "limit": 10, "count": True})

    body = payload(reply)
    assert body["count"] == 2
    assert body["next_cursor"] is None
    fetched = rows(reply)
    assert [row["key"] for row in fetched] == ["PO-1", "PO-2"]
    assert [row["revision"] for row in fetched] == [1, 1]
    handles = [row["handle"] for row in fetched]
    assert all(isinstance(handle, str) and len(handle) > 20 for handle in handles)
    assert len(set(cast(list[str], handles))) == 2
    for row in fetched:
        fields = cast(dict[str, object], row["fields"])
        assert set(fields) == {"status", "approved_amount"}
        assert fields == {"status": "PENDING_APPROVAL", "approved_amount": None}
        assert "tenant" not in row and "scope" not in row
    expected = independent_orders(business, TENANT_A, SCOPE_A)
    assert [(row["key"], row["revision"]) for row in fetched] == [
        (record[0], record[3]) for record in expected
    ]


def test_same_business_key_in_another_tenant_reads_its_own_row(root: Path) -> None:
    authority = provision(root)
    business = fixture_files(root)
    first = bind(authority, subject=SUBJECT_A, tenant=TENANT_A, scope=SCOPE_A, business=business)
    second = bind(authority, subject=SUBJECT_B, tenant=TENANT_B, scope=SCOPE_B, business=business)

    first_rows = rows(first.query({"definition": ORDER_KEY.identity, "limit": 10, "count": True}))
    second_rows = rows(second.query({"definition": ORDER_KEY.identity, "limit": 10, "count": True}))
    assert [(row["key"], row["revision"]) for row in first_rows] == [("PO-1", 1), ("PO-2", 1)]
    assert [(row["key"], row["revision"]) for row in second_rows] == [("PO-1", 7)]

    first_handle = cast(str, first_rows[0]["handle"])
    second_handle = cast(str, second_rows[0]["handle"])
    first_row = {key: value for key, value in first_rows[0].items() if key != "handle"}
    assert (
        payload(first.resolve({"definition": ORDER_KEY.identity, "handle": first_handle}))["row"]
        == first_row
    )
    resolved = payload(second.resolve({"definition": ORDER_KEY.identity, "handle": second_handle}))
    assert cast(dict[str, object], resolved["row"])["revision"] == 7
    assert independent_orders(business, TENANT_B, SCOPE_B)[0][3] == 7


def test_page_and_cursor_are_bound_to_one_query_and_session(root: Path) -> None:
    authority = provision(root)
    business = fixture_files(root)
    first = bind(authority, subject=SUBJECT_A, tenant=TENANT_A, scope=SCOPE_A, business=business)
    second = bind(authority, subject=SUBJECT_B, tenant=TENANT_B, scope=SCOPE_B, business=business)

    page = payload(first.query({"definition": ORDER_KEY.identity, "limit": 1, "count": True}))
    assert page["count"] == 2
    cursor = page["next_cursor"]
    assert isinstance(cursor, str) and cursor.startswith("hcur_")

    following = payload(
        first.query({"definition": ORDER_KEY.identity, "limit": 1, "count": True, "cursor": cursor})
    )
    assert [row["key"] for row in cast(list[dict[str, object]], following["rows"])] == ["PO-2"]
    assert following["next_cursor"] is None

    assert first.query(
        {"definition": ORDER_KEY.identity, "limit": 2, "count": True, "cursor": cursor}
    ).is_error
    assert second.query(
        {"definition": ORDER_KEY.identity, "limit": 1, "count": True, "cursor": cursor}
    ).is_error
    assert first.resolve({"definition": ORDER_KEY.identity, "handle": cursor}).is_error


def test_resolve_rechecks_live_grant_and_current_revision(root: Path) -> None:
    authority = provision(root)
    business = fixture_files(root)
    bound = bind(authority, subject=SUBJECT_A, tenant=TENANT_A, scope=SCOPE_A, business=business)

    fetched = rows(bound.query({"definition": ORDER_KEY.identity, "limit": 10, "count": True}))
    handle = cast(str, fetched[0]["handle"])
    ok = payload(bound.resolve({"definition": ORDER_KEY.identity, "handle": handle}))
    assert cast(dict[str, object], ok["row"])["key"] == "PO-1"

    authority.revoke_permission(
        SUBJECT_A,
        TENANT_A,
        "query",
        "procurement.purchase_order",
        "read",
        SCOPE_A,
        actor="operator",
    )
    assert bound.resolve({"definition": ORDER_KEY.identity, "handle": handle}).is_error
    assert bound.query({"definition": ORDER_KEY.identity, "limit": 10, "count": True}).is_error

    authority.grant_permission(
        SUBJECT_A,
        TENANT_A,
        "query",
        "procurement.purchase_order",
        "read",
        SCOPE_A,
        actor="operator",
    )
    assert payload(bound.resolve({"definition": ORDER_KEY.identity, "handle": handle}))["row"]

    with sqlite3.connect(business) as connection:
        connection.execute(
            "UPDATE purchase_orders SET version = 5 WHERE tenant = ? AND id = ?",
            (TENANT_A, "PO-1"),
        )
    assert bound.resolve({"definition": ORDER_KEY.identity, "handle": handle}).is_error


def test_fake_stale_cross_session_and_closed_handles_are_refused(root: Path) -> None:
    authority = provision(root)
    business = fixture_files(root)
    clock = FakeClock()
    first = bind(
        authority,
        subject=SUBJECT_A,
        tenant=TENANT_A,
        scope=SCOPE_A,
        business=business,
        clock=clock,
    )
    second = bind(authority, subject=SUBJECT_B, tenant=TENANT_B, scope=SCOPE_B, business=business)

    handle = cast(
        str,
        rows(first.query({"definition": ORDER_KEY.identity, "limit": 10, "count": True}))[0][
            "handle"
        ],
    )
    refusals = (
        first.resolve({"definition": ORDER_KEY.identity, "handle": "href_forged"}),
        second.resolve({"definition": ORDER_KEY.identity, "handle": handle}),
    )
    for refusal in refusals:
        assert refusal.is_error
        assert refusal.texts == ("read refused",)

    clock.seconds += 601
    assert first.resolve({"definition": ORDER_KEY.identity, "handle": handle}).is_error

    first.toolset.close()
    assert first.resolve({"definition": ORDER_KEY.identity, "handle": handle}).is_error


def test_malformed_and_self_declared_arguments_are_refused(root: Path) -> None:
    authority = provision(root)
    business = fixture_files(root)
    bound = bind(authority, subject=SUBJECT_A, tenant=TENANT_A, scope=SCOPE_A, business=business)

    bad_queries: tuple[dict[str, object], ...] = (
        {"definition": ORDER_KEY.identity, "limit": 10},
        {"definition": ORDER_KEY.identity, "limit": 10, "count": True, "tenant": TENANT_A},
        {"definition": ORDER_KEY.identity, "limit": 10, "count": True, "scope": SCOPE_A},
        {"definition": ORDER_KEY.identity, "limit": 0, "count": True},
        {"definition": ORDER_KEY.identity, "limit": 51, "count": True},
        {"definition": ORDER_KEY.identity, "limit": True, "count": True},
        {"definition": ORDER_KEY.identity, "limit": "10", "count": True},
        {"definition": ORDER_KEY.identity, "limit": 10, "count": 1},
        {"definition": ORDER_KEY.identity, "limit": 10, "count": "true"},
        {"definition": "unknown.resource", "limit": 10, "count": True},
        {"definition": ORDER_KEY.identity, "limit": 10, "count": True, "cursor": "x" * 257},
    )
    for arguments in bad_queries:
        reply = bound.query(arguments)
        assert reply.is_error
        assert reply.texts == ("read refused",)

    good = rows(bound.query({"definition": ORDER_KEY.identity, "limit": 10, "count": True}))
    handle = cast(str, good[0]["handle"])
    bad_resolves: tuple[dict[str, object], ...] = (
        {"definition": ORDER_KEY.identity},
        {"definition": ORDER_KEY.identity, "handle": handle, "tenant": TENANT_A},
        {"definition": BUDGET_KEY.identity, "handle": handle},
        {"definition": ORDER_KEY.identity, "handle": "x" * 257},
        {"definition": ORDER_KEY.identity, "handle": "bad\nhandle"},
    )
    for arguments in bad_resolves:
        reply = bound.resolve(arguments)
        assert reply.is_error
        assert reply.texts == ("read refused",)


class RecordingToolset:
    def __init__(self) -> None:
        self.definition = HostToolDefinition(
            name=QUERY_TOOL_NAME,
            description="Read one allowlisted page.",
            parameters={
                "type": "object",
                "properties": {"definition": {"type": "string"}},
                "required": ["definition"],
                "additionalProperties": False,
            },
        )
        self.bound: tuple[HostSession, str, str, HostPolicyAuthority] | None = None
        self.closed = False
        self.calls: list[tuple[HostToolCall, SessionGrantSet]] = []

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        return (self.definition,)

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        self.bound = (ticket, child, channel, policy)

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        self.calls.append((call, grants))
        return ToolReply(("business-ok",))

    def close(self) -> None:
        self.closed = True


def test_operator_session_binds_serves_and_closes_a_toolset(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "workspace").mkdir()
    authority = bootstrap(root)
    launch, channels = install_fakes(monkeypatch)
    assert channels is not None
    recorded = RecordingToolset()
    console = ScriptedConsole(secrets=(PASSWORD,))
    operator = OperatorSession(
        authority,
        console,
        root / "guard.sqlite3",
        clock=FakeClock(),
        password_profile=FAST,
        toolset=recorded,
        call_timeout=45.0,
        dispatch_timeout=15.0,
    )

    receipt = operator.open(
        OperatorSessionRequest(
            login_name=LOGIN_NAME,
            tenant_id=TENANT,
            workspace=root / "workspace",
            provider_credentials="omp_profile",
        )
    )

    assert receipt.registered_tools == (QUERY_TOOL_NAME,)
    assert launch.profile is not None
    assert launch.profile.provider_credentials == "omp_profile"
    assert [tool.name for tool in channels.tools] == [QUERY_TOOL_NAME]
    assert channels.options == {"call_timeout": 45.0, "dispatch_timeout": 15.0}
    assert recorded.bound is not None
    assert recorded.bound[1] == receipt.child_id
    assert recorded.bound[2] == receipt.channel_id
    assert isinstance(recorded.bound[3], HostPolicyAuthority)

    assert operator.prompt("read one page") == "prompt-1"
    assert channels.channel is not None
    assert channels.channel.prompts == ["read one page"]

    served: ServedCall = operator.serve()
    assert served.outcome == "answered"
    assert served.reply is not None and served.reply.texts == ("business-ok",)
    assert len(recorded.calls) == 1

    operator.close()
    assert recorded.closed is True
    with pytest.raises(OperatorSessionRefused) as refused:
        operator.serve()
    assert refused.value.stage == "read"
    assert refused.value.reason == "closed"
