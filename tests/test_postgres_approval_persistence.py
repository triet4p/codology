"""Focused, backend-free checks for the approval declaration boundary."""

from __future__ import annotations

import pytest

from codology.adapters.postgres.approval import (
    approval_tables,
    audit_columns,
    decision_columns,
    outcome_columns,
)
from codology.adapters.postgres.binding import (
    CapabilityUnavailable,
    InvalidPostgresRequest,
    PostgresAuxiliaries,
    PostgresAuxTable,
    PostgresBindingRequest,
    PostgresCapability,
    PostgresHost,
    PostgresResource,
)
from codology.adapters.value_codec import (
    CODEC_REVISION,
    FieldCodec,
    StorageProfile,
    ValueCodec,
)
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType

_ORDER = DefinitionKey("purchasing.order", "1.0.0")


def _decision(**overrides: object) -> PostgresAuxTable:
    values: dict[str, object] = {
        "table": "approval_decision",
        "tenant_column": "tenant_id",
        "columns": (
            "tenant_id",
            "callback_key",
            "execution_id",
            "approval_id",
            "decision",
            "intent_fingerprint",
            "reason",
            "principal",
            "approval",
            "authority_revision",
            "recorded_at",
        ),
        "unique_columns": (("callback_key",),),
        "field_columns": {"tenant": "tenant_id"},
    }
    values.update(overrides)
    return PostgresAuxTable(**values)  # type: ignore[arg-type]


def _audit() -> PostgresAuxTable:
    return PostgresAuxTable(
        "approval_attempt",
        "tenant_id",
        (
            "tenant_id",
            "attempt_id",
            "callback_key",
            "execution_id",
            "principal",
            "code",
            "detail",
            "decision",
            "intent_fingerprint",
            "recorded_at",
        ),
        (("attempt_id",),),
        {"tenant": "tenant_id"},
    )


def _outcome() -> PostgresAuxTable:
    return PostgresAuxTable(
        "approval_outcome",
        "tenant_id",
        ("tenant_id", "callback_key", "execution_id", "outcome", "detail", "recorded_at"),
        (("callback_key",),),
        {"tenant": "tenant_id"},
    )


def _ledger() -> PostgresAuxTable:
    return PostgresAuxTable(
        "request_ledger",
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
        (("tenant_id", "principal", "action", "request_key"),),
        {"tenant": "tenant_id"},
    )


def _binding(auxiliaries: PostgresAuxiliaries) -> PostgresBindingRequest:
    codec = ValueCodec(
        _ORDER,
        CODEC_REVISION,
        StorageProfile.POSTGRESQL,
        "orders",
        {
            "state": FieldCodec(
                "state", LogicalType.TEXT, lambda value: isinstance(value, str), True, False
            )
        },
        {"state": "state"},
    )
    resource = PostgresResource(codec, "po_key", "tenant_id", "scope_id", "row_version")
    return PostgresBindingRequest(
        PostgresHost("case_schema", "host-owned connection", "map-v1", "case_writer"),
        (resource,),
        frozenset(
            {
                PostgresCapability.ATOMIC,
                PostgresCapability.OUTBOX,
                PostgresCapability.APPROVAL,
            }
        ),
        auxiliaries,
    )


def _complete() -> PostgresAuxiliaries:
    return PostgresAuxiliaries(
        ledger=_ledger(),
        decision=_decision(),
        audit=_audit(),
        outcome=_outcome(),
        outbox=PostgresAuxTable(
            "outbox",
            "tenant_id",
            ("tenant_id", "id", "dedup_id", "payload", "status"),
            (("tenant_id", "dedup_id"),),
            {"tenant": "tenant_id"},
        ),
    )


def test_approval_auxiliaries_require_a_declared_table() -> None:
    with pytest.raises(InvalidPostgresRequest):
        PostgresAuxiliaries(audit="approval_attempt")  # type: ignore[arg-type]


def test_aux_nullable_columns_must_exist_in_the_table() -> None:
    with pytest.raises(InvalidPostgresRequest):
        PostgresAuxTable(
            "approval_attempt",
            "tenant_id",
            ("attempt_id", "tenant_id"),
            nullable_columns=("detail",),
        )


def test_decision_columns_follow_a_host_rename() -> None:
    renamed = _decision(
        columns=(
            "tenant_id",
            "callback_key",
            "execution_id",
            "approval_id",
            "decision",
            "intent_fingerprint",
            "reason_text",
            "principal",
            "approval",
            "authority_revision",
            "recorded_at",
        ),
        field_columns={"tenant": "tenant_id", "reason": "reason_text"},
    )
    columns = decision_columns(renamed)
    assert columns["callback_key"] == "callback_key"
    assert columns["reason"] == "reason_text"
    assert columns["tenant"] == "tenant_id"


def test_decision_columns_require_a_unique_callback_key() -> None:
    with pytest.raises(InvalidPostgresRequest):
        decision_columns(_decision(unique_columns=(("callback_key", "tenant_id"),)))


def test_audit_and_outcome_columns_require_their_unique_keys() -> None:
    broken = PostgresAuxTable(
        "approval_attempt",
        "tenant_id",
        (
            "tenant_id",
            "attempt_id",
            "callback_key",
            "execution_id",
            "principal",
            "code",
            "detail",
            "decision",
            "intent_fingerprint",
            "recorded_at",
        ),
        (("callback_key",),),
        {"tenant": "tenant_id"},
    )
    with pytest.raises(InvalidPostgresRequest):
        audit_columns(broken)
    assert outcome_columns(_outcome())["outcome"] == "outcome"


def test_approval_tables_refuse_an_incomplete_declaration() -> None:
    with pytest.raises(CapabilityUnavailable):
        approval_tables(
            _binding(
                PostgresAuxiliaries(ledger=_ledger(), decision=_decision(), outcome=_outcome())
            )
        )


def test_approval_tables_resolve_every_declared_record() -> None:
    tables = approval_tables(_binding(_complete()))
    assert tables.ledger_table == "request_ledger"
    assert tables.decision_table == "approval_decision"
    assert tables.audit_table == "approval_attempt"
    assert tables.outcome_table == "approval_outcome"
