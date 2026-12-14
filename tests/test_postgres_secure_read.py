"""Focused read/resolve evidence on a real isolated PostgreSQL server.

The host supplies role-separated endpoints through environment variables. A
missing endpoint fails loudly; no SQLite file, mock or skipped case substitutes
for the server. Write, ledger and invoke cases belong to later tasks.
"""

from dataclasses import replace
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from codology.adapters.sqlite.provider import DuplicateKey
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    Comparison,
    InvalidCursor,
    OrderBy,
    Principal,
    QueryPage,
    QueryPredicate,
    ReadDenied,
    ReadGrant,
    SecureQueryProvider,
    UnsupportedSecureQuery,
    VersionedRef,
    issue_cursor,
    query,
)
from conformance.field_fixture import FIELD_MAPS, FIELD_SCHEMA, ORDER_FIELDS
from conformance.fieldmap import FixtureValueMismatch, MappingDrift, UnmappedField
from conformance.fixtures import ORDERS, PENDING, SCOPE_TEAM_2, OrderSeed
from conformance.postgres import (
    PostgresConfig,
    PostgresObserver,
    PostgresReadProvider,
    build_fixture,
    corrupt_ddl,
    load_config,
    schema_for,
    server_record,
)
from conformance.secure_read import run_pair
from examples.atomic_approval.wiring import ORDER_KEY, alice, grants_for, outsider
from examples.procurement_finance import runtime

READ_ORDER = "purchase_order.read"
DEFAULT_PREDICATE = Comparison("status", "==", "PENDING_APPROVAL")
NARROW = ("team-2",)


@pytest.fixture(scope="module")
def config() -> PostgresConfig:
    return load_config()


def _case(tmp_path: Path) -> Path:
    return Path(tmp_path.name)


def _query(
    provider: SecureQueryProvider,
    principal: Principal,
    grant: ReadGrant,
    *,
    order: OrderBy | None = None,
    predicate: QueryPredicate | None = None,
    cursor: str | None = None,
    limit: int = 20,
    count_requested: bool = True,
    traverse: str | None = None,
) -> QueryPage[object]:
    return query(
        provider=provider,
        principal=principal,
        grant=grant,
        from_=ORDER_KEY,
        target=runtime.PurchaseOrder,
        order=order if order is not None else OrderBy("created_at"),
        predicate=predicate if predicate is not None else DEFAULT_PREDICATE,
        cursor=cursor,
        limit=limit,
        count_requested=count_requested,
        traverse=traverse,
    )


def test_paired_read_matches_sqlite_field_on_a_real_server(
    config: PostgresConfig, tmp_path: Path
) -> None:
    case = _case(tmp_path)
    result = run_pair(config, case, tmp_path / "run")

    assert result.matches, "PostgreSQL and SQLite FIELD outcomes differ"
    assert result.sqlite.keys == result.postgres.keys == ("PO-1", "PO-2")
    assert result.sqlite.count == result.postgres.count == 2
    assert result.sqlite.values == result.postgres.values
    assert result.postgres.definitions == ((ORDER_KEY.identity, ORDER_KEY.version),) * 2
    assert result.postgres.versions == (1, 1)
    assert result.postgres.resolved == (("PO-1", 1), ("PO-2", 1))
    assert result.observer_orders == 5
    assert result.observer_budgets == 4
    assert result.fixture.order_rows == 5

    record = server_record(config)
    assert "PostgreSQL 16" in record["server"]
    assert record["driver"].startswith("3.")
    assert record["isolation"] == "read committed"
    assert any('"po_status"' in statement for statement in result.statements)


def test_cursor_and_tiebreak_run_on_remapped_columns(
    config: PostgresConfig, tmp_path: Path
) -> None:
    case = _case(tmp_path)
    result = run_pair(config, case, tmp_path / "run", scopes=("team-1", "team-2"))
    pages = "\n".join(result.statements)

    assert result.sqlite.keys == result.postgres.keys == ("PO-1", "PO-2")
    assert result.postgres_second_page.keys == result.sqlite_second_page.keys == ("B-1",)
    assert result.postgres_second_page.count == 3
    assert '"created_epoch" ASC, "po_key" ASC' in pages
    assert '"tenant_id" = %s' in pages
    assert '"scope_id" IN' in pages
    assert "LIMIT %s" in pages


def test_wrong_grant_and_wrong_scope_cursor_are_refused(
    config: PostgresConfig, tmp_path: Path
) -> None:
    case = _case(tmp_path)
    paired = run_pair(config, case, tmp_path / "run", scopes=("team-1", "team-2"))
    provider = PostgresReadProvider(config=config, case=case)
    principal = alice()
    broad = grants_for(principal)[ORDER_KEY]
    narrow = grants_for(principal, scopes=NARROW)[ORDER_KEY]
    outsider_grant = grants_for(outsider())[ORDER_KEY]

    with pytest.raises(ReadDenied):
        _query(provider, outsider(), outsider_grant)
    narrow_page = _query(provider, principal, narrow)
    assert [row.key for row in narrow_page.rows] == ["B-1"]
    assert narrow_page.count == 1
    assert paired.postgres.next_cursor is not None
    with pytest.raises(InvalidCursor):
        _query(provider, principal, narrow, cursor=paired.postgres.next_cursor)
    with pytest.raises(InvalidCursor):
        _query(
            provider,
            principal,
            broad,
            cursor=issue_cursor("wrong-scope", 1, "PO-1"),
        )


