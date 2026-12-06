"""Focused behavior for the shared-contract semantic diff.

The cases use exact identity/version keys from Interface, Composition and
Function declarations. Declaration order and Python class names are never
membership; a pinned consumer keeps its old contract unless a new exact pin is
supplied. No consumer, handler, authority source or business row is executed.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import cast

from codology import Capability, Provider, validate_modules
from codology.adapters.sqlite.preflight import HostPreflight, preflight_binding
from codology.adapters.value_codec import StorageProfile
from codology.author.diff import ChangeKind, Impact, RevisionSide, diff_revisions
from codology.declarations import (
    Composition,
    DeclarationMeta,
    Field,
    Function,
    Interface,
    Module,
    ObjectType,
)
from codology.model.loading import ModuleDeclarations
from codology.read.mapping import ResourceBinding

INTERFACE = "workflow.reviewable"
INBOX = "approval.inbox"
PURCHASE_ORDER = "procurement.purchase_order"
EXPENSE_REQUEST = "finance.expense_request"
REMITTANCE = "finance.remittance"
READER = "consumer.inbox"
INTERFACE_KEY = f"{INTERFACE}@1.0.0"

_PROVIDER = Provider(
    "shared-contract-diff-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})
)

_SHAPE_KINDS = frozenset(
    {
        ChangeKind.CONTRACT_FIELD_ADDED,
        ChangeKind.CONTRACT_FIELD_REMOVED,
        ChangeKind.CONTRACT_FIELD_TYPE,
        ChangeKind.CONTRACT_FIELD_REQUIREDNESS,
        ChangeKind.CONTRACT_FIELD_NULLABILITY,
        ChangeKind.CONTRACT_FIELD_UNIT,
    }
)
_MEMBERSHIP_KINDS = frozenset(
    {
        ChangeKind.CONTRACT_PIN,
        ChangeKind.MEMBER_ADDED,
        ChangeKind.MEMBER_REMOVED,
        ChangeKind.MEMBER_REPLACED,
        ChangeKind.MEMBER_VERSION_MOVED,
        ChangeKind.MEMBERSHIP_FINGERPRINT,
    }
)


def _interface(
    *, class_name: str = "Reviewable", required: bool = True, nullable: bool = False
) -> type[Interface]:
    return cast(
        type[Interface],
        DeclarationMeta(
            class_name,
            (Interface,),
            {
                "identity": INTERFACE,
                "version": "1.0.0",
                "status": Field(str, required=required, nullable=nullable),
                "submitted_at": Field(datetime, required=True, nullable=False, unit="utc"),
            },
        ),
    )


def _member(
    identity: str,
    *,
    class_name: str,
    version: str = "1.0.0",
    required: bool = True,
    nullable: bool = False,
    implements: object = (INTERFACE_KEY,),
) -> type[ObjectType]:
    return cast(
        type[ObjectType],
        DeclarationMeta(
            class_name,
            (ObjectType,),
            {
                "identity": identity,
                "version": version,
                "keyType": identity.rsplit(".", 1)[-1].upper(),
                "implements": implements,
                "status": Field(str, required=required, nullable=nullable),
                "submitted_at": Field(datetime, required=True, nullable=False, unit="utc"),
            },
        ),
    )


def _composition(
    members: Sequence[type[ObjectType]],
    *,
    class_name: str = "Inbox",
    version: str = "1.0.0",
) -> type[Composition]:
    return cast(
        type[Composition],
        DeclarationMeta(
            class_name,
            (Composition,),
            {
                "identity": INBOX,
                "version": version,
                "contract": INTERFACE_KEY,
                "members": tuple(members),
            },
        ),
    )


def _reader(*, class_name: str = "Reader", dependency: str = f"{INBOX}@1.0.0") -> type[Function]:
    def handler(self: object, ctx: object) -> None:
        raise AssertionError("semantic diff never calls a handler")

    return cast(
        type[Function],
        DeclarationMeta(
            class_name,
            (Function,),
            {
                "identity": READER,
                "version": "1.0.0",
                "result": str,
                "permission": "inbox.read",
                "dependency": dependency,
                "handler": handler,
            },
        ),
    )


def _module(identity: str, class_name: str, definition: object) -> type[Module]:
    return cast(
        type[Module],
        DeclarationMeta(
            class_name,
            (Module,),
            {"identity": identity, "version": "1.0.0", "exports": (definition,)},
        ),
    )


def _groups(
    *,
    interface: type[Interface],
    members: Sequence[type[ObjectType]],
    composition: type[Composition],
    reader: type[Function] | None = None,
) -> tuple[ModuleDeclarations, ...]:
    groups = [ModuleDeclarations(_module("workflow", "WorkflowModule", interface), (interface,))]
    for index, member in enumerate(sorted(members, key=lambda item: str(item.identity))):
        groups.append(
            ModuleDeclarations(
                _module(f"members.{member.identity}", f"MemberModule{index}", member), (member,)
            )
        )
    groups.append(ModuleDeclarations(_module("inbox", "InboxModule", composition), (composition,)))
    if reader is not None:
        groups.append(ModuleDeclarations(_module("consumer", "ConsumerModule", reader), (reader,)))
    return tuple(groups)


def _side(
    label: str,
    groups: tuple[ModuleDeclarations, ...],
    *,
    bindings: tuple[ResourceBinding, ...] = (),
    database: Path | None = None,
) -> RevisionSide:
    validation = validate_modules(*groups)
    assert validation.ok, validation.diagnostics
    if not bindings:
        return RevisionSide(label, validation)
    assert database is not None
    report = preflight_binding(
        validation, HostPreflight(StorageProfile.SQLITE, database, bindings, _PROVIDER)
    )
    assert report.ok, report.diagnostics
    return RevisionSide(label, validation, bindings, report)


def _baseline(
    label: str,
    *,
    members: Sequence[type[ObjectType]] | None = None,
    interface: type[Interface] | None = None,
    composition: type[Composition] | None = None,
    reader: type[Function] | None = None,
) -> RevisionSide:
    found_members = (
        members
        if members is not None
        else (
            _member(PURCHASE_ORDER, class_name="PurchaseOrder"),
            _member(EXPENSE_REQUEST, class_name="ExpenseRequest"),
        )
    )
    return _side(
        label,
        _groups(
            interface=interface or _interface(),
            members=found_members,
            composition=composition or _composition(found_members),
            reader=reader,
        ),
    )


def test_reorder_and_physical_class_rename_are_not_membership_changes() -> None:
    before = _baseline("B1")
    renamed_po = _member(PURCHASE_ORDER, class_name="PurchaseOrderRenamed")
    renamed_expense = _member(EXPENSE_REQUEST, class_name="ExpenseRequestRenamed")
    after = _baseline(
        "B2",
        members=(renamed_expense, renamed_po),
        interface=_interface(class_name="ReviewableRenamed"),
        composition=_composition((renamed_expense, renamed_po), class_name="InboxRenamed"),
    )

    diff = diff_revisions(before, after)

    assert diff.impact is None
    assert not diff.changes
    assert not diff.changes_of(ChangeKind.MEMBERSHIP_FINGERPRINT)
    assert not diff.changes_of(ChangeKind.CONTRACT_FIELD_TYPE)


def test_member_add_remove_replace_and_version_move_break_the_old_pin() -> None:
    old_po = _member(PURCHASE_ORDER, class_name="PurchaseOrderOld")
    old_expense = _member(EXPENSE_REQUEST, class_name="ExpenseRequestOld")
    baseline = _baseline("B1", members=(old_po, old_expense))

    added = _member(REMITTANCE, class_name="Remittance")
    add_diff = diff_revisions(
        baseline,
        _baseline("add", members=(old_po, old_expense, added)),
    )
    assert add_diff.changes_of(ChangeKind.MEMBER_ADDED)[0].after == f"{REMITTANCE}@1.0.0"
    assert add_diff.changes_of(ChangeKind.MEMBERSHIP_FINGERPRINT)[0].impact is Impact.BREAKING
    assert not add_diff.changes_of(ChangeKind.MEMBER_REMOVED)

    remove_diff = diff_revisions(baseline, _baseline("remove", members=(old_po,)))
    assert remove_diff.changes_of(ChangeKind.MEMBER_REMOVED)[0].before == (
        f"{EXPENSE_REQUEST}@1.0.0"
    )
    assert remove_diff.changes_of(ChangeKind.MEMBERSHIP_FINGERPRINT)

    replaced = _member(REMITTANCE, class_name="RemittanceReplacement")
    replace_diff = diff_revisions(
        baseline,
        _baseline("replace", members=(old_po, replaced)),
    )
    replacement = replace_diff.changes_of(ChangeKind.MEMBER_REPLACED)[0]
    assert (replacement.before, replacement.after) == (
        f"{EXPENSE_REQUEST}@1.0.0",
        f"{REMITTANCE}@1.0.0",
    )
    assert not replace_diff.changes_of(ChangeKind.MEMBER_ADDED)
    assert not replace_diff.changes_of(ChangeKind.MEMBER_REMOVED)

    moved_po = _member(PURCHASE_ORDER, class_name="PurchaseOrderMoved", version="2.0.0")
    move_diff = diff_revisions(baseline, _baseline("move", members=(moved_po, old_expense)))
    movement = move_diff.changes_of(ChangeKind.MEMBER_VERSION_MOVED)[0]
    assert (movement.before, movement.after) == (
        f"{PURCHASE_ORDER}@1.0.0",
        f"{PURCHASE_ORDER}@2.0.0",
    )
    assert move_diff.changes_of(ChangeKind.MEMBERSHIP_FINGERPRINT)

    for diff in (add_diff, remove_diff, replace_diff, move_diff):
        assert diff.certifies_compatibility is False
        assert all(
            item.impact is Impact.BREAKING
            for item in diff.changes
            if item.kind in _MEMBERSHIP_KINDS
        )


def test_required_shared_field_change_is_breaking_for_the_old_pin() -> None:
    before = _baseline("B1")
    after = _baseline(
        "B2",
        interface=_interface(class_name="ReviewableChanged", required=False, nullable=True),
        members=(
            _member(
                PURCHASE_ORDER,
                class_name="PurchaseOrderChanged",
                required=False,
                nullable=True,
            ),
            _member(
                EXPENSE_REQUEST, class_name="ExpenseRequestChanged", required=False, nullable=True
            ),
        ),
    )

    diff = diff_revisions(before, after)
    field_changes = [
        item for item in diff.changes if item.identity == INTERFACE and item.kind in _SHAPE_KINDS
    ]
    assert {item.kind for item in field_changes} == {
        ChangeKind.CONTRACT_FIELD_REQUIREDNESS,
        ChangeKind.CONTRACT_FIELD_NULLABILITY,
    }
    assert all(item.impact is Impact.BREAKING for item in field_changes)
    assert not diff.changes_of(ChangeKind.CONTRACT_FIELD_ADDED)
    assert diff.impact is Impact.BREAKING


def test_function_dependency_pin_change_is_breaking_without_member_expansion() -> None:
    interface = _interface()
    members = (
        _member(PURCHASE_ORDER, class_name="PurchaseOrderFunction"),
        _member(EXPENSE_REQUEST, class_name="ExpenseRequestFunction"),
    )
    before = _side(
        "B1",
        _groups(
            interface=interface,
            members=members,
            composition=_composition(members),
            reader=_reader(),
        ),
    )
    after = _side(
        "B2",
        _groups(
            interface=interface,
            members=members,
            composition=_composition(members, class_name="InboxV2", version="2.0.0"),
            reader=_reader(class_name="ReaderV2", dependency=f"{INBOX}@2.0.0"),
        ),
    )

    diff = diff_revisions(before, after)
    dependency = diff.changes_of(ChangeKind.COMPOSITION_DEPENDENCY)
    assert len(dependency) == 1
    assert dependency[0].identity == READER
    assert (dependency[0].before, dependency[0].after) == (
        f"{INBOX}@1.0.0 (Composition)",
        f"{INBOX}@2.0.0 (Composition)",
    )
    assert dependency[0].impact is Impact.BREAKING
    assert not diff.changes_of(ChangeKind.DEPENDENCY_ADDED)
    assert not diff.changes_of(ChangeKind.DEPENDENCY_REMOVED)


def _schema(status_column: str, submitted_column: str) -> str:
    return f"""
    CREATE TABLE po_rows (
        id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
        {status_column} TEXT NOT NULL, {submitted_column} TEXT NOT NULL,
        version INTEGER NOT NULL, PRIMARY KEY (tenant, id));
    CREATE TABLE expense_rows (
        id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
        {status_column} TEXT NOT NULL, {submitted_column} TEXT NOT NULL,
        version INTEGER NOT NULL, PRIMARY KEY (tenant, id));
    """


def _bindings(status_column: str, submitted_column: str) -> tuple[ResourceBinding, ...]:
    return tuple(
        ResourceBinding(
            identity,
            "1.0.0",
            table,
            (status_column, submitted_column),
            tenant_column="tenant",
            scope_column="scope",
        )
        for identity, table in ((PURCHASE_ORDER, "po_rows"), (EXPENSE_REQUEST, "expense_rows"))
    )


def _verified(
    label: str, groups: tuple[ModuleDeclarations, ...], path: Path, *, remapped: bool
) -> RevisionSide:
    path.parent.mkdir(parents=True, exist_ok=True)
    status_column = "state" if remapped else "status"
    submitted_column = "submitted_on" if remapped else "submitted_at"
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(_schema(status_column, submitted_column))
    return _side(
        label,
        groups,
        bindings=_bindings(status_column, submitted_column),
        database=path,
    )


def test_logical_to_physical_remap_is_deployment_not_a_contract_change(tmp_path: Path) -> None:
    interface = _interface()
    members = (
        _member(PURCHASE_ORDER, class_name="PurchaseOrderRemap"),
        _member(EXPENSE_REQUEST, class_name="ExpenseRequestRemap"),
    )
    groups = _groups(
        interface=interface,
        members=members,
        composition=_composition(members),
    )
    before = _verified("B1", groups, tmp_path / "standard.sqlite3", remapped=False)
    after = _verified("B2", groups, tmp_path / "remapped.sqlite3", remapped=True)

    diff = diff_revisions(before, after)

    column_changes = diff.changes_of(ChangeKind.BINDING_COLUMNS)
    assert len(column_changes) == 2
    assert all(item.impact is Impact.DEPLOYMENT for item in column_changes)
    assert not any(
        item.kind in _MEMBERSHIP_KINDS or item.kind in _SHAPE_KINDS for item in diff.changes
    )
    assert diff.impact is Impact.DEPLOYMENT
    assert diff.certifies_compatibility is False
