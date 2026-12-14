"""Focused checks for the Finance budget-limit source binding.

The limit is an independently versioned Finance record in the same SQLite
file as the budget. These cases prove the exact version pin, same-session
deployment binding, tenant/scope visibility, the USD/2 codec pin, and
mapping drift refusal on both the standard and FIELD-renamed layouts.
"""

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from codology import DefinitionKey, ObjectMaterializationError, Principal, ReadGrant
from codology.actions.binding import SessionPlan, bind_action
from codology.actions.engine import invoke
from codology.actions.ports import Assignment, GuardedWrite, SessionMismatch
from codology.adapters.sqlite.provider import CurrencyMismatch, SQLiteProvider, UnknownResource
from codology.adapters.sqlite.typed_provider import TypedProvider, validate_codec_storage
from codology.adapters.value_codec import CodecBindingError
from codology.model.snapshot import UnknownDefinition
from codology.money import MinorMoney
from codology.read.schema import FieldValueRejected
from conformance.field_fixture import (
    FIELD_SCHEMA,
    LIMIT_FIELDS,
    FieldObserver,
    build_field_database,
    field_provider,
)
from conformance.fieldmap import FieldMappedProvider, MappingDrift
from examples.atomic_approval import consumer
from examples.atomic_approval.database import build_database
from examples.atomic_approval.wiring import (
    BUDGET_KEY,
    LIMIT_KEY,
    READ_LIMIT,
    SESSION,
    SET_LIMIT_KEY,
    TENANT_A,
    bound_set_budget_limit,
    budget_limit_codec,
    deployment,
    finance_officer,
    limit_grant,
    linked_graph,
    published_snapshot,
    split_deployment,
    sqlite_provider,
    typed_budget_limit_schema,
    validate_budget_limit_binding,
)

NEW_CEILING = MinorMoney("USD", 80_000)


def _standard(path: Path) -> tuple[Path, SQLiteProvider, Principal, dict[DefinitionKey, ReadGrant]]:
    database = build_database(path)
    provider = sqlite_provider(database)
    officer = finance_officer()
    grants = {LIMIT_KEY: limit_grant(officer)}
    return database, provider, officer, grants


def _limit_row(database: Path, key: str = "BL-1") -> tuple[int, int]:
    with closing(sqlite3.connect(database)) as connection:
        found = connection.execute(
            "SELECT ceiling, version FROM budget_limits WHERE id = ?", (key,)
        ).fetchone()
    assert found is not None
    return int(found[0]), int(found[1])


def _set_limit(
    provider: object,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
    ref: object,
    *,
    ceiling: MinorMoney,
    expected_version: int,
    request_key: str,
) -> object:
    return invoke(
        linked=linked_graph(),
        action=SET_LIMIT_KEY,
        bound=bound_set_budget_limit(),
        provider=provider,  # type: ignore[arg-type]
        principal=principal,
        grants=grants,  # type: ignore[arg-type]
        parameters={
            "limit": ref,
            "ceiling": ceiling,
            "expectedVersion": expected_version,
        },
        request_key=request_key,
    )


def test_limit_is_pinned_to_exact_version_and_same_file(tmp_path: Path) -> None:
    database, provider, _, _ = _standard(tmp_path / "limit.sqlite3")

    entry = published_snapshot().lookup(LIMIT_KEY.identity, LIMIT_KEY.version)
    assert entry.identity == "finance.budget_limit"
    with pytest.raises(UnknownDefinition):
        published_snapshot().lookup(LIMIT_KEY.identity, "9.9.9")

    binding = validate_budget_limit_binding(provider)
    budget = provider.storage_binding(BUDGET_KEY)
    assert budget is not None
    assert binding.identity == budget.identity
    assert binding.mapping.table == "budget_limits"

    plan = deployment()
    placements = {
        one.resource: (one.provider, one.session)
        for one in plan.enlistments
        if one.resource in (BUDGET_KEY.identity, LIMIT_KEY.identity)
    }
    assert (
        placements[BUDGET_KEY.identity]
        == placements[LIMIT_KEY.identity]
        == ("approval-db", SESSION)
    )
    bound = bound_set_budget_limit()
    assert bound.session is not None
    assert bound.session.writes == (LIMIT_KEY,)
    assert bound.session.session == SESSION
    assert database.exists()


