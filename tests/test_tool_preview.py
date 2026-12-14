"""Tests for the read-only preview callback over session-bound toolsets.

The preview callback is served through the real catalog dispatcher to the
real policy and planning core. A valid callback returns the typed planned
outline and leaves business rows, the ledger, the outbox and the write
observer untouched; a wrong handle, a closed session or a revoked grant
returns one uniform refusal that names no object.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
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

from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import SessionRegistry
from codology.host.business import QUERY_TOOL_NAME, RESOLVE_TOOL_NAME, HostReadToolset
from codology.host.invoke import (
    INVOKE_TOOL_NAME,
    HostBusinessToolset,
    HostInvokeToolset,
)
from codology.host.preview import PREVIEW_TOOL_NAME, HostPreviewToolset
from codology.host.rpc import HostToolCall, ToolReply
from codology.host.tool_catalog import ToolCatalog, ToolCatalogRefused
from codology.model.snapshot import DefinitionKey
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    BUDGET_KEY,
    LIMIT_KEY,
    ORDER_KEY,
    RESERVE_KEY,
    SCOPE,
    sqlite_provider,
)

READ_PINS = (ORDER_KEY, LIMIT_KEY, BUDGET_KEY)
CONTRACT_PINS = (APPROVE_KEY, ORDER_KEY, BUDGET_KEY, LIMIT_KEY)
CEILING_MINOR = 100_000


@pytest.fixture(autouse=True)
def reset_counts() -> None:
    _COUNTS["root"] = 0
    _COUNTS["child"] = 0


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "tool-preview" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def bind_preview_session(root: Path) -> Session:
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
    shared = contract(provider)
    toolset = HostBusinessToolset(
        read,
        HostInvokeToolset(read, shared),
        HostPreviewToolset(read, shared),
    )
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return Session(registry, authority, ticket, toolset, business, observed, provider)


def full_pins() -> dict[str, tuple[DefinitionKey, ...]]:
    return {
        QUERY_TOOL_NAME: READ_PINS,
        RESOLVE_TOOL_NAME: READ_PINS,
        INVOKE_TOOL_NAME: CONTRACT_PINS,
        PREVIEW_TOOL_NAME: CONTRACT_PINS,
    }


def preview_catalog(session: Session) -> ToolCatalog:
    return ToolCatalog.for_business(
        session.toolset,
        allowlist=(QUERY_TOOL_NAME, RESOLVE_TOOL_NAME, PREVIEW_TOOL_NAME, INVOKE_TOOL_NAME),
        pins=full_pins(),
    )


def query_handle(catalog: ToolCatalog, session: Session, definition: DefinitionKey) -> str:
    reply = catalog.dispatch(
        HostToolCall(
            "call-q-" + definition.identity,
            "toolu-q-" + definition.identity,
            QUERY_TOOL_NAME,
            {"definition": definition.identity, "limit": 10, "count": True},
        ),
        session.grants(),
    )
    rows = cast(list[object], body(reply)["rows"])
    first = cast(dict[str, object], rows[0])
    handle = first["handle"]
    assert isinstance(handle, str)
    return handle


def all_handles(catalog: ToolCatalog, session: Session) -> tuple[str, str, str]:
    return (
        query_handle(catalog, session, ORDER_KEY),
        query_handle(catalog, session, BUDGET_KEY),
        query_handle(catalog, session, LIMIT_KEY),
    )


def preview_via_catalog(
    catalog: ToolCatalog,
    session: Session,
    order_handle: str,
    budget_handle: str,
    limit_handle: str,
    *,
    amount_minor: int = AMOUNT,
    extra: dict[str, object] | None = None,
) -> ToolReply:
    arguments: dict[str, object] = {
        "order_handle": order_handle,
        "budget_handle": budget_handle,
        "limit_handle": limit_handle,
        "reason": "approved for the isolated case",
        "amount_minor": amount_minor,
    }
    if extra:
        arguments.update(extra)
    return catalog.dispatch(
        HostToolCall("call-preview", "toolu-preview", PREVIEW_TOOL_NAME, arguments),
        session.grants(),
    )


def invoke_via_catalog(
    catalog: ToolCatalog,
    session: Session,
    order_handle: str,
    budget_handle: str,
    limit_handle: str,
) -> ToolReply:
    return catalog.dispatch(
        HostToolCall(
            "call-invoke",
            "toolu-invoke",
            INVOKE_TOOL_NAME,
            {
                "order_handle": order_handle,
                "budget_handle": budget_handle,
                "limit_handle": limit_handle,
                "reason": "approved for the isolated case",
                "amount_minor": AMOUNT,
                "request_key": REQUEST_KEY,
            },
        ),
        session.grants(),
    )


def snapshot(session: Session) -> tuple[object, ...]:
    return (
        state(session.business),
        budget_state(session.business),
        ledger_rows(session.business),
        _outbox_rows(session.business),
        list(session.observed),
    )


def assert_preview_refused(reply: ToolReply, session: Session, before: tuple[object, ...]) -> None:
    assert reply.is_error is True
    assert reply.texts == ("preview refused",)
    text = reply.texts[0]
    for secret in ("PO-1", TENANT_A, SUBJECT_A, "approved_amount", "budget_insufficient"):
        assert secret not in text
    assert snapshot(session) == before


def test_preview_via_catalog_returns_typed_outline_and_writes_nothing(root: Path) -> None:
    session = bind_preview_session(root)
    catalog = preview_catalog(session)
    assert catalog.names == (
        QUERY_TOOL_NAME,
        RESOLVE_TOOL_NAME,
        INVOKE_TOOL_NAME,
        PREVIEW_TOOL_NAME,
    )
    order_handle, budget_handle, limit_handle = all_handles(catalog, session)
    before = snapshot(session)

    reply = preview_via_catalog(catalog, session, order_handle, budget_handle, limit_handle)

    payload = body(reply)
    assert set(payload) == {"status", "would_create", "creates", "writes", "children", "effects"}
    assert payload["status"] == "planned"
    assert payload["would_create"] is False
    assert payload["creates"] == []
    assert payload["effects"] == []
    assert payload["children"] == [RESERVE_KEY.identity]
    writes = {
        cast(str, cast(dict[str, object], item)["resource"]): cast(
            dict[str, object], cast(dict[str, object], item)["changes"]
        )
        for item in cast(list[object], payload["writes"])
    }
    assert writes == {
        ORDER_KEY.identity: {"status": "APPROVED", "approved_amount": AMOUNT},
        BUDGET_KEY.identity: {
            "reserved": AMOUNT,
            "available_after_reservation": {
                "currency": "USD",
                "minor": CEILING_MINOR - AMOUNT,
            },
            "available_source_key": "BL-1",
            "available_source_revision": 1,
            "available_source_ceiling_minor": CEILING_MINOR,
            "available_reserved_after_minor": AMOUNT,
        },
    }
    text = reply.texts[0]
    for secret in ("PO-1", TENANT_A, SUBJECT_A, "execution_id", "request_key", REQUEST_KEY):
        assert secret not in text
    # Planning ran the handlers into the in-memory collector only: no business
    # row, ledger entry, outbox row or observed write moved.
    assert _COUNTS == {"root": 1, "child": 1}
    assert snapshot(session) == before

    # The preview claimed no request identity: the same handles still commit.
    committed = body(
        invoke_via_catalog(catalog, session, order_handle, budget_handle, limit_handle)
    )
    assert committed["status"] == "COMMITTED"
    assert committed["request_key"] == REQUEST_KEY
    assert len(ledger_rows(session.business)) == 1
    assert len(session.observed) == 2
    assert _COUNTS == {"root": 2, "child": 2}


def test_preview_refuses_forged_swapped_and_self_built_arguments(root: Path) -> None:
    session = bind_preview_session(root)
    catalog = preview_catalog(session)
    order_handle, budget_handle, limit_handle = all_handles(catalog, session)
    before = snapshot(session)

    forged = preview_via_catalog(catalog, session, "href_forged", budget_handle, limit_handle)
    assert_preview_refused(forged, session, before)

    swapped = preview_via_catalog(catalog, session, budget_handle, order_handle, limit_handle)
    assert_preview_refused(swapped, session, before)

    self_built = preview_via_catalog(
        catalog,
        session,
        order_handle,
        budget_handle,
        limit_handle,
        extra={"order_ref": "PO-1"},
    )
    assert_preview_refused(self_built, session, before)

    with_request_key = preview_via_catalog(
        catalog,
        session,
        order_handle,
        budget_handle,
        limit_handle,
        extra={"request_key": REQUEST_KEY},
    )
    assert_preview_refused(with_request_key, session, before)
    assert _COUNTS == {"root": 0, "child": 0}


def test_preview_refuses_after_read_revocation_without_running_handlers(root: Path) -> None:
    session = bind_preview_session(root)
    catalog = preview_catalog(session)
    order_handle, budget_handle, limit_handle = all_handles(catalog, session)
    before = snapshot(session)
    session.authority.revoke_permission(
        SUBJECT_A, TENANT_A, "query", BUDGET_KEY.identity, "read", SCOPE, actor="operator"
    )

    reply = preview_via_catalog(catalog, session, order_handle, budget_handle, limit_handle)

    assert_preview_refused(reply, session, before)
    assert _COUNTS == {"root": 0, "child": 0}


def test_preview_refuses_after_write_revocation_at_plan_authority(root: Path) -> None:
    session = bind_preview_session(root)
    catalog = preview_catalog(session)
    order_handle, budget_handle, limit_handle = all_handles(catalog, session)
    before = snapshot(session)
    session.authority.revoke_permission(
        SUBJECT_A,
        TENANT_A,
        "write",
        ORDER_KEY.identity,
        "approved_amount",
        SCOPE,
        actor="operator",
    )

    reply = preview_via_catalog(catalog, session, order_handle, budget_handle, limit_handle)

    assert_preview_refused(reply, session, before)


def test_preview_business_rejection_writes_nothing_and_leaks_no_detail(root: Path) -> None:
    session = bind_preview_session(root)
    catalog = preview_catalog(session)
    order_handle, budget_handle, limit_handle = all_handles(catalog, session)
    before = snapshot(session)

    reply = preview_via_catalog(
        catalog,
        session,
        order_handle,
        budget_handle,
        limit_handle,
        amount_minor=CEILING_MINOR + 1,
    )

    assert_preview_refused(reply, session, before)


def test_preview_refuses_after_session_close(root: Path) -> None:
    session = bind_preview_session(root)
    catalog = preview_catalog(session)
    order_handle, budget_handle, limit_handle = all_handles(catalog, session)
    before = snapshot(session)
    session.toolset.close()

    reply = catalog.dispatch(
        HostToolCall(
            "call-preview-closed",
            "toolu-preview-closed",
            PREVIEW_TOOL_NAME,
            {
                "order_handle": order_handle,
                "budget_handle": budget_handle,
                "limit_handle": limit_handle,
                "reason": "approved for the isolated case",
                "amount_minor": AMOUNT,
            },
        ),
        session.grants(),
    )

    assert reply.is_error is True
    assert reply.texts == ("preview refused",)
    assert snapshot(session) == before


def test_preview_route_and_pins_are_host_selected(root: Path) -> None:
    session = bind_preview_session(root)
    catalog = preview_catalog(session)

    entry = next(item for item in catalog.publication() if item["name"] == PREVIEW_TOOL_NAME)
    parameters = cast(dict[str, object], entry["parameters"])
    properties = cast(dict[str, object], parameters["properties"])
    assert set(properties) == {
        "order_handle",
        "budget_handle",
        "limit_handle",
        "reason",
        "amount_minor",
    }
    assert parameters["additionalProperties"] is False
    pinned = {
        (cast(dict[str, object], item)["identity"], cast(dict[str, object], item)["version"])
        for item in cast(list[object], entry["definitions"])
    }
    assert pinned == {(pin.identity, pin.version) for pin in CONTRACT_PINS}

    preview_toolset = session.toolset.preview_toolset
    assert preview_toolset is not None
    standalone = ToolCatalog.for_preview(
        preview_toolset,
        allowlist=(PREVIEW_TOOL_NAME,),
        pins={PREVIEW_TOOL_NAME: CONTRACT_PINS},
    )
    assert standalone.names == (PREVIEW_TOOL_NAME,)

    read_only = ToolCatalog.for_business(
        session.toolset,
        allowlist=(QUERY_TOOL_NAME, RESOLVE_TOOL_NAME),
        pins={QUERY_TOOL_NAME: READ_PINS, RESOLVE_TOOL_NAME: READ_PINS},
    )
    order_handle = query_handle(read_only, session, ORDER_KEY)
    budget_handle = query_handle(read_only, session, BUDGET_KEY)
    limit_handle = query_handle(read_only, session, LIMIT_KEY)
    before = snapshot(session)
    closed_route = preview_via_catalog(
        read_only, session, order_handle, budget_handle, limit_handle
    )
    assert closed_route.is_error is True
    assert closed_route.texts == ("tool refused",)
    assert snapshot(session) == before
    assert _COUNTS == {"root": 0, "child": 0}

    wrong_pins = full_pins()
    wrong_pins[PREVIEW_TOOL_NAME] = (ORDER_KEY,)
    with pytest.raises(ToolCatalogRefused) as caught:
        ToolCatalog.for_business(
            session.toolset,
            allowlist=(QUERY_TOOL_NAME, PREVIEW_TOOL_NAME),
            pins={
                QUERY_TOOL_NAME: READ_PINS,
                PREVIEW_TOOL_NAME: wrong_pins[PREVIEW_TOOL_NAME],
            },
        )
    assert caught.value.reason == "pin"


def test_preview_allowlist_without_composed_preview_refuses_at_build(root: Path) -> None:
    from test_host_invoke import bind_session

    session = bind_session(root)
    assert session.toolset.preview_toolset is None
    with pytest.raises(ToolCatalogRefused) as caught:
        ToolCatalog.for_business(
            session.toolset,
            allowlist=(QUERY_TOOL_NAME, PREVIEW_TOOL_NAME),
            pins={QUERY_TOOL_NAME: READ_PINS, PREVIEW_TOOL_NAME: CONTRACT_PINS},
        )
    assert caught.value.reason == "config"
