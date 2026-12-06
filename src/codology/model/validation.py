"""Pure static author validation over one declared module set.

Validation composes explicit declarations through Load, Link and Snapshot. It
inspects metadata only: no handler is called, no backend is opened and nothing
is inferred from Python import paths or physical names. Host-invoked preflight
lives separately and imports these diagnostics and results.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from codology.model.linking import (
    HandlerMismatch,
    InterfaceMismatch,
    InvalidComposition,
    LinkedDeclarations,
    LinkError,
    NotExported,
    ObjectRefMismatch,
    UnresolvedReference,
    WrongKind,
    link,
)
from codology.model.loading import (
    DuplicateIdentity,
    LoadedDeclarations,
    LoadError,
    ModuleDeclarations,
    UnknownDeclarationKey,
    load,
)
from codology.model.snapshot import Snapshot, snapshot


class ValidationPhase(StrEnum):
    """The static phase in which a diagnostic was produced."""

    LOAD = "load"
    LINK = "link"
    SNAPSHOT = "snapshot"
    PREFLIGHT = "preflight"


@dataclass(frozen=True, slots=True)
class ValidationDiagnostic:
    """One phase-specific, author-facing reason a check did not pass."""

    phase: ValidationPhase
    code: str
    message: str
    module: str | None = None
    identity: str | None = None
    field: str | None = None


@dataclass(frozen=True, slots=True)
class AuthorValidation:
    """The result of Load -> Link -> Snapshot over one declared module set."""

    diagnostics: tuple[ValidationDiagnostic, ...] = ()
    loaded: LoadedDeclarations | None = None
    linked: LinkedDeclarations | None = None
    snapshot: Snapshot | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "diagnostics", tuple(self.diagnostics))

    @property
    def ok(self) -> bool:
        """Whether the static phases completed; never a deployment claim."""
        return not self.diagnostics and self.snapshot is not None

    def require_snapshot(self) -> Snapshot:
        """Return the published view or raise with the collected diagnostics."""
        if not self.ok or self.snapshot is None:
            raise AuthorValidationError(self.diagnostics)
        return self.snapshot


class AuthorValidationError(ValueError):
    """A caller required a valid model that the static phases did not publish."""

    def __init__(self, diagnostics: Sequence[ValidationDiagnostic]) -> None:
        details = "; ".join(f"{item.phase.value}: {item.message}" for item in diagnostics)
        super().__init__(details or "the declarations did not produce a snapshot.")
        self.diagnostics = tuple(diagnostics)


_LOAD_CODES: tuple[tuple[type[Exception], str], ...] = (
    (DuplicateIdentity, "duplicate_identity"),
    (UnknownDeclarationKey, "unknown_declaration_field"),
    (LoadError, "load_error"),
)
_LINK_CODES: tuple[tuple[type[Exception], str], ...] = (
    (UnresolvedReference, "unresolved_reference"),
    (InterfaceMismatch, "interface_mismatch"),
    (InvalidComposition, "invalid_composition"),
    (NotExported, "not_exported"),
    (WrongKind, "wrong_kind"),
    (ObjectRefMismatch, "object_ref_mismatch"),
    (HandlerMismatch, "handler_mismatch"),
    (LinkError, "link_error"),
)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def diagnostic_from_error(
    error: Exception,
    phase: ValidationPhase,
    code: str,
    *,
    field: str | None = None,
) -> ValidationDiagnostic:
    """Build one phase diagnostic from an exception's optional author fields."""
    return ValidationDiagnostic(
        phase=phase,
        code=code,
        message=str(error),
        module=_text(getattr(error, "module", None)),
        identity=_text(getattr(error, "identity", None)),
        field=_text(getattr(error, "field", None)) or field,
    )


def _code_for(
    error: Exception, codes: tuple[tuple[type[Exception], str], ...], default: str
) -> str:
    for kind, code in codes:
        if isinstance(error, kind):
            return code
    return default


def validate_modules(*groups: ModuleDeclarations) -> AuthorValidation:
    """Validate one composed module set through Load, Link and Snapshot.

    A failure is returned as a diagnostic carrying the phase that found it;
    earlier phases stop the pipeline. This call never calls a handler or opens
    a backend, and a successful result is not a deployability claim.
    """
    try:
        loaded = load(*groups)
    except (LoadError, TypeError) as error:
        return AuthorValidation(
            diagnostics=(
                diagnostic_from_error(
                    error,
                    ValidationPhase.LOAD,
                    _code_for(error, _LOAD_CODES, "load_error"),
                ),
            )
        )
    try:
        linked = link(loaded)
    except (LinkError, TypeError) as error:
        return AuthorValidation(
            diagnostics=(
                diagnostic_from_error(
                    error,
                    ValidationPhase.LINK,
                    _code_for(error, _LINK_CODES, "link_error"),
                ),
            )
        )
    try:
        published = snapshot(linked)
    except (TypeError, ValueError) as error:
        return AuthorValidation(
            diagnostics=(diagnostic_from_error(error, ValidationPhase.SNAPSHOT, "snapshot_error"),)
        )
    return AuthorValidation(loaded=loaded, linked=linked, snapshot=published)


__all__ = [
    "AuthorValidation",
    "AuthorValidationError",
    "ValidationDiagnostic",
    "ValidationPhase",
    "diagnostic_from_error",
    "validate_modules",
]
