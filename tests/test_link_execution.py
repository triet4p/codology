"""Focused checks for one governed, file-backed Link edge execution.

The runtime surface lives in ``codology.adapters.sqlite.link_execution``. The declared
Procurement/Finance and fixture one-to-one declarations, the real SQLite
provider and an independent state observer are reused; no traversal is faked by
a stand-in reader, and no multi-hop or PostgreSQL claim is made here.
"""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast

import pytest

from codology.actions.binding import Capability, SessionPlan
from codology.actions.ports import Assignment, GuardedWrite
from codology.actions.uow import commit_guarded_writes
from codology.adapters.sqlite.link_execution import (
    _SEAL,
    LinkEdgeResult,
    LinkExecutionRejected,
    LinkMappingProof,
    LinkSourceInvalid,
    LinkStateCorruption,
    _digest,
    _tables,
    execute_link_edge,
)
from codology.adapters.sqlite.provider import ConstraintViolation
from codology.adapters.sqlite.storage import StorageIdentity
from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import BoundLink, bind_link_graph
from codology.read.link_plan import LinkRoutePlan, plan_link_route
from codology.read.query import (
    Comparison,
    OrderBy,
    Principal,
    QueryPolicy,
    QueryRow,
    ReadGrant,
    is_issued_ref,
    query,
)
from conformance.fixtures import SCOPE_TEAM_1, TENANT_A, TENANT_B
from conformance.links import (
    ACCOUNT_KEY,
    LINK_BINDINGS,
    ONE_TO_ONE_BINDINGS,
    PROFILE_KEY,
    BillingProfile,
    LedgerAccount,
    LinkObserver,
    build_link_database,
    build_one_to_one_database,
    link_provider,
    one_to_one_links,
    one_to_one_provider,
    procurement_links,
    prove_link_mapping,
)
from examples.atomic_approval.wiring import BUDGET_KEY, ORDER_KEY, alice, grants_for
from examples.procurement_finance import runtime

ORDER_PLAN = SessionPlan(
    "link-db",
    "sqlite:links",
    frozenset({Capability.ATOMIC_TRANSACTION}),
    (ORDER_KEY,),
)


@dataclass
class _Authority:
    denied: frozenset[str] = frozenset()
    unavailable: bool = False
    events: list[str] = field(default_factory=list[str])

    def permits_definition(self, definition: DefinitionKey) -> bool:
        self.events.append(f"definition:{definition.identity}")
        if self.unavailable:
            raise RuntimeError("authority source unavailable")
        return definition.identity not in self.denied

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        self.events.append(f"link:{name}")
        if self.unavailable:
            raise RuntimeError("authority source unavailable")
        return name not in self.denied


@dataclass
class _Capabilities:
    supported: bool = True
    calls: int = 0

    def supports_route(self, plan: LinkRoutePlan) -> bool:
        self.calls += 1
        return self.supported


@dataclass
class _Setup:
    database: Path
    proof: LinkMappingProof
    plan: LinkRoutePlan
    principal: Principal
    grants: dict[DefinitionKey, ReadGrant]

    @property
    def edge(self) -> BoundLink:
        return self.plan.edges[0]


def _setup(tmp_path: Path, *, one_to_one: bool = False) -> _Setup:
    if one_to_one:
        database = build_one_to_one_database(tmp_path / "edge.sqlite3")
        linked = one_to_one_links()
        bindings = ONE_TO_ONE_BINDINGS
        source_key = ACCOUNT_KEY
        selected = bind_link_graph(linked, bindings).edges[0]
    else:
        database = build_link_database(tmp_path / "edge.sqlite3")
        linked = procurement_links()
        bindings = LINK_BINDINGS
        source_key = ORDER_KEY
        selected = bind_link_graph(linked, bindings).edges[0]
    proof = prove_link_mapping(linked, bindings, database)
    plan = plan_link_route(
        proof.graph,
        source_key,
        (selected,),
        authority=_Authority(),
        capabilities=_Capabilities(),
        max_hops=1,
    )
    principal = alice()
    return _Setup(database, proof, plan, principal, grants_for(principal))


