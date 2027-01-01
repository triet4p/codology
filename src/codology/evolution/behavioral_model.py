"""Shared types, exact pairing and validation for declared behavior IR."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, cast

from codology.evolution.report import (
    Diagnostic,
    DiagnosticKind,
    Impact,
    MigrationNeed,
    PairingKey,
    ReadDirection,
)
from codology.evolution.structural import (
    BOTH_DIRECTIONS,
    DirectionRule,
    as_text,
    escape_pointer,
    same_value,
)
from codology.model.structural_ir_export import canonical_structural_ir_bytes

BEHAVIOR_EXTENSION: Final = "org.codology.behavior/1"
_EXTENSION_POINTER: Final = "/extensions/" + escape_pointer(BEHAVIOR_EXTENSION)
_SECTIONS: Final = {"Function": "functions", "Action": "actions", "Effect": "effects"}
_BEHAVIOR_PREFIX: Final = "org.codology.behavior/"
_OUT_OF_SCOPE_REASON: Final = (
    "Handler implementations, runtime side effects, business safety, policy verdicts and "
    "transitive impact are not represented in the declared IR; absence of a behavioral delta "
    "is not a business-safety conclusion."
)


class BehavioralGroup(StrEnum):
    """One of the behavioral delta groups derived from declared behavior IR fields."""

    FUNCTION_CONTRACT = "function_contract"
    ACTION_CONTRACT = "action_contract"
    EFFECT_CONTRACT = "effect_contract"
    BEHAVIOR_EDGE = "behavior_edge"
    APPROVAL = "approval"
    PERMISSION = "permission"
    BEHAVIOR_EXPORT = "behavior_export"
    BEHAVIOR_DEFINITION = "behavior_definition"


@dataclass(frozen=True, slots=True)
class BehavioralDelta:
    """One observed behavioral contract difference with its exact read direction."""

    group: BehavioralGroup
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
            diagnostic_kind=DiagnosticKind.BEHAVIORAL_DELTA,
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


@dataclass(frozen=True, slots=True)
class BehaviorRecord:
    """One validated behavior definition read from the behavior ``/1`` extension."""

    key: PairingKey
    version: str
    owner_version: str
    body: Mapping[str, object]

    @property
    def identity(self) -> str:
        return self.key.identity

    @property
    def owner(self) -> str:
        return f"{self.key.owner_identity}@{self.owner_version}"

    @property
    def kind(self) -> str:
        return self.key.kind

    @property
    def section(self) -> str:
        return _SECTIONS[self.kind]

    def descriptor(self) -> dict[str, object]:
        return {
            "ownerIdentity": self.key.owner_identity,
            "ownerVersion": self.owner_version,
            "identity": self.identity,
            "kind": self.kind,
            "version": self.version,
        }


@dataclass
class BehavioralContext:
    pair: BehaviorRecord
    deltas: list[BehavioralDelta]

    @property
    def root(self) -> str:
        return (
            f"{_EXTENSION_POINTER}/{self.pair.section}/"
            f"{escape_pointer(self.pair.key.owner_identity)}/{escape_pointer(self.pair.identity)}"
        )

    def emit(
        self,
        *,
        group: BehavioralGroup,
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
        for read_direction in directions:
            self.deltas.append(
                BehavioralDelta(
                    group=group,
                    delta_kind=delta_kind,
                    path=path,
                    before_value=before_value,
                    after_value=after_value,
                    read_direction=read_direction,
                    reason=reason,
                    undetermined=undetermined,
                    identity=self.pair.identity,
                    owner=self.pair.owner,
                    definition_kind=self.pair.kind,
                )
            )


class _BehaviorRefusal(Exception):
    """Behavior IR is missing, malformed or ambiguous; no delta may be computed."""

    def __init__(self, code: str, message: str, path: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path


def required_text(value: object, path: str) -> str:
    item = as_text(value)
    if item is None or not item.strip():
        raise _BehaviorRefusal("invalid_behavior_record", "expected a non-empty string.", path)
    return item


def required_mapping(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise _BehaviorRefusal("invalid_behavior_record", "expected an object.", path)
    return cast(Mapping[str, object], value)


def required_array(value: object, path: str) -> list[object]:
    if type(value) is not list:
        raise _BehaviorRefusal("invalid_behavior_record", "expected an array.", path)
    return cast(list[object], value)


def canonical(value: object) -> object:
    canonical_structural_ir_bytes({"v": value})
    return value


def digest(value: object) -> str:
    return hashlib.sha256(canonical_structural_ir_bytes({"v": value})).hexdigest()[:16]


def behavior_extension(document: Mapping[str, object]) -> Mapping[str, object] | None:
    if "extensions" not in document:
        return None
    extensions = required_mapping(document["extensions"], "/extensions")
    unsupported = sorted(
        key for key in extensions if key.startswith(_BEHAVIOR_PREFIX) and key != BEHAVIOR_EXTENSION
    )
    if unsupported:
        raise _BehaviorRefusal(
            "unsupported_behavior_extension",
            "only the exact behavior /1 extension is supported.",
            "/extensions/" + escape_pointer(unsupported[0]),
        )
    if BEHAVIOR_EXTENSION not in extensions:
        return None
    return required_mapping(extensions[BEHAVIOR_EXTENSION], _EXTENSION_POINTER)


def validate_extension_shape(extension: Mapping[str, object]) -> None:
    for field in ("behaviorExports", "functions", "actions", "effects"):
        path = f"{_EXTENSION_POINTER}/{field}"
        required_array(extension.get(field), path)


def read_records(extension: Mapping[str, object]) -> tuple[BehaviorRecord, ...]:
    records: list[BehaviorRecord] = []
    seen: set[PairingKey] = set()
    for kind, section in _SECTIONS.items():
        path = f"{_EXTENSION_POINTER}/{section}"
        for index, entry in enumerate(required_array(extension[section], path)):
            entry_path = f"{path}/{index}"
            body = required_mapping(entry, entry_path)
            identity = required_text(body.get("identity"), f"{entry_path}/identity")
            version = required_text(body.get("version"), f"{entry_path}/version")
            actual_kind = required_text(body.get("kind"), f"{entry_path}/kind")
            if actual_kind != kind:
                raise _BehaviorRefusal(
                    "invalid_behavior_record",
                    f"expected kind {kind}, found {actual_kind}.",
                    f"{entry_path}/kind",
                )
            owner = required_mapping(body.get("owner"), f"{entry_path}/owner")
            owner_identity = required_text(owner.get("identity"), f"{entry_path}/owner/identity")
            owner_version = required_text(owner.get("version"), f"{entry_path}/owner/version")
            key = PairingKey(owner_identity, identity, kind)
            if key in seen:
                raise _BehaviorRefusal(
                    "duplicate_behavior_key", "duplicate behavior definition key.", entry_path
                )
            seen.add(key)
            records.append(BehaviorRecord(key, version, owner_version, body))
    return tuple(sorted(records, key=lambda item: item.key))


def pair_records(
    before: tuple[BehaviorRecord, ...], after: tuple[BehaviorRecord, ...]
) -> tuple[
    tuple[tuple[BehaviorRecord, BehaviorRecord], ...],
    tuple[BehaviorRecord, ...],
    tuple[BehaviorRecord, ...],
]:
    before_map = {item.key: item for item in before}
    after_map = {item.key: item for item in after}
    before_only = sorted(set(before_map) - set(after_map))
    after_only = sorted(set(after_map) - set(before_map))

    before_by_identity = {(key.owner_identity, key.identity): key for key in before_only}
    after_by_identity = {(key.owner_identity, key.identity): key for key in after_only}
    for identity_key in sorted(set(before_by_identity) & set(after_by_identity)):
        before_key = before_by_identity[identity_key]
        after_key = after_by_identity[identity_key]
        raise _BehaviorRefusal(
            "pairing_refused",
            f"kind changed from {before_key.kind} to {after_key.kind}.",
            f"{_EXTENSION_POINTER}/{_SECTIONS[before_key.kind]}",
        )

    def _signature(
        key: PairingKey, records: dict[PairingKey, BehaviorRecord]
    ) -> tuple[str, str, str]:
        return (key.owner_identity, records[key].version, key.kind)

    before_groups: dict[tuple[str, str, str], list[PairingKey]] = {}
    after_groups: dict[tuple[str, str, str], list[PairingKey]] = {}
    for key in before_only:
        before_groups.setdefault(_signature(key, before_map), []).append(key)
    for key in after_only:
        after_groups.setdefault(_signature(key, after_map), []).append(key)
    for signature in sorted(set(before_groups) & set(after_groups)):
        raise _BehaviorRefusal(
            "pairing_refused",
            "unconfirmed behavior definition rename shares owner, version and kind.",
            f"{_EXTENSION_POINTER}/{_SECTIONS[signature[2]]}",
        )

    common = sorted(set(before_map) & set(after_map))
    return (
        tuple((before_map[key], after_map[key]) for key in common),
        tuple(before_map[key] for key in before_only),
        tuple(after_map[key] for key in after_only),
    )


def reference_value(raw: object, path: str) -> dict[str, object]:
    item = required_mapping(raw, path)
    kind = required_text(item.get("kind"), f"{path}/kind")
    identity = required_text(item.get("identity"), f"{path}/identity")
    version = required_text(item.get("version"), f"{path}/version")
    return {"kind": kind, "identity": identity, "version": version}


def reference_key(ref: Mapping[str, object]) -> tuple[str, str]:
    return (cast(str, ref["kind"]), cast(str, ref["identity"]))


def reference_label(ref: Mapping[str, object]) -> str:
    return f"{ref['kind']}:{ref['identity']}@{ref['version']}"


def edge_path(root: str, edge: str, ref: Mapping[str, object]) -> str:
    return (
        f"{root}/{escape_pointer(edge)}/"
        f"{escape_pointer(cast(str, ref['kind']))}/{escape_pointer(cast(str, ref['identity']))}"
    )


def reference_list(raw: object, path: str) -> dict[tuple[str, str], dict[str, object]]:
    result: dict[tuple[str, str], dict[str, object]] = {}
    for index, entry in enumerate(required_array(raw, path)):
        ref = reference_value(entry, f"{path}/{index}")
        key = reference_key(ref)
        if key in result:
            raise _BehaviorRefusal(
                "duplicate_behavior_reference",
                "duplicate reference in behavior edge set.",
                f"{path}/{index}",
            )
        result[key] = ref
    return result


__all__ = [
    "BEHAVIOR_EXTENSION",
    "BehavioralContext",
    "BehavioralDelta",
    "BehavioralGroup",
    "BehaviorRecord",
    "_BehaviorRefusal",
    "_EXTENSION_POINTER",
    "_OUT_OF_SCOPE_REASON",
    "_SECTIONS",
    "behavior_extension",
    "canonical",
    "digest",
    "edge_path",
    "pair_records",
    "read_records",
    "reference_key",
    "reference_label",
    "reference_list",
    "reference_value",
    "required_array",
    "required_mapping",
    "required_text",
    "validate_extension_shape",
]
