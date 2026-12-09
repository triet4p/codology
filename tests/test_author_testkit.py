"""Focused checks for the reusable author fixture surface.

Both fixture domains run through public declarations, host wiring and the real
file-backed SQLite engine. No stand-in provider supplies transaction evidence.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from codology import (
    Capability,
    DefinitionKey,
    LogicalType,
    ModuleDeclarations,
    Principal,
    Provider,
    ReadGrant,
)
from codology.actions.engine import ActionResult
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import FieldCodec, StorageProfile
from codology.author.testkit import (
    AuthorCase,
    AuthorFixtureError,
    AuthorFixtureSpec,
    AuthorScenario,
    AuthorTestFailure,
    AuthorTestOutcome,
    ScenarioName,
    ScenarioStatus,
    check,
    check_equal,
    check_preflight,
    check_raises,
    check_validation,
    fixture_runner,
    run_author_fixture,
    static_scenarios,
)
from codology.declarations import Function, Module, ObjectType
from codology.host.read.function_call import (
    FunctionCallDenied,
    bind_function,
    bind_function_contract,
    call_function,
)
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import Snapshot
from codology.money import MinorMoney
from codology.read.mapping import ResourceBinding
from codology.read.query import OrderBy, query
from conformance.fixtures import build_database
from examples.atomic_approval import consumer
from examples.atomic_approval.wiring import (
    BUDGET_KEY,
    LIMIT_KEY,
    ORDER_KEY,
    alice,
    bob,
    bound_approval,
    grants_for,
    sqlite_provider,
)
from examples.governed_read import mapping, model
from examples.procurement_finance import runtime

AMOUNT = MinorMoney.from_decimal(Decimal("40000"), "USD")
REQUEST_KEY = "tenant-a:alice:approve:PO-1:kit"
_TOGGLE = DefinitionKey("kit.compute_toggle", "1.0.0")
_COMPUTE_PERMISSION = "kit.compute"


class ComputeToggle(Function):
    """An author-owned pure Function in each domain's declared module set."""

    identity = _TOGGLE.identity
    version = _TOGGLE.version
    permission = _COMPUTE_PERMISSION
    active: bool
    threshold: int
    result = bool

    def handler(self, ctx: object, active: bool, threshold: int) -> bool:
        assert not hasattr(ctx, "uow")
        return active and threshold > 0


class ComputeModule(Module):
    identity = "kit.compute_module"
    version = "1.0.0"
    exports = (ComputeToggle,)


class ClinicSampleModule(Module):
    identity = "kit.clinic_sample_module"
    version = "1.0.0"
    exports = (model.Sample,)


class ClinicAliquotModule(Module):
    identity = "kit.clinic_aliquot_module"
    version = "1.0.0"
    exports = (model.Aliquot,)


class ClinicFindingModule(Module):
    identity = "kit.clinic_finding_module"
    version = "1.0.0"
    exports = (model.Finding,)


_COMPUTE_GROUP = ModuleDeclarations(ComputeModule, (ComputeToggle,))
_PROCUREMENT_GROUPS = (
    ModuleDeclarations(runtime.Procurement, (runtime.PurchaseOrder, runtime.ApprovePurchaseOrder)),
    ModuleDeclarations(
        runtime.Finance,
        (runtime.Budget, runtime.BudgetLimit, runtime.ReserveBudget, runtime.SetBudgetLimit),
    ),
    _COMPUTE_GROUP,
)
_CLINIC_GROUPS = (
    ModuleDeclarations(ClinicSampleModule, (model.Sample,)),
    ModuleDeclarations(ClinicAliquotModule, (model.Aliquot,)),
    ModuleDeclarations(ClinicFindingModule, (model.Finding,)),
    _COMPUTE_GROUP,
)
_PROVIDER = Provider(
    "author-kit-db",
    "sqlite",
    frozenset({Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}),
)
_ORDER_BINDING = ResourceBinding(
    ORDER_KEY.identity,
    ORDER_KEY.version,
    "purchase_orders",
    ("status", "approved_amount"),
    tenant_column="tenant",
    scope_column="scope",
)
_BUDGET_BINDING = ResourceBinding(
    BUDGET_KEY.identity,
    BUDGET_KEY.version,
    "budgets",
    ("ceiling", "reserved"),
    tenant_column="tenant",
    scope_column="scope",
    currency="USD",
)
_LIMIT_BINDING = ResourceBinding(
    LIMIT_KEY.identity,
    LIMIT_KEY.version,
    "budget_limits",
    ("budget_key", "ceiling"),
    tenant_column="tenant",
    scope_column="scope",
    currency="USD",
)


