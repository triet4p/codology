"""Comparison of Link, export, interface and composition facts in structural IR."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from codology.evolution.report import ReadDirection
from codology.evolution.structural import (
    BOTH_DIRECTIONS,
    ComparisonContext,
    DeltaGroup,
    StructuralDelta,
    as_array,
    as_boolean,
    as_mapping,
    as_text,
    compare_presence_fact,
    escape_pointer,
    reference_map,
    same_value,
)


def _link_map(body: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    result: dict[str, Mapping[str, object]] = {}
    for entry in as_array(body.get("links")):
        item = as_mapping(entry)
        name = as_text(item.get("name"))
        if name is not None:
            result[name] = item
    return result


def compare_link_group(ctx: ComparisonContext) -> None:
    """Compare named Link edges, including cardinality-decrease ambiguity."""
    before_links = _link_map(ctx.pair.before.body)
    after_links = _link_map(ctx.pair.after.body)
    for name in sorted(set(before_links) | set(after_links)):
        path = f"{ctx.root}/links/{escape_pointer(name)}"
        before = before_links.get(name)
        after = after_links.get(name)
        if before is None:
            ctx.emit(
                group=DeltaGroup.LINK,
                delta_kind="link_added",
                path=path,
                before_value=None,
                after_value=dict(after or {}),
                direction=ReadDirection.NEW_TO_OLD,
                reason="link is declared only in after revision; no rename mapping is assumed",
            )
            continue
        if after is None:
            ctx.emit(
                group=DeltaGroup.LINK,
                delta_kind="link_removed",
                path=path,
                before_value=dict(before),
                after_value=None,
                direction=ReadDirection.OLD_TO_NEW,
                reason="link is declared only in before revision; no rename mapping is assumed",
            )
            continue
        before_target = before.get("target")
        after_target = after.get("target")
        if not same_value(before_target, after_target):
            ctx.emit(
                group=DeltaGroup.LINK,
                delta_kind="link_target_changed",
                path=f"{path}/target",
                before_value=before_target,
                after_value=after_target,
                direction=BOTH_DIRECTIONS,
                reason="link target pin differs between revisions; no target mapping is assumed",
            )
        before_card = as_text(before.get("cardinality"))
        after_card = as_text(after.get("cardinality"))
        if not same_value(before_card, after_card):
            ambiguous = before_card == "many" and after_card == "one"
            direction = ReadDirection.NEW_TO_OLD if ambiguous else ReadDirection.OLD_TO_NEW
            ctx.emit(
                group=DeltaGroup.LINK,
                delta_kind="link_cardinality_changed",
                path=f"{path}/cardinality",
                before_value=before_card,
                after_value=after_card,
                direction=direction,
                reason=(
                    "cardinality decreased from many to one; no element is selected by this layer"
                    if ambiguous
                    else "link cardinality changed; no element selection is inferred"
                ),
                undetermined=ambiguous,
            )
        compare_presence_fact(
            ctx,
            group=DeltaGroup.LINK,
            delta_kind="link_required_changed",
            path=f"{path}/required",
            fact="required",
            before=as_boolean(before.get("required")),
            after=as_boolean(after.get("required")),
        )
        before_navigable = as_boolean(before.get("navigable"))
        after_navigable = as_boolean(after.get("navigable"))
        if not same_value(before_navigable, after_navigable):
            ctx.emit(
                group=DeltaGroup.LINK,
                delta_kind="link_navigable_changed",
                path=f"{path}/navigable",
                before_value=before_navigable,
                after_value=after_navigable,
                direction=ReadDirection.NOT_APPLICABLE,
                reason="navigability is a traversal declaration, not a payload read fact",
            )
        before_visibility = as_text(before.get("visibility"))
        after_visibility = as_text(after.get("visibility"))
        if not same_value(before_visibility, after_visibility):
            ctx.emit(
                group=DeltaGroup.LINK,
                delta_kind="link_visibility_changed",
                path=f"{path}/visibility",
                before_value=before_visibility,
                after_value=after_visibility,
                direction=ReadDirection.NOT_APPLICABLE,
                reason="link visibility is a module boundary declaration, not a payload read fact",
            )


def compare_definition_export(ctx: ComparisonContext) -> None:
    """Compare one definition's export flag (module boundary, no read direction)."""
    before = as_boolean(ctx.pair.before.body.get("exported"))
    after = as_boolean(ctx.pair.after.body.get("exported"))
    if not same_value(before, after):
        ctx.emit(
            group=DeltaGroup.EXPORT,
            delta_kind="definition_export_changed",
            path=f"{ctx.root}/exported",
            before_value=before,
            after_value=after,
            direction=ReadDirection.NOT_APPLICABLE,
            reason="definition export flag changed; this is a module boundary fact",
        )


def _export_map(document: Mapping[str, object]) -> dict[tuple[str, str], dict[str, object]]:
    result: dict[tuple[str, str], dict[str, object]] = {}
    for entry in as_array(document.get("modules")):
        module = as_mapping(entry)
        module_identity = as_text(module.get("identity"))
        for raw in as_array(module.get("exports")):
            item = as_mapping(raw)
            identity = as_text(item.get("identity"))
            kind = as_text(item.get("kind"))
            if module_identity is None or identity is None or kind is None:
                continue
            result[(kind, identity)] = {
                "module": module_identity,
                "version": item.get("version"),
            }
    return result


