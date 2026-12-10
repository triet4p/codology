"""Focused checks for exact ``Member`` creation input normalization."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import cast

import pytest

from examples.governed_read.member_creation import (
    MEMBER_DEFAULT_LABEL,
    MemberCreationInputRejected,
    MemberCreationValues,
    normalize_member_creation,
)


def test_omitted_label_uses_the_stored_default_label() -> None:
    source: dict[str, object] = {}

    values = normalize_member_creation(source)

    assert values == MemberCreationValues(label=MEMBER_DEFAULT_LABEL)
    assert type(values.label) is str
    assert source == {}


def test_explicit_valid_label_is_kept() -> None:
    assert normalize_member_creation({"label": "member-nine"}).label == "member-nine"


def test_normalized_values_are_immutable() -> None:
    values = normalize_member_creation({})

    with pytest.raises(FrozenInstanceError):
        values.label = "other"  # pyright: ignore[reportAttributeAccessIssue]


def test_explicit_none_never_triggers_the_label_default() -> None:
    with pytest.raises(MemberCreationInputRejected):
        normalize_member_creation({"label": None})


@pytest.mark.parametrize(
    "values",
    [
        {"label": 1},
        {"label": b"member-nine"},
        {"label": True},
        {"label": 1.5},
    ],
    ids=("int-label", "bytes-label", "bool-label", "float-label"),
)
def test_wrong_typed_label_is_refused(values: dict[str, object]) -> None:
    with pytest.raises(MemberCreationInputRejected):
        normalize_member_creation(values)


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
        "loans",
        "reservations",
        "unknown",
    ],
)
def test_host_owned_and_unknown_input_fields_are_refused(host_owned: str) -> None:
    with pytest.raises(MemberCreationInputRejected):
        normalize_member_creation({host_owned: "caller-set"})


@pytest.mark.parametrize(
    "values",
    [None, [("label", "member-nine")], "member-nine", {1: "member-nine"}],
    ids=("none", "pairs-list", "text", "nontext-key"),
)
def test_non_mapping_and_nontext_key_input_is_refused(values: object) -> None:
    with pytest.raises(MemberCreationInputRejected):
        normalize_member_creation(cast(dict[str, object], values))


def test_typed_values_themselves_reject_wrong_types() -> None:
    with pytest.raises(MemberCreationInputRejected):
        MemberCreationValues(label=cast(str, None))
    with pytest.raises(MemberCreationInputRejected):
        MemberCreationValues(label=cast(str, 7))
