"""Author-facing and authority-gated caller views of one validated model."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from codology.author_inspection import (
    InspectionRefused,
    ModelInspection,
    describe_authored_model,
    inspect_model,
)
from codology.authoring import AuthorValidation, validate_modules
from codology.declarations import (
    Action,
    CommitRequirement,
    Function,
    Link,
    Module,
    ObjectRef,
    ObjectType,
    Value,
)
from codology.errors import ErrorCode, ErrorPhase
from codology.host_authority import AuthorityStore
from codology.host_login import LoginIdentity
from codology.host_policy import HostPolicyAuthority
from codology.host_read_authority import (
    HostFunctionGrant,
    HostLinkGrant,
    HostReadAuthority,
    HostReadResource,
)
from codology.host_session import HostSession, SessionRegistry
from codology.loading import ModuleDeclarations
from codology.snapshot import DefinitionKey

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
        SUBJECT, TENANT, "edge", MEMBER.identity, "loan", SCOPE, actor="operator"
    )
    authority.revoke_permission(
        SUBJECT, TENANT, "query", LOAN.identity, "read", SCOPE, actor="operator"
    )
    partial = inspect_model(
        _validation(), _authority(), policy, ticket, child=CHILD, channel=CHANNEL
    )
    member = next(item for item in partial.definitions if item.key == MEMBER)
    assert member.links == ()
    assert LOAN not in {item.key for item in partial.definitions}

    authority.revoke_permission(
        SUBJECT, TENANT, "function", SUMMARY.identity, "invoke", SCOPE, actor="operator"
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
        SUBJECT, TENANT, "query", MEMBER.identity, "read", SCOPE, actor="operator"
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
    )
    view = inspect_model(_validation(), broad, policy, ticket, child=CHILD, channel=CHANNEL)
    assert PRIVATE not in {item.key for item in view.definitions}
    assert PRIVATE.identity not in repr(view)
