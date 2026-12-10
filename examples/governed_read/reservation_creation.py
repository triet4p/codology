"""Host-owned creation input normalization for the exact Library ``Reservation``.

This boundary turns a caller-supplied logical mapping into the typed values
a later writer consumes. It knows only the facts a creation caller may
supply: a required non-null ``label``, the exact ``Member`` key the
reservation belongs to, and an optional exact ``Book`` key named by the
``book`` link. The ``book`` edge is declared ``one``/``optional``, so an
absent ``book`` and an explicit ``None`` both normalize to no book; a
present value must be the canonical key of a ``Book``. Admission (who may
create, for which tenant/scope) and the write itself are separate concerns;
nothing here issues a key, picks a tenant/scope/revision, or writes a row.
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
from examples.governed_read.model import RESERVATION, Reservation

_CREATION_FIELDS = frozenset({"label", "member", "book"})

RESERVATION_SCHEMA = LogicalSchema(
    RESERVATION,
    Reservation,
    {
        "label": FieldSpec(lambda value: type(value) is str),
    },
)

# Plumbing for the shared logical validator in :func:`project`, not an actor
# grant: creation admission is checked elsewhere and never inferred from read
# or field authority.
_VALIDATOR_GRANT = FieldGrant(RESERVATION, frozenset({"label"}))


class ReservationCreationInputRejected(FieldValueRejected):
    """A creation input violates the exact ``Reservation`` field contract."""


def _canonical_key(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or "*" in value
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ReservationCreationInputRejected("reservation creation input was refused.")
    return value


@dataclass(frozen=True, slots=True)
class ReservationCreationValues:
    """The typed logical values of one normalized ``Reservation`` creation input."""

    label: str
    member_key: str
    book_key: str | None

    def __post_init__(self) -> None:
        if type(self.label) is not str:
            raise ReservationCreationInputRejected("reservation creation input was refused.")
        _canonical_key(self.member_key)
        if self.book_key is not None:
            _canonical_key(self.book_key)


def normalize_reservation_creation(values: Mapping[str, object]) -> ReservationCreationValues:
    """Normalize one creation mapping, or refuse it as a whole.

    Only ``label``, ``member`` and ``book`` may appear; every other name
    (including the host-owned key, tenant, scope and revision) is refused.
    ``label`` and ``member`` must be present and non-null; ``book`` is the
    declared optional link, so it may be omitted or given as ``None`` (both
    mean no book), or as the canonical key of the exact ``Book`` the
    reservation names. Any other type is refused.
    """
    if not isinstance(cast(object, values), Mapping):
        raise ReservationCreationInputRejected("reservation creation input was refused.")
    for name in cast(Mapping[object, object], values):
        if not isinstance(name, str) or name not in _CREATION_FIELDS:
            raise ReservationCreationInputRejected("reservation creation input was refused.")
    candidate = dict(values)
    if "label" not in candidate or "member" not in candidate:
        raise ReservationCreationInputRejected("reservation creation input was refused.")
    member_key = _canonical_key(candidate["member"])
    book_value = candidate.get("book")
    book_key = None if book_value is None else _canonical_key(book_value)
    try:
        projected = project(
            RESERVATION_SCHEMA,
            {"label": candidate["label"]},
            ReadRequest(("label",)),
            _VALIDATOR_GRANT,
        )
    except FieldValueRejected:
        raise ReservationCreationInputRejected("reservation creation input was refused.") from None
    return ReservationCreationValues(
        label=cast(str, projected.values["label"]),
        member_key=member_key,
        book_key=book_key,
    )


__all__ = [
    "RESERVATION_SCHEMA",
    "ReservationCreationInputRejected",
    "ReservationCreationValues",
    "normalize_reservation_creation",
]
