"""Focused, backend-free checks for the product transaction declaration boundary."""

from __future__ import annotations

import pytest

from codology.actions.binding import Capability, SessionPlan
from codology.actions.ports import SessionMismatch
from codology.adapters.postgres.adapter import BoundPostgres
from codology.adapters.postgres.binding import (
    CapabilityUnavailable,
    InvalidPostgresRequest,
    PostgresAuxiliaries,
    PostgresAuxTable,
    PostgresBindingRequest,
    PostgresCapability,
    PostgresHost,
    PostgresProof,
    PostgresResource,
)
from codology.adapters.postgres.unit import ledger_columns, outbox_columns
from codology.adapters.value_codec import (
    CODEC_REVISION,
    FieldCodec,
    StorageProfile,
    ValueCodec,
)
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType

_ITEM = DefinitionKey("inventory.item", "1.0.0")
_SESSION = "pg:inventory"


def _codec() -> ValueCodec:
    return ValueCodec(
        _ITEM,
        CODEC_REVISION,
        StorageProfile.POSTGRESQL,
        "inventory_item",
        {
            "state": FieldCodec(
                "state", LogicalType.TEXT, lambda value: isinstance(value, str), True, False
            )
        },
        {"state": "state"},
    )


def _resource() -> PostgresResource:
    return PostgresResource(_codec(), "item_key", "tenant_id", "scope_id", "row_version")


def _ledger(*, mapped: bool = True) -> PostgresAuxTable:
    columns = (
        "tenant_id",
        "requester",
        "action_name",
        "request_key",
        "intent",
        "record",
        "action_version",
        "status",
        "payload",
    )
    return PostgresAuxTable(
        "request_ledger",
        "tenant_id",
        columns,
        (("tenant_id", "requester", "action_name", "request_key"),),
        {
            "principal": "requester",
            "action": "action_name",
            "request_key": "request_key",
            "intent_fingerprint": "intent",
            "execution_id": "record",
            "action_version": "action_version",
            "status": "status",
            "payload": "payload",
        }
        if mapped
        else {},
    )


def _outbox() -> PostgresAuxTable:
    return PostgresAuxTable(
        "outbox",
        "tenant_id",
        ("tenant_id", "id", "dedup_id", "payload", "status"),
        (("tenant_id", "dedup_id"),),
    )


def _request(
    *,
    ledger: PostgresAuxTable | None = None,
    capabilities: frozenset[PostgresCapability] = frozenset(
        {PostgresCapability.ATOMIC, PostgresCapability.OUTBOX}
    ),
) -> PostgresBindingRequest:
    return PostgresBindingRequest(
        PostgresHost("case_schema", "host-owned", "map-v1", "case_writer"),
        (_resource(),),
        capabilities,
        PostgresAuxiliaries(
            ledger=_ledger() if ledger is None else ledger,
            outbox=_outbox(),
        ),
    )


def _bound(
    request: PostgresBindingRequest,
    capabilities: frozenset[PostgresCapability],
) -> BoundPostgres:
    def never(dsn: str) -> object:
        raise AssertionError(f"the declaration gate opened a connection to {dsn!r}.")

    proof = PostgresProof(
        request.host.schema,
        request.host.mapping_version,
        "16.9",
        request.host.writer_role,
        None,
        capabilities,
        {},
        "digest",
    )
    return BoundPostgres(request, proof, never)


def _plan(
    *,
    session: str = _SESSION,
    capabilities: frozenset[Capability] = frozenset({Capability.ATOMIC_TRANSACTION}),
) -> SessionPlan:
    return SessionPlan("codology.postgres", session, capabilities, (_ITEM,))


def test_aux_field_mapping_resolves_roles_and_rejects_unknown_columns() -> None:
    columns = ledger_columns(_ledger())
    assert columns["principal"] == "requester"
    assert columns["action"] == "action_name"
    assert ledger_columns(_ledger())["tenant"] == "tenant_id"
    with pytest.raises(InvalidPostgresRequest):
        PostgresAuxTable(
            "ledger",
            "tenant_id",
            ("tenant_id", "request_key"),
            (("tenant_id", "request_key"),),
            {"principal": "absent_column"},
        )
    assert outbox_columns(_outbox())["dedup_id"] == "dedup_id"


def test_aux_uniqueness_must_cover_the_claim_identity() -> None:
    broken_ledger = PostgresAuxTable(
        "ledger",
        "tenant_id",
        (
            "tenant_id",
            "principal",
            "action",
            "request_key",
            "intent_fingerprint",
            "execution_id",
            "action_version",
            "status",
            "payload",
        ),
        (("tenant_id", "request_key"),),
    )
    with pytest.raises(InvalidPostgresRequest):
        ledger_columns(broken_ledger)
    broken_outbox = PostgresAuxTable(
        "outbox",
        "tenant_id",
        ("tenant_id", "id", "dedup_id", "payload", "status"),
        (("id",),),
    )
    with pytest.raises(InvalidPostgresRequest):
        outbox_columns(broken_outbox)


def test_provider_refuses_another_session_before_connecting() -> None:
    request = _request()
    provider = _bound(request, request.capabilities).transaction_provider(_SESSION)
    with pytest.raises(SessionMismatch):
        provider.begin(_plan(session="pg:elsewhere"))


def test_provider_refuses_unselected_atomic_capability() -> None:
    request = _request(capabilities=frozenset({PostgresCapability.READ_REF}))
    provider = _bound(request, request.capabilities).transaction_provider(_SESSION)
    with pytest.raises(CapabilityUnavailable):
        provider.begin(_plan())


def test_provider_refuses_outbox_plan_without_the_outbox_capability() -> None:
    request = _request(capabilities=frozenset({PostgresCapability.ATOMIC}))
    provider = _bound(request, request.capabilities).transaction_provider(_SESSION)
    with pytest.raises(CapabilityUnavailable):
        provider.begin(
            _plan(capabilities=frozenset({Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}))
        )


def test_provider_refuses_an_incomplete_ledger_mapping_before_connecting() -> None:
    request = _request(ledger=_ledger(mapped=False))
    provider = _bound(request, frozenset({PostgresCapability.ATOMIC})).transaction_provider(
        _SESSION
    )
    with pytest.raises(InvalidPostgresRequest):
        provider.begin(_plan())


def test_provider_exposes_only_declared_write_columns() -> None:
    request = _request()
    provider = _bound(request, request.capabilities).transaction_provider(_SESSION)
    resource = provider.resources[_ITEM.identity]
    assert resource.definition == _ITEM
    assert resource.columns == ("state",)


def test_connect_factory_is_never_used_by_a_refused_plan() -> None:
    opened: list[str] = []

    def connect(dsn: str) -> object:
        opened.append(dsn)
        raise AssertionError("a refused plan must not open a connection.")

    request = _request()
    bound = BoundPostgres(
        request,
        PostgresProof(
            request.host.schema,
            request.host.mapping_version,
            "16.9",
            request.host.writer_role,
            None,
            request.capabilities,
            {},
            "digest",
        ),
        connect,
    )
    with pytest.raises(SessionMismatch):
        bound.transaction_provider(_SESSION).begin(_plan(session="pg:other"))
    assert opened == []
