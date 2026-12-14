"""Tests for the authorized invoke callback over session-bound toolsets.

The invoke callback is served through the real catalog dispatcher to the
real policy and engine core, optionally crossing one host-selected
execution strategy. A valid callback commits the same pinned Action the
direct host invoke runs, under the session's own request identity; a
revoked root, child, read or field-write permission refuses before any
write. Discovery and a successful preview grant nothing: the callback
still passes every live gate. An independent observer reads the order,
budget and ledger rows — including the intent fingerprint and the stored
execution receipt — rather than trusting the reply alone. A session
without the separate result-read permission receives one uniform refusal
that leaks no receipt and claims no rollback: the commit stands in the
ledger and replays under the same request key once the permission
returns.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from test_host_invoke import (
    _COUNTS,  # pyright: ignore[reportPrivateUsage]
    AMOUNT,
    CHANNEL,
    CHILD,
    REQUEST_KEY,
    SUBJECT_A,
    TENANT_A,
    Session,
    _outbox_rows,  # pyright: ignore[reportPrivateUsage]
    body,
    budget_state,
    contract,
    ledger_rows,
    provision,
    resources,
    state,
)
from test_tool_preview import all_handles, preview_catalog, preview_via_catalog, snapshot

from codology.actions.results import ActionResult
from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import SessionRegistry
from codology.host.business import HostReadToolset
from codology.host.dispatch import DispatchCall
from codology.host.invoke import (
    INVOKE_TOOL_NAME,
    HostBusinessToolset,
    HostInvokeToolset,
)
from codology.host.preview import HostPreviewToolset
from codology.host.rpc import HostToolCall, ToolReply
from codology.host.tool_catalog import ToolCatalog
from codology.plugins.registry import (
    PluginDescriptor,
    PluginRegistry,
    PluginSelection,
)
from codology.read.query import ReadGrant
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    BUDGET_KEY,
    ORDER_KEY,
    RESERVE_KEY,
    SCOPE,
    sqlite_provider,
)

STRATEGY_ID = "tool-invoke.strategy"
SELECTION = PluginSelection(STRATEGY_ID, "1.0.0")


@pytest.fixture(autouse=True)
def reset_counts() -> None:
    _COUNTS["root"] = 0
    _COUNTS["child"] = 0


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "tool-invoke" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


class RecordingStrategy:
    """Strategy handle that records the call and executes it once, inline."""

    strategy_id = STRATEGY_ID
    version = "1.0.0"

    def __init__(self) -> None:
        self.calls: list[DispatchCall] = []
        self.submit_calls = 0
        self.before_execute: Callable[[], None] | None = None

    def submit(self, call: DispatchCall, execute: Callable[[], ActionResult]) -> ActionResult:
        self.submit_calls += 1
        self.calls.append(call)
        if self.before_execute is not None:
            self.before_execute()
        return execute()


class MutatingStrategy(RecordingStrategy):
    """Strategy that tries to rewrite the identified call in flight."""

    def __init__(self) -> None:
        super().__init__()
        self.mutation_errors: list[Exception] = []

    def submit(self, call: DispatchCall, execute: Callable[[], ActionResult]) -> ActionResult:
        self.submit_calls += 1
        self.calls.append(call)
        attempts: list[Callable[[], object]] = [
            lambda: setattr(call, "request_key", "strategy-key"),
            lambda: setattr(call, "principal_id", "strategy-principal"),
            lambda: cast(dict[str, object], call.parameters).__setitem__("reason", "rewritten"),
        ]
        for mutate in attempts:
            try:
                mutate()
            except Exception as error:
                self.mutation_errors.append(error)
        return execute()


class RefusingStrategy(RecordingStrategy):
    """Strategy that fails the handoff before execution, with detail."""

    def submit(self, call: DispatchCall, execute: Callable[[], ActionResult]) -> ActionResult:
        self.submit_calls += 1
        raise RuntimeError("executor backend unavailable at db-secret-path")


def strategy_registry(handle: object, *, activate: bool = True) -> PluginRegistry:
    def factory(config: Mapping[str, object]) -> object:
        return handle

    registry = PluginRegistry(supported_api_versions=("1",), selections=(SELECTION,))
    registry.register(
        PluginDescriptor(plugin_id=STRATEGY_ID, version="1.0.0", api_version="1", factory=factory)
    )
    if activate:
        registry.activate(STRATEGY_ID, {})
    return registry


def bind_invoke_session(
    root: Path,
    *,
    registry: PluginRegistry | None = None,
    selection: PluginSelection | None = None,
) -> Session:
    from conformance.fixtures import build_database

    authority = provision(root)
    business = build_database(root / "business.sqlite3")
    sessions = SessionRegistry(authority)
    ticket = sessions.open(
        LoginIdentity(SUBJECT_A, 1), tenant=TENANT_A, child=CHILD, channel=CHANNEL
    )
    policy = HostPolicyAuthority(sessions)
    observed: list[WriteStatement] = []
    provider = sqlite_provider(business)
    provider.write_observer = observed.append
    read = HostReadToolset(provider, resources())
    shared = contract(provider)
    toolset = HostBusinessToolset(
        read,
        HostInvokeToolset(
            read,
            shared,
            strategy_registry=registry,
            strategy_selection=selection,
        ),
        HostPreviewToolset(read, shared),
    )
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return Session(sessions, authority, ticket, toolset, business, observed, provider)


def invoke_via_catalog(
    catalog: ToolCatalog,
    session: Session,
    order_handle: str,
    budget_handle: str,
    limit_handle: str,
    *,
    amount_minor: int = AMOUNT,
    extra: Mapping[str, object] | None = None,
) -> ToolReply:
    arguments: dict[str, object] = {
        "order_handle": order_handle,
        "budget_handle": budget_handle,
        "limit_handle": limit_handle,
        "reason": "approved for the isolated case",
        "amount_minor": amount_minor,
        "request_key": REQUEST_KEY,
    }
    if extra:
        arguments.update(extra)
    return catalog.dispatch(
        HostToolCall("call-invoke", "toolu-invoke", INVOKE_TOOL_NAME, arguments),
        session.grants(),
    )


def ledger_receipt(business: Path) -> tuple[object, ...]:
    """Read the stored ledger row through an independent observer connection."""
    with sqlite3.connect(business) as connection:
        found = connection.execute(
            "SELECT tenant, principal, action, request_key, status, "
            "execution_id, intent_fingerprint FROM request_ledger"
        ).fetchone()
    assert found is not None
    return found


def assert_invoke_refused(reply: ToolReply, session: Session, before: tuple[object, ...]) -> None:
    assert reply.is_error is True
    assert reply.texts == ("invoke refused",)
    text = reply.texts[0]
    for secret in (TENANT_A, SUBJECT_A, REQUEST_KEY, "execution_id"):
        assert secret not in text
    assert snapshot(session) == before


def test_invoke_via_catalog_through_strategy_commits_with_request_identity(root: Path) -> None:
    strategy = RecordingStrategy()
    session = bind_invoke_session(
        root,
        registry=strategy_registry(strategy),
        selection=SELECTION,
    )
    catalog = preview_catalog(session)

    entry = next(item for item in catalog.publication() if item["name"] == INVOKE_TOOL_NAME)
    parameters = cast(dict[str, object], entry["parameters"])
    properties = cast(dict[str, object], parameters["properties"])
    assert set(properties) == {
        "order_handle",
        "budget_handle",
        "limit_handle",
        "reason",
        "amount_minor",
        "request_key",
    }
    assert parameters["additionalProperties"] is False

    order_handle, budget_handle, limit_handle = all_handles(catalog, session)
    before = snapshot(session)
    planned = body(preview_via_catalog(catalog, session, order_handle, budget_handle, limit_handle))
    assert planned["status"] == "planned"
    assert snapshot(session) == before
    assert strategy.submit_calls == 0

    reply = invoke_via_catalog(catalog, session, order_handle, budget_handle, limit_handle)

    payload = body(reply)
    assert payload["status"] == "COMMITTED"
    assert payload["deduplicated"] is False
    assert payload["request_key"] == REQUEST_KEY
    children = payload["children"]
    assert isinstance(children, list) and RESERVE_KEY.identity in children
    committed = payload["committed"]
    assert isinstance(committed, list)
    assert {
        cast(dict[str, object], item)["resource"] for item in cast(list[object], committed)
    } == {ORDER_KEY.identity, BUDGET_KEY.identity}

    assert strategy.submit_calls == 1
    (call,) = strategy.calls
    assert call.action == APPROVE_KEY
    assert call.request_key == REQUEST_KEY
    assert call.principal_id == SUBJECT_A
    assert call.tenant_id == TENANT_A
    assert call.parameters["reason"] == "approved for the isolated case"
    assert all(not isinstance(value, ReadGrant) for value in call.parameters.values())

    assert state(session.business) == ("APPROVED", AMOUNT, 2)
    assert budget_state(session.business) == (AMOUNT, 2)
    receipt = ledger_receipt(session.business)
    assert receipt[:5] == (
        TENANT_A,
        SUBJECT_A,
        APPROVE_KEY.identity,
        REQUEST_KEY,
        "COMMITTED",
    )
    assert receipt[5] == payload["execution_id"]
    assert isinstance(receipt[6], str) and receipt[6]
    assert _outbox_rows(session.business) == []
    assert _COUNTS == {"root": 2, "child": 2}
    assert len(session.observed) == 2
    assert len({statement.transaction for statement in session.observed}) == 1

    after_first = snapshot(session)
    replay = body(invoke_via_catalog(catalog, session, order_handle, budget_handle, limit_handle))
    assert replay["deduplicated"] is True
    assert replay["execution_id"] == payload["execution_id"]
    assert snapshot(session) == after_first
    assert _COUNTS == {"root": 2, "child": 2}
    assert strategy.submit_calls == 2


def test_catalog_invoke_matches_direct_host_invoke_outcome(root: Path) -> None:
    from test_host_invoke import bind_session

    direct_root = root / "direct"
    direct_root.mkdir(parents=True)
    direct = bind_session(direct_root)
    direct_handles = direct.handles()
    direct_reply = body(direct.invoke(*direct_handles))
    direct_observed = (
        direct_reply["status"],
        direct_reply["request_key"],
        direct_reply["deduplicated"],
        direct_reply["committed"],
        direct_reply["children"],
        state(direct.business),
        budget_state(direct.business),
        ledger_rows(direct.business),
    )
    assert _COUNTS == {"root": 1, "child": 1}
    _COUNTS["root"] = 0
    _COUNTS["child"] = 0

    catalog_root = root / "catalog"
    catalog_root.mkdir(parents=True)
    strategy = RecordingStrategy()
    session = bind_invoke_session(
        catalog_root,
        registry=strategy_registry(strategy),
        selection=SELECTION,
    )
    catalog = preview_catalog(session)
    handles = all_handles(catalog, session)
    via_reply = body(invoke_via_catalog(catalog, session, *handles))
    via_observed = (
        via_reply["status"],
        via_reply["request_key"],
        via_reply["deduplicated"],
        via_reply["committed"],
        via_reply["children"],
        state(session.business),
        budget_state(session.business),
        ledger_rows(session.business),
    )
    assert via_observed == direct_observed
    assert _COUNTS == {"root": 1, "child": 1}
    assert strategy.submit_calls == 1


@pytest.mark.parametrize(
    ("operation", "definition", "action", "expected_counts", "expected_submits"),
    (
        ("invoke", APPROVE_KEY.identity, "approve", {"root": 0, "child": 0}, 0),
        ("invoke", RESERVE_KEY.identity, "reserve", {"root": 0, "child": 0}, 0),
        ("query", BUDGET_KEY.identity, "read", {"root": 0, "child": 0}, 0),
        ("write", ORDER_KEY.identity, "approved_amount", {"root": 1, "child": 1}, 1),
    ),
)
def test_revoked_permission_refuses_invoke_before_any_write(
    root: Path,
    operation: str,
    definition: str,
    action: str,
    expected_counts: dict[str, int],
    expected_submits: int,
) -> None:
    strategy = RecordingStrategy()
    session = bind_invoke_session(
        root,
        registry=strategy_registry(strategy),
        selection=SELECTION,
    )
    catalog = preview_catalog(session)
    handles = all_handles(catalog, session)
    before = snapshot(session)
    session.authority.revoke_permission(
        SUBJECT_A, TENANT_A, operation, definition, action, SCOPE, actor="operator"
    )

    reply = invoke_via_catalog(catalog, session, *handles)

    assert_invoke_refused(reply, session, before)
    assert expected_counts == _COUNTS
    assert strategy.submit_calls == expected_submits
    assert ledger_rows(session.business) == []


def test_preview_and_self_declared_authority_grant_no_write_permission(root: Path) -> None:
    strategy = RecordingStrategy()
    session = bind_invoke_session(
        root,
        registry=strategy_registry(strategy),
        selection=SELECTION,
    )
    catalog = preview_catalog(session)
    handles = all_handles(catalog, session)
    planned = body(preview_via_catalog(catalog, session, *handles))
    assert planned["status"] == "planned"
    assert _COUNTS == {"root": 1, "child": 1}

    before = snapshot(session)
    self_declared = invoke_via_catalog(
        catalog,
        session,
        *handles,
        extra={"tenant": TENANT_A, "principal_id": SUBJECT_A},
    )
    assert_invoke_refused(self_declared, session, before)
    assert strategy.submit_calls == 0

    session.authority.revoke_permission(
        SUBJECT_A,
        TENANT_A,
        "invoke",
        APPROVE_KEY.identity,
        "approve",
        SCOPE,
        actor="operator",
    )
    after_preview_invoke = invoke_via_catalog(catalog, session, *handles)
    assert_invoke_refused(after_preview_invoke, session, before)
    assert _COUNTS == {"root": 1, "child": 1}
    assert strategy.submit_calls == 0


def test_strategy_cannot_rewrite_call_identity_or_parameters(root: Path) -> None:
    strategy = MutatingStrategy()
    session = bind_invoke_session(
        root,
        registry=strategy_registry(strategy),
        selection=SELECTION,
    )
    catalog = preview_catalog(session)
    handles = all_handles(catalog, session)

    payload = body(invoke_via_catalog(catalog, session, *handles))

    assert payload["status"] == "COMMITTED"
    assert payload["request_key"] == REQUEST_KEY
    assert len(strategy.mutation_errors) == 3
    assert strategy.submit_calls == 1
    receipt = ledger_receipt(session.business)
    assert receipt[1] == SUBJECT_A
    assert receipt[3] == REQUEST_KEY
    assert state(session.business) == ("APPROVED", AMOUNT, 2)


def test_revocation_between_submit_and_execution_refuses_without_writing(root: Path) -> None:
    strategy = RecordingStrategy()
    session = bind_invoke_session(
        root,
        registry=strategy_registry(strategy),
        selection=SELECTION,
    )

    def revoke_root() -> None:
        session.authority.revoke_permission(
            SUBJECT_A,
            TENANT_A,
            "invoke",
            APPROVE_KEY.identity,
            "approve",
            SCOPE,
            actor="operator",
        )

    strategy.before_execute = revoke_root
    catalog = preview_catalog(session)
    handles = all_handles(catalog, session)
    before = snapshot(session)

    reply = invoke_via_catalog(catalog, session, *handles)

    assert_invoke_refused(reply, session, before)
    assert strategy.submit_calls == 1
    assert ledger_rows(session.business) == []


def test_strategy_refusal_and_inactive_selection_write_nothing(root: Path) -> None:
    refusing = RefusingStrategy()
    refusing_root = root / "refusing"
    refusing_root.mkdir(parents=True)
    session = bind_invoke_session(
        refusing_root,
        registry=strategy_registry(refusing),
        selection=SELECTION,
    )
    catalog = preview_catalog(session)
    handles = all_handles(catalog, session)
    before = snapshot(session)

    reply = invoke_via_catalog(catalog, session, *handles)

    assert_invoke_refused(reply, session, before)
    assert "db-secret-path" not in reply.texts[0]
    assert refusing.submit_calls == 1
    assert _COUNTS == {"root": 0, "child": 0}

    inactive = RecordingStrategy()
    inactive_root = root / "inactive"
    inactive_root.mkdir(parents=True)
    _COUNTS["root"] = 0
    _COUNTS["child"] = 0
    inactive_session = bind_invoke_session(
        inactive_root,
        registry=strategy_registry(inactive, activate=False),
        selection=SELECTION,
    )
    inactive_catalog = preview_catalog(inactive_session)
    inactive_handles = all_handles(inactive_catalog, inactive_session)
    inactive_before = snapshot(inactive_session)

    inactive_reply = invoke_via_catalog(inactive_catalog, inactive_session, *inactive_handles)

    assert_invoke_refused(inactive_reply, inactive_session, inactive_before)
    assert inactive.submit_calls == 0
    assert _COUNTS == {"root": 0, "child": 0}


def test_incomplete_strategy_pair_refuses_at_build(root: Path) -> None:
    session = bind_invoke_session(root)
    read = session.toolset.read_toolset
    invoke_contract = session.toolset.invoke_toolset.contract
    registry = strategy_registry(RecordingStrategy())

    with pytest.raises(ValueError, match="together"):
        HostInvokeToolset(read, invoke_contract, strategy_registry=registry)
    with pytest.raises(ValueError, match="together"):
        HostInvokeToolset(read, invoke_contract, strategy_selection=SELECTION)
    with pytest.raises(TypeError):
        HostInvokeToolset(
            read,
            invoke_contract,
            strategy_registry=cast(PluginRegistry, object()),
            strategy_selection=SELECTION,
        )


def test_missing_result_read_hides_receipt_without_claiming_rollback(root: Path) -> None:
    strategy = RecordingStrategy()
    session = bind_invoke_session(
        root,
        registry=strategy_registry(strategy),
        selection=SELECTION,
    )
    catalog = preview_catalog(session)
    handles = all_handles(catalog, session)
    session.authority.revoke_permission(
        SUBJECT_A,
        TENANT_A,
        "record",
        APPROVE_KEY.identity,
        "approve",
        SCOPE,
        actor="operator",
    )

    reply = invoke_via_catalog(catalog, session, *handles)

    assert reply.is_error is True
    assert reply.texts == ("invoke refused",)
    text = reply.texts[0].lower()
    assert "execution_id" not in text
    assert "rollback" not in text
    assert "rolled" not in text
    # The guarded invocation committed: the refusal hides the receipt, it
    # does not undo the writes or the ledger claim.
    assert state(session.business) == ("APPROVED", AMOUNT, 2)
    assert budget_state(session.business) == (AMOUNT, 2)
    receipt = ledger_receipt(session.business)
    assert receipt[:5] == (
        TENANT_A,
        SUBJECT_A,
        APPROVE_KEY.identity,
        REQUEST_KEY,
        "COMMITTED",
    )
    stored_execution_id = receipt[5]
    assert _COUNTS == {"root": 1, "child": 1}

    session.authority.grant_permission(
        SUBJECT_A,
        TENANT_A,
        "record",
        APPROVE_KEY.identity,
        "approve",
        SCOPE,
        actor="operator",
    )
    replay = body(invoke_via_catalog(catalog, session, *handles))
    assert replay["status"] == "COMMITTED"
    assert replay["deduplicated"] is True
    assert replay["execution_id"] == stored_execution_id
    assert replay["request_key"] == REQUEST_KEY
    assert _COUNTS == {"root": 1, "child": 1}
    assert len(ledger_rows(session.business)) == 1
