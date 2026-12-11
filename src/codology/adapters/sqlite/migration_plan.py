"""Declaration checks for one host-declared migration plan.

The plan is compared before any file is opened: identity and field sets,
key/revision/tenant/scope roles, link mappings and explicit representation
changes must all describe one lossless transformation. A refusal carries a
closed-vocabulary diagnostic and never touches live data.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from codology.adapters.sqlite.migration_support import (
    AddColumn,
    MigrationDiagnostic,
    MigrationPhase,
    ResourcePlan,
    SchemaMigration,
    diagnostic,
    reject,
)
from codology.adapters.sqlite.representation import RepresentationChange
from codology.read.mapping import ResourceBinding


def resource_plans(plan: SchemaMigration) -> tuple[ResourcePlan, ...]:
    issues: list[MigrationDiagnostic] = []
    before, after = _collect_bindings(plan, issues)
    if plan.from_version == plan.to_version:
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "version_unchanged",
                "a migration must name two different schema versions.",
            )
        )
    additions, conversions = _collect_declared(plan, before, after, issues)
    plans: list[ResourcePlan] = []
    for identity, source in before.items():
        plans.append(
            _plan_resource(
                identity,
                source,
                after[identity],
                additions.get(identity, ()),
                conversions.get(identity, ()),
                issues,
            )
        )
    reject(issues)
    return tuple(plans)


def _collect_bindings(
    plan: SchemaMigration, issues: list[MigrationDiagnostic]
) -> tuple[dict[str, ResourceBinding], dict[str, ResourceBinding]]:
    before = {binding.identity: binding for binding in plan.before}
    after = {binding.identity: binding for binding in plan.after}
    if len(before) != len(plan.before) or len(after) != len(plan.after):
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE, "duplicate_identity", "a resource identity is mapped twice."
            )
        )
        reject(issues)
    if set(before) != set(after):
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "identity_set_changed",
                "before and after mappings must cover the same identities.",
            )
        )
        reject(issues)
    return before, after


def _collect_declared(
    plan: SchemaMigration,
    before: dict[str, ResourceBinding],
    after: dict[str, ResourceBinding],
    issues: list[MigrationDiagnostic],
) -> tuple[dict[str, list[AddColumn]], dict[str, list[RepresentationChange]]]:
    additions: dict[str, list[AddColumn]] = {}
    for item in plan.additions:
        additions.setdefault(item.identity, []).append(item)
    conversions: dict[str, list[RepresentationChange]] = {}
    for change in plan.changes:
        conversions.setdefault(change.identity, []).append(change)
    for identity in conversions:
        if identity not in after:
            issues.append(
                diagnostic(
                    MigrationPhase.DECLARE,
                    "unknown_resource",
                    "a representation change names an unmapped resource.",
                    identity=identity,
                )
            )
    for identity, items in additions.items():
        if identity not in after:
            issues.append(
                diagnostic(
                    MigrationPhase.DECLARE,
                    "unknown_resource",
                    "an additive column names an unmapped resource.",
                    identity=identity,
                )
            )
            continue
        names = [item.name for item in items]
        if len(names) != len(set(names)):
            issues.append(
                diagnostic(
                    MigrationPhase.DECLARE,
                    "duplicate_addition",
                    "one column is added twice.",
                    identity=identity,
                )
            )
        for item in items:
            if item.name not in after[identity].columns or item.name in before[identity].columns:
                issues.append(
                    diagnostic(
                        MigrationPhase.DECLARE,
                        "addition_mismatch",
                        "an added column must be in the destination mapping "
                        "and absent from the source mapping.",
                        identity=identity,
                        field=item.name,
                    )
                )
    return additions, conversions


def _plan_resource(
    identity: str,
    source: ResourceBinding,
    target: ResourceBinding,
    own: Sequence[AddColumn],
    declared_changes: Sequence[RepresentationChange],
    issues: list[MigrationDiagnostic],
) -> ResourcePlan:
    _check_definition_pins(source, target, identity, issues)
    _check_field_set(source, target, own, identity, issues)
    role_pairs = _role_pairs(source, target)
    _check_role_pairs(role_pairs, identity, issues)
    field_pairs = _field_pairs(source, target, own)
    link_pairs = _link_pairs(source, target, identity, issues)
    pairs = tuple(dict.fromkeys((*role_pairs, *field_pairs, *link_pairs)))
    _check_rename_ambiguity(pairs, identity, issues)
    own_changes = _validate_conversions(source, target, identity, declared_changes, issues)
    return ResourcePlan(
        source,
        target,
        tuple((old, new) for old, new in pairs if old != new),
        tuple(own),
        own_changes,
    )


def _check_definition_pins(
    source: ResourceBinding,
    target: ResourceBinding,
    identity: str,
    issues: list[MigrationDiagnostic],
) -> None:
    if source.version != target.version:
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "definition_version_changed",
                "a physical remap cannot change the definition version.",
                identity=identity,
            )
        )
    if source.currency != target.currency:
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "codec_changed",
                "a migration cannot change the pinned money codec.",
                identity=identity,
            )
        )


def _check_field_set(
    source: ResourceBinding,
    target: ResourceBinding,
    own: Sequence[AddColumn],
    identity: str,
    issues: list[MigrationDiagnostic],
) -> None:
    if len(target.columns) != len(source.columns) + len(own):
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "field_set_changed",
                "only declared additive columns may change a field set.",
                identity=identity,
            )
        )
    elif {item.name for item in own} != set(target.columns[len(source.columns) :]) or any(
        item.name in target.columns[: len(source.columns)] for item in own
    ):
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "addition_mismatch",
                "added columns must be the destination's trailing columns.",
                identity=identity,
            )
        )


def _role_pairs(source: ResourceBinding, target: ResourceBinding) -> tuple[tuple[str, str], ...]:
    return (
        (source.key_column, target.key_column),
        (source.version_column, target.version_column),
        (cast(str, source.tenant_column), cast(str, target.tenant_column)),
        (cast(str, source.scope_column), cast(str, target.scope_column)),
    )


def _check_role_pairs(
    role_pairs: tuple[tuple[str, str], ...],
    identity: str,
    issues: list[MigrationDiagnostic],
) -> None:
    if any(not left or not right for left, right in role_pairs):
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "role_mapping_missing",
                "tenant, scope, key and revision must be mapped on both sides.",
                identity=identity,
            )
        )
    if len({pair[0] for pair in role_pairs}) != 4 or len({pair[1] for pair in role_pairs}) != 4:
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "role_ambiguous",
                "key, revision, tenant and scope must be distinct.",
                identity=identity,
            )
        )


def _field_pairs(
    source: ResourceBinding, target: ResourceBinding, own: Sequence[AddColumn]
) -> tuple[tuple[str, str], ...]:
    if len(target.columns) - len(own) == len(source.columns):
        base_target = target.columns[: len(target.columns) - len(own)]
        return tuple(zip(source.columns, base_target, strict=True))
    return ()


def _link_pairs(
    source: ResourceBinding,
    target: ResourceBinding,
    identity: str,
    issues: list[MigrationDiagnostic],
) -> tuple[tuple[str, str], ...]:
    if {link.name for link in source.links} != {link.name for link in target.links}:
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "link_set_changed",
                "before and after mappings must carry the same links.",
                identity=identity,
            )
        )
        return ()
    targets = {link.name: link for link in target.links}
    if not all(targets[link.name].target == link.target for link in source.links):
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "link_target_changed",
                "a link target cannot change in a remap.",
                identity=identity,
            )
        )
        return ()
    for link in source.links:
        current = targets[link.name]
        if current.traversal != link.traversal:
            issues.append(
                diagnostic(
                    MigrationPhase.DECLARE,
                    "link_visibility_changed",
                    "a mapped link visibility cannot change in a migration.",
                    identity=identity,
                    field=link.name,
                )
            )
        if current.unique_target != link.unique_target:
            issues.append(
                diagnostic(
                    MigrationPhase.DECLARE,
                    "link_cardinality_changed",
                    "a mapped link cardinality cannot change in a migration.",
                    identity=identity,
                    field=link.name,
                )
            )
        if current.foreign_key_side != link.foreign_key_side:
            issues.append(
                diagnostic(
                    MigrationPhase.DECLARE,
                    "link_side_changed",
                    "the foreign-key side cannot change in a migration.",
                    identity=identity,
                    field=link.name,
                )
            )
    return tuple((link.foreign_key, targets[link.name].foreign_key) for link in source.links)


def _check_rename_ambiguity(
    pairs: tuple[tuple[str, str], ...],
    identity: str,
    issues: list[MigrationDiagnostic],
) -> None:
    olds = [old for old, _ in pairs]
    news = [new for _, new in pairs]
    if len(olds) != len(set(olds)) or len(news) != len(set(news)):
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "rename_ambiguous",
                "one column may not be renamed from or to two names.",
                identity=identity,
            )
        )


def _validate_conversions(
    source: ResourceBinding,
    target: ResourceBinding,
    identity: str,
    declared_changes: Sequence[RepresentationChange],
    issues: list[MigrationDiagnostic],
) -> tuple[RepresentationChange, ...]:
    own_changes = tuple(declared_changes)
    changed_fields = [item.field for item in own_changes]
    if len(changed_fields) != len(set(changed_fields)):
        issues.append(
            diagnostic(
                MigrationPhase.DECLARE,
                "duplicate_conversion",
                "one field carries two representation changes.",
                identity=identity,
            )
        )
    base_target = target.columns[: len(source.columns)]
    target_roles = {
        target.key_column,
        target.version_column,
        cast(str, target.tenant_column),
        cast(str, target.scope_column),
    }
    source_roles = {
        source.key_column,
        source.version_column,
        cast(str, source.tenant_column),
        cast(str, source.scope_column),
    }
    target_keys = {link.foreign_key for link in target.links}
    source_keys = {link.foreign_key for link in source.links}
    for change in own_changes:
        if change.from_unit != change.to_unit:
            issues.append(
                diagnostic(
                    MigrationPhase.DECLARE,
                    "unit_change_refused",
                    "a representation change cannot change the semantic unit.",
                    identity=identity,
                    field=change.field,
                )
            )
        if change.from_scale == change.to_scale:
            issues.append(
                diagnostic(
                    MigrationPhase.DECLARE,
                    "scale_unchanged",
                    "a representation change must name two different scales.",
                    identity=identity,
                    field=change.field,
                )
            )
        refusal = _conversion_refusal(
            change,
            source,
            target,
            base_target,
            target_roles,
            source_roles,
            target_keys,
            source_keys,
            identity,
        )
        if refusal is not None:
            issues.append(refusal)
    return own_changes


def _conversion_refusal(
    change: RepresentationChange,
    source: ResourceBinding,
    target: ResourceBinding,
    base_target: tuple[str, ...],
    target_roles: set[str],
    source_roles: set[str],
    target_keys: set[str],
    source_keys: set[str],
    identity: str,
) -> MigrationDiagnostic | None:
    if change.field == target.key_column:
        return diagnostic(
            MigrationPhase.DECLARE,
            "key_conversion_refused",
            "a representation change cannot rewrite a logical key.",
            identity=identity,
            field=change.field,
        )
    if change.field in target_roles:
        return diagnostic(
            MigrationPhase.DECLARE,
            "identity_conversion_refused",
            "a representation change cannot rewrite the tenant, scope or revision.",
            identity=identity,
            field=change.field,
        )
    if change.field in target_keys:
        return diagnostic(
            MigrationPhase.DECLARE,
            "link_conversion_refused",
            "a representation change cannot rewrite a foreign-key value.",
            identity=identity,
            field=change.field,
        )
    if change.field not in base_target:
        return diagnostic(
            MigrationPhase.DECLARE,
            "conversion_field_missing",
            "a representation change must target a mapped destination field.",
            identity=identity,
            field=change.field,
        )
    source_field = source.columns[base_target.index(change.field)]
    if source_field == source.key_column:
        return diagnostic(
            MigrationPhase.DECLARE,
            "key_conversion_refused",
            "a representation change cannot rewrite a logical key.",
            identity=identity,
            field=change.field,
        )
    if source_field in source_roles:
        return diagnostic(
            MigrationPhase.DECLARE,
            "identity_conversion_refused",
            "a representation change cannot rewrite the tenant, scope or revision.",
            identity=identity,
            field=change.field,
        )
    if source_field in source_keys:
        return diagnostic(
            MigrationPhase.DECLARE,
            "link_conversion_refused",
            "a representation change cannot rewrite a foreign-key value.",
            identity=identity,
            field=change.field,
        )
    return None
