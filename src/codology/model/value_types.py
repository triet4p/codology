"""Logical field value types shared by the portable read and codec layers."""

from __future__ import annotations

from enum import StrEnum


class LogicalType(StrEnum):
    """Exact Python types a bound field may carry."""

    TEXT = "str"
    INTEGER = "int"
    BOOLEAN = "bool"
    DECIMAL = "decimal"
    MONEY = "money"
    DATE = "date"
    INSTANT = "instant"
    DURATION = "duration"
