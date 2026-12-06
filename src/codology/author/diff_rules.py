"""Classification rules for observable static declaration changes.

These rules render author-facing reasons only. They never state that a revision
is compatible and never enforce a version or release gate.
"""

from __future__ import annotations

from typing import cast

from codology.author.diff_model import (
    BehaviorShape,
    ContractEdge,
    ContractField,
    DefinitionState,
    LinkShape,
    unit_like,
)
from codology.author.diff_types import Change, ChangeKind, Impact
from codology.model.snapshot import ApprovalView, CompositionView, DefinitionKey


def build_change(
    kind: ChangeKind,
    impact: Impact,
    identity: str,
    version: str | None,
    *,
    field: str | None = None,
    before: str | None = None,
    after: str | None = None,
    reason: str,
    security: bool = False,
) -> Change:
    return Change(kind, impact, identity, version, field, before, after, reason, security)


def _edge_text(edge: ContractEdge) -> str:
    suffix = f" ({edge.kind})" if edge.kind else ""
    return f"{edge.identity}@{edge.version}{suffix}"


def _field_text(field: ContractField) -> str:
    return (
        f"{field.logical_type} required={str(field.required).lower()} "
        f"nullable={str(field.nullable).lower()} unit={field.unit!r}"
    )


def _diff_contract_fields(before: DefinitionState, after: DefinitionState) -> list[Change]:
    """Compare exact logical field pins, not Python defaults or physical columns."""
    changes: list[Change] = []
    old = {item.name: item for item in before.contract_fields}
    new = {item.name: item for item in after.contract_fields}
    for name in sorted(set(old) | set(new)):
        previous = old.get(name)
        current = new.get(name)
        identity = before.key.identity
        version = after.key.version
        if previous is None:
            assert current is not None
            required = current.required
            changes.append(
                build_change(
                    ChangeKind.CONTRACT_FIELD_ADDED,
                    Impact.BREAKING if required else Impact.MINOR,
                    identity,
                    version,
                    field=name,
                    after=_field_text(current),
                    reason=(
                        "the exact shared shape gains a required field; a pinned consumer cannot "
                        "treat it as additive, because its old projection and writer shape stay "
                        "bound to the previous interface version."
                        if required
                        else "the exact shared shape gains an optional field; this does not "
                        "prove that an old pinned consumer can read it."
                    ),
                    security=unit_like(name, current.logical_type, current.unit),
                )
            )
            continue
        if current is None:
            changes.append(
                build_change(
                    ChangeKind.CONTRACT_FIELD_REMOVED,
                    Impact.BREAKING,
                    identity,
                    version,
                    field=name,
                    before=_field_text(previous),
                    reason="an old pinned projection or writer can still name this field.",
                    security=unit_like(name, previous.logical_type, previous.unit),
                )
            )
            continue
        if previous.logical_type != current.logical_type:
            changes.append(
                build_change(
                    ChangeKind.CONTRACT_FIELD_TYPE,
                    Impact.BREAKING,
                    identity,
                    version,
                    field=name,
                    before=previous.logical_type,
                    after=current.logical_type,
                    reason="the exact shared field type changed; old values or projections are "
                    "not proved to decode under the new pin.",
                    security=unit_like(name, previous.logical_type, current.logical_type),
                )
            )
        if previous.required != current.required:
            changes.append(
                build_change(
                    ChangeKind.CONTRACT_FIELD_REQUIREDNESS,
                    Impact.BREAKING,
                    identity,
                    version,
                    field=name,
                    before="required" if previous.required else "optional",
                    after="required" if current.required else "optional",
                    reason="requiredness is part of the exact shared shape; an old pinned "
                    "consumer keeps its own requiredness and cannot be upgraded silently.",
                )
            )
        if previous.nullable != current.nullable:
            changes.append(
                build_change(
                    ChangeKind.CONTRACT_FIELD_NULLABILITY,
                    Impact.BREAKING,
                    identity,
                    version,
                    field=name,
                    before="nullable" if previous.nullable else "non-null",
                    after="nullable" if current.nullable else "non-null",
                    reason="nullability is part of the exact shared shape; the accepted write "
                    "and read values change for a pinned consumer.",
                )
            )
        if previous.unit != current.unit:
            changes.append(
                build_change(
                    ChangeKind.CONTRACT_FIELD_UNIT,
                    Impact.BREAKING,
                    identity,
                    version,
                    field=name,
                    before=previous.unit,
                    after=current.unit,
                    reason="the pinned logical unit changed; equal stored values can carry a "
                    "different meaning and no coercion is implied.",
                    security=True,
                )
            )
    return changes