def _seed_order(directory: Path) -> Path:
    return build_database(directory / "approval.sqlite3")


def _seed_clinic(directory: Path) -> Path:
    return mapping.build_database(directory, model.CLINIC)


def _published(case: AuthorCase) -> tuple[Snapshot, LinkedDeclarations]:
    published = case.validation.require_snapshot()
    check(case.validation.linked is not None, "function: no linked graph")
    return published, cast(LinkedDeclarations, case.validation.linked)


def _check_function(case: AuthorCase) -> str:
    published, linked = _published(case)
    bound = bind_function(published, _TOGGLE)
    bool_codec = FieldCodec(
        "active", LogicalType.BOOLEAN, lambda value: type(value) is bool, True, False
    )
    number_codec = FieldCodec(
        "threshold", LogicalType.INTEGER, lambda value: type(value) is int, True, False
    )
    result_codec = FieldCodec(
        "result", LogicalType.BOOLEAN, lambda value: type(value) is bool, True, False
    )
    contract = bind_function_contract(
        linked,
        bound,
        {"active": bool_codec, "threshold": number_codec},
        result_codec,
    )
    allowed = Principal("kit-reader", "tenant-a", frozenset({_COMPUTE_PERMISSION}))
    result = call_function(
        published=published,
        bound=bound,
        linked=linked,
        principal=allowed,
        contract=contract,
        parameters={"active": True, "threshold": 2},
    )
    check_equal(result.value, True, "function result")
    reader_only = Principal("kit-reader", "tenant-a", frozenset())
    check_raises(
        FunctionCallDenied,
        lambda: call_function(
            published=published,
            bound=bound,
            linked=linked,
            principal=reader_only,
            contract=contract,
            parameters={"active": True, "threshold": 2},
        ),
        "function denial",
    )
    return "typed Function success and denial observed"


def _order_state(database: Path) -> tuple[str, int | None, int]:
    with closing(sqlite3.connect(database)) as connection:
        found = connection.execute(
            "SELECT status, approved_amount, version FROM purchase_orders WHERE id = 'PO-1'"
        ).fetchone()
    check(found is not None, "state: PO-1 is missing")
    assert found is not None
    return str(found[0]), None if found[1] is None else int(found[1]), int(found[2])


def _budget_state(database: Path) -> tuple[int, int, int]:
    with closing(sqlite3.connect(database)) as connection:
        found = connection.execute(
            "SELECT ceiling, reserved, version FROM budgets WHERE id = 'B-1'"
        ).fetchone()
    check(found is not None, "state: B-1 is missing")
    assert found is not None
    return int(found[0]), int(found[1]), int(found[2])


def _ledger_count(database: Path) -> int:
    with closing(sqlite3.connect(database)) as connection:
        found = connection.execute("SELECT COUNT(*) FROM request_ledger").fetchone()
    check(found is not None, "state: ledger count is unavailable")
    assert found is not None
    return int(found[0])


def _world(database: Path) -> tuple[tuple[str, int | None, int], tuple[int, int, int], int]:
    return _order_state(database), _budget_state(database), _ledger_count(database)


def _refs(case: AuthorCase, database: Path) -> tuple[object, object, object]:
    principal = alice()
    page = consumer.find_orders(sqlite_provider(database), principal, grants_for(principal))
    check_equal({row.key for row in page.rows}, {"PO-1", "PO-2"}, "typed_query keys")
    order = next(row for row in page.rows if row.key == "PO-1").as_ref()
    budget_page = consumer.find_budget(
        sqlite_provider(database), principal, grants_for(principal), "B-1"
    )
    limit_page = consumer.find_budget_limit(
        sqlite_provider(database), principal, grants_for(principal)
    )
    return order, budget_page.as_ref(), limit_page.as_ref()


def _check_query(case: AuthorCase) -> str:
    database = case.require_database()
    before = _world(database)
    principal = alice()
    page = consumer.find_orders(sqlite_provider(database), principal, grants_for(principal))
    check_equal(page.count, 2, "typed_query count")
    check_equal({row.key for row in page.rows}, {"PO-1", "PO-2"}, "typed_query keys")
    check_equal(_world(database), before, "typed_query observed state")
    return "two typed rows, whole-set count and no write"


def _invoke(
    case: AuthorCase,
    database: Path,
    principal: Principal,
    key: str,
    reason: str,
    refs: tuple[object, object, object] | None = None,
) -> ActionResult:
    order, budget, limit = refs if refs is not None else _refs(case, database)
    return consumer.approve(
        provider=sqlite_provider(database),
        linked=cast(LinkedDeclarations, case.validation.linked),
        bound=bound_approval(),
        principal=principal,
        grants=grants_for(principal),
        order=order,  # type: ignore[arg-type]
        budget=budget,  # type: ignore[arg-type]
        limit=limit,  # type: ignore[arg-type]
        reason=reason,
        amount=AMOUNT,  # type: ignore[arg-type]
        request_key=key,
    )


