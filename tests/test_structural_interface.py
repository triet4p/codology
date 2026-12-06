from __future__ import annotations

from datetime import datetime
from typing import cast

import pytest

from codology.declarations import (
    DeclarationError,
    DeclarationMeta,
    Field,
    Interface,
    Link,
    Module,
    ObjectRef,
    ObjectType,
)
from codology.model.linking import (
    InterfaceMismatch,
    LinkedDeclarations,
    NotExported,
    ResolvedReference,
    UnresolvedReference,
    WrongKind,
    link,
)
from codology.model.loading import LoadError, ModuleDeclarations, load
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


class PurchaseOrder(ObjectType):
    identity = "procurement.purchase_order"
    version = "1.0.0"
    keyType = "PO"
    implements = (Reviewable,)
    status = STATUS
    submitted_at = SUBMITTED_AT
    buyer: str


class ExpenseRequest(ObjectType):
    identity = "finance.expense_request"
    version = "1.0.0"
    keyType = "EX"
    implements = ("workflow.reviewable@1.0.0",)
    status = STATUS
    submitted_at = SUBMITTED_AT
    cost_center: str


class Procurement(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (PurchaseOrder,)


class Finance(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (ExpenseRequest,)


def _groups(*extra: ModuleDeclarations) -> tuple[ModuleDeclarations, ...]:
    return (
        ModuleDeclarations(Workflow, (Reviewable,)),
        ModuleDeclarations(Procurement, (PurchaseOrder,)),
        ModuleDeclarations(Finance, (ExpenseRequest,)),
        *extra,
    )


def _conformer(identity: str, **overrides: object) -> type[ObjectType]:
    attributes: dict[str, object] = {
        "identity": identity,
        "version": "1.0.0",
        "keyType": "X",
        "implements": (Reviewable,),
        "status": STATUS,
        "submitted_at": SUBMITTED_AT,
    }
    attributes.update(overrides)
    return cast(type[ObjectType], DeclarationMeta("Conformer", (ObjectType,), attributes))


def _implements_edges(linked: LinkedDeclarations, identity: str) -> tuple[ResolvedReference, ...]:
    definition = linked.definitions[identity]
    return tuple(edge for edge in definition.references if edge.field == "implements")


def test_two_conformers_link_with_exact_implements_and_extra_fields() -> None:
    linked = link(load(*_groups()))

    for identity in ("procurement.purchase_order", "finance.expense_request"):
        edges = _implements_edges(linked, identity)
        assert len(edges) == 1
        target = edges[0].target
        assert target.identity == "workflow.reviewable"
        assert target.version == "1.0.0"

    assert set(Reviewable.fieldSpecs) == {"status", "submitted_at"}
    assert PurchaseOrder.fieldSpecs == Reviewable.fieldSpecs
    assert "buyer" not in Reviewable.fieldSpecs
    assert "cost_center" not in Reviewable.fieldSpecs
    status = Reviewable.fieldSpecs["status"]
    submitted = Reviewable.fieldSpecs["submitted_at"]
    assert status.logical_type is str
    assert status.required and not status.nullable and status.unit is None
    assert submitted.logical_type is datetime
    assert submitted.required and not submitted.nullable and submitted.unit == "utc"


@pytest.mark.parametrize(
    ("field", "replacement"),
    (
        ("status", Field(str, required=False, nullable=False)),
        ("status", Field(str, required=True, nullable=True)),
        ("submitted_at", Field(datetime, required=False, nullable=False, unit="utc")),
        ("submitted_at", Field(datetime, required=True, nullable=True, unit="utc")),
    ),
)
def test_wrong_requiredness_or_nullability_refuses_link(field: str, replacement: object) -> None:
    bad = _conformer("procurement.bad", **{field: replacement})

    with pytest.raises(InterfaceMismatch, match=field):
        link(load(*_groups(ModuleDeclarations(Procurement, (bad,)))))


@pytest.mark.parametrize(
    ("field", "replacement"),
    (
        ("status", Field(int, required=True, nullable=False)),
        ("submitted_at", Field(str, required=True, nullable=False)),
        ("submitted_at", Field(datetime, required=True, nullable=False, unit="local")),
        ("submitted_at", Field(datetime, required=True, nullable=False)),
    ),
)
def test_wrong_type_or_unit_refuses_link(field: str, replacement: object) -> None:
    bad = _conformer("procurement.bad", **{field: replacement})

    with pytest.raises(InterfaceMismatch, match=field):
        link(load(*_groups(ModuleDeclarations(Procurement, (bad,)))))


def test_same_name_field_conflicting_with_link_refuses_link() -> None:
    bad = _conformer(
        "procurement.bad",
        links={"status": Link["procurement.bad", "one", "navigable", "optional"]},
    )

    with pytest.raises(InterfaceMismatch, match="conflicts with a declared Link"):
        link(load(*_groups(ModuleDeclarations(Procurement, (bad,)))))


def test_unexported_interface_refuses_link() -> None:
    class HiddenWorkflow(Module):
        identity = "hidden_workflow"
        version = "1.0.0"
        exports = ()

    with pytest.raises(NotExported, match="workflow.reviewable"):
        link(
            load(
                ModuleDeclarations(HiddenWorkflow, (Reviewable,)),
                ModuleDeclarations(Procurement, (PurchaseOrder,)),
                ModuleDeclarations(Finance, (ExpenseRequest,)),
            )
        )


def test_wrong_pinned_interface_version_refuses_link() -> None:
    bad = _conformer("procurement.bad", implements=("workflow.reviewable@2.0.0",))

    with pytest.raises(UnresolvedReference, match="version"):
        link(load(*_groups(ModuleDeclarations(Procurement, (bad,)))))


def test_unloaded_interface_declaration_refuses_link() -> None:
    class FutureReviewable(Interface):
        identity = "workflow.reviewable"
        version = "2.0.0"
        status = STATUS
        submitted_at = SUBMITTED_AT

    bad = _conformer("procurement.bad", implements=(FutureReviewable,))

    with pytest.raises(UnresolvedReference, match="not a definition"):
        link(load(*_groups(ModuleDeclarations(Procurement, (bad,)))))


def test_non_interface_implement_target_refuses_link() -> None:
    bad = _conformer("procurement.bad", implements=(PurchaseOrder,))

    with pytest.raises(WrongKind, match="Interface"):
        link(load(*_groups(ModuleDeclarations(Procurement, (bad,)))))


def test_shape_without_implements_is_not_conformance_evidence() -> None:
    class LookAlike(ObjectType):
        identity = "procurement.look_alike"
        version = "1.0.0"
        keyType = "L"
        status = STATUS
        submitted_at = SUBMITTED_AT

    linked = link(load(*_groups(ModuleDeclarations(Procurement, (LookAlike,)))))

    assert _implements_edges(linked, "procurement.look_alike") == ()


def test_matching_annotations_without_field_specs_do_not_conform() -> None:
    class ShapeOnly(ObjectType):
        identity = "procurement.shape_only"
        version = "1.0.0"
        keyType = "S"
        implements = (Reviewable,)
        status: str
        submitted_at: datetime

    with pytest.raises(InterfaceMismatch, match="status"):
        link(load(*_groups(ModuleDeclarations(Procurement, (ShapeOnly,)))))


def test_subclass_does_not_inherit_implements_or_links() -> None:
    class LinkedOrder(ObjectType):
        identity = "procurement.linked_order"
        version = "1.0.0"
        keyType = "LO"
        implements = (Reviewable,)
        status = STATUS
        submitted_at = SUBMITTED_AT
        budget = Link["procurement.linked_order", "one", "navigable", "optional"]

    class InheritedOrder(LinkedOrder):
        identity = "procurement.inherited_order"
        version = "1.0.0"

    linked = link(
        load(
            *_groups(
                ModuleDeclarations(Procurement, (LinkedOrder, InheritedOrder)),
            )
        )
    )

    definition = linked.definitions["procurement.inherited_order"]
    assert all(reference.field != "implements" for reference in definition.references)
    assert all(reference.field != "links.budget" for reference in definition.references)
    assert _implements_edges(linked, "procurement.linked_order")


@pytest.mark.parametrize(
    "field",
    (
        "links",
        "permission",
        "reads",
        "writes",
        "calls",
        "implements",
        "keyType",
        "defaults",
        "handler",
    ),
)
def test_interface_rejects_behavior_authority_links_and_defaults_at_load(field: str) -> None:
    def handler(self: object, ctx: object) -> None:
        raise AssertionError("an interface never calls a handler")

    values: dict[str, object] = {
        "links": {},
        "permission": "workflow.review",
        "reads": (),
        "writes": (),
        "calls": (),
        "implements": (),
        "keyType": "R",
        "defaults": {"status": "PENDING"},
        "handler": handler,
    }
    attributes: dict[str, object] = {
        "identity": f"workflow.restricted_{field}",
        "version": "1.0.0",
        "status": STATUS,
        field: values[field],
    }
    bad = cast(type[Interface], DeclarationMeta("Restricted", (Interface,), attributes))
    module = cast(
        type[Module],
        DeclarationMeta(
            "RestrictedModule",
            (Module,),
            {"identity": "restricted", "version": "1.0.0", "exports": (bad,)},
        ),
    )

    with pytest.raises(LoadError):
        load(ModuleDeclarations(module, (bad,)))


def test_interface_cannot_be_a_reference_or_link_target() -> None:
    assert not hasattr(Reviewable, "permission")
    with pytest.raises(DeclarationError, match="ObjectType"):
        ObjectRef[Reviewable]
    with pytest.raises(DeclarationError, match="ObjectType"):
        Link[Reviewable, "one", "navigable", "optional"]


def test_failed_conformance_publishes_no_snapshot() -> None:
    bad = _conformer("procurement.bad", status=Field(str, required=True, nullable=True))

    result = validate_modules(*_groups(ModuleDeclarations(Procurement, (bad,))))

    assert not result.ok
    assert result.snapshot is None
    assert any(
        item.phase.value == "link" and item.code == "interface_mismatch"
        for item in result.diagnostics
    )
