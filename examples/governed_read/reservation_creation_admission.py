"""Host admission for creating the exact Library ``Reservation``.

Admission is a host-internal provisioning check, not a consumer API: it
rechecks a verified session through the live host principal boundary for one
exact capability — operation ``write``, action ``create`` on the exact
``Reservation`` definition, in the session's tenant and one admitted scope.
The tenant, subject and scope carried by the returned context come from that
live decision, never from caller-declared identity, grants or permissions,
and a caller-declared authority mapping is refused outright. Read authority
never implies creation authority, and creation admission grants no read
authority.

A successful call returns only the internal
:class:`ReservationCreationAdmission` context a later writer consumes
(normalized values including the exact ``Member`` owner key and the optional
``Book`` key, exact definition, tenant, scope, subject and the host-owned
initial revision). It issues no key, writes no row and returns no creation
result; whether that Member (and, when named, that Book) currently exists,
is active and shares the admitted tenant and scope is proven by the writer
at the storage boundary. Every refusal — reader-only actor, missing or
unavailable authority, wrong tenant/scope/definition, or claimed host
privileges — raises the same value-free
:class:`ReservationCreationAdmissionRefused` without chaining the underlying
reason.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import NoReturn, cast

from codology.host.authority.policy import OperationTarget, PermissionClaim, PolicyRefused
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRefused
from codology.model.snapshot import DefinitionKey
from examples.governed_read.model import RESERVATION
from examples.governed_read.reservation_creation import ReservationCreationValues

#: The host operation admission checks; creation is a write, never a query.
RESERVATION_CREATE_OPERATION = "write"
#: The grant action naming the creation capability on ``Reservation``.
RESERVATION_CREATE_ACTION = "create"
#: The exact permission string a creation grant carries.
RESERVATION_CREATE_PERMISSION = f"{RESERVATION.identity}.create"
#: Initial revision the host assigns to a newly created ``Reservation``.
RESERVATION_INITIAL_REVISION = 1

_REFUSAL = "reservation creation was refused."

# Only :func:`admit_reservation_creation` holds this token, so an admission
# context cannot be assembled from caller-declared facts; the writer
# revalidates it through :func:`require_reservation_creation_admission`
# before consuming it.
_ADMISSION_TOKEN = object()


class ReservationCreationAdmissionRefused(Exception):
    """A uniform, value-free refusal of one ``Reservation`` creation admission."""

    def __init__(self) -> None:
        super().__init__(_REFUSAL)


def _refuse() -> NoReturn:
    raise ReservationCreationAdmissionRefused()


def _checked_text(value: object) -> bool:
    return (
        type(value) is str
        and bool(value)
        and value == value.strip()
        and "*" not in value
        and all(ord(character) >= 0x20 and ord(character) != 0x7F for character in value)
    )


@dataclass(frozen=True, slots=True)
class ReservationCreationAdmission:
    """Internal creation context produced only by host admission.

    Carries host-verified facts for the writer that follows: the exact
    ``Reservation`` definition, the live session's tenant and admitted
    scope, the admitted subject, the normalized creation values and the
    host-owned initial revision. It is not a creation result: no key is
    issued and no row is written by admission.
    """

    definition: DefinitionKey
    tenant: str
    scope: str
    subject: str
    values: ReservationCreationValues
    initial_revision: int
    _origin_token: object = field(default=None, repr=False, compare=False, kw_only=True)

    def __post_init__(self) -> None:
        if (
            self._origin_token is not _ADMISSION_TOKEN
            or type(self.definition) is not DefinitionKey
            or self.definition != RESERVATION
            or not _checked_text(self.tenant)
            or not _checked_text(self.scope)
            or not _checked_text(self.subject)
            or type(self.values) is not ReservationCreationValues
            or type(self.initial_revision) is not int
            or self.initial_revision != RESERVATION_INITIAL_REVISION
        ):
            raise ReservationCreationAdmissionRefused()


def require_reservation_creation_admission(
    candidate: object,
) -> ReservationCreationAdmission:
    """Revalidate an admission context before a writer consumes it."""
    if type(candidate) is not ReservationCreationAdmission:
        raise ReservationCreationAdmissionRefused()
    admission = candidate
    return ReservationCreationAdmission(
        definition=admission.definition,
        tenant=admission.tenant,
        scope=admission.scope,
        subject=admission.subject,
        values=admission.values,
        initial_revision=admission.initial_revision,
        _origin_token=_ADMISSION_TOKEN,
    )


def admit_reservation_creation(
    *,
    boundary: PrincipalBoundary,
    ticket: HostSession,
    child: str,
    channel: str,
    grants: SessionGrantSet,
    values: ReservationCreationValues,
    tenant: object,
    scope: object,
    definition: object = RESERVATION,
    declared: Mapping[str, object] | None = None,
) -> ReservationCreationAdmission:
    """Admit one ``Reservation`` creation for the exact tenant/scope/definition.

    ``tenant``, ``scope`` and ``definition`` name the requested destination;
    admission succeeds only when they match the live session's tenant, one
    scope granted for the exact creation capability, and the exact
    ``Reservation`` definition. Identity and grants are never accepted from
    the caller: the session ticket is rechecked against live authority, and
    any caller-declared authority in ``declared`` refuses the call. Refusal
    is uniform and discloses nothing about grants, tenants or existing rows.
    """
    if type(values) is not ReservationCreationValues:
        _refuse()
    if type(definition) is not DefinitionKey or definition != RESERVATION:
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
                operation=RESERVATION_CREATE_OPERATION,
                definition=RESERVATION,
                claims=(
                    PermissionClaim(
                        RESERVATION.identity,
                        RESERVATION_CREATE_ACTION,
                        RESERVATION_CREATE_PERMISSION,
                    ),
                ),
                scopes=(scope,),
            ),
            declared={} if declared is None else declared,
            grants=grants,
        )
    except (BoundaryRefused, PolicyRefused, SessionRefused, TypeError, ValueError):
        raise ReservationCreationAdmissionRefused() from None
    authority = decision.authority
    if (
        decision.tenant != tenant
        or authority.principal.tenant != tenant
        or authority.operation != RESERVATION_CREATE_OPERATION
        or authority.read_grant.definition != RESERVATION
        or tuple(authority.read_grant.scopes) != (scope,)
        or tuple(authority.scopes) != (scope,)
    ):
        _refuse()
    return ReservationCreationAdmission(
        definition=RESERVATION,
        tenant=decision.tenant,
        scope=scope,
        subject=authority.principal.identity,
        values=values,
        initial_revision=RESERVATION_INITIAL_REVISION,
        _origin_token=_ADMISSION_TOKEN,
    )


__all__ = [
    "RESERVATION_CREATE_ACTION",
    "RESERVATION_CREATE_OPERATION",
    "RESERVATION_CREATE_PERMISSION",
    "RESERVATION_INITIAL_REVISION",
    "ReservationCreationAdmission",
    "ReservationCreationAdmissionRefused",
    "admit_reservation_creation",
    "require_reservation_creation_admission",
]
