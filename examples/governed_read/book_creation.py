"""Host-owned creation input normalization for the exact Library ``Book``.

This boundary turns a caller-supplied logical mapping into the typed values a
later writer consumes. It knows only the two fields a creation caller may set
(``label`` and ``rank``): ``label`` is required and non-nullable, an omitted
``rank`` becomes the stored-value default ``0`` at creation time, and an
explicit ``rank`` must already be an ``int``. An explicit ``None`` never
triggers the default. Admission (who may create, for which tenant/scope) and
the write itself are separate concerns; nothing here issues a key, picks a
tenant/scope/revision, or writes a row.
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
from examples.governed_read.model import BOOK, Book

#: Stored value written when a creation input omits ``rank`` entirely. This is
#: a creation-time value only; reads never synthesize it for a missing field.
BOOK_DEFAULT_RANK = 0

_CREATION_FIELDS = frozenset({"label", "rank"})

BOOK_SCHEMA = LogicalSchema(
    BOOK,
    Book,
    {
        "label": FieldSpec(lambda value: type(value) is str),
        "rank": FieldSpec(
            lambda value: type(value) is int,
            required=False,
            default=BOOK_DEFAULT_RANK,
        ),
    },
)

# Plumbing for the shared logical validator in :func:`project`, not an actor
# grant: creation admission is checked elsewhere and never inferred from read
# or field authority.
_VALIDATOR_GRANT = FieldGrant(BOOK, _CREATION_FIELDS)


class BookCreationInputRejected(FieldValueRejected):
    """A creation input violates the exact ``Book`` field contract."""


@dataclass(frozen=True, slots=True)
class BookCreationValues:
    """The typed logical values of one normalized ``Book`` creation input."""

    label: str
    rank: int

    def __post_init__(self) -> None:
        if type(self.label) is not str or type(self.rank) is not int:
            raise BookCreationInputRejected("book creation input was refused.")


def normalize_book_creation(values: Mapping[str, object]) -> BookCreationValues:
    """Normalize one creation mapping, or refuse it as a whole.

    Only ``label`` and ``rank`` may appear; every other name (including the
    host-owned key, tenant, scope and revision) is refused. ``label`` must be
    present and a ``str``; ``rank`` may be omitted (stored as
    :data:`BOOK_DEFAULT_RANK`) or given as an exact ``int`` — ``bool`` is not
    an ``int`` here. ``None`` in either field is refused and never replaced
    by a default.
    """
    if not isinstance(cast(object, values), Mapping):
        raise BookCreationInputRejected("book creation input was refused.")
    for name in cast(Mapping[object, object], values):
        if not isinstance(name, str) or name not in _CREATION_FIELDS:
            raise BookCreationInputRejected("book creation input was refused.")
    candidate = dict(values)
    if "rank" not in candidate:
        candidate["rank"] = BOOK_DEFAULT_RANK
    try:
        projected = project(
            BOOK_SCHEMA,
            candidate,
            ReadRequest(("label", "rank")),
            _VALIDATOR_GRANT,
        )
    except FieldValueRejected:
        raise BookCreationInputRejected("book creation input was refused.") from None
    return BookCreationValues(
        label=cast(str, projected.values["label"]),
        rank=cast(int, projected.values["rank"]),
    )


__all__ = [
    "BOOK_DEFAULT_RANK",
    "BOOK_SCHEMA",
    "BookCreationInputRejected",
    "BookCreationValues",
    "normalize_book_creation",
]