def _diff_implements(before: DefinitionState, after: DefinitionState) -> list[Change]:
    """Compare exact published interface pins; declaration order is irrelevant."""
    changes: list[Change] = []
    old = {(edge.identity, edge.kind): edge for edge in before.implements}
    new = {(edge.identity, edge.kind): edge for edge in after.implements}
    for key in sorted(set(old) & set(new), key=lambda item: (item[0], item[1] or "")):
        previous, current = old[key], new[key]
        if previous.version == current.version:
            continue
        changes.append(
            build_change(
                ChangeKind.IMPLEMENTS_CHANGED,
                Impact.BREAKING,
                before.key.identity,
                after.key.version,
                field="implements",
                before=_edge_text(previous),
                after=_edge_text(current),
                reason="the exact interface version implemented by this definition moved; an old "
                "composition pin cannot silently follow the new conformance edge.",
                security=True,
            )
        )
    old_identities = {edge.identity for edge in old.values()}
    new_identities = {edge.identity for edge in new.values()}
    for edge in (item for item in before.implements if item.identity not in new_identities):
        changes.append(
            build_change(
                ChangeKind.IMPLEMENTS_REMOVED,
                Impact.BREAKING,
                before.key.identity,
                after.key.version,
                field="implements",
                before=_edge_text(edge),
                reason="a previously declared conformance edge is gone; the old shared contract "
                "pin no longer describes this definition.",
                security=True,
            )
        )
    for edge in (item for item in after.implements if item.identity not in old_identities):
        changes.append(
            build_change(
                ChangeKind.IMPLEMENTS_ADDED,
                Impact.MINOR,
                before.key.identity,
                after.key.version,
                field="implements",
                after=_edge_text(edge),
                reason="a new conformance surface was declared; this does not change an existing "
                "composition membership or grant.",
            )
        )
    return changes


def _membership_edges(view: CompositionView) -> tuple[ContractEdge, ...]:
    edges = (ContractEdge(key.identity, key.version) for key in view.members)
    return tuple(sorted(edges, key=lambda edge: (edge.identity, edge.version)))


