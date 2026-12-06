from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import cast

import pytest

from codology.declarations import (
    Action,
    Composition,
    DeclarationError,
    Field,
    Function,
    Interface,
    Link,
    Module,
    ObjectRef,
    ObjectType,
)
from codology.model.linking import NotExported, UnresolvedReference, WrongKind, link
from codology.model.loading import LoadError, ModuleDeclarations, load
from codology.model.snapshot import Dependency, SnapshotEntry
from codology.model.validation import validate_modules

STATUS = Field(str, required=True, nullable=False)
SUBMITTED_AT = Field(datetime, required=True, nullable=False, unit="utc")


class Reviewable(Interface):
    identity = "workflow.reviewable"
    version = "1.0.0"
    status = STATUS
    submitted_at = SUBMITTED_AT


class Workflow(Module):
    identity = "workflow"
    version = "1.0.0"
    exports = (Reviewable,)


def _conformer(identity: str, class_name: str, key_type: str) -> type[ObjectType]:
    namespace: dict[str, object] = {
        "identity": identity,
        "version": "1.0.0",
        "keyType": key_type,
        "implements": ("workflow.reviewable@1.0.0",),
        "status": STATUS,
        "submitted_at": SUBMITTED_AT,
    }
    return cast(type[ObjectType], type(class_name, (ObjectType,), namespace))


PurchaseOrder = _conformer("procurement.purchase_order", "PurchaseOrder", "PO")
ExpenseRequest = _conformer("finance.expense_request", "ExpenseRequest", "EX")


