"""Host admission for creating the exact Library ``Book``.

Admission is a host-internal provisioning check, not a consumer API: it
rechecks a verified session through the live host principal boundary for one
exact capability — operation ``write``, action ``create`` on the exact
``Book`` definition, in the session's tenant and one admitted scope. The
tenant, subject and scope carried by the returned context come from that live
decision, never from caller-declared identity, grants or permissions, and a
caller-declared authority mapping is refused outright. Read authority never
implies creation authority, and creation admission grants no read authority.

A successful call returns only the internal :class:`BookCreationAdmission`
context a later writer consumes (normalized values, exact definition, tenant,
scope, subject and the host-owned initial revision). It issues no key, writes
no row and returns no creation result. Every refusal — reader-only actor,
missing or unavailable authority, wrong tenant/scope/definition, or claimed
host privileges — raises the same value-free
:class:`BookCreationAdmissionRefused` without chaining the underlying reason.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import NoReturn, cast

from codology.host.authority.policy import OperationTarget, PermissionClaim, PolicyRefused
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRefused
from codology.model.snapshot import DefinitionKey
from examples.governed_read.book_creation import BookCreationValues
from examples.governed_read.model import BOOK

#: The host operation admission checks; creation is a write, never a query.
BOOK_CREATE_OPERATION = "write"
#: The grant action naming the creation capability on ``Book``.
BOOK_CREATE_ACTION = "create"
#: The exact permission string a creation grant carries.
BOOK_CREATE_PERMISSION = f"{BOOK.identity}.create"
#: Initial revision the host assigns to a newly created ``Book``.
BOOK_INITIAL_REVISION = 1

_REFUSAL = "book creation was refused."

# Only :func:`admit_book_creation` holds this token, so an admission context
# cannot be assembled from caller-declared facts; the writer revalidates it
# through :func:`require_book_creation_admission` before consuming it.
_ADMISSION_TOKEN = object()


class BookCreationAdmissionRefused(Exception):
    """A uniform, value-free refusal of one ``Book`` creation admission."""

    def __init__(self) -> None:
        super().__init__(_REFUSAL)


def _refuse() -> NoReturn:
    raise BookCreationAdmissionRefused()


def _checked_text(value: object) -> bool:
    return (
        type(value) is str
        and bool(value)
        and value == value.strip()
        and "*" not in value
        and all(ord(character) >= 0x20 and ord(character) != 0x7F for character in value)
    )


@dataclass(frozen=True, slots=True)
class BookCreationAdmission:
    """Internal creation context produced only by host admission.

    Carries host-verified facts for the writer that follows: the exact
    ``Book`` definition, the live session's tenant and admitted scope, the
    admitted subject, the normalized creation values and the host-owned
    initial revision. It is not a creation result: no key is issued and no
    row is written by admission.
    """

    definition: DefinitionKey
    tenant: str
    scope: str
    subject: str
    values: BookCreationValues
    initial_revision: int
    _origin_token: object = field(default=None, repr=False, compare=False, kw_only=True)

    def __post_init__(self) -> None:
        if (
            self._origin_token is not _ADMISSION_TOKEN
            or type(self.definition) is not DefinitionKey
            or self.definition != BOOK
            or not _checked_text(self.tenant)
            or not _checked_text(self.scope)
            or not _checked_text(self.subject)
            or type(self.values) is not BookCreationValues
            or type(self.initial_revision) is not int
            or self.initial_revision != BOOK_INITIAL_REVISION
        ):
            raise BookCreationAdmissionRefused()


def require_book_creation_admission(candidate: object) -> BookCreationAdmission:
    """Revalidate an admission context before a writer consumes it."""
    if type(candidate) is not BookCreationAdmission:
        raise BookCreationAdmissionRefused()
    admission = candidate
    return BookCreationAdmission(
        definition=admission.definition,
        tenant=admission.tenant,
        scope=admission.scope,
        subject=admission.subject,
        values=admission.values,
        initial_revision=admission.initial_revision,
        _origin_token=_ADMISSION_TOKEN,
    )


def admit_book_creation(
    *,
    boundary: PrincipalBoundary,
    ticket: HostSession,
    child: str,
    channel: str,
    grants: SessionGrantSet,
    values: BookCreationValues,
    tenant: object,
    scope: object,
    definition: object = BOOK,
    declared: Mapping[str, object] | None = None,
) -> BookCreationAdmission:
    """Admit one ``Book`` creation for the exact tenant/scope/definition.

    ``tenant``, ``scope`` and ``definition`` name the requested destination;
    admission succeeds only when they match the live session's tenant, one
    scope granted for the exact creation capability, and the exact ``Book``
    definition. Identity and grants are never accepted from the caller: the
    session ticket is rechecked against live authority, and any
    caller-declared authority in ``declared`` refuses the call. Refusal is
    uniform and discloses nothing about grants, tenants or existing rows.
    """
    if type(values) is not BookCreationValues:
        _refuse()
    if type(definition) is not DefinitionKey or definition != BOOK:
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
                operation=BOOK_CREATE_OPERATION,
                definition=BOOK,
                claims=(
                    PermissionClaim(BOOK.identity, BOOK_CREATE_ACTION, BOOK_CREATE_PERMISSION),
                ),
                scopes=(scope,),
            ),
            declared={} if declared is None else declared,
            grants=grants,
        )
    except (BoundaryRefused, PolicyRefused, SessionRefused, TypeError, ValueError):
        raise BookCreationAdmissionRefused() from None
    authority = decision.authority
    if (
        decision.tenant != tenant
        or authority.principal.tenant != tenant
        or authority.operation != BOOK_CREATE_OPERATION
        or authority.read_grant.definition != BOOK
        or tuple(authority.read_grant.scopes) != (scope,)
        or tuple(authority.scopes) != (scope,)
    ):
        _refuse()
    return BookCreationAdmission(
        definition=BOOK,
        tenant=decision.tenant,
        scope=scope,
        subject=authority.principal.identity,
        values=values,
        initial_revision=BOOK_INITIAL_REVISION,
        _origin_token=_ADMISSION_TOKEN,
    )


__all__ = [
    "BOOK_CREATE_ACTION",
    "BOOK_CREATE_OPERATION",
    "BOOK_CREATE_PERMISSION",
    "BOOK_INITIAL_REVISION",
    "BookCreationAdmission",
    "BookCreationAdmissionRefused",
    "admit_book_creation",
    "require_book_creation_admission",
]
