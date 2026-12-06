"""Focused, backend-free checks for the product binding declaration boundary."""

from __future__ import annotations

import importlib
import sys
from types import MappingProxyType

import pytest

from codology.adapters.postgres.binding import (
    InvalidPostgresRequest,
    PostgresAuxTable,
    PostgresBindingRequest,
    PostgresCapability,
    PostgresHost,
    PostgresLink,
    PostgresProof,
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
_BUDGET = DefinitionKey("finance.budget", "1.0.0")


def _codec(storage: StorageProfile = StorageProfile.POSTGRESQL) -> ValueCodec:
    return ValueCodec(
        _ORDER,
        CODEC_REVISION,
        storage,
        "orders",
        {
            "state": FieldCodec(
                "state", LogicalType.TEXT, lambda value: isinstance(value, str), True, False
            )
        },
        {"state": "state"},
    )


def _resource() -> PostgresResource:
    return PostgresResource(_codec(), "po_key", "tenant_id", "scope_id", "row_version")


def _host() -> PostgresHost:
    return PostgresHost("case_schema", "host-owned connection", "map-v1", "case_writer")


def _request(
    resources: tuple[PostgresResource, ...] = (_resource(),),
    capabilities: frozenset[PostgresCapability] = frozenset({PostgresCapability.READ_REF}),
) -> PostgresBindingRequest:
    return PostgresBindingRequest(_host(), resources, capabilities)


def test_postgres_host_rejects_non_identifier_schema() -> None:
    with pytest.raises(InvalidPostgresRequest):
        PostgresHost('case"; DROP SCHEMA public', "dsn", "map-v1", "case_writer")


def test_postgres_request_rejects_duplicate_definition_and_table() -> None:
    with pytest.raises(InvalidPostgresRequest):
        _request((_resource(), _resource()))


def test_postgres_request_requires_nonempty_known_capabilities() -> None:
    with pytest.raises(InvalidPostgresRequest):
        _request(capabilities=frozenset())
    with pytest.raises(InvalidPostgresRequest):
        PostgresBindingRequest(
            _host(),
            (_resource(),),
            frozenset({"not-a-capability"}),  # type: ignore[arg-type]
        )


def test_postgres_link_requires_paired_nonempty_columns() -> None:
    with pytest.raises(InvalidPostgresRequest):
        PostgresLink("broken", _BUDGET, "one", True, "source", ("tenant_id",), ())
    with pytest.raises(InvalidPostgresRequest):
        PostgresLink("broken", _BUDGET, "either", True, "source", ("tenant_id",), ("tenant_id",))  # type: ignore[arg-type]


def test_postgres_aux_table_requires_columns_and_identifier_groups() -> None:
    with pytest.raises(InvalidPostgresRequest):
        PostgresAuxTable("ledger", "tenant_id", ())
    with pytest.raises(InvalidPostgresRequest):
        PostgresAuxTable("ledger", "tenant_id", ("request_key",), (("bad-group",),))


def test_postgres_resource_rejects_sqlite_codec() -> None:
    with pytest.raises(InvalidPostgresRequest):
        PostgresResource(
            _codec(StorageProfile.SQLITE), "po_key", "tenant_id", "scope_id", "row_version"
        )


def test_proof_description_carries_no_connection_or_secret() -> None:
    proof = PostgresProof(
        "case_schema",
        "map-v1",
        "16.9",
        "case_writer",
        None,
        frozenset({PostgresCapability.READ_REF}),
        MappingProxyType({"purchasing.order@1.0.0": "abc"}),
        "digest",
    )
    described = dict(proof.describe())
    assert described["capabilities"] == ("read_ref",)
    assert described["catalog_digest"] == "digest"
    assert not any("dsn" in key.lower() for key in described)
    assert "host-owned connection" not in repr(described)


def test_adapter_imports_without_psycopg_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    import codology.adapters.postgres.adapter as adapter

    monkeypatch.setitem(sys.modules, "psycopg", None)
    reloaded = importlib.reload(adapter)
    assert callable(reloaded.bind_postgres)
