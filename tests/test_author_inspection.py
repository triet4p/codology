"""Author-facing and authority-gated caller views of one validated model."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import cast

import pytest

from codology.author.inspection import InterfaceView, ModelInspection, describe_authored_model
from codology.declarations import (
    Action,
    CommitRequirement,
    Composition,
    Declaration,
    DeclarationMeta,
    Field,
    Function,
    Interface,
    Link,
    Module,
    ObjectRef,
    ObjectType,
    Value,
)
from codology.errors import ErrorCode, ErrorPhase
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.session import HostSession, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.read.authority import (
    METADATA_OPERATION,
    HostFunctionGrant,
    HostLinkGrant,
    HostMetadataGrant,
    HostReadAuthority,
    HostReadResource,
)
from codology.host.read.inspection import InspectionRefused, inspect_model
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey, composition_fingerprint
from codology.model.validation import AuthorValidation, validate_modules

CHILD = "inspect-child"
CHANNEL = "inspect-channel"
SUBJECT = "inspect-reader"
TENANT = "inspect-tenant"
SCOPE = "inspect-scope"

MEMBER = DefinitionKey("inspect.member", "1.0.0")
LOAN = DefinitionKey("inspect.loan", "1.0.0")
PRIVATE = DefinitionKey("inspect.private_note", "1.0.0")
AMOUNT = DefinitionKey("inspect.amount", "1.0.0")
SUMMARY = DefinitionKey("inspect.member_summary", "1.0.0")
ARCHIVE = DefinitionKey("inspect.archive", "1.0.0")
SAMPLE = DefinitionKey("inspect.sample", "1.0.0")
REVIEWABLE = DefinitionKey("inspect.reviewable", "1.0.0")
ORDER = DefinitionKey("inspect.order", "1.0.0")
EXTRA = DefinitionKey("inspect.extra", "1.0.0")
INBOX = DefinitionKey("inspect.inbox", "1.0.0")

STATUS = Field(str, required=True, nullable=False)
SUBMITTED_AT = Field(datetime, required=True, nullable=False, unit="utc")
DETAIL = Field(str, required=True, nullable=False)
SPECS = {"status": STATUS, "submitted_at": SUBMITTED_AT, "detail": DETAIL}


class Amount(Value):
    identity = AMOUNT.identity
    version = AMOUNT.version
    minor: int
    currency: str


class Member(ObjectType):
    identity = MEMBER.identity
    version = MEMBER.version
    label: str
    balance: Amount
    secret: str
    loan = Link["inspect.loan", "one", "navigable", "optional"]
    hidden = Link["inspect.private_note", "one", "internal", "optional"]


class Loan(ObjectType):
    identity = LOAN.identity
    version = LOAN.version
    note: str


class PrivateNote(ObjectType):
    identity = PRIVATE.identity
    version = PRIVATE.version
    note: str


class MemberSummary(Function):
    identity = SUMMARY.identity
    version = SUMMARY.version
    permission = "inspect.summary.invoke"
    member: ObjectRef[Member]
    result = int
    reads = (Member,)

    def handler(self, ctx: object, member: Member) -> int:
        raise AssertionError("inspection must not execute a Function handler")


class DuplicateMember(ObjectType):
    identity = MEMBER.identity
    version = MEMBER.version
    label: str


class Archive(Action):
    identity = ARCHIVE.identity
    version = ARCHIVE.version
    permission = "inspect.archive.execute"
    member: ObjectRef[Member]
    reads = (Member,)
    writes = (Member,)
    commitRequirement = CommitRequirement.ATOMIC

    def handler(self, ctx: object, member: Member) -> None:
        raise AssertionError("inspection must not execute an Action handler")


class Library(Module):
    identity = "inspect.library"
    version = "1.0.0"
    exports = (Member, Loan, Amount, MemberSummary, Archive)


class Sample(ObjectType):
    identity = SAMPLE.identity
    version = SAMPLE.version
    label: str


class Clinic(Module):
    identity = "inspect.clinic"
    version = "1.0.0"
    exports = (Sample,)


def _interface(fields: tuple[str, ...]) -> type[Interface]:
    attributes: dict[str, object] = {
        "identity": REVIEWABLE.identity,
        "version": REVIEWABLE.version,
    }
    attributes.update({name: SPECS[name] for name in fields})
    return cast(type[Interface], DeclarationMeta("Reviewable", (Interface,), attributes))


def _conformer(
    key: DefinitionKey,
    contract: type[Interface],
    fields: tuple[str, ...],
    class_name: str,
) -> type[ObjectType]:
    attributes: dict[str, object] = {
        "identity": key.identity,
        "version": key.version,
        "keyType": class_name.upper(),
        "implements": (contract,),
    }
    attributes.update({name: SPECS[name] for name in fields})
    return cast(type[ObjectType], DeclarationMeta(class_name, (ObjectType,), attributes))


def _composition(
    members: tuple[type[ObjectType], ...], contract: type[Interface]
) -> type[Composition]:
    return cast(
        type[Composition],
        DeclarationMeta(
            "Inbox",
            (Composition,),
            {
                "identity": INBOX.identity,
                "version": INBOX.version,
                "contract": contract,
                "members": members,
            },
        ),
    )


def _module(identity: str, exported: tuple[type[Declaration], ...]) -> type[Module]:
    return cast(
        type[Module],
        DeclarationMeta(
            "Owner",
            (Module,),
            {"identity": identity, "version": "1.0.0", "exports": exported},
        ),
    )


def _structural_groups(
    *,
    fields: tuple[str, ...] = ("status", "submitted_at", "detail"),
    members: tuple[str, ...] = ("order", "extra"),
    include_composition: bool = True,
) -> tuple[ModuleDeclarations, ...]:
    contract = _interface(fields)
    groups: list[ModuleDeclarations] = [
        ModuleDeclarations(_module("inspect.contract", (contract,)), (contract,))
    ]
    conformers: list[type[ObjectType]] = []
    for name in members:
        key = ORDER if name == "order" else EXTRA
        conformer = _conformer(key, contract, fields, name.title())
        conformers.append(conformer)
        groups.append(ModuleDeclarations(_module(f"inspect.{name}", (conformer,)), (conformer,)))
    if include_composition:
        membership = _composition(tuple(conformers), contract)
        groups.append(ModuleDeclarations(_module("inspect.inbox", (membership,)), (membership,)))
    return tuple(groups)


def _structural_validation(
    *,
    fields: tuple[str, ...] = ("status", "submitted_at", "detail"),
    members: tuple[str, ...] = ("order", "extra"),
    include_composition: bool = True,
) -> AuthorValidation:
    result = validate_modules(
        *_structural_groups(fields=fields, members=members, include_composition=include_composition)
    )
    assert result.ok
    return result


def _structural_authority(
    *,
    fields: tuple[str, ...] = ("status", "submitted_at"),
    members: tuple[DefinitionKey, ...] = (ORDER,),
    include_composition: bool = True,
) -> HostReadAuthority:
    grants = [
        HostMetadataGrant(REVIEWABLE, (SCOPE,), fields),
        *tuple(HostMetadataGrant(key, (SCOPE,), fields) for key in members),
    ]
    if include_composition:
        grants.append(HostMetadataGrant(INBOX, (SCOPE,), (), members))
    return HostReadAuthority(resources=(), links=(), metadata=tuple(grants))


def _grant_structural(
    authority: AuthorityStore,
    *,
    fields: tuple[str, ...] = ("status", "submitted_at"),
    members: tuple[DefinitionKey, ...] = (ORDER,),
) -> None:
    field_actions = tuple(f"field:{name}" for name in fields)
    entries = [(REVIEWABLE, ("inspect",) + field_actions)]
    entries.extend((key, ("inspect",) + field_actions) for key in members)
    entries.append(
        (
            INBOX,
            ("inspect",) + tuple(f"member:{key.identity}@{key.version}" for key in members),
        )
    )
    for key, actions in entries:
        for action in actions:
            authority.grant_permission(
                SUBJECT, TENANT, METADATA_OPERATION, key.identity, action, SCOPE, actor="operator"
            )


def _structural_view(
    path: Path,
    validation: AuthorValidation,
    *,
    fields: tuple[str, ...] = ("status", "submitted_at"),
    members: tuple[DefinitionKey, ...] = (ORDER,),
    authority: HostReadAuthority | None = None,
) -> ModelInspection:
    store, _, ticket, policy = _live(path)
    _grant_structural(store, fields=fields, members=members)
    declared = (
        _structural_authority(fields=fields, members=members) if authority is None else authority
    )
    return inspect_model(validation, declared, policy, ticket, child=CHILD, channel=CHANNEL)


def _groups() -> tuple[ModuleDeclarations, ...]:
    return (
        ModuleDeclarations(Library, (Member, Loan, PrivateNote, Amount, MemberSummary, Archive)),
        ModuleDeclarations(Clinic, (Sample,)),
    )


def _validation() -> AuthorValidation:
    result = validate_modules(*_groups())
    assert result.ok
    return result


def _authority() -> HostReadAuthority:
    return HostReadAuthority(
        resources=(
            HostReadResource(
                MEMBER,
                "inspect.member.read",
                (SCOPE,),
                frozenset({"projection"}),
                {"projection": ("label", "balance")},
            ),
            HostReadResource(
                LOAN,
                "inspect.loan.read",
                (SCOPE,),
                frozenset({"projection"}),
                {"projection": ("note",)},
            ),
            HostReadResource(
                ARCHIVE,
                "inspect.archive.read",
                (SCOPE,),
                frozenset(),
                {},
            ),
        ),
        links=(HostLinkGrant(MEMBER, "loan", LOAN, (SCOPE,)),),
        functions=(HostFunctionGrant(SUMMARY, "inspect.summary.invoke", (SCOPE,)),),
        metadata=(
            HostMetadataGrant(MEMBER, (SCOPE,), ("label", "balance", "loan")),
            HostMetadataGrant(LOAN, (SCOPE,), ("note",)),
            HostMetadataGrant(SUMMARY, (SCOPE,), ("member",)),
            HostMetadataGrant(ARCHIVE, (SCOPE,), ("member",)),
        ),
    )


def _grant_all(authority: AuthorityStore) -> None:
    for definition, action in (
        (MEMBER, "read"),
        (LOAN, "read"),
        (ARCHIVE, "read"),
    ):
        authority.grant_permission(
            SUBJECT, TENANT, "query", definition.identity, action, SCOPE, actor="operator"
        )
    authority.grant_permission(
        SUBJECT, TENANT, "projection", MEMBER.identity, "projection", SCOPE, actor="operator"
    )
    for field in ("label", "balance"):
        authority.grant_permission(
            SUBJECT, TENANT, "projection", MEMBER.identity, field, SCOPE, actor="operator"
        )
    authority.grant_permission(
        SUBJECT, TENANT, "projection", LOAN.identity, "projection", SCOPE, actor="operator"
    )
    authority.grant_permission(
        SUBJECT, TENANT, "projection", LOAN.identity, "note", SCOPE, actor="operator"
    )
    authority.grant_permission(
        SUBJECT, TENANT, "edge", MEMBER.identity, "loan", SCOPE, actor="operator"
    )
    authority.grant_permission(
        SUBJECT, TENANT, "function", SUMMARY.identity, "invoke", SCOPE, actor="operator"
    )
    for key, actions in (
        (MEMBER, ("inspect", "field:label", "field:balance", "field:loan")),
        (LOAN, ("inspect", "field:note")),
        (SUMMARY, ("inspect", "field:member")),
        (ARCHIVE, ("inspect", "field:member")),
    ):
        for action in actions:
            authority.grant_permission(
                SUBJECT, TENANT, METADATA_OPERATION, key.identity, action, SCOPE, actor="operator"
            )


def _live(path: Path) -> tuple[AuthorityStore, SessionRegistry, HostSession, HostPolicyAuthority]:
    authority = AuthorityStore(path)
    authority.initialize()
    authority.create_account(
        SUBJECT, "inspect@example.test", actor="operator", credential_hash="hash"
    )
    authority.create_tenant(TENANT, "Inspect tenant", actor="operator")
    authority.add_membership(SUBJECT, TENANT, actor="operator")
    _grant_all(authority)
    sessions = SessionRegistry(authority)
    ticket = sessions.open(LoginIdentity(SUBJECT, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
    return authority, sessions, ticket, HostPolicyAuthority(sessions)


def _caller_view(
    path: Path,
    validation: AuthorValidation | None = None,
    authority: HostReadAuthority | None = None,
) -> ModelInspection:
    _, _, ticket, policy = _live(path)
    return inspect_model(
        _validation() if validation is None else validation,
        _authority() if authority is None else authority,
        policy,
        ticket,
        child=CHILD,
        channel=CHANNEL,
    )


def test_author_view_reports_owner_export_versions_fields_links_and_behavior() -> None:
    view = describe_authored_model(_validation())

    assert view.diagnostics == ()
    keys = {item.key for item in view.definitions}
    assert keys == {MEMBER, LOAN, PRIVATE, AMOUNT, SUMMARY, ARCHIVE, SAMPLE}
    member = next(item for item in view.definitions if item.key == MEMBER)
    assert member.owner == "inspect.library"
    assert member.exported is True
    fields = {field.name: field for field in member.fields}
    assert fields["label"].type == "str"
    assert fields["balance"].value is not None
    assert fields["balance"].value.identity == AMOUNT.identity
    assert {field.name for field in fields["balance"].value.properties} == {"minor", "currency"}
    assert fields["secret"].type == "str"
    links = {link.name: link for link in member.links}
    assert links["loan"].target == LOAN
    assert links["loan"].direction == "source_to_target"
    assert links["loan"].cardinality == "one"
    assert links["loan"].optionality == "optional"
    assert links["loan"].visibility == "navigable"
    assert links["hidden"].target == PRIVATE
    summary = next(item for item in view.definitions if item.key == SUMMARY)
    assert summary.behavior is not None
    assert summary.behavior.kind == "Function"
    assert summary.behavior.result == "int"
    assert summary.behavior.reads == (MEMBER,)
    archive = next(item for item in view.definitions if item.key == ARCHIVE)
    assert archive.behavior is not None
    assert archive.behavior.commit_requirement == "ATOMIC"
    assert archive.behavior.writes == (MEMBER,)
    assert {item.target for item in archive.dependencies} == {MEMBER}


def test_author_view_keeps_trusted_diagnostics_separate_from_caller_projection(
    tmp_path: Path,
) -> None:
    broken = validate_modules(
        ModuleDeclarations(Library, (Member, Loan, PrivateNote, Amount, MemberSummary, Archive)),
        ModuleDeclarations(Clinic, (DuplicateMember,)),
    )
    assert not broken.ok
    author = describe_authored_model(broken)
    assert author.definitions == ()
    assert author.diagnostics and author.diagnostics[0].code == "duplicate_identity"
    assert author.diagnostics[0].identity == MEMBER.identity

    with pytest.raises(InspectionRefused) as caught:
        _caller_view(tmp_path / "authority.sqlite3", validation=broken)
    assert PRIVATE.identity not in str(caught.value)
    assert (caught.value.code, caught.value.phase) == (
        ErrorCode.DENIED,
        ErrorPhase.PREFLIGHT,
    )


def test_caller_view_omits_ungranted_definitions_fields_edges_and_mapping(tmp_path: Path) -> None:
    view = _caller_view(tmp_path / "authority.sqlite3")
    assert isinstance(view, ModelInspection)
    definitions = view.definitions
    assert {item.key for item in definitions} == {MEMBER, LOAN, SUMMARY, ARCHIVE}

    rendered = repr(view)
    for hidden in (PRIVATE.identity, SAMPLE.identity, "secret", "hidden", "inspect.private_note"):
        assert hidden not in rendered
    for mapping in ("tenant", "scope", "table", "foreign_key", "inspect.member_loan"):
        assert mapping not in rendered

    member = next(item for item in definitions if item.key == MEMBER)
    assert {field.name for field in member.fields} == {"label", "balance"}
    assert [link.name for link in member.links] == ["loan"]
    assert all(item.target != PRIVATE for item in member.dependencies)
    summary = next(item for item in definitions if item.key == SUMMARY)
    assert summary.behavior is not None
    assert [parameter.name for parameter in summary.behavior.parameters] == ["member"]
    assert not hasattr(view, "count") and not hasattr(view, "total")


def test_denied_edge_target_and_field_stay_absent_when_grants_are_partial(tmp_path: Path) -> None:
    path = tmp_path / "authority.sqlite3"
    authority, _, ticket, policy = _live(path)
    authority.revoke_permission(
        SUBJECT, TENANT, METADATA_OPERATION, MEMBER.identity, "field:loan", SCOPE, actor="operator"
    )
    authority.revoke_permission(
        SUBJECT, TENANT, METADATA_OPERATION, LOAN.identity, "inspect", SCOPE, actor="operator"
    )
    partial = inspect_model(
        _validation(), _authority(), policy, ticket, child=CHILD, channel=CHANNEL
    )
    member = next(item for item in partial.definitions if item.key == MEMBER)
    assert member.links == ()
    assert LOAN not in {item.key for item in partial.definitions}

    authority.revoke_permission(
        SUBJECT, TENANT, METADATA_OPERATION, SUMMARY.identity, "inspect", SCOPE, actor="operator"
    )
    assert SUMMARY not in {
        item.key
        for item in inspect_model(
            _validation(), _authority(), policy, ticket, child=CHILD, channel=CHANNEL
        ).definitions
    }


def test_revocation_and_unavailable_session_share_one_redacted_refusal(tmp_path: Path) -> None:
    authority, sessions, ticket, policy = _live(tmp_path / "authority.sqlite3")
    authority.revoke_permission(
        SUBJECT, TENANT, METADATA_OPERATION, MEMBER.identity, "inspect", SCOPE, actor="operator"
    )
    revoked = inspect_model(
        _validation(), _authority(), policy, ticket, child=CHILD, channel=CHANNEL
    )
    assert MEMBER not in {item.key for item in revoked.definitions}
    assert "secret" not in repr(revoked)

    sessions.logout(ticket)
    with pytest.raises(InspectionRefused) as logged_out:
        inspect_model(_validation(), _authority(), policy, ticket, child=CHILD, channel=CHANNEL)
    with pytest.raises(InspectionRefused) as unbound:
        inspect_model(
            _validation(),
            _authority(),
            policy,
            HostSession(),
            child=CHILD,
            channel=CHANNEL,
        )
    assert logged_out.value.args == unbound.value.args
    assert (logged_out.value.code, logged_out.value.phase) == (
        ErrorCode.DENIED,
        ErrorPhase.PREFLIGHT,
    )
    assert MEMBER.identity not in str(logged_out.value)


def test_broad_declared_config_without_live_grants_reveals_nothing(tmp_path: Path) -> None:
    path = tmp_path / "authority.sqlite3"
    _, _, ticket, policy = _live(path)
    broad = replace(
        _authority(),
        resources=_authority().resources
        + (
            HostReadResource(
                PRIVATE,
                "inspect.private.read",
                (SCOPE,),
                frozenset({"projection"}),
                {"projection": ("note",)},
            ),
        ),
        metadata=_authority().metadata + (HostMetadataGrant(PRIVATE, (SCOPE,), ("note",)),),
    )
    view = inspect_model(_validation(), broad, policy, ticket, child=CHILD, channel=CHANNEL)
    assert PRIVATE not in {item.key for item in view.definitions}
    assert PRIVATE.identity not in repr(view)


def test_author_view_reports_interface_specs_and_composition_membership() -> None:
    view = describe_authored_model(_structural_validation())

    assert view.diagnostics == ()
    assert len(view.interfaces) == 1
    interface = view.interfaces[0]
    assert interface.key == REVIEWABLE
    assert interface.owner == "inspect.contract"
    assert interface.exported is True
    assert [
        (item.name, item.type, item.required, item.nullable, item.unit) for item in interface.fields
    ] == [
        ("status", "str", True, False, None),
        ("submitted_at", "datetime", True, False, "utc"),
        ("detail", "str", True, False, None),
    ]

    assert len(view.compositions) == 1
    membership = view.compositions[0]
    assert membership.key == INBOX
    assert membership.owner == "inspect.inbox"
    assert membership.exported is True
    assert membership.contract == REVIEWABLE
    assert membership.members == tuple(sorted((ORDER, EXTRA)))
    assert membership.fingerprint == composition_fingerprint(INBOX, REVIEWABLE, membership.members)


def test_author_view_reports_declaration_diagnostics_for_bad_shape_and_membership() -> None:
    contract = _interface(("status", "submitted_at", "detail"))
    short = _conformer(ORDER, contract, ("status", "submitted_at"), "ShortOrder")
    broken_shape = validate_modules(
        ModuleDeclarations(_module("inspect.contract", (contract,)), (contract,)),
        ModuleDeclarations(_module("inspect.order", (short,)), (short,)),
        ModuleDeclarations(_module("inspect.inbox", (_composition((short,), contract),)), ()),
    )
    shape = describe_authored_model(broken_shape)
    assert not broken_shape.ok
    assert any(
        item.code == "interface_mismatch" and item.identity == ORDER.identity
        for item in shape.diagnostics
    )
    assert shape.interfaces == () and shape.compositions == ()

    good_contract = _interface(("status", "submitted_at"))
    good = _conformer(ORDER, good_contract, ("status", "submitted_at"), "Order")
    empty = _composition((), good_contract)
    broken_membership = validate_modules(
        ModuleDeclarations(_module("inspect.contract", (good_contract,)), (good_contract,)),
        ModuleDeclarations(_module("inspect.order", (good,)), (good,)),
        ModuleDeclarations(_module("inspect.inbox", (empty,)), (empty,)),
    )
    membership = describe_authored_model(broken_membership)
    assert not broken_membership.ok
    assert any(
        item.code == "invalid_composition" and item.identity == INBOX.identity
        for item in membership.diagnostics
    )
    assert membership.compositions == ()


def test_caller_view_reports_exact_interface_and_composition_under_metadata_grants(
    tmp_path: Path,
) -> None:
    view = _structural_view(
        tmp_path / "authority.sqlite3",
        _structural_validation(),
        fields=("status", "submitted_at", "detail"),
        members=(ORDER, EXTRA),
    )
    assert len(view.interfaces) == 1
    assert isinstance(view.interfaces[0], InterfaceView)
    interface = view.interfaces[0]
    assert interface.key == REVIEWABLE
    assert [(item.name, item.type) for item in interface.fields] == [
        ("status", "str"),
        ("submitted_at", "datetime"),
        ("detail", "str"),
    ]
    assert len(view.compositions) == 1
    membership = view.compositions[0]
    assert membership.key == INBOX
    assert membership.contract == REVIEWABLE
    assert membership.members == tuple(sorted((ORDER, EXTRA)))
    assert membership.fingerprint is None
    assert not hasattr(membership, "count") and not hasattr(view, "total")
    order = next(item for item in view.definitions if item.key == ORDER)
    assert {item.target for item in order.dependencies} == {REVIEWABLE}


def test_ungranted_member_matches_absent_inventory(tmp_path: Path) -> None:
    hidden = _structural_view(
        tmp_path / "hidden.sqlite3",
        _structural_validation(members=("order", "extra")),
        members=(ORDER,),
    )
    absent = _structural_view(
        tmp_path / "absent.sqlite3",
        _structural_validation(members=("order",)),
        members=(ORDER,),
    )
    assert repr(hidden) == repr(absent)
    assert EXTRA not in {item.key for item in hidden.definitions}
    assert EXTRA not in hidden.compositions[0].members
    assert all(
        item.target != EXTRA
        for definition in hidden.definitions
        for item in definition.dependencies
    )
    assert EXTRA.identity not in repr(hidden)


def test_ungranted_interface_field_matches_absent_field(tmp_path: Path) -> None:
    hidden = _structural_view(
        tmp_path / "hidden.sqlite3",
        _structural_validation(fields=("status", "submitted_at", "detail")),
    )
    absent = _structural_view(
        tmp_path / "absent.sqlite3",
        _structural_validation(fields=("status", "submitted_at")),
    )
    assert repr(hidden) == repr(absent)
    assert [item.name for item in hidden.interfaces[0].fields] == ["status", "submitted_at"]
    assert "detail" not in repr(hidden)


def test_missing_root_metadata_matches_absent_root(tmp_path: Path) -> None:
    field_names = ("status", "submitted_at")
    authority = HostReadAuthority(
        resources=(),
        links=(),
        metadata=(
            HostMetadataGrant(REVIEWABLE, (SCOPE,), field_names),
            HostMetadataGrant(ORDER, (SCOPE,), field_names),
        ),
    )
    hidden = _structural_view(
        tmp_path / "hidden.sqlite3",
        _structural_validation(members=("order",)),
        authority=authority,
    )
    absent = _structural_view(
        tmp_path / "absent.sqlite3",
        _structural_validation(members=("order",), include_composition=False),
        authority=authority,
    )
    assert repr(hidden) == repr(absent)
    assert hidden.compositions == ()
    assert INBOX.identity not in repr(hidden)


def test_read_and_export_grants_do_not_replace_metadata_and_reverse(tmp_path: Path) -> None:
    path = tmp_path / "authority.sqlite3"
    authority, _, ticket, policy = _live(path)
    for key in (MEMBER, LOAN, SUMMARY, ARCHIVE):
        authority.revoke_permission(
            SUBJECT, TENANT, METADATA_OPERATION, key.identity, "inspect", SCOPE, actor="operator"
        )
    read_only = inspect_model(
        _validation(), _authority(), policy, ticket, child=CHILD, channel=CHANNEL
    )
    assert read_only.definitions == () and read_only.interfaces == ()
    live = _authority().snapshot(
        policy,
        ticket,
        child=CHILD,
        channel=CHANNEL,
        declared={},
        boundary=PrincipalBoundary(policy),
    )
    assert live.read_grant(MEMBER) is not None
    assert live.query_policy(MEMBER) is not None

    authority.grant_permission(
        SUBJECT, TENANT, METADATA_OPERATION, PRIVATE.identity, "inspect", SCOPE, actor="operator"
    )
    authority.grant_permission(
        SUBJECT, TENANT, METADATA_OPERATION, PRIVATE.identity, "field:note", SCOPE, actor="operator"
    )
    metadata_only = HostReadAuthority(
        resources=(), links=(), metadata=(HostMetadataGrant(PRIVATE, (SCOPE,), ("note",)),)
    )
    metadata_view = inspect_model(
        _validation(), metadata_only, policy, ticket, child=CHILD, channel=CHANNEL
    )
    assert [item.key for item in metadata_view.definitions] == [PRIVATE]
    assert next(iter(metadata_view.definitions)).exported is False
    metadata_live = metadata_only.snapshot(
        policy,
        ticket,
        child=CHILD,
        channel=CHANNEL,
        declared={},
        boundary=PrincipalBoundary(policy),
    )
    assert metadata_live.read_grant(PRIVATE) is None
    assert metadata_live.query_policy(PRIVATE) is None
