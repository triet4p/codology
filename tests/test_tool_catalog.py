"""Tests for the host-selected tool catalog over session-bound toolsets."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from test_host_invoke import (
    AMOUNT,
    CHANNEL,
    CHILD,
    REQUEST_KEY,
    SUBJECT_A,
    TENANT_A,
    Session,
    bind_session,
    body,
    ledger_rows,
)

from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.business import QUERY_TOOL_NAME, RESOLVE_TOOL_NAME
from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.host.tool_catalog import (
    ToolCatalog,
    ToolCatalogEntry,
    ToolCatalogRefused,
)
from codology.model.snapshot import DefinitionKey
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    APPROVE_PERMISSION,
    BUDGET_KEY,
    LIMIT_KEY,
    ORDER_KEY,
    READ_ORDER,
    SCOPE,
)

READ_PINS = (ORDER_KEY, LIMIT_KEY, BUDGET_KEY)
INVOKE_PINS = (APPROVE_KEY, ORDER_KEY, BUDGET_KEY, LIMIT_KEY)


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "tool-catalog" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def full_pins() -> dict[str, tuple[DefinitionKey, ...]]:
    return {
        QUERY_TOOL_NAME: READ_PINS,
        RESOLVE_TOOL_NAME: READ_PINS,
        INVOKE_TOOL_NAME: INVOKE_PINS,
    }


def full_catalog(session: Session) -> ToolCatalog:
    return ToolCatalog.for_business(
        session.toolset,
        allowlist=(QUERY_TOOL_NAME, RESOLVE_TOOL_NAME, INVOKE_TOOL_NAME),
        pins=full_pins(),
    )


def pinned_set(entry: Mapping[str, object]) -> set[tuple[str, str]]:
    raw = cast(list[object], entry["definitions"])
    result: set[tuple[str, str]] = set()
    for item in raw:
        mapping = cast(Mapping[str, object], item)
        identity = cast(str, mapping["identity"])
        version = cast(str, mapping["version"])
        result.add((identity, version))
    return result


def expected_pins(pins: tuple[DefinitionKey, ...]) -> set[tuple[str, str]]:
    return {(pin.identity, pin.version) for pin in pins}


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
    first = cast(Mapping[str, object], rows[0])
    handle = first["handle"]
    assert isinstance(handle, str)
    return handle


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


def test_valid_profile_publishes_exact_allowlist_pins_and_business_schema(
    root: Path,
) -> None:
    session = bind_session(root)
    catalog = full_catalog(session)

    assert catalog.names == (QUERY_TOOL_NAME, RESOLVE_TOOL_NAME, INVOKE_TOOL_NAME)
    published = catalog.publication()
    assert [cast(str, entry["name"]) for entry in published] == [
        QUERY_TOOL_NAME,
        RESOLVE_TOOL_NAME,
        INVOKE_TOOL_NAME,
    ]
    read_entries = [entry for entry in published if entry["name"] != INVOKE_TOOL_NAME]
    for entry in read_entries:
        assert pinned_set(entry) == expected_pins(READ_PINS)
    invoke_entry = published[-1]
    assert pinned_set(invoke_entry) == expected_pins(INVOKE_PINS)

    invoke_parameters = cast(Mapping[str, object], invoke_entry["parameters"])
    invoke_properties = cast(Mapping[str, object], invoke_parameters["properties"])
    assert set(invoke_properties) == {
        "order_handle",
        "budget_handle",
        "limit_handle",
        "reason",
        "amount_minor",
        "request_key",
    }
    assert invoke_parameters["additionalProperties"] is False
    query_parameters = cast(Mapping[str, object], published[0]["parameters"])
    query_properties = cast(Mapping[str, object], query_parameters["properties"])
    assert set(query_properties) == {"definition", "limit", "count", "cursor"}
    definition_schema = cast(Mapping[str, object], query_properties["definition"])
    assert definition_schema["enum"] == [
        ORDER_KEY.identity,
        LIMIT_KEY.identity,
        BUDGET_KEY.identity,
    ]

    dumped = json.dumps(published, sort_keys=True)
    for secret in (
        SUBJECT_A,
        TENANT_A,
        SCOPE,
        CHILD,
        CHANNEL,
        APPROVE_PERMISSION,
        READ_ORDER,
        "sqlite",
        "purchase_orders",
    ):
        assert secret not in dumped

    first_entry = catalog.entries[0]
    with pytest.raises(TypeError):
        cast(dict[str, object], first_entry.parameters)["type"] = "string"
    mutated = catalog.publication()
    cast(dict[str, object], cast(dict[str, object], mutated[0]["parameters"])["properties"])[
        "definition"
    ] = {"type": "string"}
    assert catalog.publication()[0]["parameters"] == published[0]["parameters"]


def test_read_only_profile_hides_invoke_and_refuses_its_route(root: Path) -> None:
    session = bind_session(root)
    order_handle, budget_handle = session.handles()
    catalog = ToolCatalog.for_business(
        session.toolset,
        allowlist=(QUERY_TOOL_NAME, RESOLVE_TOOL_NAME),
        pins={
            QUERY_TOOL_NAME: READ_PINS,
            RESOLVE_TOOL_NAME: READ_PINS,
        },
    )

    assert catalog.names == (QUERY_TOOL_NAME, RESOLVE_TOOL_NAME)
    assert INVOKE_TOOL_NAME not in catalog
    assert QUERY_TOOL_NAME in catalog

    refused = invoke_via_catalog(catalog, session, order_handle, budget_handle, "")
    assert refused.is_error is True
    assert refused.texts == ("tool refused",)
    unknown = catalog.dispatch(
        HostToolCall("call-x", "toolu-x", "host_not_a_tool", {}), session.grants()
    )
    assert unknown.is_error is True
    assert unknown.texts == ("tool refused",)
    malformed = catalog.dispatch(cast(HostToolCall, object()), session.grants())
    assert malformed.is_error is True
    assert malformed.texts == ("tool refused",)
    assert session.observed == []
    assert ledger_rows(session.business) == []

    handle = query_handle(catalog, session, ORDER_KEY)
    assert handle


def test_wrong_or_missing_pin_refuses_construction_before_publication(
    root: Path,
) -> None:
    session = bind_session(root)
    wrong_invoke = full_pins()
    wrong_invoke[INVOKE_TOOL_NAME] = (
        DefinitionKey(APPROVE_KEY.identity, "9.9.9"),
        ORDER_KEY,
        BUDGET_KEY,
        LIMIT_KEY,
    )
    with pytest.raises(ToolCatalogRefused) as caught:
        ToolCatalog.for_business(
            session.toolset,
            allowlist=(QUERY_TOOL_NAME, RESOLVE_TOOL_NAME, INVOKE_TOOL_NAME),
            pins=wrong_invoke,
        )
    assert caught.value.reason == "pin"
    assert str(caught.value) == "tool catalog refused"
    assert SUBJECT_A not in str(caught.value)
    assert TENANT_A not in str(caught.value)

    wrong_read = full_pins()
    wrong_read[QUERY_TOOL_NAME] = (
        DefinitionKey(ORDER_KEY.identity, "9.9.9"),
        LIMIT_KEY,
        BUDGET_KEY,
    )
    with pytest.raises(ToolCatalogRefused) as caught_read:
        ToolCatalog.for_business(
            session.toolset,
            allowlist=(QUERY_TOOL_NAME, RESOLVE_TOOL_NAME, INVOKE_TOOL_NAME),
            pins=wrong_read,
        )
    assert caught_read.value.reason == "pin"

    missing = full_pins()
    del missing[INVOKE_TOOL_NAME]
    with pytest.raises(ToolCatalogRefused) as caught_missing:
        ToolCatalog.for_business(
            session.toolset,
            allowlist=(QUERY_TOOL_NAME, RESOLVE_TOOL_NAME, INVOKE_TOOL_NAME),
            pins=missing,
        )
    assert caught_missing.value.reason == "pin"

    with pytest.raises(ToolCatalogRefused) as caught_unknown:
        ToolCatalog.for_business(
            session.toolset,
            allowlist=(QUERY_TOOL_NAME, "host_business_invoke_v2"),
            pins={
                QUERY_TOOL_NAME: READ_PINS,
                "host_business_invoke_v2": INVOKE_PINS,
            },
        )
    assert caught_unknown.value.reason == "config"

    with pytest.raises(ToolCatalogRefused) as caught_empty:
        ToolCatalog.for_business(session.toolset, allowlist=(), pins={})
    assert caught_empty.value.reason == "config"

    with pytest.raises(ToolCatalogRefused) as caught_duplicate:
        ToolCatalog.for_business(
            session.toolset,
            allowlist=(QUERY_TOOL_NAME, QUERY_TOOL_NAME),
            pins={QUERY_TOOL_NAME: READ_PINS},
        )
    assert caught_duplicate.value.reason == "config"


def test_catalogued_invoke_commits_and_replays_through_catalog(root: Path) -> None:
    session = bind_session(root)
    catalog = full_catalog(session)
    order_handle = query_handle(catalog, session, ORDER_KEY)
    budget_handle = query_handle(catalog, session, BUDGET_KEY)
    limit_handle = query_handle(catalog, session, LIMIT_KEY)

    committed = body(
        invoke_via_catalog(catalog, session, order_handle, budget_handle, limit_handle)
    )
    assert committed["status"] == "COMMITTED"
    assert committed["request_key"] == REQUEST_KEY
    assert session.observed
    writes_after_commit = len(session.observed)
    assert len(ledger_rows(session.business)) == 1

    replay = body(invoke_via_catalog(catalog, session, order_handle, budget_handle, limit_handle))
    assert replay["status"] == "COMMITTED"
    assert replay["deduplicated"] is True
    assert len(session.observed) == writes_after_commit
    assert len(ledger_rows(session.business)) == 1


def test_read_and_invoke_factories_pin_their_own_surfaces(root: Path) -> None:
    session = bind_session(root)
    read_catalog = ToolCatalog.for_read(
        session.toolset.read_toolset,
        allowlist=(QUERY_TOOL_NAME,),
        pins={QUERY_TOOL_NAME: READ_PINS},
    )
    assert read_catalog.names == (QUERY_TOOL_NAME,)
    assert pinned_set(read_catalog.publication()[0]) == expected_pins(READ_PINS)

    invoke_catalog = ToolCatalog.for_invoke(
        session.toolset.invoke_toolset,
        allowlist=(INVOKE_TOOL_NAME,),
        pins={INVOKE_TOOL_NAME: INVOKE_PINS},
    )
    assert invoke_catalog.names == (INVOKE_TOOL_NAME,)
    assert pinned_set(invoke_catalog.publication()[0]) == expected_pins(INVOKE_PINS)

    with pytest.raises(ToolCatalogRefused) as caught:
        ToolCatalog.for_read(
            session.toolset.read_toolset,
            allowlist=(QUERY_TOOL_NAME, RESOLVE_TOOL_NAME),
            pins={QUERY_TOOL_NAME: READ_PINS, RESOLVE_TOOL_NAME: (ORDER_KEY,)},
        )
    assert caught.value.reason == "pin"


def test_generic_constructor_cannot_bypass_business_pins(root: Path) -> None:
    session = bind_session(root)
    invoke_definition = session.toolset.definitions()[-1]
    assert invoke_definition.name == INVOKE_TOOL_NAME
    forged = ToolCatalogEntry(
        invoke_definition.name,
        invoke_definition.description,
        invoke_definition.parameters,
        (DefinitionKey(APPROVE_KEY.identity, "9.9.9"),),
    )
    with pytest.raises(ToolCatalogRefused) as caught:
        ToolCatalog(session.toolset, (forged,))
    assert caught.value.reason == "pin"

    honest = full_catalog(session).entries[-1]
    direct = ToolCatalog(session.toolset, (honest,))
    assert direct.names == (INVOKE_TOOL_NAME,)


class FakeToolset:
    """Minimal host toolset recording every delegated call."""

    def __init__(self, definition: HostToolDefinition) -> None:
        self._definition = definition
        self.dispatched: list[str] = []
        self.bindings = 0
        self.closed = 0

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        return (self._definition,)

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        self.bindings += 1

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        self.dispatched.append(call.tool_name)
        return ToolReply(("fake ok",))

    def close(self) -> None:
        self.closed += 1


def fake_definition(properties: Mapping[str, object]) -> HostToolDefinition:
    return HostToolDefinition(
        name="fake_tool",
        description="Run the fake business input.",
        parameters={
            "type": "object",
            "properties": dict(properties),
            "required": list(properties),
            "additionalProperties": False,
        },
    )


def test_generic_catalog_routes_only_catalogued_names() -> None:
    fake = FakeToolset(fake_definition({"note": {"type": "string"}}))
    catalog = ToolCatalog(
        fake,
        (
            ToolCatalogEntry(
                "fake_tool",
                "Run the fake business input.",
                {
                    "type": "object",
                    "properties": {"note": {"type": "string"}},
                    "required": ["note"],
                    "additionalProperties": False,
                },
                (ORDER_KEY,),
            ),
        ),
    )
    catalog.bind(
        cast(HostSession, object()),
        child="child",
        channel="channel",
        policy=cast(HostPolicyAuthority, object()),
    )
    assert fake.bindings == 1

    reply = catalog.dispatch(
        HostToolCall("call-1", "toolu-1", "fake_tool", {"note": "x"}),
        cast(SessionGrantSet, object()),
    )
    assert reply.texts == ("fake ok",)
    refused = catalog.dispatch(
        HostToolCall("call-2", "toolu-2", "other_tool", {}),
        cast(SessionGrantSet, object()),
    )
    assert refused.is_error is True
    assert refused.texts == ("tool refused",)
    assert fake.dispatched == ["fake_tool"]
    catalog.close()
    assert fake.closed == 1


@pytest.mark.parametrize(
    "properties",
    (
        {"tenant": {"type": "string"}},
        {"principal_id": {"type": "string"}},
        {"order": {"type": "object", "properties": {"session_token": {"type": "string"}}}},
    ),
)
def test_schema_may_not_ask_for_authority(properties: Mapping[str, object]) -> None:
    with pytest.raises(ToolCatalogRefused) as caught:
        ToolCatalogEntry(
            "fake_tool",
            "Run the fake business input.",
            {
                "type": "object",
                "properties": dict(properties),
                "required": list(properties),
                "additionalProperties": False,
            },
            (ORDER_KEY,),
        )
    assert caught.value.reason == "schema"
    assert "tenant" not in str(caught.value)


def test_entry_refuses_non_json_schema_and_duplicate_pins() -> None:
    with pytest.raises(ToolCatalogRefused) as caught_schema:
        ToolCatalogEntry(
            "fake_tool",
            "Run the fake business input.",
            {
                "type": "object",
                "properties": {"note": {"type": "string"}},
                "required": ["note"],
                "additionalProperties": False,
                "extra": {"a", "b"},
            },
            (ORDER_KEY,),
        )
    assert caught_schema.value.reason == "schema"

    with pytest.raises(ToolCatalogRefused) as caught_pin:
        ToolCatalogEntry(
            "fake_tool",
            "Run the fake business input.",
            {
                "type": "object",
                "properties": {"note": {"type": "string"}},
                "required": ["note"],
                "additionalProperties": False,
            },
            (ORDER_KEY, ORDER_KEY),
        )
    assert caught_pin.value.reason == "pin"
