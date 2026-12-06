"""Focused behavior for the bounded static semantic diff.

The cases follow the compatibility fixture matrix: rename, additive, lost
export, property/Link/key/policy changes, discovery ambiguity, digest-only
change and verified binding/deployment differences. No consumer or backend is
executed for compatibility evidence.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from codology import Capability, LinkBinding, Provider, validate_modules
from codology.adapters.sqlite.preflight import HostPreflight, preflight_binding
from codology.adapters.value_codec import StorageProfile
from codology.author.diff import (
    ChangeKind,
    DiffRefused,
    Impact,
    RevisionSide,
    VersionWarning,
    diff_revisions,
)
from codology.declarations import Module, ObjectType
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey
from codology.read.mapping import ResourceBinding
from tests.diff_domains import (
    additive,
    ambiguous,
    base,
    breaking,
    handler_changed,
    parameter_added,
    renamed,
    visibility_internal,
)

ORDER = DefinitionKey("compat.order", "1.0.0")
BUDGET = DefinitionKey("compat.budget", "1.0.0")
ACTION = DefinitionKey("compat.approve_order", "1.0.0")

_PROVIDER = Provider("compat-diff-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION}))

_BASE_SCHEMA = """
CREATE TABLE compat_budgets (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    ceiling INTEGER NOT NULL, version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id));
CREATE TABLE compat_orders (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    status TEXT NOT NULL, approved_amount INTEGER NOT NULL, budget_id TEXT,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, budget_id) REFERENCES compat_budgets (tenant, id));
"""

_CHANGED_SCHEMA = """
CREATE TABLE budgets (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    ceiling INTEGER NOT NULL, version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id));
CREATE TABLE orders (
    order_key TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    state TEXT NOT NULL, approved_amount INTEGER NOT NULL, budget_ref TEXT,
    row_version INTEGER NOT NULL,
    PRIMARY KEY (tenant, order_key),
    FOREIGN KEY (tenant, budget_ref) REFERENCES budgets (tenant, id));