def test_unmapped_version_and_traversal_refuse_before_a_row(
    config: PostgresConfig, tmp_path: Path
) -> None:
    case = _case(tmp_path)
    build_fixture(config, case)
    principal = alice()
    grant = grants_for(principal)[ORDER_KEY]
    without_order = PostgresReadProvider(config=config, case=case, maps=(FIELD_MAPS[1],))
    wrong_version = PostgresReadProvider(
        config=config,
        case=case,
        maps=(replace(ORDER_FIELDS, definition_version="9.9.9"),),
    )
    provider = PostgresReadProvider(config=config, case=case)

    with pytest.raises(UnsupportedSecureQuery):
        _query(without_order, principal, grant)
    with pytest.raises(UnsupportedSecureQuery):
        _query(wrong_version, principal, grant)
    with pytest.raises(UnmappedField):
        _query(provider, principal, grant, predicate=Comparison("unknown_field", "==", "x"))
    with pytest.raises(UnmappedField):
        _query(provider, principal, grant, order=OrderBy("unknown_field"))
    with pytest.raises(UnsupportedSecureQuery):
        _query(provider, principal, grant, traverse="internal")
    with pytest.raises(UnsupportedSecureQuery):
        _query(provider, principal, grant, traverse="navigable")


def test_duplicate_key_and_null_value_fail_closed(config: PostgresConfig, tmp_path: Path) -> None:

    duplicate_case = Path(tmp_path.name + "-duplicate")
    build_fixture(
        config,
        duplicate_case,
        ddl=corrupt_ddl(),
        orders=ORDERS + (OrderSeed("PO-1", "tenant-a", SCOPE_TEAM_2, PENDING, 6),),
    )
    duplicate_provider = PostgresReadProvider(config=config, case=duplicate_case)
    principal = alice()
    grant = grants_for(principal)[ORDER_KEY]
    with pytest.raises(DuplicateKey):
        _query(duplicate_provider, principal, grant)

    null_case = Path(tmp_path.name + "-null")
    build_fixture(
        config,
        null_case,
        ddl=FIELD_SCHEMA.replace("rev INTEGER NOT NULL", "rev INTEGER"),
    )
    with psycopg.connect(config.writer_dsn) as connection:
        connection.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_for(null_case, config)))
        )
        connection.execute(
            "UPDATE po_doc SET rev = NULL WHERE po_key = 'PO-1' AND tenant_id = 'tenant-a'"
        )
    null_provider = PostgresReadProvider(config=config, case=null_case)
    with pytest.raises(FixtureValueMismatch):
        _query(null_provider, principal, grant)
    with pytest.raises(MappingDrift):
        PostgresReadProvider(
            config=config,
            case=null_case,
            maps=(
                replace(
                    ORDER_FIELDS, fields={**ORDER_FIELDS.fields, "created_at": "missing_epoch"}
                ),
            ),
        )


def test_valid_and_denied_refs_follow_their_issuance(
    config: PostgresConfig, tmp_path: Path
) -> None:
    case = _case(tmp_path)
    build_fixture(config, case)
    provider = PostgresReadProvider(config=config, case=case)
    principal = alice()
    grant = grants_for(principal)[ORDER_KEY]
    page = _query(provider, principal, grant)
    valid_ref = page.rows[0].as_ref()
    resolved = provider.resolve(valid_ref, grant)
    assert resolved is not None and resolved.key == page.rows[0].key

    other = Principal("carol", "tenant-b", frozenset({READ_ORDER}))
    other_grant = ReadGrant("carol", ORDER_KEY, "tenant-b", ("team-2",), READ_ORDER)
    other_page = _query(provider, other, other_grant)
    other_ref = other_page.rows[0].as_ref()
    assert other_ref.key == "PO-1"
    assert provider.resolve(other_ref, grant) is None

    forged = VersionedRef.issue(ORDER_KEY, "PO-1", 1)
    assert provider.resolve(forged, grant) is None
    missing_key = replace(valid_ref, key="DOES-NOT-EXIST")
    assert provider.resolve(missing_key, grant) is None
    wrong_version = replace(valid_ref, definition=DefinitionKey(ORDER_KEY.identity, "9.9.9"))
    assert provider.resolve(wrong_version, grant) is None


def test_role_separation_and_observer_see_committed_state(
    config: PostgresConfig, tmp_path: Path
) -> None:
    case = _case(tmp_path)
    result = run_pair(config, case, tmp_path / "run")
    observer = PostgresObserver(config, case)

    with psycopg.connect(config.reader_dsn) as reader:
        readonly = reader.execute("SHOW transaction_read_only").fetchone()
        assert readonly is not None and readonly[0] == "on"
        with pytest.raises(psycopg.Error):
            reader.execute("UPDATE po_doc SET po_status = 'APPROVED'")
    names: set[str] = set()
    for dsn in (config.writer_dsn, config.reader_dsn, config.observer_dsn):
        with psycopg.connect(dsn) as connection:
            current = connection.execute("SELECT current_user").fetchone()
            assert current is not None
            names.add(str(current[0]))
    assert len(names) == 3

    order = observer.row("purchase_orders", "PO-1")
    assert order is not None and order["status"] == "PENDING_APPROVAL"
    assert observer.count("purchase_orders") == result.observer_orders
