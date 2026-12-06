"""Shared public types for the bounded static semantic diff."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, cast

from codology.adapters.sqlite.preflight import PreflightReport
from codology.model.snapshot import DefinitionKey
from codology.model.validation import AuthorValidation
from codology.read.mapping import ResourceBinding


class Impact(StrEnum):
    """How far a static difference reaches beyond the author's declarations."""

    PATCH = "patch"
    MINOR = "minor"
    UNKNOWN = "unknown"
    DEPLOYMENT = "deployment"
    BREAKING = "breaking"


_IMPACT_RANK: Mapping[Impact, int] = {
    Impact.PATCH: 0,
    Impact.MINOR: 1,
    Impact.UNKNOWN: 2,
    Impact.DEPLOYMENT: 3,
    Impact.BREAKING: 4,
}


class ChangeKind(StrEnum):
    """One observable static difference between two revisions."""

    DEFINITION_ADDED = "definition_added"
    DEFINITION_REMOVED = "definition_removed"
    KIND_CHANGED = "kind_changed"
    OWNER_CHANGED = "owner_changed"
    EXPORT_ADDED = "export_added"
    EXPORT_REMOVED = "export_removed"
    PROPERTY_ADDED = "property_added"
    PROPERTY_REMOVED = "property_removed"
    PROPERTY_TYPE = "property_type"
    PROPERTY_OPTIONALITY = "property_optionality"
    PROPERTY_VALUE_SHAPE = "property_value_shape"
    PARAMETER_ADDED = "parameter_added"
    PARAMETER_REMOVED = "parameter_removed"
    PARAMETER_TYPE = "parameter_type"
    PARAMETER_OPTIONALITY = "parameter_optionality"
    PARAMETER_DEFAULT = "parameter_default"
    KEY_TYPE = "key_type"
    LINK_ADDED = "link_added"
    LINK_REMOVED = "link_removed"
    LINK_TARGET = "link_target"
    LINK_CARDINALITY = "link_cardinality"
    LINK_OPTIONALITY = "link_optionality"
    LINK_VISIBILITY = "link_visibility"
    RESULT_TYPE = "result_type"
    DEPENDENCY_ADDED = "dependency_added"
    DEPENDENCY_REMOVED = "dependency_removed"
    APPROVAL = "approval"
    PERMISSION = "permission"
    COMMIT_REQUIREMENT = "commit_requirement"
    ARTIFACT_BYTES = "artifact_bytes"
    ARTIFACT_UNREADABLE = "artifact_unreadable"
    BINDING_ADDED = "binding_added"
    BINDING_REMOVED = "binding_removed"
    BINDING_TABLE = "binding_table"
    BINDING_COLUMNS = "binding_columns"
    BINDING_KEY = "binding_key"
    BINDING_VERSION_COLUMN = "binding_version_column"
    BINDING_IDENTITY_COLUMNS = "binding_identity_columns"
    BINDING_CURRENCY = "binding_currency"
    BINDING_LINK = "binding_link"
    DISCOVERY_AMBIGUITY = "discovery_ambiguity"
    CONTRACT_FIELD_ADDED = "contract_field_added"
    CONTRACT_FIELD_REMOVED = "contract_field_removed"
    CONTRACT_FIELD_TYPE = "contract_field_type"
    CONTRACT_FIELD_REQUIREDNESS = "contract_field_requiredness"
    CONTRACT_FIELD_NULLABILITY = "contract_field_nullability"
    CONTRACT_FIELD_UNIT = "contract_field_unit"
    CONTRACT_PIN = "contract_pin"
    IMPLEMENTS_ADDED = "implements_added"
    IMPLEMENTS_REMOVED = "implements_removed"
    IMPLEMENTS_CHANGED = "implements_changed"
    MEMBER_ADDED = "member_added"
    MEMBER_REMOVED = "member_removed"
    MEMBER_REPLACED = "member_replaced"
    MEMBER_VERSION_MOVED = "member_version_moved"
    MEMBERSHIP_FINGERPRINT = "membership_fingerprint"
    COMPOSITION_DEPENDENCY = "composition_dependency"


