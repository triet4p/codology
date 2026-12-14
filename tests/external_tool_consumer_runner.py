"""Host runner for the installed reference tool consumer package.

This file is host wiring, not consumer code: it is executed with an
interpreter whose installed distributions are a built ``codology`` wheel
and the consumer wheel, while this checkout supplies only the runner's
own example declarations and fixture builder. The host owns the session,
the grants, the catalog pins and the dispatcher binding; the consumer
package receives the catalog publication and the dispatcher only, and
never sees a grant. The runner records every outcome — including which
layer refused each malformed input — as JSON for the calling test, which
then compares business rows through its own observer connection.

Run as ``external_tool_consumer_runner.py --mode base|pydantic --root
<dir> --out <report.json>`` from a working directory outside the checkout.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path
from typing import cast

import host_tool_consumer
from host_tool_consumer import (
    ClientInputRefused,
    HostToolClient,
    InvokeInput,
    PreviewInput,
    QueryInput,
    ResolveInput,
    ToolCallRefused,
    ToolReplyData,
)

import codology
from codology import EXECUTION_READ_PERMISSION
from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.session import SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.business import (
    QUERY_TOOL_NAME,
    RESOLVE_TOOL_NAME,
    HostReadToolset,
    ReadResource,
)
from codology.host.invoke import INVOKE_TOOL_NAME, HostBusinessToolset, HostInvokeToolset
from codology.host.invoke_contract import InvokeContract
from codology.host.preview import PREVIEW_TOOL_NAME, HostPreviewToolset
from codology.host.rpc import HostToolCall
from codology.host.tool_catalog import ToolCatalog
from codology.read.query import OrderBy
from conformance.fixtures import build_database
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
    TENANT_A,
    bound_approval,
    linked_graph,
    sqlite_provider,
)
from examples.procurement_finance import runtime

CHILD = "child-consumer-1"
CHANNEL = "pipe-consumer-1"
SUBJECT = "consumer-requester"
AMOUNT = 40_000
REQUEST_KEY = "req-consumer-1"
READ_PINS = (ORDER_KEY, LIMIT_KEY, BUDGET_KEY)
CONTRACT_PINS = (APPROVE_KEY, ORDER_KEY, BUDGET_KEY, LIMIT_KEY)


def _provision(root: Path) -> AuthorityStore:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        SUBJECT, SUBJECT + "@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_tenant(TENANT_A, "Tenant A", actor="operator")
    authority.add_membership(SUBJECT, TENANT_A, actor="operator")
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
            SUBJECT, TENANT_A, operation, definition, action, SCOPE, actor="operator"
        )
    return authority


def _contract(provider: SQLiteProvider) -> InvokeContract:
    return InvokeContract(
        action=APPROVE_KEY,
        order=ORDER_KEY,
        budget=BUDGET_KEY,
        linked=linked_graph(),
        limit=LIMIT_KEY,
        bound=bound_approval(),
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


def _counts(database: Path) -> dict[str, object]:
    with closing(sqlite3.connect(database)) as connection:
        order = connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders "
            "WHERE tenant = ? AND id = 'PO-1'",
            (TENANT_A,),
        ).fetchone()
        budget = connection.execute(
            "SELECT reserved, version FROM budgets WHERE tenant = ? AND id = 'B-1'",
            (TENANT_A,),
        ).fetchone()
        ledger = connection.execute("SELECT COUNT(*) FROM request_ledger").fetchone()[0]
    return {"order": list(order or ()), "budget": list(budget or ()), "ledger": int(ledger)}


def _handle(body: Mapping[str, object]) -> str:
    rows = cast(list[object], body["rows"])
    first = cast(dict[str, object], rows[0])
    handle = first["handle"]
    if not isinstance(handle, str):
        raise AssertionError("read issued no handle")
    return handle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Host-run the installed tool consumer.")
    parser.add_argument("--mode", choices=("base", "pydantic"), required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    root = args.root
    root.mkdir(parents=True, exist_ok=True)
    business = build_database(root / "business.sqlite3")

    authority = _provision(root)
    registry = SessionRegistry(authority)
    ticket = registry.open(LoginIdentity(SUBJECT, 1), tenant=TENANT_A, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    observed: list[WriteStatement] = []
    provider = sqlite_provider(business)
    provider.write_observer = observed.append
    read = HostReadToolset(provider, _resources())
    shared = _contract(provider)
    toolset = HostBusinessToolset(
        read,
        HostInvokeToolset(read, shared),
        HostPreviewToolset(read, shared),
    )
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    catalog = ToolCatalog.for_business(
        toolset,
        allowlist=(QUERY_TOOL_NAME, RESOLVE_TOOL_NAME, PREVIEW_TOOL_NAME, INVOKE_TOOL_NAME),
        pins={
            QUERY_TOOL_NAME: READ_PINS,
            RESOLVE_TOOL_NAME: READ_PINS,
            PREVIEW_TOOL_NAME: CONTRACT_PINS,
            INVOKE_TOOL_NAME: CONTRACT_PINS,
        },
    )

    def grants() -> object:
        return registry.authorize(ticket, child=CHILD, channel=CHANNEL)

    dispatched: list[str] = []

    class _HostDispatch:
        """Host-side seam: plain tool calls in, plain reply data out."""

        def dispatch(self, tool_name: str, arguments: Mapping[str, object]) -> ToolReplyData:
            dispatched.append(tool_name)
            sequence = len(dispatched)
            call = HostToolCall(
                id=f"call-{sequence}",
                tool_call_id=f"toolu-{sequence}",
                tool_name=tool_name,
                arguments=dict(arguments),
            )
            reply = catalog.dispatch(call, grants())  # pyright: ignore[reportArgumentType]
            return ToolReplyData(reply.texts, reply.is_error)

    client = HostToolClient(publication=catalog.publication(), dispatch=_HostDispatch())

    probes: dict[str, object] = {}

    def client_refusal(label: str, attempt: Callable[[], object]) -> None:
        before = len(dispatched)
        try:
            attempt()
        except ClientInputRefused as exc:
            probes[label] = {
                "message": str(exc),
                "dispatched_delta": len(dispatched) - before,
            }
        else:
            probes[label] = {"message": "NOT REFUSED", "dispatched_delta": len(dispatched) - before}

    report: dict[str, object] = {
        "mode": args.mode,
        "codology_file": codology.__file__,
        "consumer_file": host_tool_consumer.__file__,
        "publication_names": list(client.tool_names),
        "counts_before": _counts(business),
        "observed_before": len(observed),
    }

    if args.mode == "pydantic":
        import pydantic
        from host_tool_consumer.pydantic_inputs import (
            InvokeRequest,
            PreviewRequest,
            QueryRequest,
        )
        from pydantic import ValidationError

        report["pydantic_version"] = pydantic.VERSION
        order_body = client.query(QueryRequest(definition=ORDER_KEY.identity, limit=10).to_input())
        budget_body = client.query(
            QueryRequest(definition=BUDGET_KEY.identity, limit=10).to_input()
        )
        limit_body = client.query(QueryRequest(definition=LIMIT_KEY.identity, limit=10).to_input())
        order_handle = _handle(order_body)
        budget_handle = _handle(budget_body)
        limit_handle = _handle(limit_body)
        preview = client.preview(
            PreviewRequest(
                order_handle=order_handle,
                budget_handle=budget_handle,
                reason="approved for the isolated case",
                amount_minor=AMOUNT,
                limit_handle=limit_handle,
            ).to_input()
        )
        report["preview_status"] = preview["status"]
        report["counts_after_preview"] = _counts(business)
        committed = client.invoke(
            InvokeRequest(
                order_handle=order_handle,
                budget_handle=budget_handle,
                reason="approved for the isolated case",
                request_key=REQUEST_KEY,
                amount_minor=AMOUNT,
                limit_handle=limit_handle,
            ).to_input()
        )
        report["invoke_status"] = committed["status"]
        report["invoke_request_key"] = committed["request_key"]
        report["counts_after_invoke"] = _counts(business)

        def bad_amount() -> object:
            return InvokeRequest(
                order_handle=order_handle,
                budget_handle=budget_handle,
                reason="approved for the isolated case",
                request_key="req-bad",
                amount_minor="40000",  # pyright: ignore[reportArgumentType]
                limit_handle=limit_handle,
            )

        def extra_field() -> object:
            return InvokeRequest(
                order_handle=order_handle,
                budget_handle=budget_handle,
                reason="approved for the isolated case",
                request_key="req-bad",
                amount_minor=AMOUNT,
                limit_handle=limit_handle,
                tenant=TENANT_A,  # pyright: ignore[reportCallIssue]
            )

        for label, attempt in (("pydantic_amount", bad_amount), ("pydantic_extra", extra_field)):
            before = len(dispatched)
            try:
                attempt()
            except ValidationError as exc:
                probes[label] = {
                    "error_count": len(exc.errors()),
                    "dispatched_delta": len(dispatched) - before,
                }
            else:
                probes[label] = {
                    "error_count": 0,
                    "dispatched_delta": len(dispatched) - before,
                }
        report["probes"] = probes
        report["dispatched"] = list(dispatched)
        report["counts_final"] = _counts(business)
        report["observed_final"] = len(observed)
        args.out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
        return 0

    order_body = client.query(QueryInput(definition=ORDER_KEY.identity, limit=10))
    budget_body = client.query(QueryInput(definition=BUDGET_KEY.identity, limit=10))
    limit_body = client.query(QueryInput(definition=LIMIT_KEY.identity, limit=10))
    order_handle = _handle(order_body)
    budget_handle = _handle(budget_body)
    limit_handle = _handle(limit_body)
    resolved = client.resolve(ResolveInput(definition=ORDER_KEY.identity, handle=order_handle))
    resolved_row = resolved.get("row")
    resolved_fields: object = (
        cast(Mapping[str, object], resolved_row).get("fields")
        if isinstance(resolved_row, dict)
        else None
    )
    report["resolved_status"] = (
        cast(Mapping[str, object], resolved_fields).get("status")
        if isinstance(resolved_fields, dict)
        else None
    )

    preview = client.preview(
        PreviewInput(
            order_handle=order_handle,
            budget_handle=budget_handle,
            reason="approved for the isolated case",
            amount_minor=AMOUNT,
            limit_handle=limit_handle,
        )
    )
    report["preview_status"] = preview["status"]
    report["preview_would_create"] = preview["would_create"]
    report["counts_after_preview"] = _counts(business)
    report["observed_after_preview"] = len(observed)

    valid_invoke = {
        "order_handle": order_handle,
        "budget_handle": budget_handle,
        "reason": "approved for the isolated case",
        "request_key": REQUEST_KEY,
        "amount_minor": AMOUNT,
        "limit_handle": limit_handle,
    }
    committed = client.invoke(InvokeInput(**valid_invoke))  # pyright: ignore[reportArgumentType]
    report["invoke_status"] = committed["status"]
    report["invoke_request_key"] = committed["request_key"]
    report["invoke_deduplicated"] = committed["deduplicated"]
    replay = client.invoke(InvokeInput(**valid_invoke))  # pyright: ignore[reportArgumentType]
    report["replay_deduplicated"] = replay["deduplicated"]
    report["counts_after_invoke"] = _counts(business)
    report["observed_after_invoke"] = len(observed)

    client_refusal(
        "typed_amount",
        lambda: InvokeInput(
            order_handle=order_handle,
            budget_handle=budget_handle,
            reason="approved for the isolated case",
            request_key="req-bad",
            amount_minor="40000",  # pyright: ignore[reportArgumentType]
            limit_handle=limit_handle,
        ),
    )
    client_refusal(
        "typed_limit_bool",
        lambda: QueryInput(definition=ORDER_KEY.identity, limit=True),  # pyright: ignore[reportArgumentType]
    )
    client_refusal(
        "schema_extra_tenant",
        lambda: client.call(INVOKE_TOOL_NAME, {**valid_invoke, "tenant": TENANT_A}),
    )
    client_refusal(
        "schema_missing_key",
        lambda: client.call(
            INVOKE_TOOL_NAME,
            {key: value for key, value in valid_invoke.items() if key != "request_key"},
        ),
    )
    client_refusal(
        "schema_bad_enum",
        lambda: client.call(
            QUERY_TOOL_NAME,
            {"definition": "not_a_published_resource", "limit": 10, "count": True},
        ),
    )
    client_refusal(
        "schema_unknown_tool",
        lambda: client.call("host_not_published", {}),
    )

    def host_direct(label: str, tool_name: str, arguments: Mapping[str, object]) -> None:
        reply = catalog.dispatch(
            HostToolCall(f"call-{label}", f"toolu-{label}", tool_name, dict(arguments)),
            grants(),  # pyright: ignore[reportArgumentType]
        )
        probes[label] = {"texts": list(reply.texts), "is_error": reply.is_error}

    host_direct(
        "direct_amount_string",
        INVOKE_TOOL_NAME,
        {**valid_invoke, "request_key": "req-direct", "amount_minor": "40000"},
    )
    host_direct(
        "direct_extra_tenant",
        INVOKE_TOOL_NAME,
        {**valid_invoke, "request_key": "req-direct", "tenant": TENANT_A},
    )
    host_direct(
        "direct_preview_extra",
        PREVIEW_TOOL_NAME,
        {**valid_invoke, "request_key": "req-direct"},
    )
    host_direct(
        "direct_query_bad_definition",
        QUERY_TOOL_NAME,
        {"definition": "not_a_published_resource", "limit": 10, "count": True},
    )

    forged_before = len(dispatched)
    try:
        client.invoke(
            InvokeInput(
                order_handle="href_forged",
                budget_handle=budget_handle,
                reason="approved for the isolated case",
                request_key="req-forged",
                amount_minor=AMOUNT,
                limit_handle=limit_handle,
            )
        )
    except ToolCallRefused as exc:
        probes["client_forged_handle"] = {
            "message": str(exc),
            "dispatched_delta": len(dispatched) - forged_before,
        }

    report["probes"] = probes
    report["dispatched"] = list(dispatched)
    report["counts_final"] = _counts(business)
    report["observed_final"] = len(observed)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
