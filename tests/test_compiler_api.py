"""Behavioral tests for the author-facing model check and IR export API."""

from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest

import codology.author.compiler_api as compiler_api
from codology.author.compiler_api import CompilerExportError, check, export
from codology.declarations import Function, Link, Module, ObjectType
from codology.model.ir import IrNotExported
from codology.model.linking import LinkedDeclarations, link
from codology.model.loading import LoadedDeclarations, ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey
from examples.replenishment import model as replenishment

_PRODUCT_KEY = DefinitionKey("replenishment.product", "1.0.0")


def _broken_reference_modules() -> tuple[ModuleDeclarations, ...]:
    class BrokenProduct(ObjectType):
        identity = "broken.product"
        version = "1.0.0"
        warehouse = Link["missing.warehouse", "one", "navigable", "required"]

    class BrokenCatalog(Module):
        identity = "broken.catalog"
        version = "1.0.0"
        exports = (BrokenProduct,)

    return (ModuleDeclarations(BrokenCatalog, (BrokenProduct,)),)


def test_check_accepts_valid_replenishment_modules() -> None:
    report = check((replenishment.REPLENISHMENT_GROUP,))

    assert report.ok is True
    assert report.diagnostics == ()


def test_check_reports_unresolved_reference_without_losing_message() -> None:
    report = check(_broken_reference_modules())

    assert report.ok is False
    assert len(report.diagnostics) == 1
    diagnostic = report.diagnostics[0]
    assert diagnostic.group == "unresolved-reference"
    assert "missing.warehouse" in diagnostic.message
    assert diagnostic.location == "links.warehouse"


def test_check_does_not_execute_behavior_handlers() -> None:
    class ExplodingFunction(Function):
        identity = "static.exploding_function"
        version = "1.0.0"
        permission = "static.exploding_function.invoke"
        value: int
        result = int

        def handler(self, ctx: object, value: int) -> int:
            raise AssertionError("static validation must not execute handlers")

    class StaticCatalog(Module):
        identity = "static.catalog"
        version = "1.0.0"
        exports = (ExplodingFunction,)

    report = check((ModuleDeclarations(StaticCatalog, (ExplodingFunction,)),))

    assert report.ok is True
    assert report.diagnostics == ()


def test_check_reports_duplicate_identity() -> None:
    class FirstObject(ObjectType):
        identity = "duplicate.object"
        version = "1.0.0"

    class SecondObject(ObjectType):
        identity = "duplicate.object"
        version = "1.0.0"

    class DuplicateCatalog(Module):
        identity = "duplicate.catalog"
        version = "1.0.0"

    report = check((ModuleDeclarations(DuplicateCatalog, (FirstObject, SecondObject)),))

    assert report.ok is False
    assert report.diagnostics[0].group == "duplicate-identity"
    assert "duplicate.object" in report.diagnostics[0].message


def test_export_returns_pinned_canonical_replenishment_bytes() -> None:
    # Matches the canonical replenishment digest pinned in tests/test_ir_canonical.py.
    pinned_sha256 = "171c67af7b3b1aa885d37201836c7b55b4e02c9a5c163fe629a7ba281980525d"

    actual = export((replenishment.REPLENISHMENT_GROUP,), (_PRODUCT_KEY,))

    assert isinstance(actual, bytes)
    assert hashlib.sha256(actual).hexdigest() == pinned_sha256


def test_export_wraps_model_and_ir_errors_without_partial_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken_modules = _broken_reference_modules()
    with pytest.raises(CompilerExportError) as broken_error:
        export(broken_modules, (_PRODUCT_KEY,))

    assert broken_error.value.diagnostics
    assert broken_error.value.diagnostics[0].group == "unresolved-reference"
    assert "missing.warehouse" in broken_error.value.diagnostics[0].message

    class HiddenWarehouse(ObjectType):
        identity = "hidden.warehouse"
        version = "1.0.0"
        name: str

    class HiddenExporter(Module):
        identity = "hidden.catalog"
        version = "1.0.0"
        exports = (HiddenWarehouse,)

    class HiddenNoExport(Module):
        identity = "hidden.catalog"
        version = "1.0.0"
        exports = ()

    class MainProduct(ObjectType):
        identity = "main.product"
        version = "1.0.0"
        warehouse = Link["hidden.warehouse", "one", "navigable", "required"]

    class MainCatalog(Module):
        identity = "main.catalog"
        version = "1.0.0"
        exports = (MainProduct,)

    hidden_modules = (
        ModuleDeclarations(MainCatalog, (MainProduct,)),
        ModuleDeclarations(HiddenNoExport, (HiddenWarehouse,)),
    )
    with pytest.raises(CompilerExportError) as not_exported_error:
        export(hidden_modules, (DefinitionKey("main.product", "1.0.0"),))

    assert not_exported_error.value.diagnostics
    assert not_exported_error.value.diagnostics[0].group == "not-exported"

    modules = (
        ModuleDeclarations(MainCatalog, (MainProduct,)),
        ModuleDeclarations(HiddenExporter, (HiddenWarehouse,)),
    )
    loaded = load(*modules)
    linked = link(loaded)
    hidden_module = replace(loaded.modules["hidden.catalog"], declaration=HiddenNoExport)
    hidden_source = replace(loaded, modules={**loaded.modules, "hidden.catalog": hidden_module})
    hidden_linked = replace(linked, source=hidden_source)

    # Link rejects the boundary first; this fixture exercises the IR error wrapper itself.
    def hidden_link(_loaded: LoadedDeclarations) -> LinkedDeclarations:
        return hidden_linked

    monkeypatch.setattr(compiler_api, "link", hidden_link)

    with pytest.raises(CompilerExportError) as hidden_error:
        export(modules, (DefinitionKey("main.product", "1.0.0"),))

    assert hidden_error.value.diagnostics
    assert hidden_error.value.diagnostics[0].group == "ir-not-exported"
    assert isinstance(hidden_error.value.__cause__, IrNotExported)
