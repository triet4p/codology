"""Immutable query results for the closed behavior IR v1 extension."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from codology.model._structural_ir_types import (
    ScalarName,
    StructuralIrDocument,
    StructuralKey,
    StructuralReference,
)

type BehaviorKind = Literal["Function", "Action", "Effect"]
type ComparisonOperator = Literal[">", ">=", "<", "<=", "==", "!="]
type BehaviorTypeDescriptor = BehaviorScalarType | BehaviorReferenceType


@dataclass(frozen=True, slots=True, order=True)
class BehaviorReference:
    """An exact reference to a Function, Action, or Effect record."""

    kind: BehaviorKind
    identity: str
    version: str

    @property
    def key(self) -> tuple[BehaviorKind, str, str]:
        return self.kind, self.identity, self.version


@dataclass(frozen=True, slots=True)
class BehaviorScalarType:
    """A supported primitive behavior parameter or result type."""

    name: ScalarName
    kind: Literal["scalar"] = field(default="scalar", init=False)


@dataclass(frozen=True, slots=True)
class BehaviorReferenceType:
    """A supported exact structural target used by a behavior descriptor."""

    kind: Literal["valueRef", "objectRef", "objectType"]
    target: StructuralReference


@dataclass(frozen=True, slots=True)
class BehaviorParameter:
    """One declaration-ordered named Function or Action parameter."""

    name: str
    type: BehaviorScalarType | BehaviorReferenceType


@dataclass(frozen=True, slots=True)
class ApprovalField:
    """A field path whose exact scalar type was resolved from the IR graph."""

    parameter: str
    path: tuple[str, ...]
    scalar_type: ScalarName
    kind: Literal["field"] = field(default="field", init=False)


@dataclass(frozen=True, slots=True)
class ApprovalLiteral:
    """One exact JSON scalar literal in an approval predicate."""

    type: Literal["bool", "float", "int", "str"]
    value: bool | float | int | str
    kind: Literal["literal"] = field(default="literal", init=False)


type ApprovalOperand = ApprovalField | ApprovalLiteral


@dataclass(frozen=True, slots=True)
class ApprovalComparison:
    """A typed, non-executable comparison predicate."""

    operator: ComparisonOperator
    left: ApprovalField
    right: ApprovalOperand
    op: Literal["compare"] = field(default="compare", init=False)


@dataclass(frozen=True, slots=True)
class ApprovalAll:
    """An ordered conjunction of at least two predicates."""

    parts: tuple[ApprovalPredicate, ...]
    op: Literal["all"] = field(default="all", init=False)


@dataclass(frozen=True, slots=True)
class ApprovalAny:
    """An ordered disjunction of at least two predicates."""

    parts: tuple[ApprovalPredicate, ...]
    op: Literal["any"] = field(default="any", init=False)


@dataclass(frozen=True, slots=True)
class ApprovalNot:
    """A single negated predicate."""

    operand: ApprovalPredicate
    op: Literal["not"] = field(default="not", init=False)


type ApprovalPredicate = ApprovalComparison | ApprovalAll | ApprovalAny | ApprovalNot


@dataclass(frozen=True, slots=True)
class ApprovalDefinition:
    """Static role, self-approval, and predicate metadata for an Action."""

    role: str
    self_approval: bool
    when: ApprovalPredicate


@dataclass(frozen=True, slots=True)
class FunctionDefinition:
    """A fully validated Function signature and direct graph metadata."""

    identity: str
    version: str
    owner: StructuralKey
    params: tuple[BehaviorParameter, ...]
    result: BehaviorTypeDescriptor
    reads: tuple[StructuralReference, ...]
    calls: tuple[BehaviorReference, ...]
    permission: str
    dependency: StructuralReference | None
    kind: Literal["Function"] = field(default="Function", init=False)
    _path: str = field(default="", repr=False, compare=False)

    @property
    def key(self) -> BehaviorReference:
        return BehaviorReference(self.kind, self.identity, self.version)


@dataclass(frozen=True, slots=True)
class ActionDefinition:
    """A fully validated Action signature, governance, and direct edges."""

    identity: str
    version: str
    owner: StructuralKey
    params: tuple[BehaviorParameter, ...]
    reads: tuple[StructuralReference, ...]
    writes: tuple[StructuralReference, ...]
    calls: tuple[BehaviorReference, ...]
    permission: str
    commit_requirement: Literal["ATOMIC"] | None
    approval: ApprovalDefinition | None
    effects: tuple[BehaviorReference, ...]
    kind: Literal["Action"] = field(default="Action", init=False)
    _path: str = field(default="", repr=False, compare=False)

    @property
    def key(self) -> BehaviorReference:
        return BehaviorReference(self.kind, self.identity, self.version)


@dataclass(frozen=True, slots=True)
class EffectDefinition:
    """A static Effect payload reference and ordered deduplication fields."""

    identity: str
    version: str
    owner: StructuralKey
    payload: StructuralReference
    dedup_key: tuple[str, ...]
    kind: Literal["Effect"] = field(default="Effect", init=False)
    _path: str = field(default="", repr=False, compare=False)

    @property
    def key(self) -> BehaviorReference:
        return BehaviorReference(self.kind, self.identity, self.version)


type BehaviorDefinition = FunctionDefinition | ActionDefinition | EffectDefinition


@dataclass(frozen=True, slots=True)
class BehaviorIrDocument:
    """A behavior `/1` catalog validated completely against structural `/2`."""

    structural: StructuralIrDocument
    behavior_exports: tuple[BehaviorReference, ...]
    functions: tuple[FunctionDefinition, ...]
    actions: tuple[ActionDefinition, ...]
    effects: tuple[EffectDefinition, ...]
    _records: Mapping[BehaviorReference, BehaviorDefinition] = field(repr=False, compare=False)

    def lookup(self, kind: BehaviorKind, identity: str, version: str) -> BehaviorDefinition | None:
        """Return only the exact requested behavior definition revision."""
        return self._records.get(BehaviorReference(kind, identity, version))

    def function(self, identity: str, version: str) -> FunctionDefinition | None:
        """Look up an exact Function revision without fallback."""
        result = self.lookup("Function", identity, version)
        return result if isinstance(result, FunctionDefinition) else None

    def action(self, identity: str, version: str) -> ActionDefinition | None:
        """Look up an exact Action revision without fallback."""
        result = self.lookup("Action", identity, version)
        return result if isinstance(result, ActionDefinition) else None

    def effect(self, identity: str, version: str) -> EffectDefinition | None:
        """Look up an exact Effect revision without fallback."""
        result = self.lookup("Effect", identity, version)
        return result if isinstance(result, EffectDefinition) else None
