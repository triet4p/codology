"""Focused behavior tests for the typed, read-only Function call gate."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from codology import (
    DefinitionKey,
    FieldValueRejected,
    FunctionReadRejected,
    LinkedDeclarations,
    LogicalType,
    MinorMoney,
    ModuleDeclarations,
    Principal,
    Snapshot,
    link,
    load,
    snapshot,
)
from codology.adapters.value_codec import DecimalSpec, DecimalUnit, FieldCodec, MoneySpec
from codology.declarations import Action, Function, Module, ObjectRef, ObjectType, Value
from codology.host.read.function_call import (
    FunctionCallDenied,
    FunctionContext,
    FunctionContractError,
    FunctionRefSpec,
    FunctionUnavailable,
    NotAFunction,
    bind_function,
    bind_function_contract,
    call_function,
)
from codology.read.query import OrderBy, QueryRow, ReadGrant, issue_provenance, query
from conformance.canonical import build_canonical_database, canonical_provider
from conformance.fixtures import SCOPE_TEAM_1, TENANT_A
from examples.atomic_approval.wiring import BUDGET_KEY, READ_BUDGET

_TOGGLE = DefinitionKey("finance.toggle_decision", "1.0.0")
_RATE = DefinitionKey("finance.rate_scale", "1.0.0")
_REF = DefinitionKey("finance.ref_probe", "1.0.0")
_BUDGET = DefinitionKey("finance.budget", "1.0.0")
_OTHER = DefinitionKey("finance.other_budget", "1.0.0")
_PERMISSION = "finance.compute"
_ALLOWED = Principal("analyst", "team-1", frozenset({_PERMISSION}))


class Budget(ObjectType):
    identity = "finance.budget"
    version = "1.0.0"
    limit: int


class OtherBudget(ObjectType):
    identity = "finance.other_budget"
    version = "1.0.0"
    limit: int


class ToggleDecision(Function):
    identity = "finance.toggle_decision"
    version = "1.0.0"
    permission = _PERMISSION
    active: bool
    threshold: int
    result = bool

    def handler(self, ctx: FunctionContext, active: bool, threshold: int) -> bool:
        assert not hasattr(ctx, "uow")
        assert not hasattr(ctx, "call")
        assert not hasattr(ctx, "provider")
        assert callable(ctx.query)
        return active and threshold > 0


class RateScale(Function):
    identity = "finance.rate_scale"
    version = "1.0.0"
    permission = _PERMISSION
    rate: Decimal
    result = MinorMoney

    def handler(self, ctx: object, rate: Decimal) -> MinorMoney:
        return MinorMoney.from_decimal(rate, "USD", exponent=2)


class RefProbe(Function):
    identity = "finance.ref_probe"
    version = "1.0.0"
    permission = _PERMISSION
    budget: ObjectRef[Budget]
    reads = (Budget,)
    result = bool

    def handler(self, ctx: object, budget: Budget) -> bool:
        return True


class NeedsUnsupportedCall(Function):
    identity = "finance.needs_call"
    version = "1.0.0"
    permission = _PERMISSION
    calls = ("finance.toggle_decision",)
    result = bool

    def handler(self, ctx: object) -> bool:
        return True


class FailingCompute(Function):
    identity = "finance.failing_compute"
    version = "1.0.0"
    permission = _PERMISSION
    result = bool

    def handler(self, ctx: object) -> bool:
        raise ValueError("SECRET_HANDLER_CANARY")


class BadOutput(Function):
    identity = "finance.bad_output"
    version = "1.0.0"
    permission = _PERMISSION
    result = bool

    def handler(self, ctx: object) -> bool:
        return cast(bool, 1)


class HiddenValue(Value):
    identity = "finance.hidden_value"
    version = "1.0.0"
    amount: int


class HiddenResult(Function):
    identity = "finance.hidden_result"
    version = "1.0.0"
    permission = _PERMISSION
    result = HiddenValue

    def handler(self, ctx: object) -> HiddenValue:
        raise AssertionError("the private dependency must never run")


class PrivateCompute(Function):
    identity = "finance.private_compute"
    version = "1.0.0"
    permission = _PERMISSION
    result = bool

    def handler(self, ctx: object) -> bool:
        return True


class ComputeModule(Module):
    identity = "finance.compute_module"
    version = "1.0.0"
    exports = (
        ToggleDecision,
        RateScale,
        RefProbe,
        NeedsUnsupportedCall,
        FailingCompute,
        BadOutput,
        HiddenResult,
    )


class BudgetModule(Module):
    identity = "finance.budget_module"
    version = "1.0.0"
    exports = (Budget, OtherBudget)


_DEFINITIONS = (
    ToggleDecision,
    RateScale,
    RefProbe,
    NeedsUnsupportedCall,
    FailingCompute,
    BadOutput,
    HiddenValue,
    HiddenResult,
    PrivateCompute,
)


def _published() -> tuple[Snapshot, LinkedDeclarations]:
    linked = link(
        load(
            ModuleDeclarations(ComputeModule, _DEFINITIONS),
            ModuleDeclarations(BudgetModule, (Budget, OtherBudget)),
        )
    )
    return snapshot(linked), linked


def _bool_codec(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.BOOLEAN, lambda value: type(value) is bool, True, False)


def _int_codec(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def test_pure_function_succeeds_with_declared_permission_and_typed_values() -> None:
    published, linked = _published()
    bound = bind_function(published, _TOGGLE)
    contract = bind_function_contract(
        linked,
        bound,
        {"active": _bool_codec("active"), "threshold": _int_codec("threshold")},
        _bool_codec("result"),
    )
    result = call_function(
        published=published,
        bound=bound,
        linked=linked,
        principal=_ALLOWED,
        contract=contract,
        parameters={"active": True, "threshold": 2},
    )
    assert result.value is True
    assert result.provenance.definition == _TOGGLE
    assert result.provenance.revision == 1
    assert len(result.provenance.call_id) == 32


def test_function_invoke_permission_is_declared_separately_from_read_grants() -> None:
    assert ToggleDecision.permission == _PERMISSION
    assert "permission" not in ToggleDecision.params
    published, linked = _published()
    bound = bind_function(published, _TOGGLE)
    contract = bind_function_contract(
        linked,
        bound,
        {"active": _bool_codec("active"), "threshold": _int_codec("threshold")},
        _bool_codec("result"),
    )
    reader_only = Principal("analyst", "team-1", frozenset({"finance.read"}))
    with pytest.raises(FunctionCallDenied) as denied:
        call_function(
            published=published,
            bound=bound,
            linked=linked,
            principal=reader_only,
            contract=contract,
            parameters={"active": True, "threshold": 2},
        )
    assert str(denied.value) == "the function call was refused by the read gate."
    assert denied.value.__cause__ is None


def test_revoked_or_unavailable_authority_denies_before_the_handler() -> None:
    published, linked = _published()
    bound = bind_function(published, _TOGGLE)
    contract = bind_function_contract(
        linked,
        bound,
        {"active": _bool_codec("active"), "threshold": _int_codec("threshold")},
        _bool_codec("result"),
    )
    for permissions in (frozenset[str](), frozenset({"finance.compute:revoked"})):
        with pytest.raises(FunctionCallDenied):
            call_function(
                published=published,
                bound=bound,
                linked=linked,
                principal=Principal("analyst", "team-1", permissions),
                contract=contract,
                parameters={"active": True, "threshold": 2},
            )


@pytest.mark.parametrize(
    "parameters",
    [
        {"active": 1, "threshold": 2},
        {"active": True, "threshold": "2"},
        {"active": True},
        {"active": True, "threshold": 2, "extra": "x"},
        {"active": None, "threshold": 2},
    ],
)
def test_invalid_typed_input_is_rejected_without_running_the_handler(
    parameters: dict[str, object],
) -> None:
    published, linked = _published()
    bound = bind_function(published, _TOGGLE)
    contract = bind_function_contract(
        linked,
        bound,
        {"active": _bool_codec("active"), "threshold": _int_codec("threshold")},
        _bool_codec("result"),
    )
    with pytest.raises(FieldValueRejected) as rejected:
        call_function(
            published=published,
            bound=bound,
            linked=linked,
            principal=_ALLOWED,
            contract=contract,
            parameters=parameters,
        )
    assert str(rejected.value) == "a function input does not match its declared typed contract."
    assert rejected.value.__cause__ is None


def test_decimal_and_money_inputs_use_the_same_pinned_codec_contract() -> None:
    published, linked = _published()
    bound = bind_function(published, _RATE)
    decimal_spec = DecimalSpec(2, DecimalUnit.UNITLESS)
    money_spec = MoneySpec("USD", 2)
    rate_codec = FieldCodec(
        "rate", LogicalType.DECIMAL, decimal_spec.accepts, True, False, decimal_spec
    )
    result_codec = FieldCodec(
        "result", LogicalType.MONEY, money_spec.accepts, True, False, money_spec
    )
    contract = bind_function_contract(linked, bound, {"rate": rate_codec}, result_codec)
    result = call_function(
        published=published,
        bound=bound,
        linked=linked,
        principal=_ALLOWED,
        contract=contract,
        parameters={"rate": Decimal("12.50")},
    )
    assert result.value == MinorMoney("USD", 1250)
    for wrong in (Decimal("12.345"), Decimal("0.125"), Decimal("NaN"), "12.50"):
        with pytest.raises(FieldValueRejected):
            call_function(
                published=published,
                bound=bound,
                linked=linked,
                principal=_ALLOWED,
                contract=contract,
                parameters={"rate": wrong},
            )


def test_wrong_result_unit_and_misbehaving_handler_fail_closed() -> None:
    published, linked = _published()
    rate_bound = bind_function(published, _RATE)
    decimal_spec = DecimalSpec(2, DecimalUnit.UNITLESS)
    wrong_money = MoneySpec("EUR", 2)
    rate_codec = FieldCodec(
        "rate", LogicalType.DECIMAL, decimal_spec.accepts, True, False, decimal_spec
    )
    wrong_codec = FieldCodec(
        "result", LogicalType.MONEY, wrong_money.accepts, True, False, wrong_money
    )
    wrong_contract = bind_function_contract(linked, rate_bound, {"rate": rate_codec}, wrong_codec)
    with pytest.raises(FieldValueRejected) as rejected:
        call_function(
            published=published,
            bound=rate_bound,
            linked=linked,
            principal=_ALLOWED,
            contract=wrong_contract,
            parameters={"rate": Decimal("12.50")},
        )
    assert str(rejected.value) == "a function result does not match its declared typed contract."

    bad_key = DefinitionKey("finance.bad_output", "1.0.0")
    bad_bound = bind_function(published, bad_key)
    bad_contract = bind_function_contract(linked, bad_bound, {}, _bool_codec("result"))
    with pytest.raises(FieldValueRejected):
        call_function(
            published=published,
            bound=bad_bound,
            linked=linked,
            principal=_ALLOWED,
            contract=bad_contract,
            parameters={},
        )


def test_handler_error_is_redacted_without_a_cause_or_canary() -> None:
    published, linked = _published()
    key = DefinitionKey("finance.failing_compute", "1.0.0")
    bound = bind_function(published, key)
    contract = bind_function_contract(linked, bound, {}, _bool_codec("result"))
    with pytest.raises(FunctionCallDenied) as denied:
        call_function(
            published=published,
            bound=bound,
            linked=linked,
            principal=_ALLOWED,
            contract=contract,
            parameters={},
        )
    assert str(denied.value) == "the function handler failed; no result was produced."
    assert denied.value.__cause__ is None
    assert "SECRET_HANDLER_CANARY" not in str(denied.value)
    assert "SECRET_HANDLER_CANARY" not in repr(denied.value)


def test_private_definition_wrong_version_and_unsupported_dependency_fail_closed() -> None:
    published, _ = _published()
    with pytest.raises(NotAFunction):
        bind_function(published, DefinitionKey("finance.private_compute", "1.0.0"))
    with pytest.raises(FunctionUnavailable):
        bind_function(published, DefinitionKey("finance.hidden_result", "1.0.0"))
    with pytest.raises(Exception, match="no published definition"):
        bind_function(published, DefinitionKey("finance.toggle_decision", "2.0.0"))
    with pytest.raises(FunctionUnavailable):
        bind_function(published, DefinitionKey("finance.needs_call", "1.0.0"))
    with pytest.raises(NotAFunction):
        bind_function(published, _BUDGET)


def test_drifted_dependency_revision_is_not_silent_or_pinned_to_latest() -> None:
    published, linked = _published()
    entry = published.lookup(_REF.identity, _REF.version)
    drifted_entry = replace(
        entry,
        dependencies=tuple(replace(item, target_version="9.9.9") for item in entry.dependencies),
    )
    drifted = Snapshot(
        entries={**published.entries, _REF: drifted_entry}, versions=published.versions
    )
    original = bind_function(published, _REF)
    contract = bind_function_contract(
        linked, original, {"budget": FunctionRefSpec(_BUDGET)}, _bool_codec("result")
    )
    with pytest.raises(FunctionUnavailable):
        call_function(
            published=drifted,
            bound=original,
            linked=linked,
            principal=_ALLOWED,
            contract=contract,
            parameters={"budget": object()},
        )
    with pytest.raises(FunctionUnavailable):
        bind_function(drifted, _REF)


def test_issued_ref_of_the_exact_type_and_tenant_is_accepted() -> None:
    published, linked = _published()
    bound = bind_function(published, _REF)
    contract = bind_function_contract(
        linked,
        bound,
        {"budget": FunctionRefSpec(_BUDGET)},
        _bool_codec("result"),
    )
    row = QueryRow.issue(
        _BUDGET, "budget-1", 3, {"limit": 10}, provenance=issue_provenance("team-1", ("scope-a",))
    )
    result = call_function(
        published=published,
        bound=bound,
        linked=linked,
        principal=_ALLOWED,
        contract=contract,
        parameters={"budget": row.as_ref()},
    )
    assert result.value is True
    assert result.provenance.dependencies == (_BUDGET,)
    assert "team-1" not in repr(result.provenance)
    assert "budget-1" not in repr(result.provenance)


def test_forged_wrong_type_and_cross_tenant_refs_are_refused() -> None:
    published, linked = _published()
    bound = bind_function(published, _REF)
    contract = bind_function_contract(
        linked,
        bound,
        {"budget": FunctionRefSpec(_BUDGET)},
        _bool_codec("result"),
    )
    issued = QueryRow.issue(
        _BUDGET, "budget-1", 3, {}, provenance=issue_provenance("team-1", ("scope-a",))
    ).as_ref()
    forged = replace(issued, key="budget-2")
    wrong_type = QueryRow.issue(
        _OTHER, "budget-1", 3, {}, provenance=issue_provenance("team-1", ("scope-a",))
    ).as_ref()
    other_tenant = QueryRow.issue(
        _BUDGET, "budget-1", 3, {}, provenance=issue_provenance("team-2", ("scope-a",))
    ).as_ref()
    for bad in (forged, wrong_type, other_tenant, object()):
        with pytest.raises(FieldValueRejected) as rejected:
            call_function(
                published=published,
                bound=bound,
                linked=linked,
                principal=_ALLOWED,
                contract=contract,
                parameters={"budget": bad},
            )
        assert str(rejected.value) == (
            "a function ref argument is not an issued ref of the declared type."
        )


def test_contract_must_fit_the_pinned_declaration_and_its_dependencies() -> None:
    published, linked = _published()
    bound = bind_function(published, _TOGGLE)
    with pytest.raises(FunctionContractError):
        bind_function_contract(linked, bound, {"active": _bool_codec("active")}, _bool_codec("r"))
    with pytest.raises(FunctionContractError):
        bind_function_contract(
            linked,
            bound,
            {"active": _int_codec("active"), "threshold": _int_codec("threshold")},
            _bool_codec("result"),
        )
    with pytest.raises(FunctionContractError):
        bind_function_contract(
            linked,
            bind_function(published, _REF),
            {"budget": FunctionRefSpec(_OTHER)},
            _bool_codec("result"),
        )
    with pytest.raises(FunctionContractError):
        bind_function_contract(
            linked,
            bind_function(published, _REF),
            {"budget": _bool_codec("budget")},
            _bool_codec("result"),
        )


def test_context_is_a_narrow_read_only_surface() -> None:
    context = FunctionContext(_ALLOWED, (_BUDGET,))
    assert context.dependencies == (_BUDGET,)
    for forbidden in (
        "uow",
        "call",
        "provider",
        "writes",
        "require",
        "grants",
        "adapter",
        "connection",
        "ledger",
        "enqueue_effect",
        "approve",
    ):
        assert not hasattr(context, forbidden)
    for read in ("query", "resolve", "traverse"):
        assert callable(getattr(context, read))
    with pytest.raises(FunctionReadRejected):
        context.query(Budget, order=OrderBy("limit"))
    assert not any(
        name in call_function.__code__.co_varnames
        for name in ("provider", "request_key", "ledger", "action")
    )
    assert not issubclass(ToggleDecision, Action)


def test_result_provenance_never_carries_values_or_handler_output() -> None:
    published, linked = _published()
    bound = bind_function(published, _RATE)
    decimal_spec = DecimalSpec(2, DecimalUnit.UNITLESS)
    money_spec = MoneySpec("USD", 2)
    rate_codec = FieldCodec(
        "rate", LogicalType.DECIMAL, decimal_spec.accepts, True, False, decimal_spec
    )
    result_codec = FieldCodec(
        "result", LogicalType.MONEY, money_spec.accepts, True, False, money_spec
    )
    contract = bind_function_contract(linked, bound, {"rate": rate_codec}, result_codec)
    result = call_function(
        published=published,
        bound=bound,
        linked=linked,
        principal=Principal("analyst", "team-2", frozenset({_PERMISSION})),
        contract=contract,
        parameters={"rate": Decimal("3.25")},
    )
    rendered = repr(result.provenance)
    assert "USD" not in rendered
    assert "325" not in rendered
    assert "team-2" not in rendered
    assert isinstance(result.provenance.call_id, str)


def test_sqlite_query_issued_ref_is_accepted_by_the_function_gate(tmp_path: Path) -> None:
    database = build_canonical_database(tmp_path / "function-call.sqlite3")
    provider = canonical_provider(database)
    principal = Principal("alice", TENANT_A, frozenset({READ_BUDGET, _PERMISSION}))
    grant = ReadGrant(
        principal.identity, BUDGET_KEY, principal.tenant, (SCOPE_TEAM_1,), READ_BUDGET
    )
    page = query(
        provider=provider,
        principal=principal,
        grant=grant,
        from_=BUDGET_KEY,
        target=Budget,
        order=OrderBy("id"),
    )
    ref = page.rows[0].as_ref()
    published, linked = _published()
    bound = bind_function(published, _REF)
    contract = bind_function_contract(
        linked, bound, {"budget": FunctionRefSpec(_BUDGET)}, _bool_codec("result")
    )
    result = call_function(
        published=published,
        bound=bound,
        linked=linked,
        principal=principal,
        contract=contract,
        parameters={"budget": ref},
    )
    assert result.value is True
    revoked = Principal("alice", TENANT_A, frozenset({READ_BUDGET}))
    with pytest.raises(FunctionCallDenied):
        call_function(
            published=published,
            bound=bound,
            linked=linked,
            principal=revoked,
            contract=contract,
            parameters={"budget": ref},
        )
