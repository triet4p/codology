"""Focused checks for exact ``Member`` creation admission on real host authority."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import cast

import pytest

from codology.host.authority.login import LoginIdentity
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.records import PermissionGrant
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.model.snapshot import DefinitionKey
from examples.governed_read import model, wiring
from examples.governed_read.mapping import SCOPE, TENANT, observe
from examples.governed_read.member_creation import (
    MEMBER_DEFAULT_LABEL,
    MemberCreationValues,
    normalize_member_creation,
)
from examples.governed_read.member_creation_admission import (
    MEMBER_CREATE_ACTION,
    MEMBER_CREATE_OPERATION,
    MEMBER_CREATE_PERMISSION,
    MEMBER_INITIAL_REVISION,
    MemberCreationAdmission,
    MemberCreationAdmissionRefused,
    admit_member_creation,
    require_member_creation_admission,
)
from examples.governed_read.model import BOOK, MEMBER
from examples.governed_read.wiring import CHANNEL, CHILD, SUBJECT

CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
REFUSAL = "member creation was refused."


def _provision_creator(
    host: wiring.ExampleHost,
) -> tuple[HostSession, SessionGrantSet]:
    """Give one actor only the exact Member creation grant, on live authority."""
    host.authority.create_account(
        CREATOR,
        "guide-creator@example.test",
        actor="operator",
        credential_hash="local-test-hash",
    )
    host.authority.add_membership(CREATOR, TENANT, actor="operator")
    host.authority.grant_permission(
        CREATOR,
        TENANT,
        MEMBER_CREATE_OPERATION,
        MEMBER.identity,
        MEMBER_CREATE_ACTION,
        SCOPE,
        actor="operator",
    )
    ticket = host.registry.open(
        LoginIdentity(CREATOR, 1), tenant=TENANT, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
    )
    grants = host.registry.authorize(ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL)
    return ticket, grants


_DEFAULT: object = object()


def _admit(
    host: wiring.ExampleHost,
    *,
    ticket: object,
    grants: object,
    child: object = CREATOR_CHILD,
    channel: object = CREATOR_CHANNEL,
    values: object = _DEFAULT,
    tenant: object = TENANT,
    scope: object = SCOPE,
    definition: object = MEMBER,
    declared: object = _DEFAULT,
    boundary: object = _DEFAULT,
) -> MemberCreationAdmission:
    return admit_member_creation(
        boundary=cast(
            PrincipalBoundary,
            PrincipalBoundary(host.policy) if boundary is _DEFAULT else boundary,
        ),
        ticket=cast(HostSession, ticket),
        child=cast(str, child),
        channel=cast(str, channel),
        grants=cast(SessionGrantSet, grants),
        values=cast(
            MemberCreationValues,
            normalize_member_creation({}) if values is _DEFAULT else values,
        ),
        tenant=tenant,
        scope=scope,
        definition=definition,
        declared=None if declared is _DEFAULT else cast(dict[str, object], declared),
    )


def test_exact_creator_is_admitted_without_any_write(tmp_path: Path) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    ticket, grants = _provision_creator(host)
    before = observe(host.database)

    context = _admit(host, ticket=ticket, grants=grants, values=normalize_member_creation({}))

    assert context.definition == MEMBER
    assert (context.tenant, context.scope, context.subject) == (TENANT, SCOPE, CREATOR)
    assert context.values == MemberCreationValues(label=MEMBER_DEFAULT_LABEL)
    assert context.initial_revision == MEMBER_INITIAL_REVISION == 1
    assert observe(host.database) == before
    with pytest.raises(FrozenInstanceError):
        context.tenant = "tenant-other"  # pyright: ignore[reportAttributeAccessIssue]
    assert require_member_creation_admission(context) == context


def test_explicit_label_is_carried_into_the_context(tmp_path: Path) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    ticket, grants = _provision_creator(host)
    before = observe(host.database)

    context = _admit(
        host,
        ticket=ticket,
        grants=grants,
        values=normalize_member_creation({"label": "member-nine"}),
    )

    assert context.values == MemberCreationValues(label="member-nine")
    assert observe(host.database) == before


def test_reader_only_actor_is_refused_without_disclosure_or_write(tmp_path: Path) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    before = observe(host.database)

    with pytest.raises(MemberCreationAdmissionRefused) as excinfo:
        _admit(host, ticket=host.session, grants=host.grants, child=CHILD, channel=CHANNEL)

    _assert_uniform(excinfo)
    assert observe(host.database) == before


@pytest.mark.parametrize(
    "override",
    [
        {"tenant": "tenant-other"},
        {"tenant": None},
        {"tenant": 7},
        {"scope": "scope-other"},
        {"scope": None},
        {"scope": ""},
        {"scope": "scope-*"},
        {"definition": BOOK},
        {"definition": DefinitionKey(MEMBER.identity, "9.9.9")},
        {"definition": MEMBER.identity},
    ],
    ids=(
        "other-tenant",
        "none-tenant",
        "int-tenant",
        "other-scope",
        "none-scope",
        "empty-scope",
        "wildcard-scope",
        "book-definition",
        "wrong-member-version",
        "text-definition",
    ),
)
def test_wrong_destination_is_refused_without_write(
    tmp_path: Path, override: dict[str, object]
) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    ticket, grants = _provision_creator(host)
    before = observe(host.database)

    with pytest.raises(MemberCreationAdmissionRefused) as excinfo:
        _admit(host, ticket=ticket, grants=grants, **override)

    _assert_uniform(excinfo)
    assert observe(host.database) == before


def test_declared_host_privileges_are_refused_even_for_a_granted_actor(
    tmp_path: Path,
) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    ticket, grants = _provision_creator(host)
    before = observe(host.database)

    with pytest.raises(MemberCreationAdmissionRefused) as excinfo:
        _admit(
            host,
            ticket=ticket,
            grants=grants,
            declared={
                "tenant": TENANT,
                "permission": MEMBER_CREATE_PERMISSION,
                "actor": "operator",
            },
        )

    _assert_uniform(excinfo)
    assert observe(host.database) == before


def test_forged_grant_record_does_not_substitute_live_authority(tmp_path: Path) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    before = observe(host.database)
    forged = SessionGrantSet(
        subject=SUBJECT,
        tenant=TENANT,
        membership_incarnation=1,
        roles=(),
        permissions=(
            PermissionGrant(
                membership_id=0,
                incarnation=1,
                operation=MEMBER_CREATE_OPERATION,
                definition=MEMBER.identity,
                action=MEMBER_CREATE_ACTION,
                scope=SCOPE,
            ),
        ),
    )

    with pytest.raises(MemberCreationAdmissionRefused) as excinfo:
        _admit(host, ticket=host.session, grants=forged, child=CHILD, channel=CHANNEL)

    _assert_uniform(excinfo)
    assert observe(host.database) == before


def test_revoked_creation_grant_is_refused_on_the_next_live_check(tmp_path: Path) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    ticket, _grants = _provision_creator(host)
    host.authority.revoke_permission(
        CREATOR,
        TENANT,
        MEMBER_CREATE_OPERATION,
        MEMBER.identity,
        MEMBER_CREATE_ACTION,
        SCOPE,
        actor="operator",
    )
    grants = host.registry.authorize(ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL)
    before = observe(host.database)

    with pytest.raises(MemberCreationAdmissionRefused) as excinfo:
        _admit(host, ticket=ticket, grants=grants)

    _assert_uniform(excinfo)
    assert observe(host.database) == before


def test_unavailable_and_missing_authority_is_refused(tmp_path: Path) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    ticket, grants = _provision_creator(host)
    before = observe(host.database)

    with pytest.raises(MemberCreationAdmissionRefused) as excinfo:
        _admit(host, ticket=object(), grants=grants)
    _assert_uniform(excinfo)

    with pytest.raises(MemberCreationAdmissionRefused) as excinfo:
        _admit(host, ticket=ticket, grants=grants, boundary=cast(object, None))
    _assert_uniform(excinfo)

    host.registry.logout(ticket)
    with pytest.raises(MemberCreationAdmissionRefused) as excinfo:
        _admit(host, ticket=ticket, grants=grants)
    _assert_uniform(excinfo)
    assert observe(host.database) == before


def test_wrong_session_binding_is_refused(tmp_path: Path) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    ticket, grants = _provision_creator(host)
    before = observe(host.database)

    with pytest.raises(MemberCreationAdmissionRefused) as excinfo:
        _admit(host, ticket=ticket, grants=grants, child="guide-other-child")

    _assert_uniform(excinfo)
    assert observe(host.database) == before


def test_untyped_creation_values_are_refused(tmp_path: Path) -> None:
    host = wiring.build(tmp_path, model.LIBRARY)
    ticket, grants = _provision_creator(host)
    before = observe(host.database)

    with pytest.raises(MemberCreationAdmissionRefused) as excinfo:
        _admit(host, ticket=ticket, grants=grants, values={"label": "x", "tenant": TENANT})

    _assert_uniform(excinfo)
    assert observe(host.database) == before


def test_admission_context_cannot_be_assembled_from_claimed_facts() -> None:
    with pytest.raises(MemberCreationAdmissionRefused) as excinfo:
        MemberCreationAdmission(
            definition=MEMBER,
            tenant=TENANT,
            scope=SCOPE,
            subject=CREATOR,
            values=MemberCreationValues(label=MEMBER_DEFAULT_LABEL),
            initial_revision=1,
        )
    _assert_uniform(excinfo)
    with pytest.raises(MemberCreationAdmissionRefused):
        require_member_creation_admission(object())


def _assert_uniform(excinfo: pytest.ExceptionInfo[MemberCreationAdmissionRefused]) -> None:
    assert str(excinfo.value) == REFUSAL
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None or excinfo.value.__suppress_context__
    for disclosed in (TENANT, SCOPE, CREATOR, SUBJECT, MEMBER.identity, MEMBER_CREATE_PERMISSION):
        assert disclosed not in str(excinfo.value)
