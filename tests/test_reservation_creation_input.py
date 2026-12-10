"""Focused checks for ``Reservation`` creation input normalization.

The declared ``book`` link is ``one``/``optional``: absent and explicit
``None`` both mean no book, while ``label`` and ``member`` are required
non-null facts. Every other name or type refuses as a whole.
"""

from __future__ import annotations

import pytest

from codology.read.schema import FieldValueRejected
from examples.governed_read.reservation_creation import (
    ReservationCreationInputRejected,
    normalize_reservation_creation,
)


def test_absent_book_normalizes_to_no_book() -> None:
    values = normalize_reservation_creation({"label": "r", "member": "M-1"})
    assert values.label == "r"
    assert values.member_key == "M-1"
    assert values.book_key is None


def test_explicit_none_book_normalizes_to_no_book() -> None:
    values = normalize_reservation_creation({"label": "r", "member": "M-1", "book": None})
    assert values.book_key is None


def test_named_book_normalizes_to_its_key() -> None:
    values = normalize_reservation_creation({"label": "r", "member": "M-1", "book": "B-1"})
    assert values.book_key == "B-1"


@pytest.mark.parametrize(
    "candidate",
    [
        {"member": "M-1"},  # label missing (required)
        {"label": "r"},  # member missing (required)
        {"label": None, "member": "M-1"},  # label explicitly null
        {"label": "r", "member": None},  # member explicitly null
        {"label": 3, "member": "M-1"},  # label wrong type
        {"label": "r", "member": 3},  # member wrong type
        {"label": "r", "member": "M-1", "book": 3},  # book wrong type
        {"label": "r", "member": "M-1", "book": ""},  # book not a canonical key
        {"label": "r", "member": "M-1", "book": " B-1"},  # book key not canonical
        {"label": "r", "member": "M-1", "status": "OPEN"},  # unknown field
        {"label": "r", "member": "M-1", "id": "R-1"},  # host-owned key refused
        {"label": "r", "member": "M-1", "version": 1},  # host-owned revision refused
    ],
)
def test_invalid_creation_input_refuses(candidate: dict[str, object]) -> None:
    with pytest.raises(ReservationCreationInputRejected) as caught:
        normalize_reservation_creation(candidate)
    assert isinstance(caught.value, FieldValueRejected)
    assert str(caught.value) == "reservation creation input was refused."


def test_non_mapping_input_refuses() -> None:
    with pytest.raises(ReservationCreationInputRejected):
        normalize_reservation_creation([("label", "r")])  # type: ignore[arg-type]