def _source_row(
    setup: _Setup, key: str, *, one_to_one: bool = False, source_grant: ReadGrant | None = None
) -> QueryRow[object]:
    provider = one_to_one_provider(setup.database) if one_to_one else link_provider(setup.database)
    page = query(
        provider=provider,
        principal=setup.principal,
        grant=source_grant if source_grant is not None else setup.grants[setup.plan.source],
        from_=setup.plan.source,
        target=LedgerAccount if one_to_one else runtime.PurchaseOrder,
        order=OrderBy("id"),
        predicate=Comparison("id", "==", key),
    )
    assert len(page.rows) == 1
    return page.rows[0]


def _write_budget_link(setup: _Setup, source_key: str, budget_id: str) -> None:
    results = commit_guarded_writes(
        link_provider(setup.database),
        ORDER_PLAN,
        (
            GuardedWrite(
                ORDER_KEY.identity,
                source_key,
                1,
                (Assignment("budget_id", "set", budget_id),),
                tenant=TENANT_A,
                scopes=(SCOPE_TEAM_1,),
            ),
        ),
    )
    assert len(results) == 1 and results[0].rowcount == 1


def _tamper_reference(database: Path, budget_id: str) -> None:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute(
            "UPDATE purchase_orders SET budget_id = ? WHERE tenant = ? AND id = ?",
            (budget_id, TENANT_A, "PO-1"),
        )
        connection.commit()


def _target_type(setup: _Setup) -> type:
    return runtime.Budget if setup.plan.source == ORDER_KEY else BillingProfile


def _execute(
    setup: _Setup,
    source: QueryRow[object],
    **overrides: object,
) -> LinkEdgeResult[object]:
    kwargs: dict[str, object] = {
        "provider": (
            link_provider(setup.database)
            if setup.plan.source == ORDER_KEY
            else one_to_one_provider(setup.database)
        ),
        "plan": setup.plan,
        "proof": setup.proof,
        "source": source,
        "principal": setup.principal,
        "source_grant": overrides.get("source_grant", setup.grants.get(setup.plan.source)),
        "target_grant": overrides.get("target_grant", setup.grants.get(setup.plan.edges[0].target)),
        "target_type": _target_type(setup),
        "authority": _Authority(),
        "capabilities": _Capabilities(),
    }
    kwargs.update(overrides)
    return cast(LinkEdgeResult[object], execute_link_edge(**kwargs))  # pyright: ignore[reportArgumentType]


