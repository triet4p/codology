"""Small author-facing Load, Link, and canonical IR export API."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from codology.model.behavior_projection import project_behavior_ir
from codology.model.ir import (
    IrDuplicateIdentity,
    IrError,
    IrMissingFact,
    IrNonCanonicalValue,
    IrNotExported,
    IrTargetMismatch,
    IrUnknownDefinition,
    IrUnsupportedFact,
    IrWrongKind,
    canonical_ir_bytes,
    project_ir,
)
from codology.model.linking import (
    HandlerMismatch,
    InterfaceMismatch,
    InvalidComposition,
    LinkError,
    NotExported,
    ObjectRefMismatch,
    UnresolvedReference,
    WrongKind,
    link,
)
from codology.model.loading import (
    DuplicateIdentity,
    LoadError,
    ModuleDeclarations,
    UnknownDeclarationKey,
    load,
)
from codology.model.snapshot import DefinitionKey
from codology.model.structural_ir import StructuralIrError, read_structural_ir
from codology.model.structural_ir_export import (
    canonical_structural_ir_bytes,
    project_structural_ir,
)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """One model-layer failure with its stable group and available location."""

    group: str
    message: str
    location: str | None


@dataclass(frozen=True, slots=True)
class CheckReport:
    """The result of validating declaration groups through Load and Link."""

    ok: bool
    diagnostics: tuple[Diagnostic, ...]


class CompilerExportError(Exception):
    """A failed export with all diagnostics produced by the failing pipeline stage."""

    def __init__(self, diagnostics: tuple[Diagnostic, ...]) -> None:
        if not diagnostics:
            raise ValueError("CompilerExportError requires at least one diagnostic.")
        self.diagnostics = diagnostics
        super().__init__("; ".join(diagnostic.message for diagnostic in diagnostics))


_GROUPS: Final[Mapping[type[Exception], str]] = {
    LoadError: "load-error",
    DuplicateIdentity: "duplicate-identity",
    UnknownDeclarationKey: "unknown-declaration-key",
    LinkError: "link-error",
    UnresolvedReference: "unresolved-reference",
    NotExported: "not-exported",
    WrongKind: "wrong-kind",
    ObjectRefMismatch: "object-ref-mismatch",
    HandlerMismatch: "handler-mismatch",
    InterfaceMismatch: "interface-mismatch",
    InvalidComposition: "invalid-composition",
    IrError: "ir-error",
    IrUnknownDefinition: "ir-unknown-definition",
    IrDuplicateIdentity: "ir-duplicate-identity",
    IrNotExported: "ir-not-exported",
    IrWrongKind: "ir-wrong-kind",
    IrMissingFact: "ir-missing-fact",
    IrUnsupportedFact: "ir-unsupported-fact",
    IrTargetMismatch: "ir-target-mismatch",
    IrNonCanonicalValue: "ir-non-canonical-value",
}


def check(modules: Sequence[ModuleDeclarations]) -> CheckReport:
    """Run Load and Link without executing handlers or touching a host.

    The current model's load errors map to ``load-error``,
    ``duplicate-identity``, and ``unknown-declaration-key``. Link errors map to
    ``link-error``, ``unresolved-reference``, ``not-exported``, ``wrong-kind``,
    ``object-ref-mismatch``, ``handler-mismatch``, ``interface-mismatch``, and
    ``invalid-composition``. Exporter errors use the corresponding
    ``ir-<error-name>`` group, including ``ir-not-exported``. Other subclasses
    fall back to their class name converted to kebab-case.

    ``load`` accepts ``ModuleDeclarations`` ownership groups rather than Python
    module objects, so ``modules`` is a sequence of those groups.
    """
    try:
        link(load(*modules))
    except (LoadError, LinkError) as error:
        return CheckReport(ok=False, diagnostics=(_diagnostic(error),))
    return CheckReport(ok=True, diagnostics=())


def export(modules: Sequence[ModuleDeclarations], roots: Sequence[DefinitionKey]) -> bytes:
    """Load, link, project, and canonically encode ``roots`` or raise diagnostics."""
    try:
        linked = link(load(*modules))
        return canonical_ir_bytes(project_ir(linked, roots))
    except (LoadError, LinkError, IrError) as error:
        raise CompilerExportError((_diagnostic(error),)) from error


def export_structural_ir(
    modules: Sequence[ModuleDeclarations], roots: Sequence[DefinitionKey]
) -> bytes:
    """Load, link, project, validate, and canonically encode structural IR v2 roots."""
    try:
        linked = link(load(*modules))
        payload = canonical_structural_ir_bytes(project_structural_ir(linked, roots))
        read_structural_ir(payload)
        return payload
    except StructuralIrError as error:
        invalid_export = IrUnsupportedFact(
            "projected output failed strict structural IR v2 validation.",
            path=error.path,
            expected="valid codology.ir.minimal/2 document",
            actual=error.code,
        )
        raise CompilerExportError((_diagnostic(invalid_export),)) from error
    except (LoadError, LinkError, IrError) as error:
        raise CompilerExportError((_diagnostic(error),)) from error


def export_behavior_ir(
    modules: Sequence[ModuleDeclarations], roots: Sequence[DefinitionKey]
) -> bytes:
    """Export linked Function, Action, Effect, and Approval metadata for structural roots."""
    try:
        linked = link(load(*modules))
        payload = canonical_structural_ir_bytes(project_behavior_ir(linked, roots))
        read_structural_ir(payload)
        return payload
    except StructuralIrError as error:
        invalid_export = IrUnsupportedFact(
            "projected output failed strict structural IR v2 validation.",
            path=error.path,
            expected="valid codology.ir.minimal/2 document",
            actual=error.code,
        )
        raise CompilerExportError((_diagnostic(invalid_export),)) from error
    except (LoadError, LinkError, IrError) as error:
        raise CompilerExportError((_diagnostic(error),)) from error


def _diagnostic(error: Exception) -> Diagnostic:
    group = _GROUPS.get(type(error), _kebab_case(type(error).__name__))
    return Diagnostic(group=group, message=str(error), location=_location(error))


def _location(error: Exception) -> str | None:
    path = getattr(error, "path", None)
    if isinstance(path, str):
        return path

    field = getattr(error, "field", None)
    identity = getattr(error, "identity", None)
    if field == "identity" and isinstance(identity, str):
        return identity
    if isinstance(field, str):
        return field
    if isinstance(identity, str):
        return identity
    return None


def _kebab_case(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "-", name).lower()


__all__ = [
    "CheckReport",
    "CompilerExportError",
    "Diagnostic",
    "check",
    "export",
    "export_behavior_ir",
    "export_structural_ir",
]