def _check_success(case: AuthorCase) -> str:
    database = case.require_database()
    result = _invoke(case, database, alice(), REQUEST_KEY, "approved by the kit")
    check_equal(result.attempt.code, "COMMITTED", "action success code")
    check_equal(len(result.writes), 2, "action success writes")
    check_equal(_order_state(database), ("APPROVED", 40_000, 2), "action success order")
    check_equal(_budget_state(database), (100_000, 40_000, 2), "action success budget")
    check_equal(_ledger_count(database), 1, "action success ledger")
    return "one guarded commit with two writes and one ledger record"


def _check_denied(case: AuthorCase) -> str:
    database = case.require_database()
    before = _world(database)
    result = _invoke(case, database, bob(), "tenant-a:bob:approve:PO-1:kit", "no invoke permission")
    check_equal(result.attempt.code, "DENIED", "action denied code")
    check_equal(result.execution, None, "action denied execution")
    check_equal(_world(database), before, "action denied state")
    return "reader without invoke permission changed no business or ledger row"


def _check_rollback(case: AuthorCase) -> str:
    database = case.require_database()
    refs = _refs(case, database)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("UPDATE purchase_orders SET version = version + 1 WHERE id = 'PO-1'")
        connection.commit()
    before = _world(database)
    result = _invoke(
        case,
        database,
        alice(),
        "tenant-a:alice:approve:PO-1:kit-rollback",
        "stale order must not commit",
        refs=refs,
    )
    check_equal(result.attempt.code, "StalePlan", "action rollback code")
    check_equal(result.writes, (), "action rollback writes")
    check_equal(_world(database), before, "action rollback state")
    return "stale resolved world refused on the real backend with no further write"


def _check_clinic_query(case: AuthorCase) -> str:
    database = case.require_database()
    provider = SQLiteProvider(database, model.SESSION, mapping.CLINIC_BINDINGS)
    permission = f"{model.SAMPLE.identity}.read"
    principal = Principal("clinic-reader", mapping.TENANT, frozenset({permission}))
    grant = ReadGrant(
        principal.identity, model.SAMPLE, mapping.TENANT, (mapping.SCOPE,), permission
    )
    before = mapping.observe(database)
    page = query(
        provider=provider,
        principal=principal,
        grant=grant,
        from_=model.SAMPLE,
        target=model.Sample,
        order=OrderBy("label"),
        count_requested=True,
    )
    check_equal(tuple(row.key for row in page.rows), ("S-1",), "clinic typed query keys")
    check_equal(page.count, 1, "clinic typed query count")
    check_equal(mapping.observe(database), before, "clinic typed query observed state")
    return "clinic typed query keys: S-1 with an unchanged independent observation"


_PROCUREMENT_SPEC = AuthorFixtureSpec(
    name="procurement",
    declarations=_PROCUREMENT_GROUPS,
    scenarios=(
        *static_scenarios(),
        AuthorScenario(ScenarioName.TYPED_QUERY, _check_query),
        AuthorScenario(ScenarioName.FUNCTION, _check_function),
        AuthorScenario(ScenarioName.ACTION_SUCCESS, _check_success),
        AuthorScenario(ScenarioName.ACTION_DENIED, _check_denied),
        AuthorScenario(ScenarioName.ACTION_ROLLBACK, _check_rollback),
    ),
    seed=_seed_order,
    bindings=(_ORDER_BINDING, _BUDGET_BINDING, _LIMIT_BINDING),
    provider=_PROVIDER,
)
_CLINIC_SPEC = AuthorFixtureSpec(
    name="clinic",
    declarations=_CLINIC_GROUPS,
    scenarios=(
        AuthorScenario(ScenarioName.VALIDATION, check_validation),
        AuthorScenario(ScenarioName.PREFLIGHT, check_preflight),
        AuthorScenario(ScenarioName.TYPED_QUERY, _check_clinic_query),
        AuthorScenario(ScenarioName.FUNCTION, _check_function),
    ),
    seed=_seed_clinic,
    bindings=mapping.CLINIC_BINDINGS,
    provider=Provider("clinic-kit-db", "sqlite", frozenset()),
)


@pytest.fixture
def procurement_outcome(tmp_path: Path) -> AuthorTestOutcome:
    """The shape of a fixture an author writes in their own conftest."""
    runner = fixture_runner(_PROCUREMENT_SPEC)
    return runner(tmp_path).assert_ok()


