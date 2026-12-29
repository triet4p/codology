"""Behavioral tests for the author-facing model check and IR export API."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import hashlib
import traceback
from collections.abc import Iterable
from dataclasses import replace
from typing import cast

import pytest

import codology.author.compiler_api as compiler_api
import codology.model.linking as linking
from codology.author.compiler_api import CompilerExportError, check, export
from codology.declarations import Function, Link, Module, ObjectType
from codology.model.linking import LinkedDeclarations, LinkError, link
from codology.model.loading import LoadedDeclarations, ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey
from codology.model.structural_ir_export import project_structural_ir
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
    # Contract intentionally updated: compiler diagnostics carry value-free tokens
    # instead of forwarding caller identity/field text from internal link errors.
    report = check(_broken_reference_modules())

    assert report.ok is False
    assert len(report.diagnostics) == 1
    diagnostic = report.diagnostics[0]
    assert diagnostic.group == "unresolved-reference"
    assert diagnostic.message == "model rejected by unresolved-reference (UnresolvedReference)."
    assert diagnostic.location is None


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
    assert (
        report.diagnostics[0].message == "model rejected by duplicate-identity (DuplicateIdentity)."
    )
    assert report.diagnostics[0].location is None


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
    assert broken_error.value.diagnostics[0].message == (
        "model rejected by unresolved-reference (UnresolvedReference)."
    )
    assert "missing.warehouse" not in broken_error.value.diagnostics[0].message
    assert broken_error.value.__cause__ is None
    assert broken_error.value.__context__ is None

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
    assert hidden_error.value.__cause__ is None
    assert hidden_error.value.__context__ is None


@pytest.mark.parametrize("entry_name", ["export_structural_ir", "export_behavior_ir"])
def test_export_reader_rejection_traceback_is_value_free(
    monkeypatch: pytest.MonkeyPatch,
    entry_name: str,
) -> None:
    secret_prior = "SECRET_COMPILER_PRIOR_4C8D"
    secret_actual = "SECRET_COMPILER_ACTUAL_9E2F"

    def reject_projection(
        linked: LinkedDeclarations, roots: Iterable[DefinitionKey]
    ) -> dict[str, object]:
        document = dict(project_structural_ir(linked, roots))
        modules = cast("list[dict[str, object]]", document["modules"])
        modules[0]["version"] = secret_prior
        modules.append({**modules[0], "version": secret_actual})
        return document

    monkeypatch.setattr(compiler_api, "project_structural_ir", reject_projection)
    monkeypatch.setattr(compiler_api, "project_behavior_ir", reject_projection)

    with pytest.raises(CompilerExportError) as raised:
        getattr(compiler_api, entry_name)((replenishment.REPLENISHMENT_GROUP,), (_PRODUCT_KEY,))

    error = raised.value
    diagnostic = error.diagnostics[0]
    assert diagnostic.group == "ir-unsupported-fact"
    assert diagnostic.location == "/modules/1/identity"
    assert diagnostic.message == "model rejected by ir-unsupported-fact (IrUnsupportedFact)."
    assert error.__cause__ is None
    assert error.__context__ is None
    formatted = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    assert secret_prior not in formatted
    assert secret_actual not in formatted
    assert "SECRET_" not in formatted
    assert secret_prior not in str(error)
    assert secret_actual not in str(error)
    seen: set[int] = set()
    stack: list[BaseException] = [error]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        text = f"{current!r} {vars(current)!r}"
        assert secret_prior not in text
        assert secret_actual not in text
        assert "SECRET_" not in text
        if current.__cause__ is not None:
            stack.append(current.__cause__)
        if current.__context__ is not None:
            stack.append(current.__context__)


def _assert_secret_absent(error: BaseException, secret: str) -> None:
    formatted = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    assert error.__cause__ is None
    assert error.__context__ is None
    assert secret not in formatted
    assert "SECRET_" not in formatted
    seen: set[int] = set()
    stack: list[BaseException] = [error]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        text = f"{current!r} {vars(current)!r}"
        assert secret not in text
        assert "SECRET_" not in text
        if current.__cause__ is not None:
            stack.append(current.__cause__)
        if current.__context__ is not None:
            stack.append(current.__context__)


def test_export_unresolved_secret_link_is_value_free() -> None:
    secret = "SECRET_MISSING_IDENTITY_891"
    broken_product = type(
        "BrokenProduct",
        (ObjectType,),
        {
            "identity": "broken.product",
            "version": "1.0.0",
            "warehouse": Link[secret, "one", "navigable", "required"],
        },
    )
    broken_catalog = type(
        "BrokenCatalog",
        (Module,),
        {
            "identity": "broken.catalog",
            "version": "1.0.0",
            "exports": (broken_product,),
        },
    )
    modules = (ModuleDeclarations(broken_catalog, (broken_product,)),)

    with pytest.raises(CompilerExportError) as raised:
        export(modules, (DefinitionKey("broken.product", "1.0.0"),))

    error = raised.value
    assert error.diagnostics[0].group == "unresolved-reference"
    assert error.diagnostics[0].location is None
    assert secret not in str(error)
    assert secret not in repr(error.diagnostics)
    _assert_secret_absent(error, secret)


_LINK_ERROR_TYPES: list[type[LinkError]] = sorted(
    (
        value
        for value in vars(linking).values()
        if isinstance(value, type) and issubclass(value, LinkError)
    ),
    key=lambda cls: cls.__name__,
)


@pytest.mark.parametrize("error_type", _LINK_ERROR_TYPES, ids=lambda cls: cls.__name__)
def test_export_all_link_error_kinds_never_forward_caller_values(
    monkeypatch: pytest.MonkeyPatch,
    error_type: type[LinkError],
) -> None:
    secret = "SECRET_LINK_8D4C"
    modules = _broken_reference_modules()

    def reject_link(_loaded: LoadedDeclarations) -> LinkedDeclarations:
        raise error_type(
            f"reference {secret!r} does not resolve",
            module=secret,
            identity=secret,
            field=f"links.{secret}",
        )

    monkeypatch.setattr(compiler_api, "link", reject_link)
    with pytest.raises(CompilerExportError) as raised:
        export(modules, (_PRODUCT_KEY,))

    error = raised.value
    assert error.diagnostics[0].group == compiler_api._GROUPS[error_type]
    assert error.diagnostics[0].location is None
    assert secret not in str(error)
    assert secret not in repr(error.diagnostics)
    _assert_secret_absent(error, secret)
