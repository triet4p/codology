"""Focused checks for exact ``Loan`` creation input normalization."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import cast

import pytest

from examples.governed_read.loan_creation import (
    LoanCreationInputRejected,
    LoanCreationValues,
    normalize_loan_creation,
)


def test_label_and_member_input_is_normalized_without_mutating_source() -> None:
    source = {"label": "loan-new", "member": "M-1"}

    values = normalize_loan_creation(source)

    assert values == LoanCreationValues(label="loan-new", member_key="M-1")
    assert source == {"label": "loan-new", "member": "M-1"}


def test_normalized_values_are_immutable() -> None:
    values = normalize_loan_creation({"label": "loan-new", "member": "M-1"})

    with pytest.raises(FrozenInstanceError):
        values.member_key = "M-2"  # pyright: ignore[reportAttributeAccessIssue]


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"member": "M-1"},
        {"label": "loan-new"},
        {"label": None, "member": "M-1"},
        {"label": "loan-new", "member": None},
        {"label": 1, "member": "M-1"},
        {"label": b"loan-new", "member": "M-1"},
        {"label": "loan-new", "member": 1},
        {"label": "loan-new", "member": True},
        {"label": "loan-new", "member": b"M-1"},
    ],
    ids=(
        "empty",
        "missing-label",
        "missing-member",
        "null-label",
        "null-member",
        "int-label",
        "bytes-label",
        "int-member",
        "bool-member",
        "bytes-member",
    ),
)
def test_missing_null_and_wrong_typed_input_is_refused(values: dict[str, object]) -> None:
    with pytest.raises(LoanCreationInputRejected):
        normalize_loan_creation(values)


@pytest.mark.parametrize(
    "member",
    ["", " M-1", "M-1 ", "M-*", "M\t1"],
    ids=("empty", "leading-space", "trailing-space", "wildcard", "tab"),
)
def test_noncanonical_member_key_is_refused(member: str) -> None:
    with pytest.raises(LoanCreationInputRejected):
        normalize_loan_creation({"label": "loan-new", "member": member})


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
        "status",
        "book",
        "member_id",
        "book_id",
        "unknown",
    ],
)
def test_host_owned_and_unknown_input_fields_are_refused(host_owned: str) -> None:
    with pytest.raises(LoanCreationInputRejected):
        normalize_loan_creation({"label": "loan-new", "member": "M-1", host_owned: "caller-set"})


@pytest.mark.parametrize(
    "values",
    [None, [("label", "loan-new")], "loan-new", {1: "M-1", "label": "loan-new", "member": "M-1"}],
    ids=("none", "pairs-list", "text", "nontext-key"),
)
def test_non_mapping_and_nontext_key_input_is_refused(values: object) -> None:
    with pytest.raises(LoanCreationInputRejected):
        normalize_loan_creation(cast(dict[str, object], values))


def test_typed_values_themselves_reject_wrong_types() -> None:
    with pytest.raises(LoanCreationInputRejected):
        LoanCreationValues(label="loan-new", member_key=cast(str, 7))
    with pytest.raises(LoanCreationInputRejected):
        LoanCreationValues(label=cast(str, None), member_key="M-1")
    with pytest.raises(LoanCreationInputRejected):
        LoanCreationValues(label="loan-new", member_key=" M-1")
