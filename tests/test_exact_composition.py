from __future__ import annotations

from datetime import datetime
from typing import cast

import pytest

from codology.declarations import (
    Composition,
    Declaration,
    DeclarationError,
    DeclarationMeta,
    Field,
    Interface,
    Module,
    ObjectType,
)
from codology.model.linking import (
    InvalidComposition,
    NotExported,
    UnresolvedReference,
    WrongKind,
    link,
)
from codology.model.loading import LoadError, ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey, composition_fingerprint, snapshot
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


def _conformer(
    identity: str,
    *,
    version: str = "1.0.0",
    implements: object = (Reviewable,),
    class_name: str = "Conformer",
    **fields: object,
) -> type[ObjectType]:
    attributes: dict[str, object] = {
        "identity": identity,
        "version": version,
        "keyType": "X",
        "implements": implements,
        "status": STATUS,
        "submitted_at": SUBMITTED_AT,
    }
    attributes.update(fields)
    return cast(type[ObjectType], DeclarationMeta(class_name, (ObjectType,), attributes))


PurchaseOrder = _conformer("procurement.purchase_order", class_name="PurchaseOrder", keyType="PO")
ExpenseRequest = _conformer(
    "finance.expense_request",
    implements=("workflow.reviewable@1.0.0",),
    class_name="ExpenseRequest",
    keyType="EX",
)


