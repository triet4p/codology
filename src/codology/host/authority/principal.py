"""The host principal boundary: one verified session becomes one core principal.

The embedded application receives a principal only after the parent-held
session, its child/channel binding, the live account and membership, and the
host-selected operation target have all been rechecked. Identity or authority
fields declared by the caller are refused before a decision is made. Nothing
here calls a business provider or handler; a caller may do so only after
:meth:`PrincipalBoundary.decide` returns.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast, final

from codology.host.authority.policy import (
    HostAuthorityDecision,
    HostPolicyAuthority,
    OperationTarget,
    PolicyRefused,
)
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRefused

BoundaryReason = Literal[
    "self_declared", "binding", "unavailable", "expired", "revoked", "denied", "ambiguous"
]

_NORMALIZE = re.compile(r"[^a-z0-9]")

# Caller-declared identity or authority can never enter the boundary. The
# normalized roots also catch camel/snake/kebab variants and explicit ids.
_FORBIDDEN = frozenset(
    {
        "subject",
        "subjectid",
        "tenant",
        "tenantid",
        "principal",
        "permission",
        "permissions",
        "grant",
        "grants",
        "role",
        "roles",
        "credential",
        "credentials",
        "token",
        "identity",
        "account",
        "accountid",
        "membership",
        "authority",
        "actor",
        "user",
        "username",
        "claim",
        "claims",
        "scope",
        "scopes",
    }
)


class BoundaryRefused(Exception):
    """A uniform refusal; ``reason`` belongs to the protected host audit only."""

    def __init__(self, reason: BoundaryReason) -> None:
        super().__init__("principal boundary refused the call")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class PrincipalDecision:
    """Narrow authority produced only after a fully verified boundary decision."""

    authority: HostAuthorityDecision
    tenant: str
    revision: str


def _reason(value: str) -> BoundaryReason:
    if value == "expired":
        return "expired"
    if value in ("revoked", "identity"):
        return "revoked"
    if value == "binding":
        return "binding"
    if value in ("denied", "ambiguous"):
        return value
    return "unavailable"


@final
class PrincipalBoundary:
    """The single gate from a verified host session to a core principal.

    The policy authority rereads live authority for every decision, so an
    expired, revoked, rebound or unavailable session can no longer yield a
    principal. The independent grant set supplied by the RPC layer is compared
    to the decision as a second binding check.
    """

    def __init__(self, policy: object) -> None:
        if not isinstance(policy, HostPolicyAuthority):
            raise TypeError("a live host policy authority is required.")
        self._policy: HostPolicyAuthority = policy

    def check_declared(self, declared: Mapping[str, object]) -> None:
        """Refuse caller-declared identity or authority before any decision."""
        for key in declared:
            if not isinstance(cast(object, key), str) or (
                _NORMALIZE.sub("", key.lower()) in _FORBIDDEN
            ):
                raise BoundaryRefused("self_declared")

    def decide(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        target: OperationTarget,
        declared: Mapping[str, object],
        grants: SessionGrantSet,
    ) -> PrincipalDecision:
        """Return the mapped principal or refuse before any business call."""
        self.check_declared(declared)
        try:
            authority = self._policy.authorize(ticket, child=child, channel=channel, target=target)
        except PolicyRefused as refused:
            raise BoundaryRefused(_reason(refused.reason)) from None
        except SessionRefused as refused:
            raise BoundaryRefused(_reason(refused.reason)) from None
        if (
            authority.principal.identity != grants.subject
            or authority.principal.tenant != grants.tenant
        ):
            raise BoundaryRefused("binding")
        return PrincipalDecision(
            authority=authority,
            tenant=authority.principal.tenant,
            revision=authority.revision,
        )


__all__ = [
    "BoundaryReason",
    "BoundaryRefused",
    "PrincipalBoundary",
    "PrincipalDecision",
]