def _diff_membership(before: DefinitionState, after: DefinitionState) -> list[Change]:
    """Compare the exact published member set, never declaration or class order."""
    old_view = before.entry.composition
    new_view = after.entry.composition
    if old_view is None and new_view is None:
        return []
    changes: list[Change] = []
    identity = before.key.identity
    version = after.key.version
    if old_view is None or new_view is None:
        before_text = old_view.fingerprint if old_view is not None else None
        after_text = new_view.fingerprint if new_view is not None else None
        return [
            build_change(
                ChangeKind.MEMBERSHIP_FINGERPRINT,
                Impact.BREAKING,
                identity,
                version,
                field="members",
                before=before_text,
                after=after_text,
                reason="an exact composition membership was added or lost; an old pin cannot be "
                "reinterpreted as the new member set.",
                security=True,
            )
        ]
    pin_changed = old_view.contract != new_view.contract
    if pin_changed:
        changes.append(
            build_change(
                ChangeKind.CONTRACT_PIN,
                Impact.BREAKING,
                identity,
                version,
                field="contract",
                before=f"{old_view.contract.identity}@{old_view.contract.version}",
                after=f"{new_view.contract.identity}@{new_view.contract.version}",
                reason="the exact interface pinned by the composition moved; an old consumer "
                "keeps its own interface and member closure and is never retargeted.",
                security=True,
            )
        )

    old_edges = _membership_edges(old_view)
    new_edges = _membership_edges(new_view)
    old_versions = {(edge.identity, edge.version) for edge in old_edges}
    new_versions = {(edge.identity, edge.version) for edge in new_edges}
    new_by_identity = {edge.identity: edge for edge in new_edges}
    moved = [
        (edge, new_by_identity[edge.identity])
        for edge in old_edges
        if edge.identity in new_by_identity and (edge.identity, edge.version) not in new_versions
    ]
    for previous, current in moved:
        changes.append(
            build_change(
                ChangeKind.MEMBER_VERSION_MOVED,
                Impact.BREAKING,
                identity,
                version,
                field="members",
                before=_edge_text(previous),
                after=_edge_text(current),
                reason="a member moved to another exact definition version; the old member set "
                "and fingerprint do not cover the new row set.",
                security=True,
            )
        )
    unchanged = old_versions & new_versions
    moved_old = {(edge.identity, edge.version) for edge, _ in moved}
    moved_new = {(edge.identity, edge.version) for _, edge in moved}
    remaining_old = [
        edge for edge in old_edges if (edge.identity, edge.version) not in moved_old | unchanged
    ]
    remaining_new = [
        edge for edge in new_edges if (edge.identity, edge.version) not in moved_new | unchanged
    ]
    pairs = min(len(remaining_old), len(remaining_new))
    for previous, current in zip(remaining_old[:pairs], remaining_new[:pairs], strict=True):
        changes.append(
            build_change(
                ChangeKind.MEMBER_REPLACED,
                Impact.BREAKING,
                identity,
                version,
                field="members",
                before=_edge_text(previous),
                after=_edge_text(current),
                reason="a member was replaced by a different exact definition; this is a new "
                "composition revision, not an additive extension of the old pin.",
                security=True,
            )
        )
    for edge in remaining_old[pairs:]:
        changes.append(
            build_change(
                ChangeKind.MEMBER_REMOVED,
                Impact.BREAKING,
                identity,
                version,
                field="members",
                before=_edge_text(edge),
                reason="a pinned member was removed; old consumers can no longer read its rows "
                "under the same composition pin.",
                security=True,
            )
        )
    for edge in remaining_new[pairs:]:
        changes.append(
            build_change(
                ChangeKind.MEMBER_ADDED,
                Impact.BREAKING,
                identity,
                version,
                field="members",
                after=_edge_text(edge),
                reason="a new member changes the exact set, order and count of a pinned consumer; "
                "the new-contract reader may see more, but the old pin does not expand.",
                security=True,
            )
        )
    if pin_changed or old_view.fingerprint != new_view.fingerprint:
        changes.append(
            build_change(
                ChangeKind.MEMBERSHIP_FINGERPRINT,
                Impact.BREAKING,
                identity,
                version,
                field="members",
                before=old_view.fingerprint,
                after=new_view.fingerprint,
                reason="the canonical contract/member fingerprint changed; declaration order and "
                "Python class names do not enter it, so this is a distinct exact pin.",
                security=True,
            )
        )
    return changes


def _diff_composition_dependency(before: DefinitionState, after: DefinitionState) -> list[Change]:
    """Compare one Function's exact Composition pin without expanding members."""
    old = before.composition_dependency
    new = after.composition_dependency
    if old == new:
        return []
    return [
        build_change(
            ChangeKind.COMPOSITION_DEPENDENCY,
            Impact.BREAKING,
            before.key.identity,
            after.key.version,
            field="dependency",
            before=_edge_text(old) if old is not None else None,
            after=_edge_text(new) if new is not None else None,
            reason="the exact Composition pin read by this Function moved. The edge is read "
            "as one dependency, never expanded into member reads or writes, and no old pin "
            "silently follows a newer default.",
            security=True,
        )
    ]


