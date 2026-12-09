"""Focused checks for exact ``Book`` creation input normalization."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import cast

import pytest

from examples.governed_read.book_creation import (
    BookCreationInputRejected,
    BookCreationValues,
    normalize_book_creation,
)


def test_label_only_input_uses_the_stored_rank_default() -> None:
    source = {"label": "manual"}

    values = normalize_book_creation(source)

    assert values == BookCreationValues(label="manual", rank=0)
    assert type(values.rank) is int
    assert source == {"label": "manual"}


def test_explicit_valid_rank_is_kept_including_zero() -> None:
    assert normalize_book_creation({"label": "manual", "rank": 7}).rank == 7
    assert normalize_book_creation({"label": "manual", "rank": 0}).rank == 0
    assert normalize_book_creation({"label": "manual", "rank": -3}).rank == -3


def test_normalized_values_are_immutable() -> None:
    values = normalize_book_creation({"label": "manual"})

    with pytest.raises(FrozenInstanceError):
        values.rank = 9  # pyright: ignore[reportAttributeAccessIssue]


def test_explicit_none_never_triggers_the_rank_default() -> None:
    with pytest.raises(BookCreationInputRejected):
        normalize_book_creation({"label": "manual", "rank": None})


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"rank": 3},
        {"label": None},
        {"label": None, "rank": None},
        {"label": 1, "rank": 1},
        {"label": b"manual"},
        {"label": "manual", "rank": "1"},
        {"label": "manual", "rank": 1.0},
        {"label": "manual", "rank": True},
        {"label": "manual", "rank": False},
    ],
    ids=(
        "empty",
        "missing-label",
        "null-label",
        "null-label-and-rank",
        "int-label",
        "bytes-label",
        "text-rank",
        "float-rank",
        "bool-rank",
        "false-rank",
    ),
)
def test_missing_null_and_wrong_typed_input_is_refused(values: dict[str, object]) -> None:
    with pytest.raises(BookCreationInputRejected):
        normalize_book_creation(values)


@pytest.mark.parametrize(
    "host_owned",
    [
        "id",
        "key",
        "tenant",
        "scope",
        "version",
        "revision",
        "instance_version",
        "definition",
        "identity",
        "unknown",
    ],
)
def test_host_owned_and_unknown_input_fields_are_refused(host_owned: str) -> None:
    with pytest.raises(BookCreationInputRejected):
        normalize_book_creation({"label": "manual", host_owned: "caller-set"})


@pytest.mark.parametrize(
    "values",
    [None, [("label", "manual")], "manual", {1: "manual", "label": "manual"}],
    ids=("none", "pairs-list", "text", "nontext-key"),
)
def test_non_mapping_and_nontext_key_input_is_refused(values: object) -> None:
    with pytest.raises(BookCreationInputRejected):
        normalize_book_creation(cast(dict[str, object], values))


def test_typed_values_themselves_reject_wrong_types() -> None:
    with pytest.raises(BookCreationInputRejected):
        BookCreationValues(label="manual", rank=cast(int, True))
    with pytest.raises(BookCreationInputRejected):
        BookCreationValues(label=cast(str, None), rank=0)
