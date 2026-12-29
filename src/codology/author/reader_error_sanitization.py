"""Value-free boundary over structural IR reader errors for author generators."""

from __future__ import annotations

from codology.model.structural_ir import (
    StructuralIrDocument,
    StructuralIrError,
    read_structural_ir,
)


def reader_value_token(value: object) -> str:
    """Value-free type token for reader diagnostics; never emit reader values."""
    return type(value).__name__


def sanitize_reader_error(error: StructuralIrError) -> StructuralIrError:
    """Rebuild a reader error with value-free fields, preserving code and path."""
    expected = reader_value_token(error.expected) if error.expected is not None else None
    actual = reader_value_token(error.actual) if error.actual is not None else None
    return StructuralIrError(
        error.code,
        "checked IR rejected by structural IR reader.",
        path=error.path,
        expected=expected,
        actual=actual,
    )


def read_checked_document(raw_json: str) -> StructuralIrDocument | StructuralIrError:
    """Read structural IR, returning a sanitized error instead of raising it in scope."""
    try:
        return read_structural_ir(raw_json)
    except StructuralIrError as error:
        return sanitize_reader_error(error)
