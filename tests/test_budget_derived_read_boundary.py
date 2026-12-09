"""No-serve boundary for the persisted derived budget result.

The reservation decision persists ``available_after_reservation`` and its
provenance group on the budget row, but the approved read contract serves
none of it: consumers see only the typed budget fields, and only an
auditor reconciling the raw row may compare the stored derived value
against an independently computed expectation. These checks exercise the
exact surfaces a consumer reaches -- the example consumer's budget query,
the logical-schema projection over the typed budget schema, an authorized
Function read session, and the typed-provider read -- on the standard
SQLite layout and the renamed FIELD layout, after the Finance source
changes under a committed result and after the stored derived columns are
corrupted. Expected served values are hand-computed from the seed
manifests; derived expectations are read only through independent raw
connections, never through a consumer surface.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import pytest

from codology import DefinitionKey, FieldGrant, Principal, ReadGrant
from codology.actions.engine import ScopedEngineProvider
from codology.adapters.sqlite.typed_provider import TypedProvider
from codology.money import MinorMoney
from codology.read.function_read import (
    FunctionReadProvider,
    FunctionReadRejected,
    FunctionReads,
    FunctionReadSession,
)
from codology.read.query import (
    Comparison,
    OrderBy,
    QueryPage,
    QueryPredicate,
    QueryRequest,
    SecureQueryProvider,
)
from codology.read.query_policy import QueryPolicy
from codology.read.schema import (
    FieldValueRejected,
    LogicalSchema,
    ProjectionRefused,
    ReadRequest,
    query_projection,
)
from conformance.field_fixture import (
    BUDGET_FIELDS,
    FIELD_SCHEMA,
    LIMIT_FIELDS,
    ORDER_FIELDS,
    build_field_database,
    field_provider,
)
from conformance.fieldmap import FieldMappedProvider, FixtureValueMismatch
from examples.atomic_approval import consumer
from examples.atomic_approval.database import build_database
from examples.atomic_approval.wiring import (
    BUDGET_KEY,
    BUDGET_READ_FIELDS,
    SESSION,
    alice,
    bound_approval,
    budget_field_grant,
    budget_read_policy,
    grants_for,
    linked_graph,
    sqlite_provider,
    typed_budget_schema,
    typed_value_codecs,
)
from examples.procurement_finance import runtime

DERIVED_FIELDS = (
    "available_after_reservation",
    "available_source_key",
    "available_source_revision",
    "available_source_ceiling_minor",
    "available_reserved_after_minor",
)
AMOUNT = MinorMoney("USD", 40_000)
# Seed manifest, hand-computed: limit ceiling 100_000 at revision 1,
# reserved before 0, one reservation of 40_000 commits. The stored derived
# result is therefore 60_000 with provenance BL-1@1 / 100_000 / 40_000 and
# the budget advances to version 2. The legacy Budget.ceiling stays 100_000.
STORED_STANDARD = (100_000, 40_000, 60_000, "BL-1", 1, 100_000, 40_000, 2)
STORED_FIELD = (40_000, 60_000, "BL-1", 1, 100_000, 40_000, 2)


@dataclass(frozen=True, slots=True)
class _World:
    database: Path
    provider: SecureQueryProvider
    principal: Principal
    grants: dict[DefinitionKey, ReadGrant]


def _standard_world(tmp_path: Path) -> _World:
    database = build_database(tmp_path / "boundary.sqlite3")
    principal = alice()
    return _World(database, sqlite_provider(database), principal, grants_for(principal))


def _field_world(tmp_path: Path) -> _World:
    database = build_field_database(tmp_path / "boundary-field.sqlite3")
    principal = alice()
    provider = cast(SecureQueryProvider, field_provider(database))
    return _World(database, provider, principal, grants_for(principal))


def _approve(world: _World, request_key: str) -> None:
    order = next(
        row for row in consumer.find_orders(world.provider, world.principal, world.grants).rows
    )
    budget = consumer.find_budget(world.provider, world.principal, world.grants)
    limit = consumer.find_budget_limit(world.provider, world.principal, world.grants, "B-1")
    result = consumer.approve(
        provider=cast(ScopedEngineProvider, world.provider),
        linked=linked_graph(),
        bound=bound_approval(),
        principal=world.principal,
        grants=world.grants,
        order=order.as_ref(),
        budget=budget.as_ref(),
        limit=limit.as_ref(),
        reason="read boundary check",
        amount=AMOUNT,
        request_key=request_key,
    )
    assert result.attempt.code == "COMMITTED"


def _raw_set(database: Path, statement: str) -> None:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(statement)
        connection.commit()


def _raw_one(database: Path, statement: str) -> tuple[object, ...]:
    with closing(sqlite3.connect(database)) as connection:
        row = connection.execute(statement).fetchone()
    assert row is not None
    return tuple(row)


def _standard_budget_row(database: Path) -> tuple[object, ...]:
    return _raw_one(
        database,
        "SELECT ceiling, reserved, available_after_reservation, "
        "available_source_key, available_source_revision, "
        "available_source_ceiling_minor, available_reserved_after_minor, version "
        "FROM budgets WHERE id = 'B-1'",
    )


def _field_budget_row(database: Path) -> tuple[object, ...]:
    return _raw_one(
        database,
        "SELECT reserved_minor, avail_after_minor, avail_src_key, avail_src_rev, "
        "avail_ceiling_minor, avail_reserved_minor, rev FROM budget_doc "
        "WHERE budget_key = 'B-1'",
    )


def _assert_no_derived(values: Mapping[str, object]) -> None:
    for name in DERIVED_FIELDS:
        assert name not in values, name


def _project(
    world: _World,
    provider: SecureQueryProvider,
    *,
    selected: tuple[str, ...] = ("ceiling", "reserved"),
    order_field: str = "ceiling",
    predicate: QueryPredicate | None = None,
    authority: FieldGrant | None = None,
    schema: LogicalSchema | None = None,
) -> tuple[dict[str, object], ...]:
    filters = (predicate.field,) if isinstance(predicate, Comparison) else ()
    page = query_projection(
        provider=provider,
        principal=world.principal,
        grant=world.grants[BUDGET_KEY],
        schema=schema if schema is not None else typed_budget_schema(),
        request=ReadRequest(selected, filters=filters, order=(order_field,)),
        authority=authority if authority is not None else budget_field_grant(),
        order=OrderBy(order_field),
        predicate=predicate,
        limit=5,
        count_requested=True,
    )
    assert page.count == 1
    return tuple(dict(row.projection.values) for row in page.rows)


class _CountingProvider:
    """Delegating provider that records fetches; a refusal must precede work."""

    def __init__(self, inner: SecureQueryProvider) -> None:
        self._inner = inner
        self.fetches = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.fetches += 1
        return self._inner.fetch(request)

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


class _BudgetAuthority:
    """Live Function authority over exactly the consumer budget grant."""

    def __init__(self, principal: Principal, grants: Mapping[DefinitionKey, ReadGrant]) -> None:
        self._principal = principal
        self._grants = grants

    def read_grant(self, definition: DefinitionKey) -> ReadGrant | None:
        return self._grants.get(definition)

    def query_policy(self, definition: DefinitionKey) -> QueryPolicy | None:
        if definition != BUDGET_KEY:
            return None
        return budget_read_policy(self._principal)

    def permits_definition(self, definition: DefinitionKey) -> bool:
        return definition == BUDGET_KEY

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return False


def _function_session(world: _World, provider: SecureQueryProvider) -> FunctionReadSession:
    reads = FunctionReads(
        provider=cast(FunctionReadProvider, provider),
        authority=_BudgetAuthority(world.principal, world.grants),
    )
    return FunctionReadSession(
        reads,
        world.principal,
        (BUDGET_KEY,),
        function=DefinitionKey("finance.budget_summary", "1.0.0"),
    )


def test_budget_read_fields_match_the_typed_schema() -> None:
    # One served-field authority, shared by the consumer policy, the typed
    # schema and the Function policy: if any of them drifted to include the
    # derived group, this fails before a value can be served.
    assert set(BUDGET_READ_FIELDS) == set(typed_budget_schema().fields)
    grant = budget_field_grant()
    for name in DERIVED_FIELDS:
        assert name not in BUDGET_READ_FIELDS
        assert not grant.permits(BUDGET_KEY, name)


def test_consumer_budget_row_hides_derived_after_commit(tmp_path: Path) -> None:
    world = _standard_world(tmp_path)
    _approve(world, "tenant-a:alice:approve:PO-1:boundary-001")

    row = consumer.find_budget(world.provider, world.principal, world.grants)

    _assert_no_derived(row.values)
    assert type(row.values["ceiling"]) is int and row.values["ceiling"] == 100_000
    assert type(row.values["reserved"]) is int and row.values["reserved"] == 40_000
    assert row.instance_version == 2
    # The auditor lab alone reconciles the stored derived result, here
    # through an independent raw connection.
    assert _standard_budget_row(world.database) == STORED_STANDARD


def test_derived_stays_hidden_and_stale_only_in_the_raw_row(tmp_path: Path) -> None:
    world = _standard_world(tmp_path)
    _approve(world, "tenant-a:alice:approve:PO-1:boundary-002")
    # Finance changes the source after the commit: ceiling 90_000 at
    # revision 2. A fresh computation would now give 90_000 - 40_000 =
    # 50_000, so the stored 60_000 @ source revision 1 is stale -- but no
    # consumer surface may emit either the stale stored value or a value
    # synthesized at read time.
    _raw_set(
        world.database,
        "UPDATE budget_limits SET ceiling = 90000, version = 2 WHERE id = 'BL-1'",
    )

    row = consumer.find_budget(world.provider, world.principal, world.grants)
    _assert_no_derived(row.values)
    assert row.values["ceiling"] == 100_000 and row.values["reserved"] == 40_000
    assert _project(world, world.provider) == ({"ceiling": 100_000, "reserved": 40_000},)
    assert _standard_budget_row(world.database) == STORED_STANDARD
    assert _raw_one(
        world.database, "SELECT ceiling, version FROM budget_limits WHERE id = 'BL-1'"
    ) == (90_000, 2)


def test_corrupt_derived_is_never_served_on_the_standard_layout(tmp_path: Path) -> None:
    world = _standard_world(tmp_path)
    _approve(world, "tenant-a:alice:approve:PO-1:boundary-003")
    _raw_set(
        world.database,
        "UPDATE budgets SET available_after_reservation = 'corrupt', "
        "available_source_key = 'corrupt-key' WHERE id = 'B-1'",
    )

    row = consumer.find_budget(world.provider, world.principal, world.grants)
    _assert_no_derived(row.values)
    assert row.values["ceiling"] == 100_000 and row.values["reserved"] == 40_000
    assert _project(world, world.provider) == ({"ceiling": 100_000, "reserved": 40_000},)
    # Corruption is visible only to the raw auditor, as stored.
    stored = _standard_budget_row(world.database)
    assert stored[2] == "corrupt" and stored[3] == "corrupt-key"


def test_projection_refuses_derived_use_before_the_provider(tmp_path: Path) -> None:
    world = _standard_world(tmp_path)
    _approve(world, "tenant-a:alice:approve:PO-1:boundary-004")
    counting = _CountingProvider(world.provider)
    provider = cast(SecureQueryProvider, counting)

    def refused(**kwargs: object) -> None:
        with pytest.raises(ProjectionRefused):
            _project(world, provider, **kwargs)  # type: ignore[arg-type]
        assert counting.fetches == 0

    # Selection, filtering (even with the exact stored value, so no boolean
    # oracle) and ordering by any derived or provenance field refuse whole.
    refused(selected=("available_after_reservation",))
    refused(selected=("available_source_revision",))
    refused(predicate=Comparison("available_after_reservation", "==", 60_000))
    refused(predicate=Comparison("available_source_key", "==", "BL-1"))
    refused(order_field="available_reserved_after_minor")
    # A served field outside the current grant refuses the same way.
    refused(
        selected=("ceiling", "reserved"),
        authority=FieldGrant(BUDGET_KEY, frozenset({"ceiling", "id"})),
    )


def test_projection_serves_only_the_selected_typed_fields(tmp_path: Path) -> None:
    world = _standard_world(tmp_path)
    _approve(world, "tenant-a:alice:approve:PO-1:boundary-005")

    page = query_projection(
        provider=world.provider,
        principal=world.principal,
        grant=world.grants[BUDGET_KEY],
        schema=typed_budget_schema(),
        request=ReadRequest(("ceiling", "reserved"), order=("ceiling",)),
        authority=budget_field_grant(),
        order=OrderBy("ceiling"),
        limit=5,
        count_requested=True,
    )

    assert page.count == 1 and len(page.rows) == 1
    projected = page.rows[0].projection
    assert projected.selected == ("ceiling", "reserved")
    assert dict(projected.values) == {"ceiling": 100_000, "reserved": 40_000}
    _assert_no_derived(projected.values)
    for name in DERIVED_FIELDS:
        assert not hasattr(projected, name)
        assert name not in projected.describe()
    assert page.rows[0].ref.key == "B-1" and page.rows[0].ref.instance_version == 2


def test_corrupt_served_field_refuses_the_whole_projection(tmp_path: Path) -> None:
    world = _standard_world(tmp_path)
    _approve(world, "tenant-a:alice:approve:PO-1:boundary-006")
    _raw_set(world.database, "UPDATE budgets SET reserved = 'corrupt' WHERE id = 'B-1'")

    with pytest.raises(FieldValueRejected):
        _project(world, world.provider)


def test_authorized_function_session_hides_derived_and_refuses_its_use(tmp_path: Path) -> None:
    world = _standard_world(tmp_path)
    _approve(world, "tenant-a:alice:approve:PO-1:boundary-007")
    session = _function_session(world, world.provider)
    try:
        page = session.query(
            runtime.Budget,
            order=OrderBy("id"),
            predicate=Comparison("id", "==", "B-1"),
            limit=1,
            count_requested=True,
        )
        assert page.count == 1 and len(page.rows) == 1
        _assert_no_derived(page.rows[0].values)
        assert page.rows[0].values["ceiling"] == 100_000
        assert page.rows[0].values["reserved"] == 40_000

        ref = consumer.find_budget(world.provider, world.principal, world.grants).as_ref()
        resolved = session.resolve(ref)
        assert resolved is not None
        _assert_no_derived(resolved.values)
        assert resolved.values["ceiling"] == 100_000 and resolved.values["reserved"] == 40_000

        with pytest.raises(FunctionReadRejected):
            session.query(
                runtime.Budget,
                order=OrderBy("id"),
                predicate=Comparison("available_after_reservation", "==", 60_000),
            )
        with pytest.raises(FunctionReadRejected):
            session.query(runtime.Budget, order=OrderBy("available_source_revision"))
    finally:
        session.close()


def test_field_layout_consumer_projection_and_function_hide_derived(tmp_path: Path) -> None:
    world = _field_world(tmp_path)
    _approve(world, "tenant-a:alice:approve:PO-1:boundary-field-001")

    row = consumer.find_budget(world.provider, world.principal, world.grants)
    _assert_no_derived(row.values)
    assert row.values["ceiling"] == 100_000 and row.values["reserved"] == 40_000
    assert _project(world, world.provider) == ({"ceiling": 100_000, "reserved": 40_000},)
    session = _function_session(world, world.provider)
    try:
        page = session.query(
            runtime.Budget,
            order=OrderBy("id"),
            predicate=Comparison("id", "==", "B-1"),
            limit=1,
            count_requested=True,
        )
        assert page.count == 1
        _assert_no_derived(page.rows[0].values)
    finally:
        session.close()
    # Auditor reconciliation on the renamed columns, raw only.
    assert _field_budget_row(world.database) == STORED_FIELD


def test_field_layout_refusals_happen_before_the_provider(tmp_path: Path) -> None:
    world = _field_world(tmp_path)
    _approve(world, "tenant-a:alice:approve:PO-1:boundary-field-002")
    counting = _CountingProvider(world.provider)
    provider = cast(SecureQueryProvider, counting)

    with pytest.raises(ProjectionRefused):
        _project(world, provider, selected=("available_after_reservation",))
    with pytest.raises(ProjectionRefused):
        _project(
            world,
            provider,
            predicate=Comparison("available_source_ceiling_minor", "==", 100_000),
        )
    with pytest.raises(ProjectionRefused):
        _project(world, provider, order_field="available_after_reservation")
    assert counting.fetches == 0


def test_field_layout_corrupt_derived_fails_closed_without_a_page(tmp_path: Path) -> None:
    world = _field_world(tmp_path)
    _approve(world, "tenant-a:alice:approve:PO-1:boundary-field-003")
    _raw_set(
        world.database,
        "UPDATE budget_doc SET avail_after_minor = 'corrupt' WHERE budget_key = 'B-1'",
    )

    # The FIELD provider validates every mapped column before a row is
    # issued, so corruption in the unserved group refuses the read whole
    # instead of leaking a value or returning a partial page.
    with pytest.raises(FixtureValueMismatch):
        consumer.find_budget(world.provider, world.principal, world.grants)
    with pytest.raises(FixtureValueMismatch):
        _project(world, world.provider)


_TYPED_SCHEMA = FIELD_SCHEMA.replace(
    "    reserved_minor INTEGER NOT NULL,\n",
    "    reserved_minor INTEGER NOT NULL,\n    budget_commitment_minor INTEGER NOT NULL,\n",
    1,
)
_TYPED_BUDGET_FIELDS = replace(
    BUDGET_FIELDS,
    fields={**dict(BUDGET_FIELDS.fields), "commitment_limit": "budget_commitment_minor"},
    value_types={**dict(BUDGET_FIELDS.value_types), "commitment_limit": int},
)


def _typed_provider(database: Path) -> TypedProvider:
    """Seed the post-commit budget row on the codec-bound FIELD layout."""
    if database.exists():
        database.unlink()
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(_TYPED_SCHEMA)
        connection.execute(
            "INSERT INTO budget_doc (budget_key, tenant_id, scope_id, ceiling_minor, "
            "reserved_minor, budget_commitment_minor, avail_after_minor, avail_src_key, "
            "avail_src_rev, avail_ceiling_minor, avail_reserved_minor, rev) "
            "VALUES ('B-1', 'tenant-a', 'team-1', 100000, 40000, 5000000, "
            "60000, 'BL-1', 1, 100000, 40000, 2)"
        )
        connection.commit()
    inner = FieldMappedProvider(
        database=database,
        session=SESSION,
        maps=(ORDER_FIELDS, _TYPED_BUDGET_FIELDS, LIMIT_FIELDS),
        ledger_table="ledger_entry",
    )
    return TypedProvider(inner, (typed_value_codecs()[1],), database=database)


def test_typed_provider_read_serves_typed_fields_without_derived(tmp_path: Path) -> None:
    database = tmp_path / "boundary-typed.sqlite3"
    provider = _typed_provider(database)
    principal = alice()
    grants = grants_for(principal)
    world = _World(database, cast(SecureQueryProvider, provider), principal, grants)

    row = consumer.find_budget(world.provider, world.principal, world.grants)
    _assert_no_derived(row.values)
    assert type(row.values["ceiling"]) is int and row.values["ceiling"] == 100_000
    assert type(row.values["reserved"]) is int and row.values["reserved"] == 40_000
    commitment = row.values["commitment_limit"]
    assert type(commitment) is MinorMoney and commitment == MinorMoney("USD", 5_000_000)

    projected = _project(
        world,
        world.provider,
        selected=("ceiling", "reserved", "commitment_limit"),
    )
    assert projected == (
        {
            "ceiling": 100_000,
            "reserved": 40_000,
            "commitment_limit": MinorMoney("USD", 5_000_000),
        },
    )

    _raw_set(
        database, "UPDATE budget_doc SET avail_after_minor = 'corrupt' WHERE budget_key = 'B-1'"
    )
    with pytest.raises(FixtureValueMismatch):
        consumer.find_budget(world.provider, world.principal, world.grants)
    # The stored derived group is still intact for the raw auditor apart
    # from the deliberately corrupted column.
    raw = _raw_one(
        database,
        "SELECT avail_src_key, avail_src_rev, avail_ceiling_minor, avail_reserved_minor "
        "FROM budget_doc WHERE budget_key = 'B-1'",
    )
    assert raw == ("BL-1", 1, 100_000, 40_000)