_BINDING_KINDS: frozenset[ChangeKind] = frozenset(
    {
        ChangeKind.BINDING_ADDED,
        ChangeKind.BINDING_REMOVED,
        ChangeKind.BINDING_TABLE,
        ChangeKind.BINDING_COLUMNS,
        ChangeKind.BINDING_KEY,
        ChangeKind.BINDING_VERSION_COLUMN,
        ChangeKind.BINDING_IDENTITY_COLUMNS,
        ChangeKind.BINDING_CURRENCY,
        ChangeKind.BINDING_LINK,
    }
)


@dataclass(frozen=True, slots=True)
class Change:
    """One classified difference; ``security`` marks a review flag, not a verdict."""

    kind: ChangeKind
    impact: Impact
    identity: str
    version: str | None
    field: str | None
    before: str | None
    after: str | None
    reason: str
    security: bool = False


@dataclass(frozen=True, slots=True)
class DependencyImpact:
    """One declared dependent of a changed definition, never an inferred consumer."""

    dependent: DefinitionKey
    target_identity: str
    field: str
    target_kind: str
    side: str


@dataclass(frozen=True, slots=True)
class VersionChange:
    """A declared version move between the two revisions."""

    identity: str
    before: str
    after: str


@dataclass(frozen=True, slots=True)
class VersionWarning:
    """Advisory version signal; no release or deprecation gate is enforced."""

    identity: str
    code: str
    message: str


class DiffRefused(ValueError):
    """A side is not a verified snapshot/binding pair, so no diff was computed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class RevisionSide:
    """One verified static revision and its optional verified binding.

    ``validation`` must have completed Load, Link and Snapshot. When
    ``bindings`` are supplied they must carry the successful preflight report
    produced for exactly those bindings; a bare mapping claim is refused.
    """

    label: str
    validation: AuthorValidation
    bindings: tuple[ResourceBinding, ...] = ()
    preflight: PreflightReport | None = None

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.label), str) or not self.label.strip():
            raise TypeError("RevisionSide.label must be a non-empty string.")
        if not isinstance(cast(object, self.validation), AuthorValidation):
            raise TypeError("RevisionSide.validation must be an AuthorValidation result.")
        if not isinstance(cast(object, self.preflight), PreflightReport | None):
            raise TypeError("RevisionSide.preflight must be a PreflightReport or None.")
        bindings = tuple(self.bindings)
        for binding in bindings:
            if not isinstance(cast(object, binding), ResourceBinding):
                raise TypeError("RevisionSide.bindings must contain ResourceBinding instances.")
        object.__setattr__(self, "bindings", bindings)


@dataclass(frozen=True, slots=True)
class SemanticDiff:
    """A bounded static diff; it never states that the revisions are compatible."""

    before: str
    after: str
    changes: tuple[Change, ...]
    dependencies: tuple[DependencyImpact, ...]
    version_changes: tuple[VersionChange, ...]
    version_warnings: tuple[VersionWarning, ...]
    unobserved: tuple[str, ...]

    certifies_compatibility: ClassVar[bool] = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "changes", tuple(self.changes))
        object.__setattr__(self, "dependencies", tuple(self.dependencies))
        object.__setattr__(self, "version_changes", tuple(self.version_changes))
        object.__setattr__(self, "version_warnings", tuple(self.version_warnings))
        object.__setattr__(self, "unobserved", tuple(self.unobserved))

    @property
    def impact(self) -> Impact | None:
        """The highest static impact observed, or ``None`` for an empty diff."""
        if not self.changes:
            return None
        return max(self.changes, key=lambda item: _IMPACT_RANK[item.impact]).impact

    @property
    def breaking(self) -> tuple[Change, ...]:
        return tuple(item for item in self.changes if item.impact is Impact.BREAKING)

    @property
    def deployment(self) -> tuple[Change, ...]:
        return tuple(item for item in self.changes if item.impact is Impact.DEPLOYMENT)

    @property
    def unknown(self) -> tuple[Change, ...]:
        return tuple(item for item in self.changes if item.impact is Impact.UNKNOWN)

    @property
    def security_changes(self) -> tuple[Change, ...]:
        return tuple(item for item in self.changes if item.security)

    def changes_of(self, kind: ChangeKind) -> tuple[Change, ...]:
        """Return every change of one kind."""
        return tuple(item for item in self.changes if item.kind is kind)
