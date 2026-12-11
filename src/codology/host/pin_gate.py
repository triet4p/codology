"""Host contract validation for exact Action revision bindings."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import cast

from codology.actions.binding import BoundAction
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey


def pin_catalog(
    action: DefinitionKey,
    bound: BoundAction,
    linked: LinkedDeclarations,
    revisions: tuple[LinkedDeclarations, ...],
    bindings: Mapping[DefinitionKey, BoundAction],
) -> tuple[tuple[LinkedDeclarations, ...], Mapping[DefinitionKey, BoundAction]]:
    """Freeze the current binding and exact versions usable for stored resumes."""
    if bound.action != action:
        raise ValueError("the binding must name the pinned break-glass action.")
    available = tuple(revisions) or (linked,)
    exact = dict(bindings) or {action: bound}
    if action not in exact or any(
        type(key) is not DefinitionKey
        or not isinstance(cast(object, value), BoundAction)
        or value.action != key
        or key.identity != action.identity
        for key, value in exact.items()
    ):
        raise ValueError("resume bindings must cover exact versions of this action.")
    return available, MappingProxyType(exact)
