"""Embedded author validation and opt-in host preflight.

Validation composes one explicit set of module declarations through Load,
Link and Snapshot. It inspects metadata only: no handler is called, no backend
is opened and nothing is inferred from Python import paths or physical names.

Preflight is a separate, host-invoked check of a versioned mapping against one
explicit backend scope. It reads DDL metadata, seals the result to that exact
file, and deliberately says nothing about live authority, data state, provider
capability at execution time or deploy readiness.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast

from codology.adapter import ResourceBinding
from codology.binding import Capability, Provider
from codology.declarations import Action, CommitRequirement
from codology.link_execution import (
    LinkExecutionRejected,
    LinkMappingProof,
    issue_link_mapping_proof,
)
from codology.link_graph import BoundLinkGraph, bind_link_graph
from codology.linking import (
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
from codology.loading import (
    DuplicateIdentity,
    LoadedDeclarations,
    LoadError,
    ModuleDeclarations,
    UnknownDeclarationKey,
    load,
)
from codology.snapshot import Snapshot, snapshot
from codology.value_codec import StorageProfile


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


def _diagnostic(
    error: Exception,
    phase: ValidationPhase,
    code: str,
    *,
    field: str | None = None,
) -> ValidationDiagnostic:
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
                _diagnostic(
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
                _diagnostic(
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
            diagnostics=(_diagnostic(error, ValidationPhase.SNAPSHOT, "snapshot_error"),)
        )
    return AuthorValidation(loaded=loaded, linked=linked, snapshot=published)


@dataclass(frozen=True, slots=True)
class HostPreflight:
    """The host-declared backend scope for one opt-in mapping preflight."""

    backend: StorageProfile
    database: Path
    bindings: Sequence[ResourceBinding]
    provider: Provider

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.backend), StorageProfile):
            raise TypeError("HostPreflight.backend must be a StorageProfile member.")
        if not isinstance(cast(object, self.database), Path):
            raise TypeError("HostPreflight.database must be a Path.")
        bindings = tuple(self.bindings)
        for binding in bindings:
            if not isinstance(cast(object, binding), ResourceBinding):
                raise TypeError("HostPreflight.bindings must contain ResourceBinding instances.")
        if not isinstance(cast(object, self.provider), Provider):
            raise TypeError("HostPreflight.provider must be a Provider.")
        object.__setattr__(self, "bindings", bindings)


@dataclass(frozen=True, slots=True)
class PreflightReport:
    """Result of checking a validated graph against one exact backend scope."""

    diagnostics: tuple[ValidationDiagnostic, ...] = ()
    graph: BoundLinkGraph | None = None
    proof: LinkMappingProof | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "diagnostics", tuple(self.diagnostics))

    @property
    def ok(self) -> bool:
        """Whether the checked scope produced a sealed mapping proof."""
        return not self.diagnostics and self.proof is not None


def _preflight_error(message: str, code: str) -> ValidationDiagnostic:
    return ValidationDiagnostic(ValidationPhase.PREFLIGHT, code, message)


def _required_capabilities(linked: LinkedDeclarations) -> dict[Capability, str]:
    required: dict[Capability, str] = {}
    for item in linked.all_definitions:
        declaration = item.definition.declaration
        identity = item.definition.identity or declaration.__qualname__
        if issubclass(declaration, Action):
            if getattr(declaration, "commitRequirement", None) is CommitRequirement.ATOMIC:
                required.setdefault(Capability.ATOMIC_TRANSACTION, identity)
            if getattr(declaration, "effects", ()):
                required.setdefault(Capability.OUTBOX, identity)
    return required


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _table_columns(connection: sqlite3.Connection, table: str) -> dict[str, bool]:
    found = connection.execute(f"PRAGMA table_info({_quote(table)})").fetchall()
    return {str(row[1]): bool(int(cast(int, row[3]))) for row in found}


def _unique_columns(connection: sqlite3.Connection, table: str) -> tuple[frozenset[str], ...]:
    unique: list[frozenset[str]] = []
    for row in connection.execute(f"PRAGMA index_list({_quote(table)})"):
        if int(cast(int, row[2])) != 1:
            continue
        origin = str(row[3]) if len(row) > 3 else ""
        partial = int(cast(int, row[4])) if len(row) > 4 else 0
        if origin not in ("", "u", "pk") or partial:
            continue
        index = str(row[1])
        columns = frozenset(
            str(entry[2])
            for entry in connection.execute(f"PRAGMA index_info({_quote(index)})")
            if entry[2] is not None
        )
        unique.append(columns)
    return tuple(unique)


def _foreign_keys(
    connection: sqlite3.Connection, table: str
) -> tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...]:
    grouped: dict[int, list[tuple[int, str, str, str]]] = {}
    for row in connection.execute(f"PRAGMA foreign_key_list({_quote(table)})"):
        key = int(cast(int, row[0]))
        grouped.setdefault(key, []).append(
            (int(cast(int, row[1])), str(row[2]), str(row[3]), str(row[4]))
        )
    found: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = []
    for entries in grouped.values():
        ordered = sorted(entries)
        found.append(
            (
                ordered[0][1],
                tuple(item[2] for item in ordered),
                tuple(item[3] for item in ordered),
            )
        )
    return tuple(found)


def _check_resources(
    connection: sqlite3.Connection,
    bindings: Sequence[ResourceBinding],
    diagnostics: list[ValidationDiagnostic],
) -> None:
    for binding in bindings:
        columns = _table_columns(connection, binding.table)
        if not columns:
            diagnostics.append(
                _preflight_error(
                    f"resource {binding.identity!r} maps table {binding.table!r}, "
                    "which does not exist in the checked scope.",
                    "mapping_drift",
                )
            )
            continue
        expected = set(binding.columns)
        expected.update((binding.key_column, binding.version_column))
        missing = sorted(expected.difference(columns))
        if missing:
            diagnostics.append(
                _preflight_error(
                    f"resource {binding.identity!r} maps columns absent from "
                    f"{binding.table!r}: {missing!r}.",
                    "mapping_drift",
                )
            )
        tenant = binding.tenant_column
        scope = binding.scope_column
        if tenant is None or scope is None or tenant == scope:
            diagnostics.append(
                _preflight_error(
                    f"resource {binding.identity!r} needs distinct tenant and scope columns.",
                    "tenant_drift",
                )
            )
        else:
            if columns.get(tenant) is False:
                diagnostics.append(
                    _preflight_error(
                        f"resource {binding.identity!r} maps a nullable tenant column.",
                        "tenant_drift",
                    )
                )
            if columns.get(scope) is False:
                diagnostics.append(
                    _preflight_error(
                        f"resource {binding.identity!r} maps a nullable scope column.",
                        "tenant_drift",
                    )
                )
        if tenant == binding.key_column or scope == binding.key_column:
            diagnostics.append(
                _preflight_error(
                    f"resource {binding.identity!r} maps the key column ambiguously.",
                    "key_drift",
                )
            )
        key_nullable = columns.get(binding.key_column)
        version_nullable = columns.get(binding.version_column)
        if key_nullable is False or version_nullable is False:
            diagnostics.append(
                _preflight_error(
                    f"resource {binding.identity!r} has a nullable key or version column.",
                    "key_drift",
                )
            )
        if (
            tenant is not None
            and key_nullable is not None
            and frozenset((tenant, binding.key_column))
            not in _unique_columns(connection, binding.table)
        ):
            diagnostics.append(
                _preflight_error(
                    f"resource {binding.identity!r} has no unique tenant/key constraint.",
                    "key_drift",
                )
            )


def _check_links(
    connection: sqlite3.Connection,
    graph: BoundLinkGraph,
    bindings: Mapping[str, ResourceBinding],
    diagnostics: list[ValidationDiagnostic],
) -> None:
    for edge in graph.edges:
        source = bindings.get(edge.source.identity)
        target = bindings.get(edge.target.identity)
        if source is None or target is None:
            diagnostics.append(
                _preflight_error(
                    f"link {edge.name!r} has no exact versioned mapping at both endpoints.",
                    "mapping_drift",
                )
            )
            continue
        referencing, referenced = (
            (source, target) if edge.foreign_key_side == "source" else (target, source)
        )
        tenant = referencing.tenant_column
        referenced_tenant = referenced.tenant_column
        expected = (
            {tenant: referenced_tenant, edge.foreign_key: referenced.key_column}
            if tenant is not None and referenced_tenant is not None
            else {}
        )
        if len(expected) != 2 or referenced_tenant == referenced.key_column:
            diagnostics.append(
                _preflight_error(
                    f"link {edge.name!r} maps tenant and reference columns ambiguously.",
                    "tenant_drift",
                )
            )
            continue
        columns = _table_columns(connection, referencing.table)
        if edge.foreign_key not in columns:
            diagnostics.append(
                _preflight_error(
                    f"link {edge.name!r} maps a foreign key absent from {referencing.table!r}.",
                    "foreign_key_drift",
                )
            )
        else:
            matches = any(
                parent == referenced.table
                and len(from_columns) == 2
                and dict(zip(from_columns, to_columns, strict=True)) == expected
                for parent, from_columns, to_columns in _foreign_keys(connection, referencing.table)
            )
            if not matches:
                diagnostics.append(
                    _preflight_error(
                        f"link {edge.name!r} has no matching tenant-scoped foreign key from "
                        f"{referencing.table!r} to {referenced.table!r}.",
                        "foreign_key_drift",
                    )
                )
            if edge.foreign_key_side == "source":
                not_null = columns[edge.foreign_key]
                if edge.optionality == "optional" and not_null:
                    diagnostics.append(
                        _preflight_error(
                            f"link {edge.name!r} declares optionality 'optional' but its "
                            "foreign key is NOT NULL.",
                            "schema_drift",
                        )
                    )
                if edge.optionality == "required" and not not_null:
                    diagnostics.append(
                        _preflight_error(
                            f"link {edge.name!r} declares optionality 'required' but its "
                            "foreign key is nullable.",
                            "schema_drift",
                        )
                    )
                unique = frozenset((tenant, edge.foreign_key)) in _unique_columns(
                    connection, referencing.table
                )
                if unique != edge.unique_target:
                    diagnostics.append(
                        _preflight_error(
                            f"link {edge.name!r} disagrees with the unique target constraint "
                            "in the checked scope.",
                            "schema_drift",
                        )
                    )


def preflight_binding(validation: AuthorValidation, host: HostPreflight) -> PreflightReport:
    """Check a validated graph against one host-declared backend scope.

    This is opt-in: the caller supplies the exact file, versioned resource
    bindings and claimed capabilities. Only DDL metadata is read; no business
    row, handler, authority store or execution plan is consulted. A passing
    report seals the mapping to that file and still grants nothing.
    """
    if not isinstance(cast(object, validation), AuthorValidation):
        raise TypeError("preflight_binding() expects an AuthorValidation result.")
    if not isinstance(cast(object, host), HostPreflight):
        raise TypeError("preflight_binding() expects a HostPreflight declaration.")
    diagnostics: list[ValidationDiagnostic] = []
    if not validation.ok or validation.linked is None:
        return PreflightReport(
            diagnostics=(
                _preflight_error(
                    "static validation must pass before a host preflight can start.",
                    "static_validation_required",
                ),
            )
        )
    if host.backend is not StorageProfile.SQLITE:
        return PreflightReport(
            diagnostics=(
                _preflight_error(
                    "only the SQLite local file scope is preflighted; other backends are "
                    "not evaluated here.",
                    "unsupported_backend",
                ),
            )
        )
    if host.provider.kind != "sqlite":
        diagnostics.append(
            _preflight_error(
                "the declared provider does not name the SQLite backend scope.",
                "backend_scope_mismatch",
            )
        )
    database = host.database.resolve()
    if not database.is_file():
        diagnostics.append(
            _preflight_error(
                "the declared backend file is absent; no mapping was checked.",
                "backend_scope_missing",
            )
        )
        return PreflightReport(diagnostics=tuple(diagnostics))

    claimed = host.provider.capabilities
    for capability, identity in _required_capabilities(validation.linked).items():
        if capability not in claimed:
            diagnostics.append(
                _preflight_error(
                    f"definition {identity!r} requires capability {capability.value!r}, "
                    "which the declared provider does not claim.",
                    "capability_missing",
                )
            )

    try:
        graph = bind_link_graph(validation.linked, host.bindings)
    except (ValueError, TypeError) as error:
        diagnostics.append(_diagnostic(error, ValidationPhase.PREFLIGHT, "mapping_drift"))
        return PreflightReport(diagnostics=tuple(diagnostics))

    try:
        connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    except (sqlite3.Error, OSError):
        diagnostics.append(
            _preflight_error(
                "the declared backend file cannot be opened for DDL inspection.",
                "backend_scope_missing",
            )
        )
        return PreflightReport(diagnostics=tuple(diagnostics))
    by_identity = {binding.identity: binding for binding in host.bindings}
    with closing(connection):
        _check_resources(connection, host.bindings, diagnostics)
        _check_links(connection, graph, by_identity, diagnostics)
    if diagnostics:
        return PreflightReport(diagnostics=tuple(diagnostics))

    try:
        proof = issue_link_mapping_proof(graph, host.bindings, database)
    except (LinkExecutionRejected, TypeError, OSError) as error:
        return PreflightReport(
            diagnostics=(_diagnostic(error, ValidationPhase.PREFLIGHT, "mapping_drift"),)
        )
    return PreflightReport(graph=graph, proof=proof)


__all__ = [
    "AuthorValidation",
    "AuthorValidationError",
    "HostPreflight",
    "PreflightReport",
    "ValidationDiagnostic",
    "ValidationPhase",
    "preflight_binding",
    "validate_modules",
]