"""


def _database(path: Path, schema: str) -> Path:
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(schema)
    return path


def _host(database: Path, bindings: tuple[ResourceBinding, ...]) -> HostPreflight:
    return HostPreflight(StorageProfile.SQLITE, database, bindings, _PROVIDER)


def _bindings(*, currency: str | None = None) -> tuple[ResourceBinding, ResourceBinding]:
    order = ResourceBinding(
        ORDER.identity,
        ORDER.version,
        "compat_orders",
        ("status", "approved_amount", "budget_id"),
        tenant_column="tenant",
        scope_column="scope",
        currency=currency,
        links=(LinkBinding("budget", BUDGET, "navigable", "budget_id"),),
    )
    budget = ResourceBinding(
        BUDGET.identity,
        BUDGET.version,
        "compat_budgets",
        ("ceiling",),
        tenant_column="tenant",
        scope_column="scope",
    )
    return order, budget


def _changed_bindings() -> tuple[ResourceBinding, ResourceBinding]:
    order = ResourceBinding(
        ORDER.identity,
        ORDER.version,
        "orders",
        ("state", "approved_amount", "budget_ref"),
        key_column="order_key",
        version_column="row_version",
        tenant_column="tenant",
        scope_column="scope",
        links=(LinkBinding("budget", BUDGET, "navigable", "budget_ref"),),
    )
    budget = ResourceBinding(
        BUDGET.identity,
        BUDGET.version,
        "budgets",
        ("ceiling",),
        tenant_column="tenant",
        scope_column="scope",
    )
    return order, budget


def _side(
    label: str,
    groups: tuple[ModuleDeclarations, ...],
    *,
    bindings: tuple[ResourceBinding, ...] | None = None,
    database: Path | None = None,
) -> RevisionSide:
    validation = validate_modules(*groups)
    if bindings is None:
        return RevisionSide(label, validation)
    assert database is not None
    report = preflight_binding(validation, _host(database, bindings))
    assert report.ok, report.diagnostics
    return RevisionSide(label, validation, bindings, report)


def _plain(label: str, groups: tuple[ModuleDeclarations, ...]) -> RevisionSide:
    return _side(label, groups)


def _verified(
    label: str,
    groups: tuple[ModuleDeclarations, ...],
    tmp_path: Path,
    *,
    schema: str = _BASE_SCHEMA,
    bindings: tuple[ResourceBinding, ...] | None = None,
) -> RevisionSide:
    tmp_path.mkdir(parents=True, exist_ok=True)
    database = _database(tmp_path / f"{label}.sqlite3", schema)
    return _side(
        label,
        groups,
        bindings=_bindings() if bindings is None else bindings,
        database=database,
    )


class VersionOnlyOne(ObjectType):
    identity = "compat.version_only"
    version = "1.0.0"
    label: str


class VersionOnlyModuleOne(Module):
    identity = "compat.version_only_module"
    version = "1.0.0"
    exports = (VersionOnlyOne,)


class VersionOnlyTwo(ObjectType):
    identity = "compat.version_only"
    version = "2.0.0"
    label: str


class VersionOnlyModuleTwo(Module):
    identity = "compat.version_only_module"
    version = "2.0.0"
    exports = (VersionOnlyTwo,)


class DuplicateOne(ObjectType):
    identity = "compat.duplicate"
    version = "1.0.0"
    label: str


class DuplicateTwo(ObjectType):
    identity = "compat.duplicate"
    version = "1.0.0"
    label: str


class DuplicateModule(Module):
    identity = "compat.duplicate_module"
    version = "1.0.0"
    exports = (DuplicateOne, DuplicateTwo)


def test_rename_keeps_the_contract_and_reports_only_new_artifact_bytes() -> None:
    diff = diff_revisions(_plain("B1", base.GROUPS), _plain("B2", renamed.GROUPS))

    assert diff.impact is Impact.PATCH
    assert diff.breaking == ()
    assert len(diff.changes_of(ChangeKind.ARTIFACT_BYTES)) == 4
    assert {item.identity for item in diff.changes_of(ChangeKind.ARTIFACT_BYTES)} == {
        "compat.amount",
        "compat.budget",
        "compat.order",
        "compat.approve_order",
    }
    assert diff.version_changes == ()
    assert {item.code for item in diff.version_warnings} == {"version_reused"}
    assert diff.certifies_compatibility is False


def test_additive_nullable_property_and_exports_are_minor() -> None:
    diff = diff_revisions(_plain("B1", base.GROUPS), _plain("B2", additive.GROUPS))

    assert diff.impact is Impact.MINOR
    assert diff.breaking == ()
    added = {item.field: item for item in diff.changes_of(ChangeKind.PROPERTY_ADDED)}
    assert added["note"].impact is Impact.MINOR
    definitions = {item.identity: item for item in diff.changes_of(ChangeKind.DEFINITION_ADDED)}
    assert definitions["compat.audit"].impact is Impact.MINOR
    assert definitions["compat.draft"].impact is Impact.PATCH
    assert any(
        item.code == "version_reused" and item.identity == "compat.order"
        for item in diff.version_warnings
    )
    assert all("enforces no release" in item.message for item in diff.version_warnings)


def test_breaking_property_link_key_and_policy_changes_are_all_reported() -> None:
    diff = diff_revisions(_plain("B1", base.GROUPS), _plain("B2", breaking.GROUPS))

    assert diff.impact is Impact.BREAKING
    kinds = {item.kind for item in diff.changes}
    assert {
        ChangeKind.PROPERTY_TYPE,
        ChangeKind.PROPERTY_ADDED,
        ChangeKind.KEY_TYPE,
        ChangeKind.LINK_TARGET,
        ChangeKind.LINK_CARDINALITY,
        ChangeKind.LINK_VISIBILITY,
        ChangeKind.PERMISSION,
        ChangeKind.APPROVAL,
        ChangeKind.COMMIT_REQUIREMENT,
        ChangeKind.DEPENDENCY_ADDED,
        ChangeKind.EXPORT_REMOVED,
    } <= kinds
    assert {item.kind for item in diff.breaking} >= {
        ChangeKind.PROPERTY_TYPE,
        ChangeKind.KEY_TYPE,
        ChangeKind.LINK_TARGET,
        ChangeKind.EXPORT_REMOVED,
    }
    assert all(
        item.security
        for item in diff.changes_of(ChangeKind.KEY_TYPE)
        + diff.changes_of(ChangeKind.LINK_TARGET)
        + diff.changes_of(ChangeKind.PERMISSION)
        + diff.changes_of(ChangeKind.APPROVAL)
    )
    assert {item.identity for item in diff.version_changes} == {
        "compat.order",
        "compat.approve_order",
    }
    assert diff.changes_of(ChangeKind.DEFINITION_ADDED)[0].identity == "compat.reserve"
    assert diff.certifies_compatibility is False


def test_second_navigable_route_is_reported_as_discovery_breaking() -> None:
    diff = diff_revisions(_plain("B1", base.GROUPS), _plain("B2", ambiguous.GROUPS))

    ambiguity = diff.changes_of(ChangeKind.DISCOVERY_AMBIGUITY)
    assert len(ambiguity) == 1
    assert ambiguity[0].impact is Impact.BREAKING
    assert ambiguity[0].identity == "compat.order"
    assert "second declared path" in ambiguity[0].reason
    assert diff.impact is Impact.BREAKING
    assert diff.changes_of(ChangeKind.DEFINITION_ADDED)[0].identity == "compat.audit_line"


def test_handler_only_change_is_patch_and_behavior_stays_unknown() -> None:
    diff = diff_revisions(_plain("B1", base.GROUPS), _plain("B2", handler_changed.GROUPS))

    assert diff.impact is Impact.PATCH
    assert diff.breaking == ()
    assert len(diff.changes_of(ChangeKind.ARTIFACT_BYTES)) == 4
    assert all(item.kind is ChangeKind.ARTIFACT_BYTES for item in diff.changes)
    assert any("Handler bodies" in item for item in diff.unobserved)
    assert diff.certifies_compatibility is False


def test_added_parameter_with_default_is_breaking_under_the_current_invocation() -> None:
    diff = diff_revisions(_plain("B1", base.GROUPS), _plain("B2", parameter_added.GROUPS))

    added = diff.changes_of(ChangeKind.PARAMETER_ADDED)
    assert len(added) == 1
    assert added[0].impact is Impact.BREAKING
    assert "exact parameter-name set" in added[0].reason
    assert diff.impact is Impact.BREAKING


def test_opening_visibility_is_unknown_until_destination_grants_are_checked() -> None:
    diff = diff_revisions(_plain("B1", visibility_internal.GROUPS), _plain("B2", base.GROUPS))

    visibility = diff.changes_of(ChangeKind.LINK_VISIBILITY)
    assert len(visibility) == 1
    assert visibility[0].impact is Impact.UNKNOWN
    assert visibility[0].security is True
    assert "destination grant" in visibility[0].reason
    assert diff.impact is Impact.UNKNOWN


def test_verified_binding_rename_is_a_deployment_migration(tmp_path: Path) -> None:
    before = _verified("B1", base.GROUPS, tmp_path / "before")
    after = _verified(
        "B2",
        base.GROUPS,
        tmp_path / "after",
        schema=_CHANGED_SCHEMA,
        bindings=_changed_bindings(),
    )

    diff = diff_revisions(before, after)

    assert diff.impact is Impact.DEPLOYMENT
    assert diff.breaking == ()
    assert {item.kind for item in diff.changes} == {
        ChangeKind.BINDING_TABLE,
        ChangeKind.BINDING_COLUMNS,
        ChangeKind.BINDING_KEY,
        ChangeKind.BINDING_VERSION_COLUMN,
        ChangeKind.BINDING_LINK,
    }
    assert all(item.impact is Impact.DEPLOYMENT for item in diff.deployment)
    assert diff.unknown == ()
    assert not any("No verified binding" in item for item in diff.unobserved)


def test_verified_binding_currency_change_is_breaking_and_security(
    tmp_path: Path,
) -> None:
    before = _verified("B1", base.GROUPS, tmp_path / "before")
    after = _verified(
        "B2",
        base.GROUPS,
        tmp_path / "after",
        bindings=_bindings(currency="VND"),
    )

    diff = diff_revisions(before, after)

    currency = diff.changes_of(ChangeKind.BINDING_CURRENCY)
    assert len(currency) == 1
    assert currency[0].impact is Impact.BREAKING
    assert currency[0].security is True
    assert diff.impact is Impact.BREAKING
    assert diff.certifies_compatibility is False


def test_declared_dependents_are_listed_without_guessing_external_consumers() -> None:
    diff = diff_revisions(_plain("B1", base.GROUPS), _plain("B2", breaking.GROUPS))

    pairs = {
        (item.dependent.identity, item.target_identity, item.field) for item in diff.dependencies
    }
    assert ("compat.approve_order", "compat.budget", "reads") in pairs
    assert all(item.side in {"B1", "B2"} for item in diff.dependencies)
    assert any("Consumers outside the declared graph" in item for item in diff.unobserved)


def test_version_warning_is_advisory_and_never_a_gate() -> None:
    before = RevisionSide(
        "B1", validate_modules(ModuleDeclarations(VersionOnlyModuleOne, (VersionOnlyOne,)))
    )
    after = RevisionSide(
        "B2", validate_modules(ModuleDeclarations(VersionOnlyModuleTwo, (VersionOnlyTwo,)))
    )

    diff = diff_revisions(before, after)

    assert diff.impact is None
    assert len(diff.version_changes) == 1
    assert diff.version_changes[0].before == "1.0.0"
    assert diff.version_changes[0].after == "2.0.0"
    assert diff.version_warnings[0].code == "version_changed_without_contract_change"
    assert "enforces no release rule" in diff.version_warnings[0].message
    assert diff.certifies_compatibility is False


def test_unverified_snapshot_or_bare_binding_is_refused(tmp_path: Path) -> None:
    invalid = validate_modules(ModuleDeclarations(DuplicateModule, (DuplicateOne, DuplicateTwo)))
    assert not invalid.ok
    with pytest.raises(DiffRefused) as refused:
        diff_revisions(RevisionSide("bad", invalid), _plain("good", base.GROUPS))
    assert refused.value.code == "validation_required"
    assert "compat.duplicate" not in str(refused.value)

    valid = validate_modules(*base.GROUPS)
    bare = RevisionSide("bare", valid, _bindings())
    with pytest.raises(DiffRefused) as refused:
        diff_revisions(bare, _plain("good", base.GROUPS))
    assert refused.value.code == "binding_preflight_required"

    database = _database(tmp_path / "binding.sqlite3", _BASE_SCHEMA)
    report = preflight_binding(validate_modules(*base.GROUPS), _host(database, _bindings()))
    assert report.ok
    mixed = RevisionSide("mixed", valid, _changed_bindings(), report)
    with pytest.raises(DiffRefused) as refused:
        diff_revisions(mixed, _plain("good", base.GROUPS))
    assert refused.value.code == "binding_mismatch"


def test_wrong_side_type_is_rejected() -> None:
    with pytest.raises(TypeError):
        diff_revisions(cast(RevisionSide, "not a side"), _plain("good", base.GROUPS))


def test_empty_diff_has_no_impact_and_keeps_non_claims() -> None:
    diff = diff_revisions(_plain("B1", base.GROUPS), _plain("B2", base.GROUPS))

    assert diff.changes == ()
    assert diff.impact is None
    assert diff.version_warnings == ()
    assert any("no consumer or backend was executed" in item for item in diff.unobserved)


def test_version_warning_type_is_exposed() -> None:
    assert VersionWarning("compat.order", "version_reused", "advisory").code == "version_reused"
