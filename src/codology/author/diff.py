"""Bounded static semantic diff between two verified author revisions.

The diff compares two validated declaration revisions and, when supplied, their
preflighted physical bindings. It reports only edges published by the snapshot
IR and the declarations the author supplied; it never opens a backend, calls a
handler, reads authority or inspects a business row. A result classifies each
observable difference but never certifies compatibility: consumers outside the
graph, handler behavior, host policy, persisted data, cursors and caches, and
runtime or backend behavior remain unobserved.

The input snapshot is already the published static view. Artifact bytes are
compared only for the same identity/version pair, using the same module digest
that manifest pinning defines; a different revision is a separate artifact and
is not compared byte-for-byte. Version warnings are advisory because the
owner-approved public boundary is an experimental in-process Python API with no
versioning, deprecation or release gate. This module must not be used to enforce
a SemVer decision or to replace a real old-consumer, data or deployment test.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from codology.author.diff_model import (
    MAX_PATH_EXPANSIONS,
    DefinitionState,
    SideState,
    definition_states,
)
from codology.author.diff_rules import build_change, diff_definition, target_text
from codology.author.diff_types import (
    Change,
    ChangeKind,
    DependencyImpact,
    DiffRefused,
    Impact,
    RevisionSide,
    SemanticDiff,
    VersionChange,
    VersionWarning,
)
from codology.model.snapshot import DefinitionKey
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding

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


def _check_bindings(side: RevisionSide) -> Mapping[DefinitionKey, ResourceBinding]:
    if not side.bindings:
        if side.preflight is not None:
            raise DiffRefused(
                "binding_scope_required",
                f"revision {side.label!r} supplied a preflight report without bindings.",
            )
        return {}
    if side.preflight is None or not side.preflight.ok or side.preflight.graph is None:
        raise DiffRefused(
            "binding_preflight_required",
            f"revision {side.label!r} supplied bindings without a successful preflight; "
            "run preflight_binding() on exactly these bindings first.",
        )
    resources = side.preflight.graph.resources
    expected = {
        DefinitionKey(binding.identity, binding.version): binding for binding in side.bindings
    }
    if set(expected) != set(resources):
        raise DiffRefused(
            "binding_mismatch",
            f"revision {side.label!r} supplied bindings that do not match its preflight scope.",
        )
    for key, binding in expected.items():
        resource = resources[key]
        observed = (
            resource.table,
            resource.key_column,
            resource.tenant_column,
            resource.scope_column,
        )
        claimed = (
            binding.table,
            binding.key_column,
            binding.tenant_column,
            binding.scope_column,
        )
        if observed != claimed:
            raise DiffRefused(
                "binding_mismatch",
                f"revision {side.label!r} binding for {key.identity!r}@{key.version!r} "
                "does not match its preflight scope.",
            )
    edges = {(edge.source, edge.name) for edge in side.preflight.graph.edges}
    for binding in side.bindings:
        key = DefinitionKey(binding.identity, binding.version)
        for link in binding.links:
            if (key, link.name) not in edges:
                raise DiffRefused(
                    "binding_mismatch",
                    f"revision {side.label!r} link mapping {binding.identity!r}.{link.name} "
                    "is absent from its preflight scope.",
                )
    return expected


def _side_state(side: RevisionSide) -> SideState:
    if not side.validation.ok:
        reasons = "; ".join(
            f"{item.phase.value}:{item.code}" for item in side.validation.diagnostics
        )
        raise DiffRefused(
            "validation_required",
            f"revision {side.label!r} did not complete static validation "
            f"({reasons or 'no snapshot'}); fix diagnostics before diffing.",
        )
    definitions = definition_states(side.validation)
    bindings = _check_bindings(side)
    if side.preflight is not None and side.preflight.graph is not None:
        by_key = {item.key: item for item in definitions}
        for key, resource in side.preflight.graph.resources.items():
            state = by_key.get(key)
            if (
                state is None
                or state.owner != resource.owner
                or state.exported != resource.exported
            ):
                raise DiffRefused(
                    "binding_mismatch",
                    f"revision {side.label!r} preflight scope does not describe this model.",
                )
    return SideState(label=side.label, definitions=definitions, bindings=bindings)


def _binding_identity_columns(binding: ResourceBinding) -> str:
    return f"tenant={binding.tenant_column} scope={binding.scope_column}"


def _binding_text(binding: ResourceBinding) -> str:
    return (
        f"{binding.table} key={binding.key_column} version={binding.version_column} "
        f"columns={binding.columns!r} {_binding_identity_columns(binding)}"
    )


def _diff_binding(before: ResourceBinding, after: ResourceBinding) -> list[Change]:
    changes: list[Change] = []
    identity = before.identity
    version = after.version
    if before.table != after.table:
        changes.append(
            build_change(
                ChangeKind.BINDING_TABLE,
                Impact.DEPLOYMENT,
                identity,
                version,
                field="table",
                before=before.table,
                after=after.table,
                reason=(
                    "the physical table mapping changed; DDL/data migration and a new mapping "
                    "version are required. Definition identity does not change."
                ),
            )
        )
    if before.columns != after.columns:
        changes.append(
            build_change(
                ChangeKind.BINDING_COLUMNS,
                Impact.DEPLOYMENT,
                identity,
                version,
                field="columns",
                before=str(before.columns),
                after=str(after.columns),
                reason=(
                    "mapped physical columns changed; a rename and a re-mapping look alike here."
                ),
            )
        )
    if before.key_column != after.key_column:
        changes.append(
            build_change(
                ChangeKind.BINDING_KEY,
                Impact.DEPLOYMENT,
                identity,
                version,
                field="key_column",
                before=before.key_column,
                after=after.key_column,
                reason=(
                    "the physical key column changed; logical keys, refs and rows need an "
                    "independent audit before this is treated as a pure rename."
                ),
            )
        )
    if before.version_column != after.version_column:
        changes.append(
            build_change(
                ChangeKind.BINDING_VERSION_COLUMN,
                Impact.DEPLOYMENT,
                identity,
                version,
                field="version_column",
                before=before.version_column,
                after=after.version_column,
                reason="the physical instance-revision column changed.",
            )
        )
    if _binding_identity_columns(before) != _binding_identity_columns(after):
        changes.append(
            build_change(
                ChangeKind.BINDING_IDENTITY_COLUMNS,
                Impact.DEPLOYMENT,
                identity,
                version,
                field="tenant/scope",
                before=_binding_identity_columns(before),
                after=_binding_identity_columns(after),
                reason=(
                    "tenant/scope mapping changed; uniqueness, isolation and cross-tenant "
                    "reads need an independent data audit, not only DDL success."
                ),
                security=True,
            )
        )
    if before.currency != after.currency:
        changes.append(
            build_change(
                ChangeKind.BINDING_CURRENCY,
                Impact.BREAKING,
                identity,
                version,
                field="currency",
                before=before.currency,
                after=after.currency,
                reason=(
                    "the pinned currency or codec unit changed; the same stored coefficient "
                    "can mean a different amount. No FX or coercion is implied."
                ),
                security=True,
            )
        )
    old_links = {link.name: link for link in before.links}
    new_links = {link.name: link for link in after.links}
    for name in sorted(set(old_links) | set(new_links)):
        previous = old_links.get(name)
        current = new_links.get(name)
        field = f"links.{name}"
        if previous is None or current is None:
            changes.append(
                build_change(
                    ChangeKind.BINDING_LINK,
                    Impact.DEPLOYMENT,
                    identity,
                    version,
                    field=field,
                    before=_link_binding_text(previous),
                    after=_link_binding_text(current),
                    reason="a physical Link mapping was added or removed.",
                )
            )
            continue
        if (
            previous.foreign_key_side != current.foreign_key_side
            or previous.unique_target != current.unique_target
        ):
            changes.append(
                build_change(
                    ChangeKind.BINDING_LINK,
                    Impact.BREAKING,
                    identity,
                    version,
                    field=field,
                    before=_link_binding_text(previous),
                    after=_link_binding_text(current),
                    reason=(
                        "the foreign-key side or unique-target constraint changed the accepted "
                        "write/read shape and referential rule, not only a physical name."
                    ),
                    security=True,
                )
            )
        elif previous.foreign_key != current.foreign_key or previous.traversal != current.traversal:
            changes.append(
                build_change(
                    ChangeKind.BINDING_LINK,
                    Impact.DEPLOYMENT,
                    identity,
                    version,
                    field=field,
                    before=_link_binding_text(previous),
                    after=_link_binding_text(current),
                    reason="the physical foreign-key column or mapped visibility changed.",
                )
            )
    return changes


def _link_binding_text(binding: LinkBinding | None) -> str | None:
    if binding is None:
        return None
    return (
        f"target={target_text(binding.target)} traversal={binding.traversal} "
        f"foreign_key={binding.foreign_key} side={binding.foreign_key_side} "
        f"unique={binding.unique_target}"
    )


def _diff_bindings(before: SideState, after: SideState) -> list[Change]:
    changes: list[Change] = []
    for key in sorted(set(before.bindings) | set(after.bindings)):
        previous = before.bindings.get(key)
        current = after.bindings.get(key)
        if previous is None or current is None:
            present = previous if previous is not None else current
            assert present is not None
            changes.append(
                build_change(
                    ChangeKind.BINDING_ADDED if previous is None else ChangeKind.BINDING_REMOVED,
                    Impact.DEPLOYMENT,
                    key.identity,
                    key.version,
                    field="binding",
                    after=_binding_text(present) if previous is None else None,
                    before=_binding_text(present) if previous is not None else None,
                    reason="the verified physical binding exists on only one side.",
                )
            )
            continue
        changes.extend(_diff_binding(previous, current))
    return changes


def _navigable_graph(
    states: Mapping[str, DefinitionState],
) -> dict[DefinitionKey, tuple[DefinitionKey, ...]]:
    graph: dict[DefinitionKey, tuple[DefinitionKey, ...]] = {}
    for state in states.values():
        targets: list[DefinitionKey] = []
        for _, link in state.links:
            if link.visibility == "navigable" and link.target is not None:
                targets.append(link.target)
        graph[state.key] = tuple(targets)
    return graph


def _reachable(
    graph: Mapping[DefinitionKey, tuple[DefinitionKey, ...]],
    source: DefinitionKey,
) -> set[DefinitionKey]:
    seen = {source}
    queue: deque[DefinitionKey] = deque([source])
    while queue:
        node = queue.popleft()
        for target in graph.get(node, ()):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return seen


@dataclass(slots=True)
class _PathBudget:
    expansions: int = 0
    exceeded: bool = False


def _path_count(
    graph: Mapping[DefinitionKey, tuple[DefinitionKey, ...]],
    source: DefinitionKey,
    destination: DefinitionKey,
    budget: _PathBudget,
    *,
    cap: int = 2,
) -> int | None:
    if budget.exceeded:
        return None
    visited = {source}

    def walk(node: DefinitionKey) -> int:
        if node == destination:
            return 1
        total = 0
        for target in graph.get(node, ()):
            if target in visited:
                continue
            budget.expansions += 1
            if budget.expansions > MAX_PATH_EXPANSIONS:
                budget.exceeded = True
                return 0
            visited.add(target)
            total += walk(target)
            visited.remove(target)
            if total >= cap:
                return cap
        return total

    return None if budget.exceeded else walk(source)


def _new_navigable_edges(
    before: SideState,
    after: SideState,
) -> tuple[tuple[DefinitionKey, str, DefinitionKey, str], ...]:
    found: list[tuple[DefinitionKey, str, DefinitionKey, str]] = []
    for state in after.definitions:
        previous = before.find(state.key.identity)
        old_links = dict(previous.links) if previous is not None else {}
        for name, link in state.links:
            if link.visibility != "navigable" or link.target is None:
                continue
            old = old_links.get(name)
            if old is None or old.visibility != "navigable":
                found.append((state.key, name, link.target, state.key.identity))
    return tuple(found)


def _discovery_changes(
    before: SideState,
    after: SideState,
) -> list[Change]:
    before_graph = _navigable_graph({item.key.identity: item for item in before.definitions})
    after_states = {item.key.identity: item for item in after.definitions}
    after_graph = _navigable_graph(after_states)
    budget = _PathBudget()
    found: list[Change] = []
    seen: set[tuple[DefinitionKey, DefinitionKey]] = set()
    for source, name, _, identity in _new_navigable_edges(before, after):
        for destination in sorted(_reachable(after_graph, source)):
            if destination == source or (source, destination) in seen:
                continue
            old_count = _path_count(before_graph, source, destination, budget)
            if budget.exceeded:
                found.append(
                    build_change(
                        ChangeKind.DISCOVERY_AMBIGUITY,
                        Impact.UNKNOWN,
                        identity,
                        source.version,
                        field=f"links.{name}",
                        reason=(
                            "the bounded static path walk exhausted its budget, so discovery "
                            "ambiguity is not concluded here."
                        ),
                    )
                )
                return found
            if old_count != 1:
                continue
            new_count = _path_count(after_graph, source, destination, budget)
            if new_count is not None and new_count >= 2:
                seen.add((source, destination))
                found.append(
                    build_change(
                        ChangeKind.DISCOVERY_AMBIGUITY,
                        Impact.BREAKING,
                        identity,
                        source.version,
                        field=f"links.{name}",
                        before="one declared route",
                        after="two or more declared routes",
                        reason=(
                            f"discovery from {source.identity!r} to {destination.identity!r} "
                            "gains a second declared path, so an old discovery call can now "
                            "refuse as ambiguous instead of returning its previous target."
                        ),
                    )
                )
            if budget.exceeded:
                found.append(
                    build_change(
                        ChangeKind.DISCOVERY_AMBIGUITY,
                        Impact.UNKNOWN,
                        identity,
                        source.version,
                        field=f"links.{name}",
                        reason=(
                            "the bounded static path walk exhausted its budget, so discovery "
                            "ambiguity is not concluded here."
                        ),
                    )
                )
                return found
    return found


def _version_warnings(
    version_changes: Sequence[VersionChange],
    changed_identities: set[str],
) -> tuple[VersionWarning, ...]:
    found: list[VersionWarning] = []
    for change in version_changes:
        if change.identity not in changed_identities:
            found.append(
                VersionWarning(
                    change.identity,
                    "version_changed_without_contract_change",
                    "the declared version changed while no observable static contract change "
                    "was found; this warning enforces no release rule.",
                )
            )
    return tuple(found)


def _dependency_impacts(
    before: SideState,
    after: SideState,
    changed_identities: set[str],
) -> tuple[DependencyImpact, ...]:
    found: list[DependencyImpact] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for side in (before, after):
        for state in side.definitions:
            for dependency in state.entry.dependencies:
                target = dependency.target_identity
                if target is None or target not in changed_identities:
                    continue
                marker = (
                    side.label,
                    state.key.identity,
                    state.key.version,
                    dependency.field,
                    target,
                )
                if marker in seen:
                    continue
                seen.add(marker)
                found.append(
                    DependencyImpact(
                        dependent=state.key,
                        target_identity=target,
                        field=dependency.field,
                        target_kind=dependency.target_kind,
                        side=side.label,
                    )
                )
    return tuple(found)


def _unobserved(
    before: SideState,
    after: SideState,
    version_changes: Sequence[VersionChange],
) -> tuple[str, ...]:
    found: list[str] = [
        "Consumers outside the declared graph (installed SDK/CLI, dashboards, ETL, human "
        "procedures and external services) are not observable here.",
        "Handler bodies and arbitrary Python behavior are not analyzed; only module bytes "
        "are compared for the same identity and version.",
        "Host policy, live grants, principals and authority decisions are not read.",
        "Persisted rows, refs, cursors, caches and pending executions are not inspected.",
        "A green snapshot or binding preflight is not compatibility, migration or deploy "
        "evidence, and no consumer or backend was executed.",
        "The snapshot IR does not publish Action payload/dedupKey, sensitivity, derivation, "
        "field-level policy, codec revision or a logical-to-physical field mapping; changes "
        "to those are not diffed here.",
        "Data invariants (NULL on a new required field, duplicate keys, dangling Link targets, "
        "unit/scale corruption) require an independent data audit and are not run here.",
    ]
    if not before.bindings and not after.bindings:
        found.append(
            "No verified binding was supplied on either side; mapping and deployment effects are "
            "not compared."
        )
    elif not before.bindings:
        found.append(
            f"Revision {before.label!r} has no verified binding; deployment effects are incomplete."
        )
    elif not after.bindings:
        found.append(
            f"Revision {after.label!r} has no verified binding; deployment effects are incomplete."
        )
    for side in (before, after):
        for state in side.definitions:
            if state.digest is None:
                found.append(
                    f"Artifact bytes for {state.key.identity!r}@{state.key.version!r} in "
                    f"revision {side.label!r} are unreadable; digest equality is unknown."
                )
            if state.behavior is not None and not state.handler_covered:
                found.append(
                    f"The handler of {state.key.identity!r}@{state.key.version!r} in revision "
                    f"{side.label!r} is outside its declaration module, so that module digest "
                    "does not cover the handler bytes."
                )
    if version_changes:
        found.append(
            "Artifact bytes across different versions are not compared; each revision needs "
            "its own pinned digest."
        )
    return tuple(found)


def diff_revisions(before: RevisionSide, after: RevisionSide) -> SemanticDiff:
    """Compare two verified revisions and classify only observable static differences.

    Both sides must contain a completed static validation, and a supplied
    binding must come with the successful preflight for exactly that binding.
    The result is author-facing metadata; it is not a grant, a caller-facing
    projection, a release gate or a compatibility certificate.
    """
    if not isinstance(cast(object, before), RevisionSide):
        raise TypeError("diff_revisions() expects a RevisionSide for 'before'.")
    if not isinstance(cast(object, after), RevisionSide):
        raise TypeError("diff_revisions() expects a RevisionSide for 'after'.")
    old = _side_state(before)
    new = _side_state(after)

    changes: list[Change] = []
    version_changes: list[VersionChange] = []
    changed_identities: set[str] = set()
    identity_versions: dict[str, str] = {
        item.key.identity: item.key.version for item in old.definitions
    }
    after_versions = {item.key.identity: item.key.version for item in new.definitions}

    for identity in sorted(set(identity_versions) | set(after_versions)):
        previous_version = identity_versions.get(identity)
        current_version = after_versions.get(identity)
        previous = old.find(identity)
        current = new.find(identity)
        if previous is None and current is not None:
            impact = Impact.MINOR if current.exported else Impact.PATCH
            changes.append(
                build_change(
                    ChangeKind.DEFINITION_ADDED,
                    impact,
                    current.key.identity,
                    current.key.version,
                    after=current.kind,
                    reason=(
                        "a new exported definition is an additive surface."
                        if current.exported
                        else "a new internal definition is not a caller surface."
                    ),
                )
            )
            continue
        if current is None and previous is not None:
            impact = Impact.BREAKING if previous.exported else Impact.PATCH
            changes.append(
                build_change(
                    ChangeKind.DEFINITION_REMOVED,
                    impact,
                    previous.key.identity,
                    previous.key.version,
                    before=previous.kind,
                    reason=(
                        "an exported definition disappeared; old consumers fail to resolve it."
                        if previous.exported
                        else "an internal definition was removed."
                    ),
                )
            )
            continue
        if previous is None or current is None:
            continue
        if previous_version != current_version:
            assert previous_version is not None and current_version is not None
            version_changes.append(VersionChange(identity, previous_version, current_version))
        definition_changes = diff_definition(previous, current)
        if definition_changes:
            changed_identities.add(identity)
        changes.extend(definition_changes)
        if previous_version == current_version and not definition_changes:
            if previous.digest is None or current.digest is None:
                if previous.digest is not None or current.digest is not None:
                    changes.append(
                        build_change(
                            ChangeKind.ARTIFACT_UNREADABLE,
                            Impact.UNKNOWN,
                            identity,
                            current_version,
                            field="artifact",
                            reason=(
                                "artifact bytes are readable on one side only, so byte "
                                "equality cannot be concluded."
                            ),
                        )
                    )
            elif previous.digest != current.digest:
                changed_identities.add(identity)
                changes.append(
                    build_change(
                        ChangeKind.ARTIFACT_BYTES,
                        Impact.PATCH,
                        identity,
                        current_version,
                        field="artifact",
                        before=previous.digest,
                        after=current.digest,
                        reason=(
                            "the module bytes changed while the published metadata did not; "
                            "handler behavior is not observable statically and a new artifact "
                            "must be published and pinned."
                        ),
                    )
                )

    changes.extend(_diff_bindings(old, new))
    changes.extend(_discovery_changes(old, new))

    changed_for_dependencies = {
        item.identity for item in changes if item.kind not in _BINDING_KINDS
    }
    warnings = list(_version_warnings(version_changes, changed_identities))
    for item in old.definitions:
        same_version = identity_versions.get(item.key.identity) == after_versions.get(
            item.key.identity
        )
        if same_version and item.key.identity in changed_identities:
            warnings.append(
                VersionWarning(
                    item.key.identity,
                    "version_reused",
                    "the same declared version is reused for changed metadata or bytes; "
                    "this warning enforces no release or deprecation rule.",
                )
            )
    return SemanticDiff(
        before=old.label,
        after=new.label,
        changes=tuple(changes),
        dependencies=_dependency_impacts(old, new, changed_for_dependencies),
        version_changes=tuple(version_changes),
        version_warnings=tuple(warnings),
        unobserved=_unobserved(old, new, version_changes),
    )


__all__ = [
    "Change",
    "ChangeKind",
    "DependencyImpact",
    "DiffRefused",
    "Impact",
    "RevisionSide",
    "SemanticDiff",
    "VersionChange",
    "VersionWarning",
    "diff_revisions",
]
