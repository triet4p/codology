"""Host admission for creating the exact Library ``Member``.

Admission is a host-internal provisioning check, not a consumer API: it
rechecks a verified session through the live host principal boundary for one
exact capability — operation ``write``, action ``create`` on the exact
``Member`` definition, in the session's tenant and one admitted scope. The
tenant, subject and scope carried by the returned context come from that live
decision, never from caller-declared identity, grants or permissions, and a
caller-declared authority mapping is refused outright. Read authority never
implies creation authority, and creation admission grants no read authority.

A successful call returns only the internal :class:`MemberCreationAdmission`
context a later writer consumes (normalized values, exact definition,
tenant, scope, subject and the host-owned initial revision). It issues no
key, writes no row and returns no creation result. Every refusal —
reader-only actor, missing or unavailable authority, wrong
tenant/scope/definition, or claimed host privileges — raises the same
value-free :class:`MemberCreationAdmissionRefused` without chaining the
underlying reason.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import NoReturn, cast

from codology.host.authority.policy import OperationTarget, PermissionClaim, PolicyRefused
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRefused
from codology.model.snapshot import DefinitionKey
from examples.governed_read.member_creation import MemberCreationValues
from examples.governed_read.model import MEMBER

#: The host operation admission checks; creation is a write, never a query.
MEMBER_CREATE_OPERATION = "write"
#: The grant action naming the creation capability on ``Member``.
MEMBER_CREATE_ACTION = "create"
#: The exact permission string a creation grant carries.
MEMBER_CREATE_PERMISSION = f"{MEMBER.identity}.create"
#: Initial revision the host assigns to a newly created ``Member``.
MEMBER_INITIAL_REVISION = 1

_REFUSAL = "member creation was refused."

# Only :func:`admit_member_creation` holds this token, so an admission context
# cannot be assembled from caller-declared facts; the writer revalidates it
# through :func:`require_member_creation_admission` before consuming it.
_ADMISSION_TOKEN = object()


class MemberCreationAdmissionRefused(Exception):
    """A uniform, value-free refusal of one ``Member`` creation admission."""

    def __init__(self) -> None:
        super().__init__(_REFUSAL)


def _refuse() -> NoReturn:
    raise MemberCreationAdmissionRefused()


def _checked_text(value: object) -> bool:
    return (
        type(value) is str
        and bool(value)
        and value == value.strip()
        and "*" not in value
        and all(ord(character) >= 0x20 and ord(character) != 0x7F for character in value)
    )


@dataclass(frozen=True, slots=True)
class MemberCreationAdmission:
    """Internal creation context produced only by host admission.

    Carries host-verified facts for the writer that follows: the exact
    ``Member`` definition, the live session's tenant and admitted scope, the
    admitted subject, the normalized creation values and the host-owned
    initial revision. It is not a creation result: no key is issued and no
    row is written by admission.
    """

    definition: DefinitionKey
    tenant: str
    scope: str
    subject: str
    values: MemberCreationValues
    initial_revision: int
    _origin_token: object = field(default=None, repr=False, compare=False, kw_only=True)

    def __post_init__(self) -> None:
        if (
            self._origin_token is not _ADMISSION_TOKEN
            or type(self.definition) is not DefinitionKey
            or self.definition != MEMBER
            or not _checked_text(self.tenant)
            or not _checked_text(self.scope)
            or not _checked_text(self.subject)
            or type(self.values) is not MemberCreationValues
            or type(self.initial_revision) is not int
            or self.initial_revision != MEMBER_INITIAL_REVISION
        ):
            raise MemberCreationAdmissionRefused()


def require_member_creation_admission(candidate: object) -> MemberCreationAdmission:
    """Revalidate an admission context before a writer consumes it."""
    if type(candidate) is not MemberCreationAdmission:
        raise MemberCreationAdmissionRefused()
    admission = candidate
    return MemberCreationAdmission(
        definition=admission.definition,
        tenant=admission.tenant,
        scope=admission.scope,
        subject=admission.subject,
        values=admission.values,
        initial_revision=admission.initial_revision,
        _origin_token=_ADMISSION_TOKEN,
    )


def admit_member_creation(
    *,
    boundary: PrincipalBoundary,
    ticket: HostSession,
    child: str,
    channel: str,
    grants: SessionGrantSet,
    values: MemberCreationValues,
    tenant: object,
    scope: object,
    definition: object = MEMBER,
    declared: Mapping[str, object] | None = None,
) -> MemberCreationAdmission:
    """Admit one ``Member`` creation for the exact tenant/scope/definition.

    ``tenant``, ``scope`` and ``definition`` name the requested destination;
    admission succeeds only when they match the live session's tenant, one
    scope granted for the exact creation capability, and the exact ``Member``
    definition. Identity and grants are never accepted from the caller: the
    session ticket is rechecked against live authority, and any
    caller-declared authority in ``declared`` refuses the call. Refusal is
    uniform and discloses nothing about grants, tenants or existing rows.
    """
    if type(values) is not MemberCreationValues:
        _refuse()
    if type(definition) is not DefinitionKey or definition != MEMBER:
        _refuse()
    if type(tenant) is not str or type(scope) is not str:
        _refuse()
    if not isinstance(cast(object, boundary), PrincipalBoundary):
        _refuse()
    if not isinstance(cast(object, grants), SessionGrantSet):
        _refuse()
    try:
        decision = boundary.decide(
            ticket,
            child=child,
            channel=channel,
            target=OperationTarget(
                operation=MEMBER_CREATE_OPERATION,
                definition=MEMBER,
                claims=(
                    PermissionClaim(
                        MEMBER.identity, MEMBER_CREATE_ACTION, MEMBER_CREATE_PERMISSION
                    ),
                ),
                scopes=(scope,),
            ),
            declared={} if declared is None else declared,
            grants=grants,
        )
    except (BoundaryRefused, PolicyRefused, SessionRefused, TypeError, ValueError):
        raise MemberCreationAdmissionRefused() from None
    authority = decision.authority
    if (
        decision.tenant != tenant
        or authority.principal.tenant != tenant
        or authority.operation != MEMBER_CREATE_OPERATION
        or authority.read_grant.definition != MEMBER
        or tuple(authority.read_grant.scopes) != (scope,)
        or tuple(authority.scopes) != (scope,)
    ):
        _refuse()
    return MemberCreationAdmission(
        definition=MEMBER,
        tenant=decision.tenant,
        scope=scope,
        subject=authority.principal.identity,
        values=values,
        initial_revision=MEMBER_INITIAL_REVISION,
        _origin_token=_ADMISSION_TOKEN,
    )


__all__ = [
    "MEMBER_CREATE_ACTION",
    "MEMBER_CREATE_OPERATION",
    "MEMBER_CREATE_PERMISSION",
    "MEMBER_INITIAL_REVISION",
    "MemberCreationAdmission",
    "MemberCreationAdmissionRefused",
    "admit_member_creation",
    "require_member_creation_admission",
]