def _diff_fields(before: DefinitionState, after: DefinitionState) -> list[Change]:
    changes: list[Change] = []
    behavior = before.behavior is not None
    old = {item.name: item for item in before.fields}
    new = {item.name: item for item in after.fields}
    for name in sorted(set(old) | set(new)):
        previous = old.get(name)
        current = new.get(name)
        if previous is None:
            assert current is not None
            if behavior:
                changes.append(
                    build_change(
                        ChangeKind.PARAMETER_ADDED,
                        Impact.BREAKING,
                        before.key.identity,
                        after.key.version,
                        field=name,
                        after=current.core,
                        reason=(
                            "the current invocation contract matches the exact parameter-name "
                            "set; an old call omits the new parameter even when a Python "
                            "default is declared."
                        ),
                    )
                )
                continue
            impact = Impact.MINOR if current.optional else Impact.BREAKING
            reason = (
                "a nullable property is additive only if readers and decoders accept an "
                "absent or NULL value; the annotation does not prove an executable default."
                if current.optional
                else "a required property makes an old write that lacks the value invalid."
            )
            changes.append(
                build_change(
                    ChangeKind.PROPERTY_ADDED,
                    impact,
                    before.key.identity,
                    after.key.version,
                    field=name,
                    after=current.core,
                    reason=reason,
                    security=unit_like(name, current.core),
                )
            )
            continue
        if current is None:
            changes.append(
                build_change(
                    ChangeKind.PARAMETER_REMOVED if behavior else ChangeKind.PROPERTY_REMOVED,
                    Impact.BREAKING,
                    before.key.identity,
                    after.key.version,
                    field=name,
                    before=previous.core,
                    reason="an old caller or reader may still supply or request this field.",
                )
            )
            continue
        if previous.core != current.core:
            changes.append(
                build_change(
                    ChangeKind.PARAMETER_TYPE if behavior else ChangeKind.PROPERTY_TYPE,
                    Impact.BREAKING,
                    before.key.identity,
                    after.key.version,
                    field=name,
                    before=previous.core,
                    after=current.core,
                    reason=(
                        "a value or argument accepted under the old type may be rejected or "
                        "change meaning under the new type; an explicit data audit and "
                        "conversion are required."
                    ),
                    security=unit_like(name, previous.core, current.core),
                )
            )
        if previous.optional != current.optional:
            changes.append(
                build_change(
                    ChangeKind.PARAMETER_OPTIONALITY
                    if behavior
                    else ChangeKind.PROPERTY_OPTIONALITY,
                    Impact.BREAKING,
                    before.key.identity,
                    after.key.version,
                    field=name,
                    before="optional" if previous.optional else "required",
                    after="optional" if current.optional else "required",
                    reason=(
                        "nullability changes both the accepted write shape and the read shape; "
                        "a missing value or NULL is observable to old consumers."
                    ),
                )
            )
        if previous.value_shape != current.value_shape:
            changes.append(
                build_change(
                    ChangeKind.PROPERTY_VALUE_SHAPE,
                    Impact.BREAKING,
                    before.key.identity,
                    after.key.version,
                    field=name,
                    before=previous.value_shape or None,
                    after=current.value_shape or None,
                    reason=(
                        "the inline Value shape changed while the outer annotation stayed "
                        "the same; old encoded values may no longer decode."
                    ),
                    security=unit_like(name, previous.value_shape, current.value_shape),
                )
            )
        if behavior and previous.has_default != current.has_default:
            changes.append(
                build_change(
                    ChangeKind.PARAMETER_DEFAULT,
                    Impact.BREAKING,
                    before.key.identity,
                    after.key.version,
                    field=name,
                    before="default" if previous.has_default else "required",
                    after="default" if current.has_default else "required",
                    reason=(
                        "the current invocation contract matches the exact parameter-name "
                        "set; a declared default does not make an omitted parameter accepted."
                    ),
                )
            )
    return changes