def test_procurement_fixture_runs_every_scenario_on_a_real_backend(
    procurement_outcome: AuthorTestOutcome,
) -> None:
    assert tuple(item.scenario for item in procurement_outcome.results) == tuple(
        item.name for item in _PROCUREMENT_SPEC.scenarios
    )
    assert all(item.status is ScenarioStatus.PASSED for item in procurement_outcome.results)
    assert procurement_outcome.exit_code == 0


def test_second_domain_adds_no_engine_change_and_runs_read_and_function(
    tmp_path: Path,
) -> None:
    outcome = run_author_fixture(_CLINIC_SPEC, tmp_path).assert_ok()
    assert len(outcome.results) == 4
    assert all(item.status is ScenarioStatus.PASSED for item in outcome.results)
    assert "clinic typed query keys" in outcome.result(ScenarioName.TYPED_QUERY).detail


def test_deliberate_wrong_expectation_fails_only_the_named_scenario(tmp_path: Path) -> None:
    def wrong_query(case: AuthorCase) -> str:
        database = case.require_database()
        principal = alice()
        page = consumer.find_orders(sqlite_provider(database), principal, grants_for(principal))
        check_equal({row.key for row in page.rows}, {"PO-9"}, "typed_query keys")
        return "unreachable"

    scenarios = tuple(
        AuthorScenario(ScenarioName.TYPED_QUERY, wrong_query)
        if item.name is ScenarioName.TYPED_QUERY
        else item
        for item in _PROCUREMENT_SPEC.scenarios
    )
    outcome = run_author_fixture(replace(_PROCUREMENT_SPEC, scenarios=scenarios), tmp_path)
    outcome.require_failure(ScenarioName.TYPED_QUERY, "typed_query keys")
    assert outcome.exit_code == 1
    assert not outcome.not_run
    assert len(outcome.passed) == len(scenarios) - 1
    assert "FAILED — at least one declared scenario" in outcome.summary()


def test_static_failure_stops_runtime_scenarios_with_the_phase_reason(tmp_path: Path) -> None:
    class DuplicateOrder(ObjectType):
        identity = runtime.PurchaseOrder.identity
        version = runtime.PurchaseOrder.version
        status: str

    broken = replace(
        _PROCUREMENT_SPEC,
        declarations=(
            ModuleDeclarations(
                runtime.Procurement,
                (runtime.PurchaseOrder, DuplicateOrder, runtime.ApprovePurchaseOrder),
            ),
        ),
        scenarios=(
            AuthorScenario(ScenarioName.VALIDATION, check_validation),
            AuthorScenario(ScenarioName.TYPED_QUERY, _check_query),
        ),
    )
    outcome = run_author_fixture(broken, tmp_path)
    assert outcome.result(ScenarioName.VALIDATION).status is ScenarioStatus.FAILED
    assert "load:duplicate_identity" in outcome.result(ScenarioName.VALIDATION).detail
    assert outcome.result(ScenarioName.TYPED_QUERY).status is ScenarioStatus.NOT_RUN
    assert "load:duplicate_identity" in outcome.result(ScenarioName.TYPED_QUERY).detail
    assert outcome.exit_code == 1


def test_runtime_scenarios_reject_a_missing_real_backend(tmp_path: Path) -> None:
    with pytest.raises(AuthorFixtureError, match="real fixture seed"):
        AuthorFixtureSpec(
            name="no-backend",
            declarations=_PROCUREMENT_GROUPS,
            scenarios=(AuthorScenario(ScenarioName.TYPED_QUERY, _check_query),),
        )
    static_only = AuthorFixtureSpec(
        name="static-only",
        declarations=_PROCUREMENT_GROUPS,
        scenarios=(AuthorScenario(ScenarioName.VALIDATION, check_validation),),
    )
    assert run_author_fixture(static_only, tmp_path).exit_code == 0


def test_fixture_reports_unmet_expectations_instead_of_silently_passing(
    tmp_path: Path,
) -> None:
    def wrong_expectation(case: AuthorCase) -> str:
        check_equal(case.validation.ok, False, "expected a broken model")
        return "unreachable"

    spec = replace(
        _CLINIC_SPEC,
        scenarios=(AuthorScenario(ScenarioName.VALIDATION, wrong_expectation),),
    )
    with pytest.raises(AuthorTestFailure, match="expected a broken model"):
        run_author_fixture(spec, tmp_path).assert_ok()


def test_fixture_rejects_a_non_sqlite_backend_claim() -> None:
    with pytest.raises(AuthorFixtureError, match="real SQLite file"):
        replace(
            _PROCUREMENT_SPEC,
            storage=cast(StorageProfile, "in-memory"),
        )
