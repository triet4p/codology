"""Exact representation changes for host-owned data migration.

A representation change moves one stored integer coefficient to a new fixed
point scale without changing its semantic unit, key, tenant, revision or
currency. Only an exact power-of-ten move is supported: a scale increase
multiplies and a scale decrease requires divisibility, with both checked
against the signed 64-bit range. Nothing is rounded, renumbered or converted
between units or currencies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import cast

from codology.adapters.value_codec import DecimalUnit

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_I64_MIN = -(2**63)
_I64_MAX = 2**63 - 1
_MIN_SCALE = 0
_MAX_SCALE = 18


class ConversionRefused(ValueError):
    """One stored coefficient cannot be carried exactly to the target scale."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class RepresentationChange:
    """A host-declared exact scale move for one mapped field.

    ``field`` names the destination column, so a migration that also renames a
    field declares the new name here. ``from_unit`` and ``to_unit`` must be the
    same semantic unit; a unit or currency change is never expressed as a scale
    change.
    """

    identity: str
    field: str
    from_scale: int
    to_scale: int
    from_unit: DecimalUnit = DecimalUnit.UNITLESS
    to_unit: DecimalUnit = DecimalUnit.UNITLESS

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.identity), str) or not self.identity.strip():
            raise TypeError("RepresentationChange.identity must be a non-empty string.")
        if not isinstance(cast(object, self.field), str) or not _IDENTIFIER.fullmatch(self.field):
            raise ValueError("RepresentationChange.field must be a plain SQL identifier.")
        for label, scale in (("from_scale", self.from_scale), ("to_scale", self.to_scale)):
            if type(scale) is not int or not _MIN_SCALE <= scale <= _MAX_SCALE:
                raise ValueError(
                    f"RepresentationChange.{label} must be an integer from "
                    f"{_MIN_SCALE} to {_MAX_SCALE}."
                )
        for label, unit in (("from_unit", self.from_unit), ("to_unit", self.to_unit)):
            if type(unit) is not DecimalUnit:
                raise TypeError(f"RepresentationChange.{label} must be a DecimalUnit.")


def convert_coefficient(value: object, change: RepresentationChange) -> object:
    """Move one raw coefficient to the declared target scale, exactly.

    ``None`` stays ``None`` (NULL is not a zero). A non-integer stored value,
    an inexact scale decrease or a value outside the signed 64-bit target is
    refused rather than coerced.
    """
    if value is None:
        return None
    if type(value) is not int:
        raise ConversionRefused("nonconvertible_value")
    delta = change.to_scale - change.from_scale
    if delta > 0:
        factor = 10**delta
        if value > _I64_MAX // factor or value < _I64_MIN // factor:
            raise ConversionRefused("value_out_of_range")
        converted = value * factor
    elif delta < 0:
        divisor = 10**-delta
        if value % divisor:
            raise ConversionRefused("inexact_conversion")
        converted = value // divisor
    else:
        converted = value
    if not _I64_MIN <= converted <= _I64_MAX:
        raise ConversionRefused("value_out_of_range")
    return converted


__all__ = [
    "ConversionRefused",
    "RepresentationChange",
    "convert_coefficient",
]