def _diff_links(before: DefinitionState, after: DefinitionState) -> list[Change]:
    changes: list[Change] = []
    old = dict(before.links)
    new = dict(after.links)
    for name in sorted(set(old) | set(new)):
        previous = old.get(name)
        current = new.get(name)
        field = f"links.{name}"
        if previous is None:
            assert current is not None
            if current.visibility == "navigable":
                changes.append(
                    build_change(
                        ChangeKind.LINK_ADDED,
                        Impact.MINOR,
                        before.key.identity,
                        after.key.version,
                        field=field,
                        after=_link_text(current),
                        reason=(
                            "a new navigable Link adds a traversal surface; whether it exposes "
                            "the target depends on host grants, which this diff does not read. "
                            "Discovery ambiguity is checked separately."
                        ),
                        security=True,
                    )
                )
            else:
                changes.append(
                    build_change(
                        ChangeKind.LINK_ADDED,
                        Impact.PATCH,
                        before.key.identity,
                        after.key.version,
                        field=field,
                        after=_link_text(current),
                        reason="an internal Link is not a caller traversal surface.",
                    )
                )
            continue
        if current is None:
            changes.append(
                build_change(
                    ChangeKind.LINK_REMOVED,
                    Impact.BREAKING,
                    before.key.identity,
                    after.key.version,
                    field=field,
                    before=_link_text(previous),
                    reason="a previously declared traversal is gone; a matching old call fails.",
                    security=True,
                )
            )
            continue
        if previous.target != current.target:
            changes.append(
                build_change(
                    ChangeKind.LINK_TARGET,
                    Impact.BREAKING,
                    before.key.identity,
                    after.key.version,
                    field=field,
                    before=target_text(previous.target),
                    after=target_text(current.target),
                    reason="the relationship now names a different definition identity or version.",
                    security=True,
                )
            )
        if previous.cardinality != current.cardinality:
            changes.append(
                build_change(
                    ChangeKind.LINK_CARDINALITY,
                    Impact.BREAKING,
                    before.key.identity,
                    after.key.version,
                    field=field,
                    before=previous.cardinality,
                    after=current.cardinality,
                    reason="a single-value read shape becomes a collection, or the reverse.",
                    security=True,
                )
            )
        if previous.optionality != current.optionality:
            changes.append(
                build_change(
                    ChangeKind.LINK_OPTIONALITY,
                    Impact.BREAKING,
                    before.key.identity,
                    after.key.version,
                    field=field,
                    before=previous.optionality,
                    after=current.optionality,
                    reason=(
                        "required/optional changes the accepted write shape and whether a "
                        "missing target is observable."
                    ),
                    security=True,
                )
            )
        if previous.visibility != current.visibility:
            if current.visibility == "navigable":
                changes.append(
                    build_change(
                        ChangeKind.LINK_VISIBILITY,
                        Impact.UNKNOWN,
                        before.key.identity,
                        after.key.version,
                        field=field,
                        before=previous.visibility,
                        after=current.visibility,
                        reason=(
                            "opening traversal is additive only when the destination grant "
                            "stays separate; host grants are outside this static diff."
                        ),
                        security=True,
                    )
                )
            else:
                changes.append(
                    build_change(
                        ChangeKind.LINK_VISIBILITY,
                        Impact.BREAKING,
                        before.key.identity,
                        after.key.version,
                        field=field,
                        before=previous.visibility,
                        after=current.visibility,
                        reason="a previously navigable edge is now closed to traversal.",
                        security=True,
                    )
                )
    return changes


def _link_text(shape: LinkShape) -> str:
    return (
        f"{target_text(shape.target)} {shape.cardinality} {shape.visibility} "
        f"{shape.optionality or 'unspecified'}"
    )


def target_text(target: DefinitionKey | None) -> str:
    return "unresolved" if target is None else f"{target.identity}@{target.version}"


def _diff_dependencies(
    before: BehaviorShape,
    after: BehaviorShape,
    identity: str,
    version: str,
) -> list[Change]:
    changes: list[Change] = []
    for field in ("reads", "writes", "calls", "effects"):
        old = set(cast(tuple[str, ...], getattr(before, field)))
        new = set(cast(tuple[str, ...], getattr(after, field)))
        for identity in sorted(new - old):
            changes.append(
                build_change(
                    ChangeKind.DEPENDENCY_ADDED,
                    Impact.BREAKING,
                    identity,
                    version,
                    field=field,
                    after=identity,
                    reason=(
                        "the declared execution closure gains a dependency, so the pinned "
                        "manifest, required bindings or live grants can differ."
                    ),
                    security=field in {"reads", "writes", "effects"},
                )
            )
        for identity in sorted(old - new):
            changes.append(
                build_change(
                    ChangeKind.DEPENDENCY_REMOVED,
                    Impact.BREAKING,
                    identity,
                    version,
                    field=field,
                    before=identity,
                    reason="the declared execution closure loses a dependency or effect.",
                    security=field in {"reads", "writes", "effects"},
                )
            )
    return changes


