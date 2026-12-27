"""Linked declarations for the behavior IR Function exporter tests."""

from __future__ import annotations

from typing import Literal

from codology.declarations import (
    Composition,
    Declaration,
    Function,
    Interface,
    Module,
    ObjectRef,
    ObjectType,
    Value,
)
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey


def build_function_model(
    *,
    alternate_read: bool = False,
    include_helper_call: bool = False,
    duplicate_read: bool = False,
    duplicate_call: bool = False,
    permission: str = "behavior.read_stock",
) -> tuple[tuple[ModuleDeclarations, ...], tuple[DefinitionKey, ...]]:
    class StockSource(Interface):
        identity = "behavior.stock_source"
        version = "1.0.0"
        name: str

    class PrimarySource(ObjectType):
        identity = "behavior.primary_source"
        version = "1.0.0"
        implements = (StockSource,)
        name: str

    class BackupSource(ObjectType):
        identity = "behavior.backup_source"
        version = "1.0.0"
        implements = (StockSource,)
        name: str

    class StockSources(Composition):
        identity = "behavior.stock_sources"
        version = "1.0.0"
        contract = StockSource
        members = (PrimarySource, BackupSource)

    class StockRequest(Value):
        identity = "behavior.stock_request"
        version = "1.0.0"
        quantity: int
        reason: str

    read_source = BackupSource if alternate_read else PrimarySource
    read_edges = (read_source, read_source) if duplicate_read else (read_source,)
    if duplicate_call:
        call_edges = ("behavior.read_helper", "behavior.read_helper")
    elif include_helper_call:
        call_edges = ("behavior.read_helper",)
    else:
        call_edges = ()
    permission_label = permission

    class AvailableStock(Function):
        identity = "behavior.available_stock"
        version = "1.0.0"
        source: ObjectRef[PrimarySource]
        request: StockRequest
        result = int
        reads = read_edges
        calls = call_edges
        permission = permission_label
        dependency = StockSources

        def handler(self, ctx: object, source: PrimarySource, request: StockRequest) -> int:
            raise AssertionError("Function handler must not execute during export.")

    class Inventory(Module):
        identity = "behavior.inventory"
        version = "1.0.0"
        exports = (
            StockSource,
            PrimarySource,
            BackupSource,
            StockSources,
            StockRequest,
            AvailableStock,
        )

    group = ModuleDeclarations(
        Inventory,
        (StockSource, PrimarySource, BackupSource, StockSources, StockRequest, AvailableStock),
    )

    class ReadHelper(Function):
        identity = "behavior.read_helper"
        version = "1.0.0"
        result = int
        permission = "behavior.read_helper"
        calls = ()

        def handler(self, ctx: object) -> int:
            raise AssertionError("Function handler must not execute during export.")

    class ReadHelpers(Module):
        identity = "behavior.read_helpers"
        version = "1.0.0"
        exports = (ReadHelper,)

    helper_group = ModuleDeclarations(ReadHelpers, (ReadHelper,))
    groups = (group, helper_group) if include_helper_call or duplicate_call else (group,)
    return groups, (DefinitionKey("behavior.primary_source", "1.0.0"),)


def build_invalid_dependency_model(
    target_kind: Literal["wrong_kind", "not_exported"],
) -> tuple[tuple[ModuleDeclarations, ...], tuple[DefinitionKey, ...]]:
    class LocalSource(ObjectType):
        identity = "behavior.local_source"
        version = "1.0.0"
        name: str

    extra_definitions: tuple[type[Declaration], ...] = ()
    foreign_group: ModuleDeclarations | None = None
    if target_kind == "wrong_kind":

        class WrongDependency(ObjectType):
            identity = "behavior.wrong_dependency"
            version = "1.0.0"
            name: str

        dependency_target: type[Declaration] = WrongDependency
        extra_definitions = (WrongDependency,)
    else:

        class ForeignContract(Interface):
            identity = "behavior.foreign_contract"
            version = "1.0.0"
            name: str

        class ForeignSource(ObjectType):
            identity = "behavior.foreign_source"
            version = "1.0.0"
            implements = (ForeignContract,)
            name: str

        class HiddenDependency(Composition):
            identity = "behavior.hidden_dependency"
            version = "1.0.0"
            contract = ForeignContract
            members = (ForeignSource,)

        class ForeignModule(Module):
            identity = "behavior.foreign"
            version = "1.0.0"
            exports = (ForeignContract, ForeignSource)

        dependency_target = HiddenDependency
        foreign_group = ModuleDeclarations(
            ForeignModule,
            (ForeignContract, ForeignSource, HiddenDependency),
        )

    class Reader(Function):
        identity = "behavior.reader"
        version = "1.0.0"
        result = int
        reads = (LocalSource,)
        permission = "behavior.read"
        dependency = dependency_target

        def handler(self, ctx: object) -> int:
            raise AssertionError("Function handler must not execute during export.")

    local_definitions: tuple[type[Declaration], ...] = (LocalSource, Reader, *extra_definitions)

    class LocalModule(Module):
        identity = "behavior.local"
        version = "1.0.0"
        exports = local_definitions

    local_group = ModuleDeclarations(LocalModule, local_definitions)
    groups = (local_group,) if foreign_group is None else (local_group, foreign_group)
    return groups, (DefinitionKey("behavior.local_source", "1.0.0"),)
