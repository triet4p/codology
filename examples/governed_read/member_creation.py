"""Host-owned creation input normalization for the exact Library ``Member``.

This boundary turns a caller-supplied logical mapping into the typed values a
later writer consumes. It knows only the one field a creation caller may set
(``label``): an explicit ``label`` must already be a ``str``, and an omitted
``label`` becomes the stored-value default :data:`MEMBER_DEFAULT_LABEL` at
creation time. An explicit ``None`` never triggers the default. Admission
(who may create, for which tenant/scope) and the write itself are separate
concerns; nothing here issues a key, picks a tenant/scope/revision, or writes
a row.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from codology.read.schema import (
    FieldGrant,
    FieldSpec,
    FieldValueRejected,
    LogicalSchema,
    ReadRequest,
    project,
)
from examples.governed_read.model import MEMBER, Member

#: Stored value written when a creation input omits ``label`` entirely. This
#: is a creation-time value only; reads never synthesize it for a missing
#: field.
MEMBER_DEFAULT_LABEL = "unnamed"

_CREATION_FIELDS = frozenset({"label"})

MEMBER_SCHEMA = LogicalSchema(
    MEMBER,
    Member,
    {
        "label": FieldSpec(
            lambda value: type(value) is str,
            required=False,
            default=MEMBER_DEFAULT_LABEL,
        ),
    },
)

# Plumbing for the shared logical validator in :func:`project`, not an actor
# grant: creation admission is checked elsewhere and never inferred from read
# or field authority.
_VALIDATOR_GRANT = FieldGrant(MEMBER, _CREATION_FIELDS)


class MemberCreationInputRejected(FieldValueRejected):
    """A creation input violates the exact ``Member`` field contract."""


@dataclass(frozen=True, slots=True)
class MemberCreationValues:
    """The typed logical values of one normalized ``Member`` creation input."""

    label: str

    def __post_init__(self) -> None:
        if type(self.label) is not str:
            raise MemberCreationInputRejected("member creation input was refused.")


def normalize_member_creation(values: Mapping[str, object]) -> MemberCreationValues:
    """Normalize one creation mapping, or refuse it as a whole.

    Only ``label`` may appear; every other name (including the host-owned
    key, tenant, scope and revision, and the ``loans``/``reservations``
    links) is refused. ``label`` may be omitted (stored as
    :data:`MEMBER_DEFAULT_LABEL`) or given as an exact ``str``; an explicit
    ``None`` is refused and never replaced by the default.
    """
    if not isinstance(cast(object, values), Mapping):
        raise MemberCreationInputRejected("member creation input was refused.")
    for name in cast(Mapping[object, object], values):
        if not isinstance(name, str) or name not in _CREATION_FIELDS:
            raise MemberCreationInputRejected("member creation input was refused.")
    candidate = dict(values)
    if "label" not in candidate:
        candidate["label"] = MEMBER_DEFAULT_LABEL
    try:
        projected = project(
            MEMBER_SCHEMA,
            candidate,
            ReadRequest(("label",)),
            _VALIDATOR_GRANT,
        )
    except FieldValueRejected:
        raise MemberCreationInputRejected("member creation input was refused.") from None
    return MemberCreationValues(label=cast(str, projected.values["label"]))


__all__ = [
    "MEMBER_DEFAULT_LABEL",
    "MEMBER_SCHEMA",
    "MemberCreationInputRejected",
    "MemberCreationValues",
    "normalize_member_creation",
]
