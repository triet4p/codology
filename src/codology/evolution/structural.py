"""Structural and wire delta model, stable IR paths and field-group comparison.

Only facts present in the IR are compared. Read direction follows the declared
revision whose expectation is additional or stricter; compatibility verdicts,
dependency impact, consumer sets and migration needs stay undetermined here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal, cast

from codology.evolution.report import (
    DefinitionPair,
    Diagnostic,
    DiagnosticKind,
    Impact,
    MigrationNeed,
    ReadDirection,
)
from codology.model.structural_ir_export import canonical_structural_ir_bytes

type DirectionRule = ReadDirection | Literal["both"]

BOTH_DIRECTIONS: Final = "both"


class DeltaGroup(StrEnum):
    """One of the eight structural/wire delta groups derived from real IR fields."""

    FIELD_CONSTRAINT = "field_constraint"
    DOMAIN_SCALAR_ENUM = "domain_scalar_enum"
    PRESENCE = "presence"
    UNIT_SCALE = "unit_scale"
    LINK = "link"
    EXPORT = "export"
    INTERFACE = "interface"
    COMPOSITION = "composition"


@dataclass(frozen=True, slots=True)
class StructuralDelta:
    """One observed structural or wire difference with its exact read direction."""

    group: DeltaGroup
    delta_kind: str
    path: str
    before_value: object
    after_value: object
    read_direction: ReadDirection
    reason: str
    undetermined: bool = False
    identity: str = ""
    owner: str | None = None
    definition_kind: str | None = None

    def to_diagnostic(self, before_revision: str | None, after_revision: str | None) -> Diagnostic:
        """Project this delta into the canonical report diagnostic shape."""
        return Diagnostic(
            identity=self.identity,
            owner=self.owner,
            definition_kind=self.definition_kind,
            declared_before_revision=before_revision,
            declared_after_revision=after_revision,
            diagnostic_kind=DiagnosticKind.STRUCTURAL_DELTA,
            path=self.path,
            before_value=self.before_value,
            after_value=self.after_value,
            read_direction=self.read_direction,
            read_impact=Impact.UNDETERMINED,
            source_impact=Impact.UNDETERMINED,
            reason=self.reason,
            migration_need=MigrationNeed.UNDETERMINED,
            undetermined=self.undetermined,
            delta_group=self.group.value,
            delta_kind=self.delta_kind,
        )


@dataclass
class ComparisonContext:
    pair: DefinitionPair
    deltas: list[StructuralDelta]

    @property
    def root(self) -> str:
        record = self.pair.after
        section = record.path.partition("/")[2].partition("/")[0]
        owner = escape_pointer(record.key.owner_identity)
        return f"/{section}/{owner}/{escape_pointer(record.identity)}"

    def emit(
        self,
        *,
        group: DeltaGroup,
        delta_kind: str,
        path: str,
        before_value: object,
        after_value: object,
        direction: DirectionRule,
        reason: str,
        undetermined: bool = False,
    ) -> None:
        if same_value(before_value, after_value) and not undetermined:
            return
        directions: tuple[ReadDirection, ...]
        if direction == BOTH_DIRECTIONS:
            directions = (ReadDirection.NEW_TO_OLD, ReadDirection.OLD_TO_NEW)
        else:
            directions = (direction,)
        record = self.pair.after
        for read_direction in directions:
            self.deltas.append(
                StructuralDelta(
                    group=group,
                    delta_kind=delta_kind,
                    path=path,
                    before_value=before_value,
                    after_value=after_value,
                    read_direction=read_direction,
                    reason=reason,
                    undetermined=undetermined,
                    identity=record.identity,
                    owner=record.owner,
                    definition_kind=record.kind,
                )
            )


def escape_pointer(segment: str) -> str:
    return segment.replace("~", "~0").replace("/", "~1")


def same_value(before: object, after: object) -> bool:
    return canonical_structural_ir_bytes({"v": before}) == canonical_structural_ir_bytes(
        {"v": after}
    )


def as_mapping(value: object) -> Mapping[str, object]:
    return cast(Mapping[str, object], value) if isinstance(value, Mapping) else {}


def as_array(value: object) -> list[object]:
    return cast(list[object], value) if type(value) is list else []


def as_text(value: object) -> str | None:
    return value if type(value) is str else None


def as_integer(value: object) -> int | None:
    return value if type(value) is int else None


def as_boolean(value: object) -> bool | None:
    return value if type(value) is bool else None


def _field_map(body: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    raw = body.get("fields")
    if raw is None:
        raw = body.get("fieldSpecs")
    result: dict[str, Mapping[str, object]] = {}
    for entry in as_array(raw):
        item = as_mapping(entry)
        name = as_text(item.get("name"))
        if name is not None:
            result[name] = item
    return result


def _field_type(field: Mapping[str, object]) -> Mapping[str, object]:
    raw = field.get("type")
    if isinstance(raw, Mapping):
        return cast(Mapping[str, object], raw)
    logical = as_text(field.get("logicalType"))
    if logical is not None:
        return {"kind": "scalar", "name": logical}
    return {}


def _constraints(type_info: Mapping[str, object]) -> Mapping[str, object]:
    return as_mapping(type_info.get("constraints"))


def reference_map(body: Mapping[str, object], key: str) -> dict[str, Mapping[str, object]]:
    result: dict[str, Mapping[str, object]] = {}
    for entry in as_array(body.get(key)):
        item = as_mapping(entry)
        identity = as_text(item.get("identity"))
        if identity is not None:
            result[identity] = item
    return result


def compare_presence_fact(
    ctx: ComparisonContext,
    *,
    group: DeltaGroup,
    delta_kind: str,
    path: str,
    fact: str,
    before: bool | None,
    after: bool | None,
) -> None:
    if same_value(before, after):
        return
    missing_fact = before is None or after is None
    if fact == "required":
        if after is True:
            direction: DirectionRule = ReadDirection.NEW_TO_OLD
            reason = "after revision requires a field that may be absent in before data"
        elif before is True:
            direction = ReadDirection.OLD_TO_NEW
            reason = "before revision required a field that is not required in after data"
        else:
            direction = ReadDirection.NEW_TO_OLD if after is False else ReadDirection.OLD_TO_NEW
            reason = "declared required fact changed without a declared default"
    else:
        if after is False:
            direction = ReadDirection.NEW_TO_OLD
            reason = "after revision forbids null; before data may contain null"
        elif before is False:
            direction = ReadDirection.OLD_TO_NEW
            reason = "before revision forbade null; after data may contain null"
        else:
            direction = ReadDirection.NEW_TO_OLD if after is True else ReadDirection.OLD_TO_NEW
            reason = "declared nullable fact changed without declared reader behavior"
    ctx.emit(
        group=group,
        delta_kind=delta_kind,
        path=path,
        before_value=before,
        after_value=after,
        direction=direction,
        reason=reason + ("; one side does not declare this fact" if missing_fact else ""),
        undetermined=missing_fact,
    )


def compare_bound_fact(
    ctx: ComparisonContext,
    *,
    group: DeltaGroup,
    delta_kind: str,
    path: str,
    before: int | None,
    after: int | None,
    label: str,
) -> None:
    if same_value(before, after):
        return
    undetermined = before is None or after is None
    if before is None:
        direction: DirectionRule = ReadDirection.NEW_TO_OLD
        reason = f"{label} constraint is newly declared in after revision"
    elif after is None:
        direction = ReadDirection.OLD_TO_NEW
        reason = f"{label} constraint is no longer declared in after revision"
    elif after > before:
        direction = ReadDirection.OLD_TO_NEW
        reason = f"{label} increased from {before} to {after}; after data may exceed before bound"
    else:
        direction = ReadDirection.NEW_TO_OLD
        reason = f"{label} decreased from {before} to {after}; before data may exceed after bound"
    ctx.emit(
        group=group,
        delta_kind=delta_kind,
        path=path,
        before_value=before,
        after_value=after,
        direction=direction,
        reason=reason + ("; no default or conversion is declared in IR" if undetermined else ""),
        undetermined=undetermined,
    )


def _compare_fields(
    ctx: ComparisonContext,
    path_prefix: str,
    before_fields: dict[str, Mapping[str, object]],
    after_fields: dict[str, Mapping[str, object]],
) -> None:
    for name in sorted(set(before_fields) | set(after_fields)):
        path = f"{path_prefix}/{escape_pointer(name)}"
        before_field = before_fields.get(name)
        after_field = after_fields.get(name)
        if before_field is None:
            ctx.emit(
                group=DeltaGroup.FIELD_CONSTRAINT,
                delta_kind="field_added",
                path=path,
                before_value=None,
                after_value=dict(after_field or {}),
                direction=ReadDirection.NEW_TO_OLD,
                reason="field is declared only in after revision; no rename mapping is assumed",
            )
            continue
        if after_field is None:
            ctx.emit(
                group=DeltaGroup.FIELD_CONSTRAINT,
                delta_kind="field_removed",
                path=path,
                before_value=dict(before_field),
                after_value=None,
                direction=ReadDirection.OLD_TO_NEW,
                reason="field is declared only in before revision; no rename mapping is assumed",
            )
            continue
        _compare_field_pair(ctx, path, before_field, after_field)


def _compare_field_pair(
    ctx: ComparisonContext,
    path: str,
    before_field: Mapping[str, object],
    after_field: Mapping[str, object],
) -> None:
    before_type = _field_type(before_field)
    after_type = _field_type(after_field)
    type_path = f"{path}/type"
    before_kind = as_text(before_type.get("kind"))
    after_kind = as_text(after_type.get("kind"))
    if not same_value(before_kind, after_kind):
        ctx.emit(
            group=DeltaGroup.FIELD_CONSTRAINT,
            delta_kind="field_type_kind_changed",
            path=f"{type_path}/kind",
            before_value=before_kind,
            after_value=after_kind,
            direction=BOTH_DIRECTIONS,
            reason="field type kind differs; no representation mapping is declared",
        )
    else:
        _compare_typed_field(ctx, type_path, before_kind, before_type, after_type)

    compare_presence_fact(
        ctx,
        group=DeltaGroup.PRESENCE,
        delta_kind="field_required_changed",
        path=f"{path}/required",
        fact="required",
        before=as_boolean(before_field.get("required")),
        after=as_boolean(after_field.get("required")),
    )
    compare_presence_fact(
        ctx,
        group=DeltaGroup.PRESENCE,
        delta_kind="field_nullable_changed",
        path=f"{path}/nullable",
        fact="nullable",
        before=as_boolean(before_field.get("nullable")),
        after=as_boolean(after_field.get("nullable")),
    )
    before_unit = as_text(before_field.get("unit"))
    after_unit = as_text(after_field.get("unit"))
    if not same_value(before_unit, after_unit):
        ctx.emit(
            group=DeltaGroup.UNIT_SCALE,
            delta_kind="unit_changed",
            path=f"{path}/unit",
            before_value=before_unit,
            after_value=after_unit,
            direction=BOTH_DIRECTIONS,
            reason="declared unit token differs between revisions; no conversion is declared in IR",
        )


def _compare_typed_field(
    ctx: ComparisonContext,
    type_path: str,
    kind: str | None,
    before_type: Mapping[str, object],
    after_type: Mapping[str, object],
) -> None:
    before_constraints = _constraints(before_type)
    after_constraints = _constraints(after_type)
    if kind == "scalar":
        before_name = as_text(before_type.get("name"))
        after_name = as_text(after_type.get("name"))
        if not same_value(before_name, after_name):
            ctx.emit(
                group=DeltaGroup.DOMAIN_SCALAR_ENUM,
                delta_kind="scalar_name_changed",
                path=f"{type_path}/name",
                before_value=before_name,
                after_value=after_name,
                direction=BOTH_DIRECTIONS,
                reason="declared scalar name differs; no wire coercion is inferred from IR",
            )
        compare_bound_fact(
            ctx,
            group=DeltaGroup.FIELD_CONSTRAINT,
            delta_kind="precision_changed",
            path=f"{type_path}/constraints/precision",
            before=as_integer(before_constraints.get("precision")),
            after=as_integer(after_constraints.get("precision")),
            label="precision",
        )
        compare_bound_fact(
            ctx,
            group=DeltaGroup.UNIT_SCALE,
            delta_kind="scale_changed",
            path=f"{type_path}/constraints/scale",
            before=as_integer(before_constraints.get("scale")),
            after=as_integer(after_constraints.get("scale")),
            label="scale",
        )
        compare_bound_fact(
            ctx,
            group=DeltaGroup.UNIT_SCALE,
            delta_kind="minor_unit_scale_changed",
            path=f"{type_path}/constraints/minor_unit_scale",
            before=as_integer(before_constraints.get("minor_unit_scale")),
            after=as_integer(after_constraints.get("minor_unit_scale")),
            label="minor_unit_scale",
        )
        before_currency = as_text(before_constraints.get("currency"))
        after_currency = as_text(after_constraints.get("currency"))
        if not same_value(before_currency, after_currency):
            ctx.emit(
                group=DeltaGroup.UNIT_SCALE,
                delta_kind="currency_changed",
                path=f"{type_path}/constraints/currency",
                before_value=before_currency,
                after_value=after_currency,
                direction=BOTH_DIRECTIONS,
                reason="declared currency differs; no conversion is declared in IR",
            )
    elif kind == "enum":
        before_open = as_boolean(before_type.get("open"))
        after_open = as_boolean(after_type.get("open"))
        if not same_value(before_open, after_open):
            if before_open is False and after_open is True:
                direction: DirectionRule = ReadDirection.OLD_TO_NEW
            elif before_open is True and after_open is False:
                direction = ReadDirection.NEW_TO_OLD
            else:
                direction = BOTH_DIRECTIONS
            ctx.emit(
                group=DeltaGroup.DOMAIN_SCALAR_ENUM,
                delta_kind="enum_open_changed",
                path=f"{type_path}/open",
                before_value=before_open,
                after_value=after_open,
                direction=direction,
                reason="enum open/closed declaration differs; token acceptance is not inferred",
                undetermined=before_open is None or after_open is None,
            )
        before_members = {
            token for token in as_array(before_type.get("members")) if type(token) is str
        }
        after_members = {
            token for token in as_array(after_type.get("members")) if type(token) is str
        }
        for token in sorted(after_members - before_members):
            ctx.emit(
                group=DeltaGroup.DOMAIN_SCALAR_ENUM,
                delta_kind="enum_member_added",
                path=f"{type_path}/members/{escape_pointer(token)}",
                before_value=None,
                after_value=token,
                direction=ReadDirection.NEW_TO_OLD,
                reason="enum token is declared only in after revision; no token mapping is assumed",
            )
        for token in sorted(before_members - after_members):
            ctx.emit(
                group=DeltaGroup.DOMAIN_SCALAR_ENUM,
                delta_kind="enum_member_removed",
                path=f"{type_path}/members/{escape_pointer(token)}",
                before_value=token,
                after_value=None,
                direction=ReadDirection.OLD_TO_NEW,
                reason="enum token is declared only in before revision; no mapping is assumed",
            )
    elif kind == "valueRef":
        before_target = before_type.get("target")
        after_target = after_type.get("target")
        if not same_value(before_target, after_target):
            ctx.emit(
                group=DeltaGroup.FIELD_CONSTRAINT,
                delta_kind="value_ref_target_changed",
                path=f"{type_path}/target",
                before_value=before_target,
                after_value=after_target,
                direction=BOTH_DIRECTIONS,
                reason="named Value reference pin differs; no target mapping is assumed",
            )
    elif kind == "inlineValue":
        _compare_fields(
            ctx,
            f"{type_path}/fields",
            _field_map({"fields": before_type.get("fields")}),
            _field_map({"fields": after_type.get("fields")}),
        )


def compare_field_groups(ctx: ComparisonContext) -> None:
    """Compare field/constraint, domain scalar/enum, presence and unit/scale facts."""
    _compare_fields(
        ctx,
        f"{ctx.root}/fields",
        _field_map(ctx.pair.before.body),
        _field_map(ctx.pair.after.body),
    )
    before = as_text(ctx.pair.before.body.get("keyType"))
    after = as_text(ctx.pair.after.body.get("keyType"))
    if not same_value(before, after):
        ctx.emit(
            group=DeltaGroup.FIELD_CONSTRAINT,
            delta_kind="key_type_changed",
            path=f"{ctx.root}/keyType",
            before_value=before,
            after_value=after,
            direction=BOTH_DIRECTIONS,
            reason="object key type declaration differs; no key mapping is assumed",
        )


__all__ = ["DeltaGroup", "StructuralDelta", "compare_field_groups"]