class Procurement(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (PurchaseOrder,)


class Finance(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (ExpenseRequest,)


def _composition(
    identity: str,
    members: object,
    *,
    contract: object = Reviewable,
    version: str = "1.0.0",
    class_name: str = "Inbox",
) -> type[Composition]:
    attributes: dict[str, object] = {
        "identity": identity,
        "version": version,
        "contract": contract,
        "members": members,
    }
    return cast(type[Composition], DeclarationMeta(class_name, (Composition,), attributes))


def _owner(
    definition: type[Declaration], *, identity: str = "inbox", exported: bool = True
) -> type[Module]:
    return cast(
        type[Module],
        DeclarationMeta(
            "Owner",
            (Module,),
            {
                "identity": identity,
                "version": "1.0.0",
                "exports": (definition,) if exported else (),
            },
        ),
    )


def _groups(
    composition: type[Composition],
    *,
    owner: type[Module] | None = None,
    extra: tuple[ModuleDeclarations, ...] = (),
    workflow: type[Module] = Workflow,
    procurement: type[Module] = Procurement,
    finance: type[Module] = Finance,
) -> tuple[ModuleDeclarations, ...]:
    return (
        ModuleDeclarations(workflow, (Reviewable,)),
        ModuleDeclarations(procurement, (PurchaseOrder,)),
        ModuleDeclarations(finance, (ExpenseRequest,)),
        ModuleDeclarations(owner or _owner(composition), (composition,)),
        *extra,
    )


def _fingerprint(composition: type[Composition]) -> str:
    published = snapshot(link(load(*_groups(composition))))
    view = published.lookup(
        cast(str, composition.identity), cast(str, composition.version)
    ).composition
    assert view is not None
    return view.fingerprint


def _refuse(groups: tuple[ModuleDeclarations, ...], code: str) -> None:
    result = validate_modules(*groups)
    assert not result.ok
    assert result.snapshot is None
    assert any(item.phase.value == "link" and item.code == code for item in result.diagnostics)


def test_composition_pins_owner_export_contract_members_and_exact_snapshot_edges() -> None:
    composition = _composition("approval.inbox", (PurchaseOrder, ExpenseRequest))
    published = snapshot(link(load(*_groups(composition))))

    entry = published.lookup("approval.inbox", "1.0.0")
    assert entry.kind == "Composition"
    assert entry.owner == "inbox"
    assert entry.exported
    assert published.lookup("workflow.reviewable", "1.0.0").kind == "Interface"
    assert published.lookup("procurement.purchase_order", "1.0.0").kind == "ObjectType"

    edges = {
        (edge.field, edge.target_identity, edge.target_version, edge.target_kind)
        for edge in entry.dependencies
    }
    assert (
        "contract",
        "workflow.reviewable",
        "1.0.0",
        "Interface",
    ) in edges
    assert (
        "member",
        "procurement.purchase_order",
        "1.0.0",
        "ObjectType",
    ) in edges
    assert (
        "member",
        "finance.expense_request",
        "1.0.0",
        "ObjectType",
    ) in edges
    member_entry = published.lookup("procurement.purchase_order", "1.0.0")
    assert (
        "implements",
        "workflow.reviewable",
        "1.0.0",
        "Interface",
    ) in {
        (edge.field, edge.target_identity, edge.target_version, edge.target_kind)
        for edge in member_entry.dependencies
    }

    view = entry.composition
    assert view is not None
    assert view.contract == DefinitionKey("workflow.reviewable", "1.0.0")
    assert view.members == (
        DefinitionKey("finance.expense_request", "1.0.0"),
        DefinitionKey("procurement.purchase_order", "1.0.0"),
    )
    assert view.fingerprint.startswith("sha256:")
    assert len(view.fingerprint) == len("sha256:") + 64


def test_member_names_pin_exact_definition_keys_not_python_classes() -> None:
    composition = _composition(
        "approval.inbox",
        ("procurement.purchase_order@1.0.0", "finance.expense_request@1.0.0"),
    )
    published = snapshot(link(load(*_groups(composition))))
    view = published.lookup("approval.inbox", "1.0.0").composition

    assert view is not None
    assert view.members == (
        DefinitionKey("finance.expense_request", "1.0.0"),
        DefinitionKey("procurement.purchase_order", "1.0.0"),
    )
    assert "Inbox" not in view.fingerprint
    assert "PurchaseOrder" not in view.fingerprint


def test_reversed_member_order_preserves_fingerprint() -> None:
    first = _composition("approval.inbox", (PurchaseOrder, ExpenseRequest))
    second = _composition("approval.inbox", (ExpenseRequest, PurchaseOrder))

    assert _fingerprint(first) == _fingerprint(second)


def test_fingerprint_depends_on_exact_composition_contract_and_member_keys() -> None:
    base = _composition("approval.inbox", (PurchaseOrder, ExpenseRequest))
    other_identity = _composition("approval.other_inbox", (PurchaseOrder, ExpenseRequest))
    other_version = _composition("approval.inbox", (PurchaseOrder, ExpenseRequest), version="2.0.0")
    subset = _composition("approval.inbox", (PurchaseOrder,))
    v2_member = _conformer(
        "procurement.purchase_order", version="2.0.0", class_name="PurchaseOrderV2"
    )
    reversioned = _composition("approval.inbox", ("procurement.purchase_order@2.0.0",))

    expected = composition_fingerprint(
        DefinitionKey("approval.inbox", "1.0.0"),
        DefinitionKey("workflow.reviewable", "1.0.0"),
        (
            DefinitionKey("finance.expense_request", "1.0.0"),
            DefinitionKey("procurement.purchase_order", "1.0.0"),
        ),
    )
    assert _fingerprint(base) == expected
    assert len({_fingerprint(item) for item in (base, other_identity, other_version, subset)}) == 4

    published = snapshot(
        link(
            load(
                ModuleDeclarations(Workflow, (Reviewable,)),
                ModuleDeclarations(_owner(v2_member, identity="member_owner"), (v2_member,)),
                ModuleDeclarations(Finance, (ExpenseRequest,)),
                ModuleDeclarations(
                    _owner(reversioned, identity="composition_owner"), (reversioned,)
                ),
            )
        )
    )
    changed = published.lookup("approval.inbox", "1.0.0").composition
    assert changed is not None
    assert changed.members == (DefinitionKey("procurement.purchase_order", "2.0.0"),)
    assert changed.fingerprint != _fingerprint(subset)


def test_changed_membership_publishes_a_different_revision() -> None:
    first = _composition("approval.inbox", (PurchaseOrder,))
    second = _composition("approval.inbox", (PurchaseOrder, ExpenseRequest), version="2.0.0")

    first_snapshot = snapshot(link(load(*_groups(first))))
    second_snapshot = snapshot(link(load(*_groups(second))))
    assert first_snapshot.versions_of("approval.inbox") == ("1.0.0",)
    assert second_snapshot.versions_of("approval.inbox") == ("2.0.0",)
    first_view = first_snapshot.lookup("approval.inbox", "1.0.0").composition
    second_view = second_snapshot.lookup("approval.inbox", "2.0.0").composition
    assert first_view is not None and second_view is not None
    assert first_view.fingerprint != second_view.fingerprint


def test_python_class_name_and_unrelated_host_inputs_do_not_change_fingerprint() -> None:
    first = _composition("approval.inbox", (PurchaseOrder, ExpenseRequest), class_name="Alpha")
    renamed = _composition("approval.inbox", (PurchaseOrder, ExpenseRequest), class_name="Beta")

    assert _fingerprint(first) == _fingerprint(renamed)
    assert composition_fingerprint(
        DefinitionKey("approval.inbox", "1.0.0"),
        DefinitionKey("workflow.reviewable", "1.0.0"),
        (
            DefinitionKey("finance.expense_request", "1.0.0"),
            DefinitionKey("procurement.purchase_order", "1.0.0"),
        ),
    ) == composition_fingerprint(
        DefinitionKey("approval.inbox", "1.0.0"),
        DefinitionKey("workflow.reviewable", "1.0.0"),
        (
            DefinitionKey("procurement.purchase_order", "1.0.0"),
            DefinitionKey("finance.expense_request", "1.0.0"),
        ),
    )


def test_declared_subset_does_not_include_loaded_conformers() -> None:
    third = _conformer("finance.invoice", implements=(Reviewable,), class_name="Invoice")
    extra_module = cast(
        type[Module],
        DeclarationMeta(
            "Extra",
            (Module,),
            {"identity": "extra", "version": "1.0.0", "exports": (third,)},
        ),
    )
    subset = _composition("approval.inbox", (PurchaseOrder,))
    groups = _groups(subset, extra=(ModuleDeclarations(extra_module, (third,)),))
    published = snapshot(link(load(*groups)))

    view = published.lookup("approval.inbox", "1.0.0").composition
    assert view is not None
    assert view.members == (DefinitionKey("procurement.purchase_order", "1.0.0"),)
    assert "finance.invoice" not in {key.identity for key in view.members}
    assert published.lookup("finance.invoice", "1.0.0").kind == "ObjectType"


def test_conformer_outside_the_declared_set_is_not_a_member() -> None:
    third = _conformer("finance.invoice", implements=(Reviewable,), class_name="Invoice")
    extra_module = cast(
        type[Module],
        DeclarationMeta(
            "Extra",
            (Module,),
            {"identity": "extra", "version": "1.0.0", "exports": (third,)},
        ),
    )
    composition = _composition("approval.inbox", (PurchaseOrder, ExpenseRequest))
    linked = link(load(*_groups(composition, extra=(ModuleDeclarations(extra_module, (third,)),))))

    member_keys = {
        (edge.target_identity, edge.target_version)
        for edge in snapshot(linked).lookup("approval.inbox", "1.0.0").dependencies
        if edge.field == "member"
    }
    assert member_keys == {
        ("procurement.purchase_order", "1.0.0"),
        ("finance.expense_request", "1.0.0"),
    }


def test_shape_only_type_without_implements_refuses_membership() -> None:
    accidental = _conformer("finance.invoice", implements=(), class_name="ShapeOnly")
    hidden_owner = cast(
        type[Module],
        DeclarationMeta(
            "Extra",
            (Module,),
            {"identity": "extra", "version": "1.0.0", "exports": (accidental,)},
        ),
    )
    composition = _composition("approval.inbox", (accidental,))
    groups = _groups(composition, extra=(ModuleDeclarations(hidden_owner, (accidental,)),))

    with pytest.raises(InvalidComposition, match="implements"):
        link(load(*groups))
    _refuse(groups, "invalid_composition")


def test_member_implementing_another_interface_version_refuses_membership() -> None:
    class Other(Interface):
        identity = "workflow.other"
        version = "1.0.0"
        status = STATUS
        submitted_at = SUBMITTED_AT

    other_module = cast(
        type[Module],
        DeclarationMeta(
            "OtherWorkflow",
            (Module,),
            {"identity": "other_workflow", "version": "1.0.0", "exports": (Other,)},
        ),
    )
    accidental = _conformer("finance.invoice", implements=(Other,), class_name="OtherConformer")
    extra_module = cast(
        type[Module],
        DeclarationMeta(
            "Extra",
            (Module,),
            {"identity": "extra", "version": "1.0.0", "exports": (accidental,)},
        ),
    )
    composition = _composition("approval.inbox", (accidental,))
    groups = _groups(
        composition,
        extra=(
            ModuleDeclarations(other_module, (Other,)),
            ModuleDeclarations(extra_module, (accidental,)),
        ),
    )

    with pytest.raises(InvalidComposition, match="implements"):
        link(load(*groups))


def test_empty_member_set_refuses_link_before_snapshot() -> None:
    composition = _composition("approval.inbox", ())
    groups = _groups(composition)

    with pytest.raises(InvalidComposition, match="non-empty"):
        link(load(*groups))
    _refuse(groups, "invalid_composition")


def test_duplicate_member_declaration_refuses_link_before_snapshot() -> None:
    composition = _composition(
        "approval.inbox", (PurchaseOrder, "procurement.purchase_order@1.0.0")
    )
    groups = _groups(composition)

    with pytest.raises(InvalidComposition, match="twice"):
        link(load(*groups))
    _refuse(groups, "invalid_composition")


@pytest.mark.parametrize(
    ("members", "message"),
    (
        (("procurement.missing@1.0.0",), "does not resolve"),
        (("procurement.purchase_order@9.0.0",), "version"),
    ),
)
def test_unresolved_or_wrong_version_member_refuses_before_snapshot(
    members: object, message: str
) -> None:
    composition = _composition("approval.inbox", members)
    groups = _groups(composition)

    with pytest.raises(UnresolvedReference, match=message):
        link(load(*groups))
    _refuse(groups, "unresolved_reference")


@pytest.mark.parametrize(
    ("contract", "members", "message"),
    (
        ("procurement.purchase_order@1.0.0", (PurchaseOrder,), "Interface"),
        (Reviewable, ("workflow.reviewable@1.0.0",), "ObjectType"),
        ("workflow.reviewable@9.0.0", (PurchaseOrder,), "version"),
        ("workflow.missing@1.0.0", (PurchaseOrder,), "does not resolve"),
    ),
)
def test_wrong_contract_or_member_kind_or_version_refuses_before_snapshot(
    contract: object, members: object, message: str
) -> None:
    composition = _composition("approval.inbox", members, contract=contract)
    groups = _groups(composition)

    with pytest.raises((UnresolvedReference, WrongKind), match=message):
        link(load(*groups))


def test_unexported_member_refuses_link_before_snapshot() -> None:
    hidden_procurement = cast(
        type[Module],
        DeclarationMeta(
            "HiddenProcurement",
            (Module,),
            {"identity": "hidden_procurement", "version": "1.0.0", "exports": ()},
        ),
    )
    composition = _composition("approval.inbox", (PurchaseOrder,))
    groups = _groups(composition, procurement=hidden_procurement)

    with pytest.raises(NotExported, match="purchase_order"):
        link(load(*groups))
    _refuse(groups, "not_exported")


def test_unexported_contract_refuses_link_before_snapshot() -> None:
    hidden_workflow = cast(
        type[Module],
        DeclarationMeta(
            "HiddenWorkflow",
            (Module,),
            {"identity": "hidden_workflow", "version": "1.0.0", "exports": ()},
        ),
    )
    composition = _composition("approval.inbox", (PurchaseOrder,))
    groups = _groups(composition, workflow=hidden_workflow)

    with pytest.raises(NotExported, match="reviewable"):
        link(load(*groups))
    _refuse(groups, "not_exported")


def test_private_composition_is_published_without_export() -> None:
    composition = _composition("approval.inbox", (PurchaseOrder,))
    groups = _groups(composition, owner=_owner(composition, exported=False))
    published = snapshot(link(load(*groups)))

    entry = published.lookup("approval.inbox", "1.0.0")
    assert not entry.exported
    assert entry.composition is not None


def test_composition_requires_own_identity_and_rejects_behavior_at_load() -> None:
    with pytest.raises(DeclarationError, match="identity"):
        DeclarationMeta(
            "NoIdentity",
            (Composition,),
            {"contract": Reviewable, "members": (PurchaseOrder,)},
        )

    class WithBehavior(Composition):
        identity = "approval.inbox"
        version = "1.0.0"
        contract = Reviewable
        members = (PurchaseOrder,)
        permission = "inbox.read"

    with pytest.raises(LoadError, match="composition pins references only"):
        load(ModuleDeclarations(_owner(WithBehavior), (WithBehavior,)))

    bad = cast(
        type[Composition],
        DeclarationMeta(
            "WithField",
            (Composition,),
            {
                "identity": "approval.inbox",
                "version": "1.0.0",
                "contract": Reviewable,
                "members": (PurchaseOrder,),
                "extra": str,
            },
        ),
    )
    with pytest.raises(LoadError, match="unknown field"):
        load(ModuleDeclarations(_owner(bad), (bad,)))


def test_composition_rejects_unpinned_or_wrong_kind_declaration_entries() -> None:
    with pytest.raises(DeclarationError, match="identity@version"):
        _composition("approval.inbox", (PurchaseOrder,), contract="workflow.reviewable")
    with pytest.raises(DeclarationError, match="exact version"):
        _composition("approval.inbox", ("procurement.purchase_order",))
    with pytest.raises(DeclarationError, match="ObjectType"):
        _composition("approval.inbox", (42,))
    with pytest.raises(DeclarationError, match="contract"):
        _composition("approval.inbox", (PurchaseOrder,), contract=42)


def test_ambiguous_member_name_refuses_link_before_snapshot() -> None:
    first = _conformer("procurement.first", class_name="SharedName")
    second = _conformer("finance.second", class_name="SharedName")
    first_owner = cast(
        type[Module],
        DeclarationMeta(
            "FirstOwner",
            (Module,),
            {"identity": "first_owner", "version": "1.0.0", "exports": (first,)},
        ),
    )
    second_owner = cast(
        type[Module],
        DeclarationMeta(
            "SecondOwner",
            (Module,),
            {"identity": "second_owner", "version": "1.0.0", "exports": (second,)},
        ),
    )
    composition = _composition("approval.inbox", ("SharedName@1.0.0",))
    groups = (
        ModuleDeclarations(Workflow, (Reviewable,)),
        ModuleDeclarations(first_owner, (first,)),
        ModuleDeclarations(second_owner, (second,)),
        ModuleDeclarations(_owner(composition), (composition,)),
    )

    with pytest.raises(UnresolvedReference, match="ambiguous"):
        link(load(*groups))
    _refuse(groups, "unresolved_reference")