def test_authorized_finance_writer_advances_only_the_limit_revision(tmp_path: Path) -> None:
    database, provider, officer, grants = _standard(tmp_path / "write.sqlite3")
    row = consumer.find_budget_limit(provider, officer, grants, "B-1")  # type: ignore[arg-type]
    assert row.values["ceiling"] == 100_000

    result = _set_limit(
        provider,
        officer,
        grants,
        row.as_ref(),  # type: ignore[arg-type]
        ceiling=NEW_CEILING,
        expected_version=row.instance_version,
        request_key="tenant-a:frank:set-limit:001",
    )

    assert result.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    assert _limit_row(database) == (80_000, 2)
    with closing(sqlite3.connect(database)) as connection:
        budget = connection.execute(
            "SELECT ceiling, reserved, version FROM budgets WHERE id = 'B-1'"
        ).fetchone()
    assert budget == (100_000, 0, 1)

    replay = _set_limit(
        provider,
        officer,
        grants,
        row.as_ref(),  # type: ignore[arg-type]
        ceiling=NEW_CEILING,
        expected_version=row.instance_version,
        request_key="tenant-a:frank:set-limit:001",
    )
    assert replay.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    assert _limit_row(database) == (80_000, 2)


def test_read_grant_and_stale_revision_never_write_the_limit(tmp_path: Path) -> None:
    database, provider, officer, grants = _standard(tmp_path / "denied.sqlite3")
    row = consumer.find_budget_limit(provider, officer, grants, "B-1")  # type: ignore[arg-type]

    reader = Principal("gwen", TENANT_A, frozenset({READ_LIMIT}))
    reader_grants = {LIMIT_KEY: limit_grant(reader)}
    assert consumer.find_budget_limit(provider, reader, reader_grants, "B-1").key == "BL-1"  # type: ignore[arg-type]
    denied = _set_limit(
        provider,
        reader,
        reader_grants,
        row.as_ref(),  # type: ignore[arg-type]
        ceiling=NEW_CEILING,
        expected_version=row.instance_version,
        request_key="tenant-a:gwen:set-limit:001",
    )
    assert denied.attempt.code == "DENIED"  # type: ignore[attr-defined]

    stale = _set_limit(
        provider,
        officer,
        grants,
        row.as_ref(),  # type: ignore[arg-type]
        ceiling=NEW_CEILING,
        expected_version=99,
        request_key="tenant-a:frank:set-limit:stale",
    )
    assert stale.attempt.code == "StalePlan"  # type: ignore[attr-defined]
    assert _limit_row(database) == (100_000, 1)


def test_incompatible_units_are_refused_without_coercion(tmp_path: Path) -> None:
    database, provider, officer, grants = _standard(tmp_path / "units.sqlite3")
    row = consumer.find_budget_limit(provider, officer, grants, "B-1")  # type: ignore[arg-type]

    wrong_currency = _set_limit(
        provider,
        officer,
        grants,
        row.as_ref(),  # type: ignore[arg-type]
        ceiling=MinorMoney("EUR", 80_000),
        expected_version=row.instance_version,
        request_key="tenant-a:frank:set-limit:eur",
    )
    assert wrong_currency.attempt.code == "DENIED"  # type: ignore[attr-defined]

    codec = budget_limit_codec()
    assert codec.definition == LIMIT_KEY
    assert codec.encode_value("ceiling", MinorMoney("USD", 5)) == 5
    with pytest.raises(FieldValueRejected):
        codec.encode_value("ceiling", MinorMoney("EUR", 5))
    with pytest.raises(FieldValueRejected):
        codec.encode_value("ceiling", MinorMoney("USD", 2**63))
    with pytest.raises(FieldValueRejected):
        codec.decode_value("ceiling", "100000")
    with pytest.raises(FieldValueRejected):
        codec.decode_value("ceiling", True)
    assert _limit_row(database) == (100_000, 1)


def test_missing_wrong_tenant_and_duplicate_sources_refuse(tmp_path: Path) -> None:
    database, provider, officer, grants = _standard(tmp_path / "missing.sqlite3")

    with pytest.raises(LookupError):
        consumer.find_budget_limit(provider, officer, grants, "B-404")  # type: ignore[arg-type]

    narrow = {LIMIT_KEY: limit_grant(officer, scopes=("team-2",))}
    with pytest.raises(LookupError):
        consumer.find_budget_limit(provider, officer, narrow, "B-1")  # type: ignore[arg-type]

    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "INSERT INTO budget_limits VALUES ('BL-2', ?, 'team-1', 'B-1', 1, 1)",
            (TENANT_A,),
        )
        connection.commit()
    with pytest.raises(LookupError):
        consumer.find_budget_limit(provider, officer, grants, "B-1")  # type: ignore[arg-type]