class Procurement(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (PurchaseOrder,)


class Finance(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (ExpenseRequest,)


class ApprovalInbox(Composition):
    identity = "approval.inbox"
    version = "1.0.0"
    contract = Reviewable
    members = (PurchaseOrder, ExpenseRequest)


class Approvals(Module):
    identity = "approvals"
    version = "1.0.0"
    exports = (ApprovalInbox,)


class HiddenInbox(Composition):
    identity = "approval.inbox"
    version = "1.0.0"
    contract = Reviewable
    members = (PurchaseOrder, ExpenseRequest)


class HiddenApprovals(Module):
    identity = "hidden_approvals"
    version = "1.0.0"
    exports = ()


def _reader(
    dependency: object,
    *,
    identity: str = "consumer.inbox",
    calls: list[int] | None = None,
) -> type[Function]:
    def handler(self: object, ctx: object) -> None:
        if calls is not None:
            calls.append(1)

    namespace: dict[str, object] = {
        "identity": identity,
        "version": "1.0.0",
        "result": str,
        "permission": "inbox.read",
        "dependency": dependency,
        "handler": handler,
    }
    return cast(type[Function], type("PendingReviewInbox", (Function,), namespace))


def _consumer(reader: type[Function]) -> type[Module]:
    namespace: dict[str, object] = {
        "identity": "consumer",
        "version": "1.0.0",
        "exports": (reader,),
    }
    return cast(type[Module], type("Consumer", (Module,), namespace))


def _groups(
    reader: type[Function],
    *,
    composition: type[Composition] = ApprovalInbox,
    owner: type[Module] = Approvals,
) -> tuple[ModuleDeclarations, ...]:
    return (
        ModuleDeclarations(Workflow, (Reviewable,)),
        ModuleDeclarations(Procurement, (PurchaseOrder,)),
        ModuleDeclarations(Finance, (ExpenseRequest,)),
        ModuleDeclarations(owner, (composition,)),
        ModuleDeclarations(_consumer(reader), (reader,)),
    )


def _only_dependency_edge(entry: SnapshotEntry) -> Dependency:
    dependencies = entry.dependencies
    assert len(dependencies) == 1
    return dependencies[0]


def _refuse_with_diagnostic(reader: type[Function], code: str) -> None:
    result = validate_modules(*_groups(reader))
    assert not result.ok
    assert result.snapshot is None
    assert any(item.phase.value == "link" and item.code == code for item in result.diagnostics)


def test_function_pins_exported_composition_as_one_snapshot_read_edge() -> None:
    reader = _reader(ApprovalInbox)

    result = validate_modules(*_groups(reader))
    assert result.ok
    published = result.require_snapshot()
    entry = published.lookup("consumer.inbox", "1.0.0")
    assert entry.kind == "Function"
    edge = _only_dependency_edge(entry)
    assert (
        edge.field,
        edge.target_identity,
        edge.target_version,
        edge.target_owner,
        edge.target_kind,
    ) == ("dependency", "approval.inbox", "1.0.0", "approvals", "Composition")
    assert reader.reads == ()
    assert "writes" not in vars(reader)
    membership = published.lookup("approval.inbox", "1.0.0").composition
    assert membership is not None
    assert {key.identity for key in membership.members} == {
        "procurement.purchase_order",
        "finance.expense_request",
    }


def test_string_dependency_pins_the_exact_composition_version() -> None:
    reader = _reader("approval.inbox@1.0.0")

    published = validate_modules(*_groups(reader)).require_snapshot()
    edge = _only_dependency_edge(published.lookup("consumer.inbox", "1.0.0"))
    assert (edge.target_identity, edge.target_version) == ("approval.inbox", "1.0.0")


def test_wrong_dependency_version_refuses_before_snapshot() -> None:
    reader = _reader("approval.inbox@2.0.0")

    with pytest.raises(UnresolvedReference, match="version"):
        link(load(*_groups(reader)))
    _refuse_with_diagnostic(reader, "unresolved_reference")


@pytest.mark.parametrize(
    ("dependency", "match"),
    (
        (PurchaseOrder, "expected Composition"),
        ("workflow.reviewable@1.0.0", "expected Composition"),
        (Reviewable, "expected Composition"),
    ),
)
def test_wrong_dependency_kind_refuses_before_snapshot(dependency: object, match: str) -> None:
    reader = _reader(dependency)

    with pytest.raises(WrongKind, match=match):
        link(load(*_groups(reader)))
    _refuse_with_diagnostic(reader, "wrong_kind")


def test_undeclared_dependency_refuses_before_snapshot() -> None:
    reader = _reader("approval.missing@1.0.0")

    with pytest.raises(UnresolvedReference, match="does not resolve"):
        link(load(*_groups(reader)))
    _refuse_with_diagnostic(reader, "unresolved_reference")


def test_unexported_dependency_refuses_before_snapshot() -> None:
    reader = _reader(HiddenInbox)
    groups = _groups(reader, composition=HiddenInbox, owner=HiddenApprovals)

    with pytest.raises(NotExported, match="not exported"):
        link(load(*groups))
    result = validate_modules(*groups)
    assert not result.ok
    assert result.snapshot is None
    assert any(item.code == "not_exported" for item in result.diagnostics)


@pytest.mark.parametrize(
    "dependency",
    (None, (), (ApprovalInbox,), "approval.inbox", 42),
)
def test_dependency_must_be_one_pinned_reference(dependency: object) -> None:
    with pytest.raises(DeclarationError, match="dependency"):
        _reader(dependency)


def test_only_a_function_may_declare_a_dependency() -> None:
    class BadAction(Action):
        identity = "consumer.bad_action"
        version = "1.0.0"
        permission = "inbox.read"
        dependency = ApprovalInbox

        def handler(self: object, ctx: object) -> None:
            raise AssertionError("declaration creation must never execute a handler")

    with pytest.raises(LoadError, match="only a function"):
        load(ModuleDeclarations(Workflow, (BadAction,)))


@pytest.mark.parametrize(
    "make_target",
    (
        lambda: Link[ApprovalInbox, "one", "navigable", "optional"],
        lambda: Link[Reviewable, "one", "navigable", "optional"],
        lambda: ObjectRef[ApprovalInbox],
        lambda: ObjectRef[Reviewable],
    ),
)
def test_interface_and_composition_are_not_link_or_ref_targets(
    make_target: Callable[[], object],
) -> None:
    with pytest.raises(DeclarationError, match="ObjectType"):
        make_target()


def test_behavior_access_scope_cannot_name_contract_declarations() -> None:
    with pytest.raises(DeclarationError, match="ObjectType"):

        class BadAction(Action):
            identity = "consumer.bad_reads"
            version = "1.0.0"
            reads = cast(tuple[type[ObjectType] | str, ...], (ApprovalInbox,))
            writes = ()
            permission = "inbox.read"

            def handler(self: object, ctx: object) -> None:
                raise AssertionError("declaration creation must never execute a handler")

        _ = BadAction

    with pytest.raises(DeclarationError, match="ObjectType"):

        class BadFunction(Function):
            identity = "consumer.bad_reads_function"
            version = "1.0.0"
            result = str
            reads = cast(tuple[type[ObjectType] | str, ...], (Reviewable,))
            permission = "inbox.read"

            def handler(self: object, ctx: object) -> None:
                raise AssertionError("declaration creation must never execute a handler")

        _ = BadFunction


class InboxParameterReader(Function):
    identity = "consumer.inbox_parameter"
    version = "1.0.0"
    result = str
    permission = "inbox.read"
    inbox: ApprovalInbox

    def handler(self: object, ctx: object, inbox: ApprovalInbox) -> None:
        raise AssertionError("link must never execute a handler")


class InterfaceParameterReader(Function):
    identity = "consumer.interface_parameter"
    version = "1.0.0"
    result = str
    permission = "inbox.read"
    shape: Reviewable

    def handler(self: object, ctx: object, shape: Reviewable) -> None:
        raise AssertionError("link must never execute a handler")


@pytest.mark.parametrize(
    "reader",
    (InboxParameterReader, InterfaceParameterReader),
)
def test_handler_parameters_cannot_name_contract_declarations(reader: type[Function]) -> None:
    with pytest.raises(WrongKind, match="not handler parameter targets"):
        link(load(*_groups(reader)))
    _refuse_with_diagnostic(reader, "wrong_kind")


def test_failed_and_successful_links_never_run_the_function_handler() -> None:
    refused_calls: list[int] = []
    refused = _reader("approval.inbox@2.0.0", calls=refused_calls)
    assert not validate_modules(*_groups(refused)).ok
    assert refused_calls == []

    accepted_calls: list[int] = []
    accepted = _reader(ApprovalInbox, calls=accepted_calls)
    assert validate_modules(*_groups(accepted)).ok
    assert accepted_calls == []