def test_governed_edge_returns_the_real_target_and_leaves_state_unchanged(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _write_budget_link(setup, "PO-1", "B-1")
    before = LinkObserver(setup.database).rows("purchase_orders")

    result = _execute(setup, _source_row(setup, "PO-1"))

    assert result.present is True
    targets = result.targets
    assert len(targets) == 1
    target = targets[0]
    assert target.definition == BUDGET_KEY
    assert target.key == "B-1"
    assert target.values["ceiling"] == 100_000
    assert is_issued_ref(target.as_ref())
    observer = LinkObserver(setup.database)
    assert observer.rows("purchase_orders") == before
    assert observer.row("budgets", TENANT_A, "B-1") is not None
    assert observer.count("request_ledger") == 0


def test_optional_null_reference_is_absence_not_a_failure(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    before = LinkObserver(setup.database).rows("budgets")

    result = _execute(setup, _source_row(setup, "PO-2"))

    assert result.present is False
    assert result.targets == ()
    assert LinkObserver(setup.database).rows("budgets") == before


def test_dangling_reference_is_corruption_without_target_details(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _tamper_reference(setup.database, "B-MISSING")

    with pytest.raises(LinkStateCorruption) as raised:
        _execute(setup, _source_row(setup, "PO-1"))

    text = str(raised.value)
    assert "B-MISSING" not in text and BUDGET_KEY.identity not in text
    assert TENANT_A not in text and "100000" not in text
    order = LinkObserver(setup.database).row("purchase_orders", TENANT_A, "PO-1")
    assert order is not None and order["budget_id"] == "B-MISSING"


def test_target_only_in_another_tenant_is_not_visible_or_disclosed(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _tamper_reference(setup.database, "B-9")
    before = LinkObserver(setup.database).rows("budgets")

    with pytest.raises(LinkStateCorruption) as raised:
        _execute(setup, _source_row(setup, "PO-1"))

    text = str(raised.value)
    assert "B-9" not in text and TENANT_B not in text
    assert "budgets" not in text and "100000" not in text
    assert LinkObserver(setup.database).rows("budgets") == before


def test_target_grant_from_another_tenant_is_refused_before_read(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _write_budget_link(setup, "PO-1", "B-1")
    other_tenant = replace(setup.grants[BUDGET_KEY], tenant=TENANT_B)

    with pytest.raises(LinkExecutionRejected) as raised:
        _execute(setup, _source_row(setup, "PO-1"), target_grant=other_tenant)

    assert TENANT_B not in str(raised.value) and "B-1" not in str(raised.value)


def test_target_scope_wider_than_the_source_row_is_refused(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _write_budget_link(setup, "PO-1", "B-1")
    wider = replace(setup.grants[BUDGET_KEY], scopes=(SCOPE_TEAM_1, "team-2"))

    with pytest.raises(LinkExecutionRejected) as raised:
        _execute(setup, _source_row(setup, "PO-1"), target_grant=wider)

    assert "team-2" not in str(raised.value) and "B-1" not in str(raised.value)


def test_revoked_target_permission_is_refused_before_read(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _write_budget_link(setup, "PO-1", "B-1")
    revoked = replace(setup.grants[BUDGET_KEY], permission="finance.budget.write")

    with pytest.raises(LinkExecutionRejected) as raised:
        _execute(setup, _source_row(setup, "PO-1"), target_grant=revoked)

    assert "write" not in str(raised.value) and "B-1" not in str(raised.value)


def test_target_field_policy_redacts_canary_from_the_issued_target(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _write_budget_link(setup, "PO-1", "B-1")
    policy = QueryPolicy(
        definition=BUDGET_KEY,
        principal=setup.principal.identity,
        tenant=setup.principal.tenant,
        operations=frozenset({"projection", "predicate", "order", "count", "cursor"}),
        fields={
            "projection": frozenset({"reserved"}),
            "predicate": frozenset({"id"}),
            "order": frozenset({"id"}),
            "count": frozenset(),
        },
        revision="edge-policy-1",
    )

    result = _execute(setup, _source_row(setup, "PO-1"), policy=policy)

    targets = result.targets
    assert len(targets) == 1
    assert "ceiling" not in targets[0].values
    assert "100000" not in str(targets[0].values)

    denied = replace(policy, operations=frozenset({"projection", "predicate", "order", "cursor"}))
    with pytest.raises(LinkExecutionRejected) as raised:
        _execute(setup, _source_row(setup, "PO-1"), policy=denied)
    assert "count" not in str(raised.value)


def test_unissued_or_mismatched_source_row_is_refused(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _write_budget_link(setup, "PO-1", "B-1")
    forged = QueryRow.issue(ORDER_KEY, "PO-1", 1, {"budget_id": "B-1"})

    with pytest.raises(LinkSourceInvalid) as raised:
        _execute(setup, forged)

    assert "B-1" not in str(raised.value) and TENANT_A not in str(raised.value)


def test_execution_reauthorizes_the_edge_and_route_capability(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _write_budget_link(setup, "PO-1", "B-1")
    source = _source_row(setup, "PO-1")
    before = LinkObserver(setup.database).rows("purchase_orders")

    with pytest.raises(LinkExecutionRejected):
        _execute(setup, source, authority=_Authority(denied=frozenset({"budget"})))
    with pytest.raises(LinkExecutionRejected):
        _execute(setup, source, authority=_Authority(unavailable=True))
    with pytest.raises(LinkExecutionRejected):
        _execute(setup, source, capabilities=_Capabilities(supported=False))

    assert LinkObserver(setup.database).rows("purchase_orders") == before


def test_multi_hop_plan_is_not_silently_executed_as_one_edge(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _write_budget_link(setup, "PO-1", "B-1")
    second = BoundLink(
        BUDGET_KEY, "fixture_next", PROFILE_KEY, "one", "optional", "navigable", "id", False
    )
    two_hop = LinkRoutePlan(ORDER_KEY, (setup.edge, second), 2)

    with pytest.raises(LinkExecutionRejected) as raised:
        _execute(setup, _source_row(setup, "PO-1"), plan=two_hop)

    assert "budget" not in str(raised.value) and PROFILE_KEY.identity not in str(raised.value)


def test_proof_from_another_database_does_not_certify_this_provider(tmp_path: Path) -> None:
    setup = _setup(tmp_path / "first")

    other = _setup(tmp_path / "second")
    _write_budget_link(other, "PO-1", "B-1")

    with pytest.raises(LinkExecutionRejected) as raised:
        _execute(other, _source_row(other, "PO-1"), proof=setup.proof)

    assert "B-1" not in str(raised.value) and str(other.database) not in str(raised.value)


def test_ddl_drift_after_preflight_refuses_execution(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _write_budget_link(setup, "PO-1", "B-1")
    with closing(sqlite3.connect(setup.database)) as connection:
        connection.execute("ALTER TABLE budgets ADD COLUMN canary TEXT")
        connection.commit()

    with pytest.raises(LinkExecutionRejected) as raised:
        _execute(setup, _source_row(setup, "PO-1"))

    assert "canary" not in str(raised.value) and "B-1" not in str(raised.value)


def test_duplicate_target_for_one_is_not_masked_by_first_row(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    graph = bind_link_graph(procurement_links(), LINK_BINDINGS)
    with closing(sqlite3.connect(setup.database)) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("DROP TABLE budgets")
        connection.execute(
            "CREATE TABLE budgets "
            "(id TEXT, tenant TEXT, scope TEXT, ceiling INTEGER, reserved INTEGER, version INTEGER)"
        )
        connection.executemany(
            "INSERT INTO budgets (id, tenant, scope, ceiling, reserved, version) "
            "VALUES (?, ?, ?, ?, 0, 1)",
            (
                ("B-1", TENANT_A, SCOPE_TEAM_1, 100_000),
                ("B-1", TENANT_A, "team-2", 999_999),
            ),
        )
        connection.execute(
            "UPDATE purchase_orders SET budget_id = 'B-1' WHERE tenant = ? AND id = ?",
            (TENANT_A, "PO-1"),
        )
        connection.commit()
    storage = StorageIdentity.of(setup.database)
    proof = LinkMappingProof(graph, storage, _digest(Path(storage.path), _tables(graph)), _SEAL)

    with pytest.raises(LinkStateCorruption) as raised:
        _execute(setup, _source_row(setup, "PO-1"), proof=proof)

    text = str(raised.value)
    assert "B-1" not in text and "999999" not in text and "100000" not in text


def test_one_to_one_mapping_executes_its_unique_target(tmp_path: Path) -> None:
    setup = _setup(tmp_path / "oto", one_to_one=True)
    with closing(sqlite3.connect(setup.database)) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute(
            "UPDATE ledger_accounts SET profile_id = 'BP-1' WHERE tenant = ? AND id = ?",
            (TENANT_A, "AC-1"),
        )
        connection.commit()
    source_grant = ReadGrant(
        setup.principal.identity, ACCOUNT_KEY, TENANT_A, (SCOPE_TEAM_1,), "purchase_order.read"
    )
    target_grant = ReadGrant(
        setup.principal.identity, PROFILE_KEY, TENANT_A, (SCOPE_TEAM_1,), "finance.budget.read"
    )
    with pytest.raises(ConstraintViolation):
        commit_guarded_writes(
            one_to_one_provider(setup.database),
            SessionPlan(
                "link-db",
                "sqlite:links",
                frozenset({Capability.ATOMIC_TRANSACTION}),
                (ACCOUNT_KEY,),
            ),
            (
                GuardedWrite(
                    ACCOUNT_KEY.identity,
                    "AC-2",
                    1,
                    (Assignment("profile_id", "set", "BP-1"),),
                    tenant=TENANT_A,
                    scopes=(SCOPE_TEAM_1,),
                ),
            ),
        )

    result = _execute(
        setup,
        _source_row(setup, "AC-1", one_to_one=True, source_grant=source_grant),
        source_grant=source_grant,
        target_grant=target_grant,
    )
    targets = result.targets
    assert len(targets) == 1
    assert targets[0].definition == PROFILE_KEY
    assert targets[0].key == "BP-1"
    assert targets[0].values["tier"] == "basic"
    assert LinkObserver(setup.database).row("billing_profiles", TENANT_A, "BP-1") is not None


def test_execution_does_not_mutate_authority_counts_across_repeated_reads(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _write_budget_link(setup, "PO-1", "B-1")
    authority = _Authority()
    capabilities = _Capabilities()
    source = _source_row(setup, "PO-1")
    before = LinkObserver(setup.database).rows("budgets")

    for _ in range(2):
        result = _execute(setup, source, authority=authority, capabilities=capabilities)
        assert len(result.targets) == 1

    assert LinkObserver(setup.database).rows("budgets") == before
    assert len(authority.events) == 6
    assert capabilities.calls == 2
