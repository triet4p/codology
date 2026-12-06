"""Real SQLite execution of one governed, bounded, multi-hop Link request."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event

import pytest

from codology import (
    LinkTraversalCancelled,
    LinkTraversalCorruption,
    LinkTraversalLimitExceeded,
    LinkTraversalLimits,
    LinkTraversalMeasurement,
    LinkTraversalRejected,
    LinkTraversalResult,
    Principal,
    QueryPolicy,
    ReadGrant,
    execute_link_route,
)
from codology.adapters.sqlite.link_execution import LinkMappingProof
from codology.adapters.sqlite.link_routes import SQLiteLinkRouteAdapter
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.model.snapshot import DefinitionKey
from codology.read.link_plan import InvalidLinkRoute, LinkRoutePlan, plan_link_route
from codology.read.query import QueryPage, QueryRequest
from conformance.link_routes import (
    ROUTE_BINDINGS,
    ROUTE_MIDDLE_KEY,
    ROUTE_SCOPE,
    ROUTE_SESSION,
    ROUTE_SOURCE_KEY,
    ROUTE_TARGET_KEY,
    ROUTE_TENANT,
    RouteObserver,
    RouteTarget,
    build_route_database,
    route_declarations,
)
from conformance.links import prove_link_mapping


class _FetchSpy(SQLiteProvider):
    """Real SQLite provider that counts legacy single-query entry calls."""

    def __init__(self, database: Path) -> None:
        super().__init__(database, ROUTE_SESSION, ROUTE_BINDINGS)
        self.fetch_calls = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.fetch_calls += 1
        return super().fetch(request)


class _CancelOnProbe(Event):
    """Set a real cancellation event on the selected route-cancellation poll."""

    def __init__(self, trigger: int) -> None:
        super().__init__()
        self.trigger = trigger
        self.probes = 0

    def is_set(self) -> bool:
        self.probes += 1
        if self.probes == self.trigger:
            self.set()
        return super().is_set()


@dataclass
class _Authority:
    denied_definitions: frozenset[DefinitionKey] = frozenset()
    denied_links: frozenset[tuple[DefinitionKey, str, DefinitionKey]] = frozenset()
    events: list[str] | None = None

    def __post_init__(self) -> None:
        if self.events is None:
            self.events = []

    def permits_definition(self, definition: DefinitionKey) -> bool:
        assert self.events is not None
        self.events.append(f"definition:{definition.identity}")
        return definition not in self.denied_definitions

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        assert self.events is not None
        self.events.append(f"link:{name}")
        return (source, name, target) not in self.denied_links


@dataclass
class _Measurements:
    entries: list[LinkTraversalMeasurement]

    def observe(self, measurement: LinkTraversalMeasurement) -> None:
        self.entries.append(measurement)


@dataclass
class _Setup:
    database: Path
    proof: LinkMappingProof
    provider: _FetchSpy
    adapter: SQLiteLinkRouteAdapter
    plan: LinkRoutePlan
    principal: Principal
    grants: dict[DefinitionKey, ReadGrant]
    policies: dict[DefinitionKey, QueryPolicy]
    observer: RouteObserver


def _setup(tmp_path: Path) -> _Setup:
    database = build_route_database(tmp_path / "routes.sqlite3")
    proof = prove_link_mapping(route_declarations(), ROUTE_BINDINGS, database)
    provider = _FetchSpy(database)
    adapter = SQLiteLinkRouteAdapter(provider, proof)
    first = next(edge for edge in proof.graph.outgoing(ROUTE_SOURCE_KEY) if edge.name == "children")
    second = next(edge for edge in proof.graph.outgoing(ROUTE_MIDDLE_KEY) if edge.name == "target")
    authority = _Authority()
    plan = plan_link_route(
        proof.graph,
        ROUTE_SOURCE_KEY,
        (first, second),
        authority=authority,
        capabilities=adapter,
        max_hops=2,
    )
    permissions = frozenset(
        f"{definition.identity}.read"
        for definition in (
            ROUTE_SOURCE_KEY,
            ROUTE_MIDDLE_KEY,
            ROUTE_TARGET_KEY,
        )
    )
    principal = Principal("route-consumer", ROUTE_TENANT, permissions)
    definitions = (ROUTE_SOURCE_KEY, ROUTE_MIDDLE_KEY, ROUTE_TARGET_KEY)
    grants = {
        definition: ReadGrant(
            principal.identity,
            definition,
            principal.tenant,
            (ROUTE_SCOPE,),
            f"{definition.identity}.read",
        )
        for definition in definitions
    }
    policies = {
        definition: QueryPolicy(
            definition=definition,
            principal=principal.identity,
            tenant=principal.tenant,
            operations=frozenset({"projection"}),
            fields={
                "projection": (
                    frozenset({"label"}) if definition == ROUTE_TARGET_KEY else frozenset()
                )
            },
            revision=f"route-policy-{definition.identity}",
        )
        for definition in definitions
    }
    return _Setup(
        database,
        proof,
        provider,
        adapter,
        plan,
        principal,
        grants,
        policies,
        RouteObserver(database),
    )


def _execute(
    setup: _Setup,
    *,
    authority: _Authority | None = None,
    adapter: SQLiteLinkRouteAdapter | None = None,
    grants: Mapping[DefinitionKey, ReadGrant] | None = None,
    policies: Mapping[DefinitionKey, QueryPolicy] | None = None,
    limits: LinkTraversalLimits | None = None,
    measurements: _Measurements | None = None,
) -> LinkTraversalResult[RouteTarget]:
    result = execute_link_route(
        adapter=adapter if adapter is not None else setup.adapter,
        plan=setup.plan,
        principal=setup.principal,
        grants=grants if grants is not None else setup.grants,
        policies=policies if policies is not None else setup.policies,
        target_type=RouteTarget,
        authority=authority if authority is not None else _Authority(),
        limits=(
            limits
            if limits is not None
            else LinkTraversalLimits(
                max_depth=2,
                max_expansions=64,
                max_rows=16,
                max_work_units=100_000,
                timeout_seconds=10,
            )
        ),
        observer=measurements,
    )
    return result


def test_route_fans_out_and_deduplicates_fan_in_targets_in_one_read(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    before = setup.observer.snapshot()
    measurements = _Measurements([])

    result = _execute(setup, measurements=measurements)

    assert tuple(row.key for row in result.rows) == ("C-1", "C-2")
    assert tuple(row.values["label"] for row in result.rows) == ("shared-target", "second-target")
    assert setup.provider.fetch_calls == 0
    assert setup.observer.snapshot() == before
    assert len(measurements.entries) == 1
    measurement = measurements.entries[0]
    assert measurement.depth == 2
    assert measurement.expansions == 5
    assert measurement.rows == 2
    assert measurement.read_statements == 1
    assert measurement.elapsed_seconds >= 0
    assert measurement.outcome == "completed"
    assert setup.proof.graph.outgoing(ROUTE_SOURCE_KEY)[0].cardinality == "many"
    assert setup.proof.graph.outgoing(ROUTE_SOURCE_KEY)[0].foreign_key_side == "target"


def test_optional_empty_and_null_edges_are_absent_not_partial_rows(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    with closing(sqlite3.connect(setup.database)) as connection:
        connection.execute("UPDATE route_middles SET target_id = NULL")
        connection.commit()
    before = setup.observer.snapshot()
    measurements = _Measurements([])

    result = _execute(setup, measurements=measurements)

    assert result.rows == ()
    assert setup.observer.snapshot() == before
    assert measurements.entries[0].outcome == "completed"
    assert measurements.entries[0].expansions == 5
    assert measurements.entries[0].rows == 0


def test_dangling_intermediate_edge_fails_without_a_partial_result(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    with closing(sqlite3.connect(setup.database)) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("UPDATE route_middles SET target_id = 'C-DANGLING' WHERE id = 'B-1'")
        connection.commit()
    before = setup.observer.snapshot()
    measurements = _Measurements([])

    with pytest.raises(LinkTraversalCorruption) as raised:
        _execute(setup, measurements=measurements)

    assert str(raised.value) == "the Link route state is inconsistent."
    assert "C-DANGLING" not in str(raised.value)
    assert setup.observer.snapshot() == before
    assert measurements.entries[0].outcome == "corrupt"
    assert measurements.entries[0].rows is None


def test_intermediate_revocation_is_checked_before_adapter_execution(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    before = setup.observer.snapshot()
    measurements = _Measurements([])
    authority = _Authority(denied_definitions=frozenset({ROUTE_MIDDLE_KEY}))

    with pytest.raises(LinkTraversalRejected) as raised:
        _execute(setup, authority=authority, measurements=measurements)

    assert str(raised.value) == "the selected Link route is not available."
    assert authority.events is not None
    assert authority.events[-1] == f"definition:{ROUTE_MIDDLE_KEY.identity}"
    assert measurements.entries == []
    assert setup.provider.fetch_calls == 0
    assert setup.observer.snapshot() == before


def test_narrower_scope_and_per_hop_projection_policy_are_required(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    wider_target = dict(setup.grants)
    wider_target[ROUTE_TARGET_KEY] = replace(
        setup.grants[ROUTE_TARGET_KEY], scopes=("scope-other",)
    )
    with pytest.raises(LinkTraversalRejected):
        _execute(setup, grants=wider_target)

    revoked_middle_policy = dict(setup.policies)
    revoked_middle_policy[ROUTE_MIDDLE_KEY] = replace(
        setup.policies[ROUTE_MIDDLE_KEY], operations=frozenset()
    )
    with pytest.raises(LinkTraversalRejected):
        _execute(setup, policies=revoked_middle_policy)
    assert setup.provider.fetch_calls == 0


def test_explicit_cycle_and_repeated_definition_semantics_remain_rejected(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    first = next(
        edge for edge in setup.proof.graph.outgoing(ROUTE_SOURCE_KEY) if edge.name == "children"
    )
    back = next(
        edge for edge in setup.proof.graph.outgoing(ROUTE_MIDDLE_KEY) if edge.name == "back"
    )

    with pytest.raises(InvalidLinkRoute):
        plan_link_route(
            setup.proof.graph,
            ROUTE_SOURCE_KEY,
            (first, back),
            authority=_Authority(),
            capabilities=setup.adapter,
            max_hops=2,
        )


def test_expansion_and_result_row_budgets_raise_instead_of_returning_partial_sets(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    depth_measurements = _Measurements([])
    depth_limits = LinkTraversalLimits(1, 8, 16, 100_000, 10)
    with pytest.raises(LinkTraversalLimitExceeded):
        _execute(setup, limits=depth_limits, measurements=depth_measurements)
    depth_measurement = depth_measurements.entries[0]
    assert depth_measurement.depth == 2
    assert depth_measurement.expansions is None
    assert depth_measurement.rows is None
    assert depth_measurement.read_statements == 0
    assert depth_measurement.outcome == "budget_exhausted"
    measurements = _Measurements([])
    expansion_limits = LinkTraversalLimits(2, 2, 8, 100_000, 10)
    with pytest.raises(LinkTraversalLimitExceeded) as expansion_error:
        _execute(setup, limits=expansion_limits, measurements=measurements)

    assert str(expansion_error.value) == "the Link route exceeded its execution budget."
    assert measurements.entries[-1].expansions == 3
    assert measurements.entries[-1].rows is None
    assert measurements.entries[-1].outcome == "budget_exhausted"

    row_measurements = _Measurements([])
    row_limits = LinkTraversalLimits(2, 8, 1, 100_000, 10)
    with pytest.raises(LinkTraversalLimitExceeded):
        _execute(setup, limits=row_limits, measurements=row_measurements)
    assert row_measurements.entries[-1].rows == 2
    assert row_measurements.entries[-1].outcome == "budget_exhausted"


def test_work_budget_cancellation_time_limit_and_session_cleanup(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    with closing(sqlite3.connect(setup.database)) as connection:
        connection.executemany(
            "INSERT INTO route_middles VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                (f"B-X-{index:05d}", ROUTE_TENANT, ROUTE_SCOPE, "work-row", 1, "A-1", "C-1")
                for index in range(2500)
            ),
        )
        connection.commit()
    before = setup.observer.snapshot()
    measurements = _Measurements([])
    work_limits = LinkTraversalLimits(2, 3000, 8, 1, 10)

    with pytest.raises(LinkTraversalLimitExceeded):
        _execute(setup, limits=work_limits, measurements=measurements)

    work_measurement = measurements.entries[-1]
    assert work_measurement.outcome == "budget_exhausted"
    assert work_measurement.work_units == 1
    assert work_measurement.read_statements == 1
    assert work_measurement.expansions is None
    assert tuple(
        row.key
        for row in _execute(
            setup,
            limits=LinkTraversalLimits(2, 3000, 8, 100_000, 10),
        ).rows
    ) == ("C-1", "C-2")

    cancelled = Event()
    cancelled.set()
    cancel_measurements = _Measurements([])
    with pytest.raises(LinkTraversalCancelled) as cancellation_error:
        _execute(
            setup,
            limits=LinkTraversalLimits(2, 3000, 8, 100_000, 10, cancel=cancelled),
            measurements=cancel_measurements,
        )
    assert str(cancellation_error.value) == "the Link route was cancelled."
    assert cancel_measurements.entries[0].outcome == "cancelled"
    assert cancel_measurements.entries[0].read_statements == 0

    progress_cancel = _CancelOnProbe(11)
    progress_measurements = _Measurements([])
    with pytest.raises(LinkTraversalCancelled) as progress_error:
        _execute(
            setup,
            limits=LinkTraversalLimits(2, 3000, 8, 100_000, 10, cancel=progress_cancel),
            measurements=progress_measurements,
        )
    assert str(progress_error.value) == "the Link route was cancelled."
    progress_measurement = progress_measurements.entries[0]
    assert progress_measurement.outcome == "cancelled"
    assert progress_measurement.read_statements == 1
    assert progress_measurement.work_units == 1
    assert progress_measurement.expansions is None
    assert progress_measurement.rows is None
    assert tuple(
        row.key
        for row in _execute(
            setup,
            limits=LinkTraversalLimits(2, 3000, 8, 100_000, 10),
        ).rows
    ) == ("C-1", "C-2")

    time_measurements = _Measurements([])
    with pytest.raises(LinkTraversalLimitExceeded):
        _execute(
            setup,
            limits=LinkTraversalLimits(2, 3000, 8, 100_000, 1e-12),
            measurements=time_measurements,
        )
    assert time_measurements.entries[0].outcome == "budget_exhausted"
    assert time_measurements.entries[0].read_statements == 0
    assert setup.observer.snapshot() == before


def test_mapping_proof_rejects_a_different_file_and_schema_drift(tmp_path: Path) -> None:
    setup = _setup(tmp_path / "first")
    other_database = build_route_database(tmp_path / "other" / "routes.sqlite3")
    other_adapter = SQLiteLinkRouteAdapter(_FetchSpy(other_database), setup.proof)
    assert not other_adapter.supports_route(setup.plan)
    with pytest.raises(LinkTraversalRejected):
        _execute(setup, adapter=other_adapter)

    with closing(sqlite3.connect(setup.database)) as connection:
        connection.execute("ALTER TABLE route_targets ADD COLUMN drift TEXT")
        connection.commit()
    assert not setup.adapter.supports_route(setup.plan)
    with pytest.raises(LinkTraversalRejected):
        _execute(setup)


def test_target_set_is_consistent_and_independent_observer_sees_no_side_effects(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    before = setup.observer.snapshot()
    measurements = _Measurements([])

    result = _execute(setup, measurements=measurements)

    assert len(result.rows) == 2
    assert len({(row.definition, row.key) for row in result.rows}) == 2
    assert measurements.entries[0].read_statements == 1
    assert setup.observer.snapshot() == before
