"""Coarse, stable diagnostics for curated Python actor surfaces.

Only ``code`` and ``phase`` are programmatic control-flow fields. Messages are
fixed, generic strings: they never repeat caller input, resource names, keys,
SQL, physical mapping names, grants or policy detail. Hidden and absent
resources therefore refuse with the same presentation.

This module is the curated error surface for the in-process actor paths. It
does not replace the experimental, module-specific host exceptions, which stay
outside any consumer compatibility promise.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType


class ErrorCode(StrEnum):
    """The approved coarse error classes."""

    INVALID_INPUT = "INVALID_INPUT"
    DENIED = "DENIED"
    UNSUPPORTED = "UNSUPPORTED"
    CONFLICT = "CONFLICT"
    UNAVAILABLE = "UNAVAILABLE"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"


class ErrorPhase(StrEnum):
    """The approved coarse execution phases."""

    LOAD = "load"
    LINK = "link"
    SNAPSHOT = "snapshot"
    PREFLIGHT = "preflight"
    BIND = "bind"
    READ = "read"
    FUNCTION = "function"
    INVOKE = "invoke"
    DECISION = "decision"
    RESUME = "resume"
    RECONCILE = "reconcile"
    COMMIT = "commit"


_MESSAGES: Mapping[ErrorCode, str] = MappingProxyType(
    {
        ErrorCode.INVALID_INPUT: "the request is invalid",
        ErrorCode.DENIED: "the request is not permitted",
        ErrorCode.UNSUPPORTED: "the request is not supported",
        ErrorCode.CONFLICT: "the request conflicts with the current state",
        ErrorCode.UNAVAILABLE: "the request cannot be served now",
        ErrorCode.OUTCOME_UNKNOWN: "the outcome is unknown",
    }
)


class CodologyError(Exception):
    """A refusal with only coarse ``code`` and ``phase`` as stable fields."""

    code: ErrorCode
    phase: ErrorPhase

    def __init__(self, code: ErrorCode, phase: ErrorPhase) -> None:
        if type(code) is not ErrorCode or type(phase) is not ErrorPhase:
            raise TypeError("code and phase must be coarse error values.")
        super().__init__(_MESSAGES[code])
        self.code = code
        self.phase = phase


__all__ = ["CodologyError", "ErrorCode", "ErrorPhase"]
