"""Host-owned creation input normalization for the exact Library ``Loan``.

This boundary turns a caller-supplied logical mapping into the typed values a
later writer consumes. It knows only the two facts a creation caller may
supply: a required non-null ``label`` and the exact ``Member`` key the draft
must belong to. The stored status is not caller input: every created draft
is persisted with :data:`LOAN_DRAFT_STATUS`, and attaching a ``Book`` is a
separate business transition, never part of creation. Admission (who may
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
from examples.governed_read.model import LOAN, Loan

#: Stored status written for every newly created draft ``Loan``. This is a
#: creation-time persisted value only; reads never synthesize it.
LOAN_DRAFT_STATUS = "DRAFT"

_CREATION_FIELDS = frozenset({"label", "member"})

LOAN_SCHEMA = LogicalSchema(
    LOAN,
    Loan,
    {
        "label": FieldSpec(lambda value: type(value) is str),
    },
)

# Plumbing for the shared logical validator in :func:`project`, not an actor
# grant: creation admission is checked elsewhere and never inferred from read
# or field authority.
_VALIDATOR_GRANT = FieldGrant(LOAN, frozenset({"label"}))


class LoanCreationInputRejected(FieldValueRejected):
    """A creation input violates the exact ``Loan`` field contract."""


def _canonical_member_key(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or "*" in value
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise LoanCreationInputRejected("loan creation input was refused.")
    return value


@dataclass(frozen=True, slots=True)
class LoanCreationValues:
    """The typed logical values of one normalized ``Loan`` creation input."""

    label: str
    member_key: str

    def __post_init__(self) -> None:
        if type(self.label) is not str:
            raise LoanCreationInputRejected("loan creation input was refused.")
        _canonical_member_key(self.member_key)


def normalize_loan_creation(values: Mapping[str, object]) -> LoanCreationValues:
    """Normalize one creation mapping, or refuse it as a whole.

    Only ``label`` and ``member`` may appear; every other name (including
    ``status``, ``book`` and the host-owned key, tenant, scope and revision)
    is refused. ``label`` must be present and a ``str``; ``member`` must be
    the canonical key of the exact ``Member`` the draft belongs to. ``None``
    in either field is refused.
    """
    if not isinstance(cast(object, values), Mapping):
        raise LoanCreationInputRejected("loan creation input was refused.")
    for name in cast(Mapping[object, object], values):
        if not isinstance(name, str) or name not in _CREATION_FIELDS:
            raise LoanCreationInputRejected("loan creation input was refused.")
    candidate = dict(values)
    if "label" not in candidate or "member" not in candidate:
        raise LoanCreationInputRejected("loan creation input was refused.")
    member_key = _canonical_member_key(candidate["member"])
    try:
        projected = project(
            LOAN_SCHEMA,
            candidate,
            ReadRequest(("label",)),
            _VALIDATOR_GRANT,
        )
    except FieldValueRejected:
        raise LoanCreationInputRejected("loan creation input was refused.") from None
    return LoanCreationValues(
        label=cast(str, projected.values["label"]),
        member_key=member_key,
    )


__all__ = [
    "LOAN_DRAFT_STATUS",
    "LOAN_SCHEMA",
    "LoanCreationInputRejected",
    "LoanCreationValues",
    "normalize_loan_creation",
]