def compare_module_exports(
    before: Mapping[str, object], after: Mapping[str, object]
) -> list[StructuralDelta]:
    """Compare exact module export pins once per document pair, independent of array order."""
    deltas: list[StructuralDelta] = []
    before_exports = _export_map(before)
    after_exports = _export_map(after)
    for key in sorted(set(before_exports) | set(after_exports)):
        kind, identity = key
        before_entry = before_exports.get(key)
        after_entry = after_exports.get(key)
        if same_value(before_entry, after_entry):
            continue
        owner = cast(str, (after_entry or before_entry or {}).get("module"))
        path = (
            f"/modules/{escape_pointer(owner)}/exports/"
            f"{escape_pointer(kind)}/{escape_pointer(identity)}"
        )
        if before_entry is None:
            delta_kind, reason = (
                "module_export_added",
                "definition is newly listed in module exports",
            )
        elif after_entry is None:
            delta_kind, reason = (
                "module_export_removed",
                "definition is no longer listed in module exports",
            )
        else:
            delta_kind, reason = (
                "module_export_pin_changed",
                "module export pin differs between declared revisions",
            )
        deltas.append(
            StructuralDelta(
                group=DeltaGroup.EXPORT,
                delta_kind=delta_kind,
                path=path,
                before_value=before_entry,
                after_value=after_entry,
                read_direction=ReadDirection.NOT_APPLICABLE,
                reason=reason,
                identity=identity,
                owner=owner,
                definition_kind=kind,
            )
        )
    return deltas


def compare_interface_group(ctx: ComparisonContext) -> None:
    """Compare ObjectType implements edges; interface field facts live in field groups."""
    before_refs = reference_map(ctx.pair.before.body, "implements")
    after_refs = reference_map(ctx.pair.after.body, "implements")
    for identity in sorted(set(before_refs) | set(after_refs)):
        path = f"{ctx.root}/implements/{escape_pointer(identity)}"
        before = before_refs.get(identity)
        after = after_refs.get(identity)
        if before is None:
            delta_kind = "implements_added"
        elif after is None:
            delta_kind = "implements_removed"
        else:
            delta_kind = "implements_version_changed"
        ctx.emit(
            group=DeltaGroup.INTERFACE,
            delta_kind=delta_kind,
            path=path,
            before_value=before,
            after_value=after,
            direction=ReadDirection.NOT_APPLICABLE,
            reason="interface conformance edge is a static contract, not a payload read fact",
        )


def compare_composition_group(ctx: ComparisonContext) -> None:
    """Compare composition contract pins and exact member identity sets."""
    before_contract = ctx.pair.before.body.get("contract")
    after_contract = ctx.pair.after.body.get("contract")
    if not same_value(before_contract, after_contract):
        ctx.emit(
            group=DeltaGroup.COMPOSITION,
            delta_kind="contract_changed",
            path=f"{ctx.root}/contract",
            before_value=before_contract,
            after_value=after_contract,
            direction=ReadDirection.NOT_APPLICABLE,
            reason="composition contract pin changed; no read direction is inferred from it",
        )
    before_members = reference_map(ctx.pair.before.body, "members")
    after_members = reference_map(ctx.pair.after.body, "members")
    for identity in sorted(set(before_members) | set(after_members)):
        path = f"{ctx.root}/members/{escape_pointer(identity)}"
        before = before_members.get(identity)
        after = after_members.get(identity)
        if before is None:
            ctx.emit(
                group=DeltaGroup.COMPOSITION,
                delta_kind="member_added",
                path=path,
                before_value=None,
                after_value=after,
                direction=ReadDirection.NEW_TO_OLD,
                reason="composition member declared only in after revision; no rename is inferred",
            )
        elif after is None:
            ctx.emit(
                group=DeltaGroup.COMPOSITION,
                delta_kind="member_removed",
                path=path,
                before_value=before,
                after_value=None,
                direction=ReadDirection.OLD_TO_NEW,
                reason="composition member declared only in before revision; no rename is inferred",
            )
        elif not same_value(before, after):
            ctx.emit(
                group=DeltaGroup.COMPOSITION,
                delta_kind="member_version_changed",
                path=path,
                before_value=before,
                after_value=after,
                direction=BOTH_DIRECTIONS,
                reason="composition member version pin differs; no mapping is assumed",
            )
    if len(after_members) < len(before_members) and not set(after_members) <= set(before_members):
        ctx.emit(
            group=DeltaGroup.COMPOSITION,
            delta_kind="member_cardinality_decreased_ambiguous",
            path=f"{ctx.root}/members",
            before_value=sorted(before_members),
            after_value=sorted(after_members),
            direction=ReadDirection.NEW_TO_OLD,
            reason=(
                "member cardinality decreased with unmatched identities; no element is selected "
                "and no rename mapping is assumed"
            ),
            undetermined=True,
        )


__all__ = [
    "compare_composition_group",
    "compare_definition_export",
    "compare_interface_group",
    "compare_link_group",
    "compare_module_exports",
]
