"""Authority-gated caller view of one validated declaration graph.

The host reads one live grant snapshot through its policy and session path and
projects only permitted definitions, Interface fields, Composition members,
directed Link edges, dependencies and behavior metadata. Row and export grants
never stand in for metadata permission. A denied, private or unavailable item
is absent; no name, edge, physical mapping, count, digest or existence
indicator is emitted for it. The representation and projection rules are shared
with the author view through ``codology.author.inspection``.

This is an experimental embedded Python value. There is no CLI, wire format,
serialization contract or stability promise, no handler execution and no
business-row access. Grants are never accepted from the caller: the snapshot is
read afresh on every call, so revocation is visible immediately.
"""

from __future__ import annotations

from typing import cast

from codology.author.inspection import (
    ModelInspection,
    _Context,  # pyright: ignore[reportPrivateUsage]
    _definitions,  # pyright: ignore[reportPrivateUsage]
    _structural,  # pyright: ignore[reportPrivateUsage]
)
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.authority.policy import HostPolicyAuthority, PolicyRefused
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession
from codology.host.read.authority import HostReadAuthority, HostReadSnapshot
from codology.model.snapshot import DefinitionKey
from codology.model.validation import AuthorValidation


class InspectionRefused(CodologyError):
    """Uniform caller-facing refusal; it names no reason, target or grant."""

    def __init__(self) -> None:
        super().__init__(ErrorCode.DENIED, ErrorPhase.PREFLIGHT)


def _caller_context(live: HostReadSnapshot) -> _Context:
    """Project only items backed by live, independent metadata grants."""

    def permits(key: DefinitionKey) -> bool:
        return live.permits_metadata(key)

    def permits_field(key: DefinitionKey, name: str) -> bool:
        return live.permits_metadata_field(key, name)

    def permits_member(root: DefinitionKey, member: DefinitionKey) -> bool:
        return live.permits_metadata_member(root, member)

    def permits_link(source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return permits_field(source, name) and permits(target)

    return _Context(
        permits=permits,
        permits_field=permits_field,
        permits_member=permits_member,
        permits_link=permits_link,
    )


def inspect_model(
    validation: AuthorValidation,
    authority: HostReadAuthority,
    policy: HostPolicyAuthority,
    ticket: HostSession,
    *,
    child: object,
    channel: object,
) -> ModelInspection:
    """Project one validated model under one freshly read host authority set.

    The caller supplies only the host-owned policy, session ticket and binding;
    no grant, principal, identity or authority snapshot is accepted from it.
    Denied, private and unavailable definitions, fields, edges and targets are
    omitted. Any authority, binding or model failure is the same uniform
    refusal, so a caller cannot distinguish denial from absence.
    """
    if not isinstance(cast(object, validation), AuthorValidation):
        raise TypeError("inspect_model() expects an AuthorValidation result.")
    if not isinstance(cast(object, authority), HostReadAuthority):
        raise TypeError("inspect_model() expects a HostReadAuthority declaration.")
    if not isinstance(cast(object, policy), HostPolicyAuthority):
        raise TypeError("inspect_model() expects a host policy authority.")
    if not isinstance(cast(object, ticket), HostSession):
        raise TypeError("inspect_model() expects the host-issued session ticket.")
    try:
        live = authority.snapshot(
            policy,
            ticket,
            child=child,
            channel=channel,
            declared={},
            boundary=PrincipalBoundary(policy),
        )
    except (PolicyRefused, BoundaryRefused, TypeError, ValueError):
        raise InspectionRefused() from None
    if not validation.ok or validation.snapshot is None or validation.linked is None:
        raise InspectionRefused()
    context = _caller_context(live)
    interfaces, compositions = _structural(validation, context)
    return ModelInspection(_definitions(validation, context), interfaces, compositions)


__all__ = ["InspectionRefused", "inspect_model"]