def _diff_behavior(before: DefinitionState, after: DefinitionState) -> list[Change]:
    previous = before.behavior
    current = after.behavior
    if previous is None or current is None:
        return []
    changes: list[Change] = []
    if previous.permission != current.permission:
        changes.append(
            build_change(
                ChangeKind.PERMISSION,
                Impact.BREAKING,
                before.key.identity,
                after.key.version,
                field="permission",
                before=previous.permission,
                after=current.permission,
                reason="the access claim required to invoke the definition changed.",
                security=True,
            )
        )
    if previous.commit_requirement != current.commit_requirement:
        changes.append(
            build_change(
                ChangeKind.COMMIT_REQUIREMENT,
                Impact.BREAKING,
                before.key.identity,
                after.key.version,
                field="commitRequirement",
                before=previous.commit_requirement,
                after=current.commit_requirement,
                reason=(
                    "the declared commit guarantee or required provider capability changed; "
                    "pending executions and deployment binding can be affected."
                ),
                security=True,
            )
        )
    if previous.approval != current.approval:
        changes.append(
            build_change(
                ChangeKind.APPROVAL,
                Impact.BREAKING,
                before.key.identity,
                after.key.version,
                field="approval",
                before=_approval_text(previous.approval),
                after=_approval_text(current.approval),
                reason=(
                    "an approval condition, role or self-approval rule changed; a decision "
                    "that used to pass may now take another branch or require reapproval."
                ),
                security=True,
            )
        )
    if previous.result != current.result or previous.result_optional != current.result_optional:
        changes.append(
            build_change(
                ChangeKind.RESULT_TYPE,
                Impact.BREAKING,
                before.key.identity,
                after.key.version,
                field="result",
                before=previous.result,
                after=current.result,
                reason="the declared Function/Action result shape changed.",
                security=unit_like(previous.result, current.result),
            )
        )
    changes.extend(_diff_dependencies(previous, current, before.key.identity, after.key.version))
    return changes


def _approval_text(approval: ApprovalView | None) -> str:
    if approval is None:
        return "absent"
    return f"role={approval.role} self_approval={approval.self_approval} when={approval.when!r}"


def diff_definition(before: DefinitionState, after: DefinitionState) -> list[Change]:
    changes: list[Change] = []
    if before.kind != after.kind:
        changes.append(
            build_change(
                ChangeKind.KIND_CHANGED,
                Impact.BREAKING,
                before.key.identity,
                after.key.version,
                before=before.kind,
                after=after.kind,
                reason="the definition kind changed; lookup and call shape cannot stay the same.",
            )
        )
        return changes
    if before.owner != after.owner:
        changes.append(
            build_change(
                ChangeKind.OWNER_CHANGED,
                Impact.BREAKING,
                before.key.identity,
                after.key.version,
                field="owner",
                before=before.owner,
                after=after.owner,
                reason="the owning module, export boundary and administrative authority changed.",
                security=True,
            )
        )
    if before.exported != after.exported:
        kind = ChangeKind.EXPORT_ADDED if after.exported else ChangeKind.EXPORT_REMOVED
        changes.append(
            build_change(
                kind,
                Impact.MINOR if after.exported else Impact.BREAKING,
                before.key.identity,
                after.key.version,
                field="export",
                before=str(before.exported).lower(),
                after=str(after.exported).lower(),
                reason=(
                    "a new exported definition is additive for old consumers."
                    if after.exported
                    else "an old consumer outside the graph can no longer name this definition."
                ),
            )
        )
    if before.kind == "ObjectType" and before.key_type != after.key_type:
        changes.append(
            build_change(
                ChangeKind.KEY_TYPE,
                Impact.BREAKING,
                before.key.identity,
                after.key.version,
                field="keyType",
                before=before.key_type,
                after=after.key_type,
                reason=(
                    "the declared key grammar or identity metadata changed; old keys and refs "
                    "are not proven to resolve and need a data/ref audit."
                ),
                security=True,
            )
        )
    changes.extend(_diff_fields(before, after))
    if before.kind == "ObjectType":
        changes.extend(_diff_links(before, after))
    changes.extend(_diff_behavior(before, after))
    changes.extend(_diff_contract_fields(before, after))
    changes.extend(_diff_implements(before, after))
    if before.kind == "Composition":
        changes.extend(_diff_membership(before, after))
    changes.extend(_diff_composition_dependency(before, after))
    return changes
