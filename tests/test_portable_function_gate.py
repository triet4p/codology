"""Behavior tests for the portable Function call gate and its import boundary."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from codology import (
    DefinitionKey,
    FunctionCallDenied,
    FunctionContext,
    FunctionContractError,
    LinkedDeclarations,
    LogicalType,
    ModuleDeclarations,
    Principal,
    Snapshot,
    bind_function,
    bind_function_contract,
    call_function,
    link,
    load,
    snapshot,
)
from codology.adapters.value_codec import FieldCodec
from codology.declarations import Function, Module
from codology.read.schema import FieldValueRejected

_REMAINING = DefinitionKey("portable_probe.remaining", "1.0.0")
_SET_PROBE = DefinitionKey("portable_probe.set_probe", "1.0.0")
_PERMISSION = "portable_probe.remaining.invoke"
_RUNS: list[str] = []


class Remaining(Function):
    identity = "portable_probe.remaining"
    version = "1.0.0"
    permission = _PERMISSION
    needed: int
    available: int
    result = int

    def handler(self, ctx: FunctionContext, needed: int, available: int) -> int:
        assert isinstance(ctx, FunctionContext)
        _RUNS.append("remaining")
        return max(0, needed - available)


class SetProbe(Function):
    identity = "portable_probe.set_probe"
    version = "1.0.0"
    permission = _PERMISSION
    result = bool

    def handler(self, ctx: FunctionContext) -> bool:
        _RUNS.append("set_probe")
        ctx.read_set(object())
        return True


class ProbeModule(Module):
    identity = "portable_probe.catalog"
    version = "1.0.0"
    exports = (Remaining, SetProbe)


def _int_codec(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.INTEGER, lambda value: type(value) is int, True, False)


def _bool_codec(name: str) -> FieldCodec:
    return FieldCodec(name, LogicalType.BOOLEAN, lambda value: type(value) is bool, True, False)


def _published() -> tuple[Snapshot, LinkedDeclarations]:
    linked = link(load(ModuleDeclarations(ProbeModule, (Remaining, SetProbe))))
    return snapshot(linked), linked


def _principal(*permissions: str) -> Principal:
    return Principal("local-probe", "local-tenant", frozenset(permissions))


def test_function_invokes_through_portable_gate_with_local_permission() -> None:
    published, linked = _published()
    bound = bind_function(published, _REMAINING)
    contract = bind_function_contract(
        linked,
        bound,
        {"needed": _int_codec("needed"), "available": _int_codec("available")},
        _int_codec("result"),
    )
    runs_before = len(_RUNS)

    shortage = call_function(
        published=published,
        bound=bound,
        linked=linked,
        principal=_principal(_PERMISSION),
        contract=contract,
        parameters={"needed": 10, "available": 3},
    )
    covered = call_function(
        published=published,
        bound=bound,
        linked=linked,
        principal=_principal(_PERMISSION),
        contract=contract,
        parameters={"needed": 3, "available": 10},
    )

    assert shortage.value == 7
    assert covered.value == 0
    assert shortage.provenance.definition == _REMAINING
    assert len(_RUNS) == runs_before + 2


def test_missing_permission_refuses_before_handler_runs() -> None:
    published, linked = _published()
    bound = bind_function(published, _REMAINING)
    contract = bind_function_contract(
        linked,
        bound,
        {"needed": _int_codec("needed"), "available": _int_codec("available")},
        _int_codec("result"),
    )
    runs_before = len(_RUNS)

    with pytest.raises(FunctionCallDenied):
        call_function(
            published=published,
            bound=bound,
            linked=linked,
            principal=_principal("portable_probe.other.invoke"),
            contract=contract,
            parameters={"needed": 10, "available": 3},
        )

    assert len(_RUNS) == runs_before


def test_mistyped_argument_is_refused_by_the_codec_contract() -> None:
    published, linked = _published()
    bound = bind_function(published, _REMAINING)
    contract = bind_function_contract(
        linked,
        bound,
        {"needed": _int_codec("needed"), "available": _int_codec("available")},
        _int_codec("result"),
    )

    with pytest.raises(FieldValueRejected):
        call_function(
            published=published,
            bound=bound,
            linked=linked,
            principal=_principal(_PERMISSION),
            contract=contract,
            parameters={"needed": 10, "available": "3"},
        )


def test_contract_codec_mismatch_is_refused_at_bind_time() -> None:
    published, linked = _published()
    bound = bind_function(published, _REMAINING)

    with pytest.raises(FunctionContractError):
        bind_function_contract(
            linked,
            bound,
            {"needed": _int_codec("needed"), "available": _int_codec("available")},
            _bool_codec("result"),
        )


def test_whole_set_read_is_refused_by_the_portable_gate() -> None:
    published, linked = _published()
    bound = bind_function(published, _SET_PROBE)
    contract = bind_function_contract(linked, bound, {}, _bool_codec("result"))

    with pytest.raises(FunctionCallDenied):
        call_function(
            published=published,
            bound=bound,
            linked=linked,
            principal=_principal(_PERMISSION),
            contract=contract,
            parameters={},
        )


def test_portable_gate_import_pulls_no_host_or_password_hasher() -> None:
    code = (
        "import sys\n"
        "import codology\n"
        "import codology.actions.function_call\n"
        "leaked = [name for name in sys.modules "
        "if name == 'argon2' or name.startswith('codology.host') "
        "or name.startswith('codology.adapters.sqlite') "
        "or name.startswith('codology.adapters.postgres')]\n"
        "assert not leaked, leaked\n"
        "assert codology.FunctionContext is not None\n"
        "print('portable-import-ok')\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "portable-import-ok" in completed.stdout
