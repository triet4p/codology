"""Comparison of declared Function, Action, Effect, approval and permission facts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from codology.evolution.behavioral_model import (
    _EXTENSION_POINTER,
    BehavioralContext,
    BehavioralDelta,
    BehavioralGroup,
    _BehaviorRefusal,
    canonical,
    digest,
    edge_path,
    reference_key,
    reference_label,
    reference_list,
    reference_value,
    required_array,
    required_mapping,
    required_text,
)
from codology.evolution.report import ReadDirection
from codology.evolution.structural import (
    BOTH_DIRECTIONS,
    as_boolean,
    as_text,
    escape_pointer,
    same_value,
)
from codology.model.structural_ir_export import canonical_structural_ir_bytes


def compare_reference_set(
    ctx: BehavioralContext,
    *,
    group: BehavioralGroup,
    edge: str,
    before_raw: object,
    after_raw: object,
) -> None:
    path = f"{ctx.root}/{edge}"
    before_refs = reference_list(before_raw, path)
    after_refs = reference_list(after_raw, path)
    for key in sorted(set(before_refs) | set(after_refs)):
        before = before_refs.get(key)
        after = after_refs.get(key)
        if before is None and after is not None:
            ctx.emit(
                group=group,
                delta_kind=f"{edge}_added",
                path=edge_path(ctx.root, edge, after),
                before_value=None,
                after_value=after,
                direction=ReadDirection.NEW_TO_OLD,
                reason=f"{edge} gained declared child pin {reference_label(after)}; "
                "child revision compatibility is not declared in IR.",
            )
        elif after is None and before is not None:
            ctx.emit(
                group=group,
                delta_kind=f"{edge}_removed",
                path=edge_path(ctx.root, edge, before),
                before_value=before,
                after_value=None,
                direction=ReadDirection.OLD_TO_NEW,
                reason=f"{edge} lost declared child pin {reference_label(before)}; "
                "no fallback child is declared in IR.",
            )
        elif before is not None and after is not None and not same_value(before, after):
            ctx.emit(
                group=group,
                delta_kind=f"{edge}_version_changed",
                path=edge_path(ctx.root, edge, after),
                before_value=before,
                after_value=after,
                direction=BOTH_DIRECTIONS,
                reason=f"{edge} child revision pin changed from {reference_label(before)} "
                f"to {reference_label(after)}; exact pin, no compatibility verdict.",
            )


def compare_single_reference(
    ctx: BehavioralContext,
    *,
    group: BehavioralGroup,
    edge: str,
    before_raw: object,
    after_raw: object,
) -> None:
    path = f"{ctx.root}/{edge}"
    before = None if before_raw is None else reference_value(before_raw, path)
    after = None if after_raw is None else reference_value(after_raw, path)
    if before is None and after is None:
        return
    if before is None and after is not None:
        ctx.emit(
            group=group,
            delta_kind=f"{edge}_added",
            path=path,
            before_value=None,
            after_value=after,
            direction=ReadDirection.NEW_TO_OLD,
            reason=f"{edge} declares child pin {reference_label(after)}; "
            "no previous pin exists and child compatibility is undetermined.",
        )
        return
    if after is None and before is not None:
        ctx.emit(
            group=group,
            delta_kind=f"{edge}_removed",
            path=path,
            before_value=before,
            after_value=None,
            direction=ReadDirection.OLD_TO_NEW,
            reason=f"{edge} no longer declares child pin {reference_label(before)}; "
            "no replacement pin is declared in IR.",
        )
        return
    assert before is not None and after is not None
    if not same_value(before, after):
        version_only = reference_key(before) == reference_key(after)
        ctx.emit(
            group=group,
            delta_kind=f"{edge}_version_changed" if version_only else f"{edge}_changed",
            path=path,
            before_value=before,
            after_value=after,
            direction=BOTH_DIRECTIONS,
            reason=f"{edge} child pin changed from {reference_label(before)} "
            f"to {reference_label(after)}; exact pin, no compatibility verdict.",
        )


def _parameters(raw: object, path: str) -> tuple[dict[str, object], ...]:
    result: list[dict[str, object]] = []
    seen: set[str] = set()
    for index, entry in enumerate(required_array(raw, path)):
        entry_path = f"{path}/{index}"
        item = required_mapping(entry, entry_path)
        name = required_text(item.get("name"), f"{entry_path}/name")
        if name in seen:
            raise _BehaviorRefusal(
                "duplicate_parameter", "duplicate behavior parameter name.", f"{entry_path}/name"
            )
        seen.add(name)
        descriptor = required_mapping(item.get("type"), f"{entry_path}/type")
        canonical(descriptor)
        result.append({"name": name, "type": descriptor})
    return tuple(result)


def compare_parameters(
    ctx: BehavioralContext, group: BehavioralGroup, before_raw: object, after_raw: object
) -> None:
    path = f"{ctx.root}/params"
    before_params = _parameters(before_raw, path)
    after_params = _parameters(after_raw, path)
    before_map = {cast(str, item["name"]): item["type"] for item in before_params}
    after_map = {cast(str, item["name"]): item["type"] for item in after_params}
    for name in sorted(set(before_map) | set(after_map)):
        param_path = f"{path}/{escape_pointer(name)}/type"
        before_type = before_map.get(name)
        after_type = after_map.get(name)
        if before_type is None and after_type is not None:
            ctx.emit(
                group=group,
                delta_kind="param_added",
                path=param_path,
                before_value=None,
                after_value=after_type,
                direction=ReadDirection.NEW_TO_OLD,
                reason=f"parameter {name} is newly declared; callers pinned to before "
                "do not supply this argument.",
            )
        elif after_type is None and before_type is not None:
            ctx.emit(
                group=group,
                delta_kind="param_removed",
                path=param_path,
                before_value=before_type,
                after_value=None,
                direction=ReadDirection.OLD_TO_NEW,
                reason=f"parameter {name} was removed; callers pinned to before "
                "still supply this argument.",
            )
        elif (
            before_type is not None
            and after_type is not None
            and not same_value(before_type, after_type)
        ):
            ctx.emit(
                group=group,
                delta_kind="param_type_changed",
                path=param_path,
                before_value=before_type,
                after_value=after_type,
                direction=BOTH_DIRECTIONS,
                reason=f"parameter {name} type descriptor changed; exact call compatibility "
                "is not evaluated in IR.",
            )
    before_order = [cast(str, item["name"]) for item in before_params]
    after_order = [cast(str, item["name"]) for item in after_params]
    if set(before_order) == set(after_order) and before_order != after_order:
        ctx.emit(
            group=group,
            delta_kind="param_order_changed",
            path=path,
            before_value=before_order,
            after_value=after_order,
            direction=ReadDirection.NOT_APPLICABLE,
            reason="parameter declaration order changed; positional call compatibility "
            "is outside the declared IR.",
            undetermined=True,
        )


def compare_permission(ctx: BehavioralContext, before_raw: object, after_raw: object) -> None:
    path = f"{ctx.root}/permission"
    before = as_text(before_raw)
    after = as_text(after_raw)
    if before is None or after is None:
        raise _BehaviorRefusal("invalid_behavior_record", "permission must be a string.", path)
    before_value = before if before.strip() else None
    after_value = after if after.strip() else None
    if before_value is None and after_value is None:
        return
    if before_value is None and after_value is not None:
        ctx.emit(
            group=BehavioralGroup.PERMISSION,
            delta_kind="permission_added",
            path=path,
            before_value=None,
            after_value=after_value,
            direction=ReadDirection.NEW_TO_OLD,
            reason=f"permission {after_value} is newly declared; before revision had none.",
        )
    elif after_value is None and before_value is not None:
        ctx.emit(
            group=BehavioralGroup.PERMISSION,
            delta_kind="permission_removed",
            path=path,
            before_value=before_value,
            after_value=None,
            direction=ReadDirection.OLD_TO_NEW,
            reason=f"permission {before_value} was removed; no replacement is declared.",
        )
    elif before_value is not None and after_value is not None and before_value != after_value:
        ctx.emit(
            group=BehavioralGroup.PERMISSION,
            delta_kind="permission_changed",
            path=path,
            before_value=before_value,
            after_value=after_value,
            direction=BOTH_DIRECTIONS,
            reason=f"permission changed from {before_value} to {after_value}; "
            "authorization policy decisions are outside IR.",
        )


def _predicate_anchor(node: Mapping[str, object]) -> str:
    op = as_text(node.get("op")) or ""
    if op == "compare":
        left = digest(canonical(node.get("left")))
        return f"compare/{left}"
    if op in {"all", "any"}:
        return op
    if op == "not":
        return "not"
    return f"unknown/{digest(canonical(node))}"


def _flatten_children(
    children: list[object], prefix: str, out: dict[str, Mapping[str, object]]
) -> None:
    canonical_children = [canonical(required_mapping(child, prefix)) for child in children]
    anchors = [_predicate_anchor(cast(Mapping[str, object], item)) for item in canonical_children]
    order_by_anchor: dict[str, list[bytes]] = {}
    for item, anchor in zip(canonical_children, anchors, strict=True):
        order_by_anchor.setdefault(anchor, []).append(canonical_structural_ir_bytes({"v": item}))
    ranks = {
        anchor: {payload: index for index, payload in enumerate(sorted(payloads))}
        for anchor, payloads in order_by_anchor.items()
    }
    for item, anchor in zip(canonical_children, anchors, strict=True):
        payload = canonical_structural_ir_bytes({"v": item})
        suffix = f"-{ranks[anchor][payload]}" if len(order_by_anchor[anchor]) > 1 else ""
        path = f"{prefix}/{escape_pointer(anchor)}{suffix}"
        node = cast(Mapping[str, object], item)
        out[path] = node
        _flatten_node(node, path, out)


def _flatten_node(
    node: Mapping[str, object], prefix: str, out: dict[str, Mapping[str, object]]
) -> None:
    op = as_text(node.get("op"))
    if op in {"all", "any"}:
        _flatten_children(
            required_array(node.get("parts"), f"{prefix}/{op}/parts"),
            f"{prefix}/{op}/parts",
            out,
        )
    elif op == "not":
        operand = required_mapping(node.get("operand"), prefix)
        _flatten_children(
            [operand],
            f"{prefix}/not/operand",
            out,
        )
    elif op != "compare":
        raise _BehaviorRefusal(
            "invalid_approval_predicate", "unknown approval predicate operator.", f"{prefix}/op"
        )


def _flatten_predicate(
    node: Mapping[str, object], root_path: str
) -> dict[str, Mapping[str, object]]:
    out: dict[str, Mapping[str, object]] = {root_path: node}
    _flatten_node(node, root_path, out)
    return out


def compare_predicate(ctx: BehavioralContext, before_raw: object, after_raw: object) -> None:
    root_path = f"{ctx.root}/approval/when"
    before_tree = canonical(required_mapping(before_raw, root_path))
    after_tree = canonical(required_mapping(after_raw, root_path))
    before_flat = _flatten_predicate(cast(Mapping[str, object], before_tree), root_path)
    after_flat = _flatten_predicate(cast(Mapping[str, object], after_tree), root_path)
    added_paths = set(after_flat) - set(before_flat)
    removed_paths = set(before_flat) - set(after_flat)

    def _nested_in(path: str, candidates: set[str]) -> bool:
        segments = path.split("/")
        return any("/".join(segments[:index]) in candidates for index in range(1, len(segments)))

    for path in sorted(set(before_flat) | set(after_flat)):
        before_node = before_flat.get(path)
        after_node = after_flat.get(path)
        if before_node is None and after_node is not None:
            if _nested_in(path, added_paths):
                continue
            ctx.emit(
                group=BehavioralGroup.APPROVAL,
                delta_kind="approval_predicate_added",
                path=path,
                before_value=None,
                after_value=after_node,
                direction=ReadDirection.NEW_TO_OLD,
                reason="approval predicate node is newly declared; before revision "
                "does not include this condition.",
            )
        elif after_node is None and before_node is not None:
            if _nested_in(path, removed_paths):
                continue
            ctx.emit(
                group=BehavioralGroup.APPROVAL,
                delta_kind="approval_predicate_removed",
                path=path,
                before_value=before_node,
                after_value=None,
                direction=ReadDirection.OLD_TO_NEW,
                reason="approval predicate node was removed; after revision "
                "no longer includes this condition.",
            )
        elif before_node is not None and after_node is not None:
            for key in ("op", "operator"):
                if (key in before_node or key in after_node) and not same_value(
                    before_node.get(key), after_node.get(key)
                ):
                    ctx.emit(
                        group=BehavioralGroup.APPROVAL,
                        delta_kind="approval_operator_changed",
                        path=f"{path}/{key}",
                        before_value=before_node.get(key),
                        after_value=after_node.get(key),
                        direction=BOTH_DIRECTIONS,
                        reason="approval predicate operator changed; no policy "
                        "equivalence is assumed.",
                    )
            for key in ("left", "right", "operand"):
                if (key in before_node or key in after_node) and not same_value(
                    before_node.get(key), after_node.get(key)
                ):
                    ctx.emit(
                        group=BehavioralGroup.APPROVAL,
                        delta_kind="approval_operand_changed",
                        path=f"{path}/{key}",
                        before_value=before_node.get(key),
                        after_value=after_node.get(key),
                        direction=BOTH_DIRECTIONS,
                        reason="approval predicate operand changed; no policy "
                        "equivalence is assumed.",
                    )


def compare_approval(ctx: BehavioralContext, before_raw: object, after_raw: object) -> None:
    path = f"{ctx.root}/approval"
    before = None if before_raw is None else required_mapping(before_raw, path)
    after = None if after_raw is None else required_mapping(after_raw, path)
    if before is None and after is None:
        return
    if before is None and after is not None:
        ctx.emit(
            group=BehavioralGroup.APPROVAL,
            delta_kind="approval_added",
            path=path,
            before_value=None,
            after_value=after,
            direction=ReadDirection.NEW_TO_OLD,
            reason="approval rule is newly declared; before revision declares none.",
        )
        return
    if after is None and before is not None:
        ctx.emit(
            group=BehavioralGroup.APPROVAL,
            delta_kind="approval_removed",
            path=path,
            before_value=before,
            after_value=None,
            direction=ReadDirection.OLD_TO_NEW,
            reason="approval rule was removed; after revision declares none.",
        )
        return
    assert before is not None and after is not None
    before_role = required_text(before.get("role"), f"{path}/role")
    after_role = required_text(after.get("role"), f"{path}/role")
    if before_role != after_role:
        ctx.emit(
            group=BehavioralGroup.APPROVAL,
            delta_kind="approval_role_changed",
            path=f"{path}/role",
            before_value=before_role,
            after_value=after_role,
            direction=BOTH_DIRECTIONS,
            reason=f"approval role changed from {before_role} to {after_role}; "
            "role attribution is outside IR.",
        )
    before_self = as_boolean(before.get("selfApproval"))
    after_self = as_boolean(after.get("selfApproval"))
    if before_self is None or after_self is None:
        raise _BehaviorRefusal(
            "invalid_behavior_record", "selfApproval must be a boolean.", f"{path}/selfApproval"
        )
    if before_self != after_self:
        ctx.emit(
            group=BehavioralGroup.APPROVAL,
            delta_kind="approval_self_approval_changed",
            path=f"{path}/selfApproval",
            before_value=before_self,
            after_value=after_self,
            direction=BOTH_DIRECTIONS,
            reason="approval selfApproval flag changed; policy compatibility is not evaluated.",
        )
    compare_predicate(ctx, before.get("when"), after.get("when"))


def _dedup_key(raw: object, path: str) -> tuple[str, ...]:
    values = required_array(raw, path)
    entries: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(values):
        entry = required_text(item, f"{path}/{index}")
        if entry in seen:
            raise _BehaviorRefusal(
                "duplicate_dedup_key", "duplicate dedupKey entry.", f"{path}/{index}"
            )
        seen.add(entry)
        entries.append(entry)
    return tuple(entries)


def compare_dedup_key(ctx: BehavioralContext, before_raw: object, after_raw: object) -> None:
    path = f"{ctx.root}/dedupKey"
    before = _dedup_key(before_raw, path)
    after = _dedup_key(after_raw, path)
    for name in sorted(set(before) | set(after)):
        entry_path = f"{path}/{escape_pointer(name)}"
        if name not in before:
            ctx.emit(
                group=BehavioralGroup.EFFECT_CONTRACT,
                delta_kind="dedup_key_added",
                path=entry_path,
                before_value=None,
                after_value=name,
                direction=ReadDirection.NEW_TO_OLD,
                reason=f"dedupKey gained {name}; before dedup identity may differ.",
            )
        elif name not in after:
            ctx.emit(
                group=BehavioralGroup.EFFECT_CONTRACT,
                delta_kind="dedup_key_removed",
                path=entry_path,
                before_value=name,
                after_value=None,
                direction=ReadDirection.OLD_TO_NEW,
                reason=f"dedupKey lost {name}; after dedup identity may differ.",
            )
    if set(before) == set(after) and before != after:
        ctx.emit(
            group=BehavioralGroup.EFFECT_CONTRACT,
            delta_kind="dedup_key_order_changed",
            path=path,
            before_value=list(before),
            after_value=list(after),
            direction=ReadDirection.NOT_APPLICABLE,
            reason="dedupKey field order changed; key assembly semantics are outside IR.",
            undetermined=True,
        )


def compare_commit_requirement(
    ctx: BehavioralContext, before: Mapping[str, object], after: Mapping[str, object]
) -> None:
    path = f"{ctx.root}/commitRequirement"
    before_value = before.get("commitRequirement")
    after_value = after.get("commitRequirement")
    if before_value is None and after_value is None:
        return
    if before_value is None and after_value is not None:
        ctx.emit(
            group=BehavioralGroup.ACTION_CONTRACT,
            delta_kind="commit_requirement_added",
            path=path,
            before_value=None,
            after_value=after_value,
            direction=ReadDirection.NEW_TO_OLD,
            reason="commitRequirement is newly declared; before revision declares none.",
        )
    elif after_value is None and before_value is not None:
        ctx.emit(
            group=BehavioralGroup.ACTION_CONTRACT,
            delta_kind="commit_requirement_removed",
            path=path,
            before_value=before_value,
            after_value=None,
            direction=ReadDirection.OLD_TO_NEW,
            reason="commitRequirement was removed; after revision declares none.",
        )
    elif not same_value(before_value, after_value):
        ctx.emit(
            group=BehavioralGroup.ACTION_CONTRACT,
            delta_kind="commit_requirement_changed",
            path=path,
            before_value=before_value,
            after_value=after_value,
            direction=BOTH_DIRECTIONS,
            reason="commitRequirement changed; backend guarantee is not evaluated in IR.",
        )


def compare_function(
    ctx: BehavioralContext, before: Mapping[str, object], after: Mapping[str, object]
) -> None:
    compare_parameters(
        ctx, BehavioralGroup.FUNCTION_CONTRACT, before.get("params"), after.get("params")
    )
    result_path = f"{ctx.root}/result"
    before_result = canonical(required_mapping(before.get("result"), result_path))
    after_result = canonical(required_mapping(after.get("result"), result_path))
    if not same_value(before_result, after_result):
        ctx.emit(
            group=BehavioralGroup.FUNCTION_CONTRACT,
            delta_kind="result_changed",
            path=result_path,
            before_value=before_result,
            after_value=after_result,
            direction=BOTH_DIRECTIONS,
            reason="Function result descriptor changed; no return conversion is declared in IR.",
        )
    compare_reference_set(
        ctx,
        group=BehavioralGroup.FUNCTION_CONTRACT,
        edge="reads",
        before_raw=before.get("reads"),
        after_raw=after.get("reads"),
    )
    compare_reference_set(
        ctx,
        group=BehavioralGroup.BEHAVIOR_EDGE,
        edge="calls",
        before_raw=before.get("calls"),
        after_raw=after.get("calls"),
    )
    compare_single_reference(
        ctx,
        group=BehavioralGroup.BEHAVIOR_EDGE,
        edge="dependency",
        before_raw=before.get("dependency"),
        after_raw=after.get("dependency"),
    )
    compare_permission(ctx, before.get("permission"), after.get("permission"))


def compare_action(
    ctx: BehavioralContext, before: Mapping[str, object], after: Mapping[str, object]
) -> None:
    compare_parameters(
        ctx, BehavioralGroup.ACTION_CONTRACT, before.get("params"), after.get("params")
    )
    for edge in ("reads", "writes"):
        compare_reference_set(
            ctx,
            group=BehavioralGroup.ACTION_CONTRACT,
            edge=edge,
            before_raw=before.get(edge),
            after_raw=after.get(edge),
        )
    compare_reference_set(
        ctx,
        group=BehavioralGroup.BEHAVIOR_EDGE,
        edge="calls",
        before_raw=before.get("calls"),
        after_raw=after.get("calls"),
    )
    compare_reference_set(
        ctx,
        group=BehavioralGroup.BEHAVIOR_EDGE,
        edge="effects",
        before_raw=before.get("effects"),
        after_raw=after.get("effects"),
    )
    compare_commit_requirement(ctx, before, after)
    compare_approval(ctx, before.get("approval"), after.get("approval"))
    compare_permission(ctx, before.get("permission"), after.get("permission"))


def compare_effect(
    ctx: BehavioralContext, before: Mapping[str, object], after: Mapping[str, object]
) -> None:
    compare_single_reference(
        ctx,
        group=BehavioralGroup.EFFECT_CONTRACT,
        edge="payload",
        before_raw=before.get("payload"),
        after_raw=after.get("payload"),
    )
    compare_dedup_key(ctx, before.get("dedupKey"), after.get("dedupKey"))


def compare_behavior_exports(
    before: Mapping[str, object], after: Mapping[str, object], deltas: list[BehavioralDelta]
) -> None:
    path = f"{_EXTENSION_POINTER}/behaviorExports"

    def _exports(extension: Mapping[str, object]) -> dict[tuple[str, str], str]:
        result: dict[tuple[str, str], str] = {}
        for index, entry in enumerate(required_array(extension.get("behaviorExports"), path)):
            ref = reference_value(entry, f"{path}/{index}")
            key = reference_key(ref)
            if key in result:
                raise _BehaviorRefusal(
                    "duplicate_behavior_reference",
                    "duplicate reference in behaviorExports.",
                    f"{path}/{index}",
                )
            result[key] = cast(str, ref["version"])
        return result

    before_exports = _exports(before)
    after_exports = _exports(after)

    def _emit(
        *,
        delta_kind: str,
        kind: str,
        identity: str,
        before_value: object,
        after_value: object,
        direction: ReadDirection,
        reason: str,
    ) -> None:
        deltas.append(
            BehavioralDelta(
                group=BehavioralGroup.BEHAVIOR_EXPORT,
                delta_kind=delta_kind,
                path=f"{path}/{escape_pointer(kind)}/{escape_pointer(identity)}",
                before_value=before_value,
                after_value=after_value,
                read_direction=direction,
                reason=reason,
                identity=identity,
                owner=None,
                definition_kind=kind,
            )
        )

    for kind, identity in sorted(set(before_exports) | set(after_exports)):
        before_version = before_exports.get((kind, identity))
        after_version = after_exports.get((kind, identity))
        if before_version is None and after_version is not None:
            _emit(
                delta_kind="behavior_export_added",
                kind=kind,
                identity=identity,
                before_value=None,
                after_value=after_version,
                direction=ReadDirection.NEW_TO_OLD,
                reason=f"behavior export {kind}:{identity}@{after_version} is newly declared.",
            )
        elif after_version is None and before_version is not None:
            _emit(
                delta_kind="behavior_export_removed",
                kind=kind,
                identity=identity,
                before_value=before_version,
                after_value=None,
                direction=ReadDirection.OLD_TO_NEW,
                reason=f"behavior export {kind}:{identity}@{before_version} was removed.",
            )
        elif (
            before_version is not None
            and after_version is not None
            and before_version != after_version
        ):
            reason = (
                f"behavior export {kind}:{identity} pin changed from "
                f"{before_version} to {after_version}; exact pin, no compatibility verdict."
            )
            for direction in (ReadDirection.NEW_TO_OLD, ReadDirection.OLD_TO_NEW):
                _emit(
                    delta_kind="behavior_export_version_changed",
                    kind=kind,
                    identity=identity,
                    before_value=before_version,
                    after_value=after_version,
                    direction=direction,
                    reason=reason,
                )


__all__ = [
    "compare_action",
    "compare_approval",
    "compare_behavior_exports",
    "compare_commit_requirement",
    "compare_dedup_key",
    "compare_effect",
    "compare_function",
    "compare_parameters",
    "compare_permission",
    "compare_predicate",
    "compare_reference_set",
    "compare_single_reference",
]