def test_split_session_and_unmapped_limit_refuse_at_begin(tmp_path: Path) -> None:
    database, provider, _, _ = _standard(tmp_path / "split.sqlite3")

    split_bound = bind_action(published_snapshot(), split_deployment(), SET_LIMIT_KEY)
    assert split_bound.session is not None
    assert split_bound.session.session == "sqlite:budget"
    with pytest.raises(SessionMismatch):
        provider.begin(split_bound.session)

    plan = SessionPlan("approval-db", SESSION, frozenset(), (LIMIT_KEY,))
    from conformance.field_fixture import BUDGET_FIELDS, ORDER_FIELDS

    unmapped = FieldMappedProvider(
        database=build_field_database(tmp_path / "unmapped.sqlite3"),
        session=SESSION,
        maps=(ORDER_FIELDS, BUDGET_FIELDS),
        ledger_table="ledger_entry",
    )
    with pytest.raises(UnknownResource):
        unmapped.begin(plan)
    with pytest.raises(ObjectMaterializationError):
        validate_budget_limit_binding(unmapped)  # type: ignore[arg-type]
    assert _limit_row(database) == (100_000, 1)


def test_field_layout_serves_declared_names_and_typed_money(tmp_path: Path) -> None:
    database = build_field_database(tmp_path / "field.sqlite3")
    provider = field_provider(database)
    officer = finance_officer()
    grants = {LIMIT_KEY: limit_grant(officer)}

    row = consumer.find_budget_limit(provider, officer, grants, "B-1")  # type: ignore[arg-type]
    assert row.key == "BL-1"
    assert row.values["budget_key"] == "B-1"
    assert row.values["ceiling"] == 100_000
    assert set(row.values) == {"id", "version", "tenant", "scope", "budget_key", "ceiling"}

    typed = TypedProvider(provider, (budget_limit_codec(),), database=database)
    typed_row = typed.resolve(row.as_ref(), grants[LIMIT_KEY])  # type: ignore[arg-type]
    assert typed_row is not None
    assert typed_row.values["ceiling"] == MinorMoney("USD", 100_000)

    bound = bound_set_budget_limit()
    assert bound.session is not None
    unit = provider.begin(bound.session)
    try:
        with pytest.raises(CurrencyMismatch):
            unit.apply(
                GuardedWrite(
                    resource=LIMIT_KEY.identity,
                    key="BL-1",
                    expected_version=1,
                    changes=(Assignment("ceiling", "set", MinorMoney("EUR", 1)),),
                    tenant=TENANT_A,
                    scopes=("team-1",),
                )
            )
        result = unit.apply(
            GuardedWrite(
                resource=LIMIT_KEY.identity,
                key="BL-1",
                expected_version=1,
                changes=(Assignment("ceiling", "set", MinorMoney("USD", 123)),),
                tenant=TENANT_A,
                scopes=("team-1",),
            )
        )
        assert result.rowcount == 1
        unit.commit()
    finally:
        unit.close()

    observed = FieldObserver(database).row("budget_limits", "BL-1")
    assert observed is not None
    assert observed["ceiling"] == 123
    assert observed["version"] == 2
    with closing(sqlite3.connect(database)) as connection:
        columns = {str(r[1]) for r in connection.execute("PRAGMA table_info(limit_doc)")}
    assert "ceiling_minor" in columns and "ceiling" not in columns


def test_field_drift_and_wrong_version_refuse_before_work(tmp_path: Path) -> None:
    drifted = build_field_database(tmp_path / "drift.sqlite3")
    with closing(sqlite3.connect(drifted)) as connection:
        connection.execute("ALTER TABLE limit_doc RENAME COLUMN ceiling_minor TO ceiling_wrong")
        connection.commit()
    with pytest.raises(MappingDrift):
        field_provider(drifted)
    with pytest.raises(CodecBindingError):
        validate_codec_storage(budget_limit_codec(), drifted)

    wrong_type = build_field_database(
        tmp_path / "wrong-type.sqlite3",
        schema=FIELD_SCHEMA.replace("ceiling_minor INTEGER", "ceiling_minor TEXT"),
    )
    with pytest.raises(MappingDrift):
        field_provider(wrong_type)

    database = build_field_database(tmp_path / "version.sqlite3")
    wrong_version = FieldMappedProvider(
        database=database,
        session=SESSION,
        maps=(replace(LIMIT_FIELDS, definition_version="9.9.9"),),
        ledger_table="ledger_entry",
    )
    with pytest.raises(ObjectMaterializationError):
        validate_budget_limit_binding(wrong_version)  # type: ignore[arg-type]
    schema = typed_budget_limit_schema()
    assert schema.definition == LIMIT_KEY
