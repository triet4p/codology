"""Installed-candidate budget vectors, run only in a child of the installed wheel.

This module is staged beside a byte-pinned copy of the Procurement/Finance
application and executed with the candidate environment's interpreter. The
``codology`` package it imports must come from that environment's
site-packages, never from a checkout. Each invocation is one fresh process
for one layout and scenario (or one resume phase); the parent test owns
every expected DB row and reads the SQLite files itself through raw
connections. This runner computes no expected business value: it drives the
real consumer, engine and host workflow surfaces and reports only attempt
codes, dispatch statuses and refusal flags.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))
if str(_APP / "tests") not in sys.path:
    sys.path.insert(0, str(_APP / "tests"))

from host_workflow_support import (  # noqa: E402  # noqa: E402
    AMOUNT,
    CHANNEL,
    CHILD,
    REQUEST_KEY,
    SUBJECT,
    Requester,
    _authority,  # pyright: ignore[reportPrivateUsage]
    _contract,  # pyright: ignore[reportPrivateUsage]
    _create_approval_schema,  # pyright: ignore[reportPrivateUsage]
    _graph,  # pyright: ignore[reportPrivateUsage]
    _resources,  # pyright: ignore[reportPrivateUsage]
    open_approver,
    open_requester,
)

import codology  # noqa: E402
from codology.actions.binding import bind_action  # noqa: E402
from codology.actions.engine import invoke  # noqa: E402
from codology.adapters.sqlite.provider import SQLiteProvider  # noqa: E402
from codology.adapters.sqlite.resume import ResumeSQLiteProvider, ResumeSQLiteUnit  # noqa: E402
from codology.host.approval import (  # noqa: E402
    DECIDE_TOOL_NAME,
    PENDING_TOOL_NAME,
)
from codology.host.authority.login import LoginIdentity  # noqa: E402
from codology.host.authority.policy import HostPolicyAuthority  # noqa: E402
from codology.host.authority.session import SessionRegistry  # noqa: E402
from codology.host.authority.store import AuthorityStore  # noqa: E402
from codology.host.business import HostReadToolset  # noqa: E402
from codology.host.invoke import INVOKE_TOOL_NAME, HostBusinessToolset, HostInvokeToolset  # noqa: E402
from codology.host.rpc import HostToolCall, ToolReply  # noqa: E402
from codology.host.workflow import (  # noqa: E402
    RESUME_TOOL_NAME,
    HostActionWorkflowToolset,
    HostResumeToolset,
    ResumeContract,
)
from codology.model.snapshot import snapshot  # noqa: E402
from codology.money import MinorMoney  # noqa: E402
from conformance.field_fixture import FIELD_MAPS, build_field_database, field_provider  # noqa: E402
from conformance.fieldmap import FieldMappedProvider  # noqa: E402
from examples.atomic_approval import consumer  # noqa: E402
from examples.atomic_approval.database import build_database  # noqa: E402
from examples.atomic_approval.wiring import (  # noqa: E402
    APPROVE_KEY,
    BUDGET_KEY,
    LIMIT_KEY,
    SET_LIMIT_KEY,
    TENANT_A,
    alice,
    bound_approval,
    bound_set_budget_limit,
    deployment,
    finance_officer,
    grants_for,
    limit_grant,
    linked_graph,
    sqlite_provider,
)

IMMEDIATE_KEY = "tenant-a:alice:approve:PO-1:installed-immediate"
RACE_SET_LIMIT_KEY = "tenant-a:frank:set-limit:installed-race"
RESUME_SET_LIMIT_KEY = "tenant-a:frank:set-limit:installed-resume"
IMMEDIATE_AMOUNT = 25_000
RACE_CEILING = 80_000
RESUME_CEILING = 90_000

_FIELD_MAPS = {item.identity: item for item in FIELD_MAPS}


def _body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False, reply.texts
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def _provider(layout: str, database: Path) -> object:
    if layout == "standard":
        return sqlite_provider(database)
    return field_provider(database)


def _build(layout: str, database: Path) -> Path:
    if layout == "standard":
        return build_database(database)
    return build_field_database(database)


def _set_limit(layout: str, database: Path, ceiling: int, request_key: str) -> str:
    provider = _provider(layout, database)
    officer = finance_officer()
    grants = {LIMIT_KEY: limit_grant(officer)}
    limit_row = consumer.find_budget_limit(provider, officer, grants, "B-1")  # type: ignore[arg-type]
    result = invoke(
        linked=linked_graph(),
        action=SET_LIMIT_KEY,
        bound=bound_set_budget_limit(),
        provider=provider,  # type: ignore[arg-type]
        principal=officer,
        grants=grants,
        parameters={
            "limit": limit_row.as_ref(),
            "ceiling": MinorMoney("USD", ceiling),
            "expectedVersion": limit_row.instance_version,
        },
        request_key=request_key,
    )
    return result.attempt.code


def _refs(provider: object, principal: object, grants: object) -> tuple[object, object, object]:
    order = next(row for row in consumer.find_orders(provider, principal, grants).rows)  # type: ignore[arg-type]
    budget = consumer.find_budget(provider, principal, grants)  # type: ignore[arg-type]
    limit = consumer.find_budget_limit(provider, principal, grants, "B-1")  # type: ignore[arg-type]
    return order.as_ref(), budget.as_ref(), limit.as_ref()


def _immediate(layout: str, work: Path) -> dict[str, object]:
    database = _build(layout, work / "business.sqlite3")
    provider = _provider(layout, database)
    principal = alice()
    grants = grants_for(principal)
    order_ref, budget_ref, limit_ref = _refs(provider, principal, grants)
    result = consumer.approve(
        provider=provider,  # type: ignore[arg-type]
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order_ref,  # type: ignore[arg-type]
        budget=budget_ref,  # type: ignore[arg-type]
        limit=limit_ref,  # type: ignore[arg-type]
        reason="installed immediate approval",
        amount=MinorMoney("USD", IMMEDIATE_AMOUNT),
        request_key=IMMEDIATE_KEY,
    )
    return {"code": result.attempt.code}


def _race(layout: str, work: Path) -> dict[str, object]:
    database = _build(layout, work / "business.sqlite3")
    provider = _provider(layout, database)
    principal = alice()
    grants = grants_for(principal)
    order_ref, budget_ref, limit_ref = _refs(provider, principal, grants)
    fired: list[bool] = []
    update_codes: list[str] = []

    def write_authorizer(definition: object, fields: frozenset[str]) -> None:
        if fired or definition != BUDGET_KEY or "reserved" not in fields:
            return
        fired.append(True)
        # The handler has resolved the limit and registered its plan; the
        # independent Finance writer now commits a new ceiling. Only the
        # limit revision advances; the budget revision stays pinned.
        update_codes.append(_set_limit(layout, database, RACE_CEILING, RACE_SET_LIMIT_KEY))

    # No request key on this invoke: a ledger claim would open the commit
    # transaction before planning and lock out the independent Finance
    # writer below. Without it the writer commits after the handler plan
    # and before the transaction begins, so only the in-transaction
    # freshness guard can refuse the stale commit.
    result = invoke(
        linked=linked_graph(),
        action=APPROVE_KEY,
        bound=bound_approval(),
        provider=provider,  # type: ignore[arg-type]
        principal=principal,
        grants=grants,
        parameters={
            "order": order_ref,
            "budget": budget_ref,
            "limit": limit_ref,
            "reason": "installed race approval",
            "amount": MinorMoney("USD", IMMEDIATE_AMOUNT),
        },
        write_authorizer=write_authorizer,  # type: ignore[arg-type]
    )
    return {"code": result.attempt.code, "fired": fired, "update_codes": update_codes}


class _TranslatingResumeUnit(ResumeSQLiteUnit):
    """Resume unit translating declared columns onto the FIELD layout.

    The engine-facing provider exposes logical resources; the resume unit
    itself is built over the physical bindings, so declared write and guard
    columns are translated through the fixture field map before delegating,
    mirroring the invoke-side field-mapped unit.
    """

    def apply(self, write):  # type: ignore[no-untyped-def, override]
        mapping = _FIELD_MAPS[write.resource]
        translated = replace(
            write,
            changes=tuple(
                replace(item, column=mapping.physical(item.column)) for item in write.changes
            ),
            conditions=tuple(
                replace(item, column=mapping.physical(item.column)) for item in write.conditions
            ),
        )
        return super().apply(translated)

    def check_guard(self, guard):  # type: ignore[no-untyped-def, override]
        mapping = _FIELD_MAPS[guard.resource]
        translated = replace(
            guard,
            conditions=tuple(
                replace(item, column=mapping.physical(item.column)) for item in guard.conditions
            ),
        )
        return super().check_guard(translated)


class _FieldResumeProvider(ResumeSQLiteProvider):
    """Resume provider over a field-mapped provider on the renamed layout."""

    def __init__(self, field: FieldMappedProvider) -> None:
        self._field = field
        inner = field._inner  # pyright: ignore[reportPrivateUsage]
        super().__init__(inner)
        self.resources = field.resources

    def _new_unit(self, connection):  # type: ignore[no-untyped-def, override]
        return _TranslatingResumeUnit(
            connection,
            self._provider.resources,
            self._provider.ledger_table,
            self._provider.decision_table,
            self.resume_table,
            self._provider.outbox_table,
            self._provider.effect_dedup,
        )

    def fetch(self, request):  # type: ignore[no-untyped-def, override]
        return self._field.fetch(request)

    def resolve(self, ref, grant):  # type: ignore[no-untyped-def, override]
        return self._field.resolve(ref, grant)

    def begin(self, plan):  # type: ignore[no-untyped-def, override]
        return self._field.begin(plan)


def _open_field_requester(
    root: Path, *, authority: AuthorityStore | None = None, business: Path | None = None
) -> Requester:
    authority_store = authority if authority is not None else _authority(root)
    if business is None:
        business_path = build_field_database(root / "business.sqlite3")
        _create_approval_schema(business_path)
    else:
        business_path = business
    registry = SessionRegistry(authority_store)
    ticket = registry.open(
        LoginIdentity(SUBJECT, 1), tenant="tenant-a", child=CHILD, channel=CHANNEL
    )
    policy = HostPolicyAuthority(registry)
    provider = field_provider(business_path)
    read = HostReadToolset(provider, _resources())
    invoke_toolset = HostInvokeToolset(read, _contract(provider))  # type: ignore[arg-type]
    business_tools = HostBusinessToolset(read, invoke_toolset)
    resume_provider = _FieldResumeProvider(provider)
    pinned_graph = _graph()
    pinned_bound = bind_action(snapshot(pinned_graph), deployment(), APPROVE_KEY)
    resume = HostResumeToolset(
        ResumeContract(
            invoke_toolset,
            resume_provider,
            authority_store,
            approval_action="approve",
            revisions=(pinned_graph,),
            bindings={APPROVE_KEY: pinned_bound},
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
        cast(SQLiteProvider, provider),
        invoke_toolset,
        resume_provider,
    )


def _open_requester(layout: str, root: Path, *, reopen: bool) -> Requester:
    if layout == "field":
        if reopen:
            return _open_field_requester(
                root,
                authority=AuthorityStore(root / "authority.sqlite3"),
                business=root / "business.sqlite3",
            )
        return _open_field_requester(root)
    if reopen:
        return open_requester(
            root,
            authority=AuthorityStore(root / "authority.sqlite3"),
            business=root / "business.sqlite3",
        )
    return open_requester(root)


def _approve_pending(requester: Requester, execution_id: str) -> None:
    approver, approver_grants = open_approver(requester.authority, requester.resume_provider)
    pending = _body(
        approver.dispatch(
            HostToolCall(
                "call-pending", "toolu-pending", PENDING_TOOL_NAME, {"execution_id": execution_id}
            ),
            approver_grants,
        )
    )
    fingerprint = pending["intent_fingerprint"]
    assert isinstance(fingerprint, str)
    decision = _body(
        approver.dispatch(
            HostToolCall(
                "call-decision",
                "toolu-decision",
                DECIDE_TOOL_NAME,
                {
                    "execution_id": execution_id,
                    "intent_fingerprint": fingerprint,
                    "decision": "approve",
                    "reason": "budget confirmed",
                },
            ),
            approver_grants,
        )
    )
    assert decision["decision"] == "APPROVE"
    approver.close()


def _resume_prepare(layout: str, work: Path) -> dict[str, object]:
    requester = _open_requester(layout, work, reopen=False)
    try:
        order_handle, budget_handle = requester.handles()
        invoked = _body(
            requester.dispatch(
                INVOKE_TOOL_NAME,
                {
                    "order_handle": order_handle,
                    "budget_handle": budget_handle,
                    "limit_handle": requester.limit_handle(),
                    "reason": "finance review required",
                    "amount_minor": AMOUNT,
                    "request_key": REQUEST_KEY,
                },
            )
        )
        execution_id = invoked["execution_id"]
        assert isinstance(execution_id, str)
        _approve_pending(requester, execution_id)
    finally:
        requester.toolset.close()
    (work / "execution_id.txt").write_text(execution_id, encoding="utf-8")
    update_code = _set_limit(
        layout, work / "business.sqlite3", RESUME_CEILING, RESUME_SET_LIMIT_KEY
    )
    return {"invoke_status": invoked["status"], "update_code": update_code}


def _resume_reapprove(layout: str, work: Path) -> dict[str, object]:
    execution_id = (work / "execution_id.txt").read_text(encoding="utf-8")
    requester = _open_requester(layout, work, reopen=True)
    try:
        resumed = _body(requester.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}))
    finally:
        requester.toolset.close()
    return {"resume_status": resumed["status"]}


def _resume_commit(layout: str, work: Path) -> dict[str, object]:
    execution_id = (work / "execution_id.txt").read_text(encoding="utf-8")
    requester = _open_requester(layout, work, reopen=True)
    try:
        _approve_pending(requester, execution_id)
        resumed = _body(requester.dispatch(RESUME_TOOL_NAME, {"execution_id": execution_id}))
    finally:
        requester.toolset.close()
    return {"resume_status": resumed["status"]}


def _origin() -> dict[str, object]:
    origin = Path(codology.__file__).resolve()
    in_site_packages = any(part == "site-packages" for part in origin.parts)
    inventory = sorted(
        (item.metadata["Name"].lower().replace("_", "-"), item.version)
        for item in importlib.metadata.distributions()
        if item.metadata["Name"]
    )
    return {
        "origin_in_site_packages": in_site_packages,
        "origin_is_source_tree": "src" in origin.parts
        and origin.name == "__init__.py"
        and "codology" in origin.parts,
        "inventory": [list(item) for item in inventory],
        "tenant": TENANT_A,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--layout", required=True, choices=("standard", "field"))
    parser.add_argument(
        "--scenario",
        required=True,
        choices=("immediate", "race", "resume-prepare", "resume-reapprove", "resume-commit"),
    )
    parser.add_argument("--work", required=True)
    args = parser.parse_args()
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    if args.scenario == "immediate":
        outcome = _immediate(args.layout, work)
    elif args.scenario == "race":
        outcome = _race(args.layout, work)
    elif args.scenario == "resume-prepare":
        outcome = _resume_prepare(args.layout, work)
    elif args.scenario == "resume-reapprove":
        outcome = _resume_reapprove(args.layout, work)
    else:
        outcome = _resume_commit(args.layout, work)
    report: dict[str, object] = {
        "layout": args.layout,
        "scenario": args.scenario,
        "outcome": outcome,
        "origin": _origin(),
    }
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
