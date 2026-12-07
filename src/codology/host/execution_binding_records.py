"""Host-internal records for an exact revision-to-execution trust seam.

These dataclasses are the separately provisioned expectation side of
``codology.host.exact_binding``.  They carry no authority and never derive a
value from the observations the gate is checking.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, cast

from codology.actions.binding import BoundAction
from codology.artifacts.channel import ArtifactRef
from codology.artifacts.revision_resolution import (
    Compatibility,
    LogicComponent,
    RevisionRecord,
)
from codology.model.snapshot import DefinitionKey

TRUST_FORMAT: Final = "codology.execution-binding-trust/1"
GRAPH_FORMAT: Final = "codology.execution-graph/1"
_DIGEST_PATTERN: Final = "sha256:"


class ExecutionBindingRefused(ValueError):
    """The live execution does not match the separately provisioned binding."""

    def __init__(self, reason: str, detail: str = "") -> None:
        message = f"execution binding refused: {reason}"
        if detail:
            message += f" ({detail})"
        super().__init__(message)
        self.reason = reason
        self.detail = detail

    @property
    def code(self) -> str:
        return f"binding_{self.reason}"


def definition_key_document(key: DefinitionKey) -> dict[str, str]:
    return {"identity": key.identity, "version": key.version}


def _definition_key_from_document(value: object) -> DefinitionKey:
    if not isinstance(value, dict):
        raise ValueError("a definition key must be a document")
    document = cast(dict[str, object], value)
    identity = document.get("identity")
    version = document.get("version")
    if not isinstance(identity, str) or not isinstance(version, str):
        raise ValueError("a definition key needs string identity and version")
    return DefinitionKey(identity, version)


@dataclass(frozen=True, slots=True)
class SourcePin:
    """One module source file pinned independently of the live import path."""

    module: str
    digest: str

    def __post_init__(self) -> None:
        if not self.module or not self.digest.startswith(_DIGEST_PATTERN):
            raise ValueError("a source pin needs a module and SHA-256 digest.")

    def to_document(self) -> dict[str, str]:
        return {"module": self.module, "digest": self.digest}

    @classmethod
    def from_document(cls, value: object) -> SourcePin:
        if not isinstance(value, dict):
            raise ValueError("a source pin must be a document")
        document = cast(dict[str, object], value)
        module = document.get("module")
        digest = document.get("digest")
        if not isinstance(module, str) or not isinstance(digest, str):
            raise ValueError("a source pin needs string module and digest")
        return cls(module, digest)


@dataclass(frozen=True, slots=True)
class GraphPin:
    """The exact operation graph digest and every source file it was loaded from."""

    digest: str
    sources: tuple[SourcePin, ...]

    def __post_init__(self) -> None:
        if not self.digest.startswith(_DIGEST_PATTERN) or not self.sources:
            raise ValueError("a graph pin needs a SHA-256 digest and at least one source.")

    def to_document(self) -> dict[str, object]:
        return {
            "digest": self.digest,
            "sources": [item.to_document() for item in self.sources],
        }

    @classmethod
    def from_document(cls, value: object) -> GraphPin:
        if not isinstance(value, dict):
            raise ValueError("a graph pin must be a document")
        document = cast(dict[str, object], value)
        digest = document.get("digest")
        sources = document.get("sources")
        if not isinstance(digest, str) or not isinstance(sources, list):
            raise ValueError("a graph pin needs a digest and sources")
        source_items = cast(list[object], sources)
        return cls(digest, tuple(SourcePin.from_document(item) for item in source_items))


@dataclass(frozen=True, slots=True)
class SessionBindingPin:
    """The provider session and capabilities a pinned Action must open."""

    provider: str
    session: str
    capabilities: tuple[str, ...]
    writes: tuple[DefinitionKey, ...]

    def __post_init__(self) -> None:
        if not self.provider or not self.session:
            raise ValueError("a session binding needs provider and session names.")
        if not self.writes:
            raise ValueError("a session binding needs at least one write.")

    def to_document(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "session": self.session,
            "capabilities": list(self.capabilities),
            "writes": [definition_key_document(item) for item in self.writes],
        }

    @classmethod
    def from_document(cls, value: object) -> SessionBindingPin:
        if not isinstance(value, dict):
            raise ValueError("a session binding must be a document")
        document = cast(dict[str, object], value)
        provider = document.get("provider")
        session = document.get("session")
        capabilities = document.get("capabilities")
        writes = document.get("writes")
        if (
            not isinstance(provider, str)
            or not isinstance(session, str)
            or not isinstance(capabilities, list)
            or not isinstance(writes, list)
        ):
            raise ValueError("a session binding is malformed")
        if any(not isinstance(item, str) for item in cast(list[object], capabilities)):
            raise ValueError("session capabilities must be strings")
        write_items = cast(list[object], writes)
        return cls(
            provider,
            session,
            tuple(cast(list[str], capabilities)),
            tuple(_definition_key_from_document(item) for item in write_items),
        )


@dataclass(frozen=True, slots=True)
class BindingPin:
    """The exact BoundAction projection the pin was admitted against."""

    action: DefinitionKey
    commit_requirement: str | None
    writes: tuple[tuple[str, str, str, str], ...]
    calls: tuple[tuple[DefinitionKey, DefinitionKey], ...]
    delegations: tuple[tuple[DefinitionKey, DefinitionKey, str], ...]
    session: SessionBindingPin | None
    effects: tuple[tuple[str, str, str, str, str], ...]

    @classmethod
    def from_bound(cls, bound: BoundAction) -> BindingPin:
        if not isinstance(cast(object, bound), BoundAction):
            raise TypeError("BindingPin.from_bound() expects a BoundAction.")
        session = (
            None
            if bound.session is None
            else SessionBindingPin(
                bound.session.provider,
                bound.session.session,
                tuple(sorted(capability.value for capability in bound.session.capabilities)),
                tuple(sorted(bound.session.writes)),
            )
        )
        return cls(
            bound.action,
            bound.commit_requirement,
            tuple(
                sorted(
                    (write.resource.identity, write.resource.version, write.provider, write.session)
                    for write in bound.writes
                )
            ),
            tuple(sorted((call.caller, call.callee) for call in bound.calls)),
            tuple(
                sorted(
                    (grant.caller, grant.callee, grant.permission) for grant in bound.delegations
                )
            ),
            session,
            tuple(
                sorted(
                    (
                        effect.definition.identity,
                        effect.definition.version,
                        effect.provider,
                        effect.session,
                        effect.dedup,
                    )
                    for effect in bound.effects
                )
            ),
        )

    def matches(self, bound: BoundAction) -> bool:
        """Whether a live BoundAction is exactly this projected binding."""
        return self == BindingPin.from_bound(bound)

    def to_document(self) -> dict[str, object]:
        return {
            "action": definition_key_document(self.action),
            "commit_requirement": self.commit_requirement,
            "writes": [list(item) for item in self.writes],
            "calls": [
                [definition_key_document(caller), definition_key_document(callee)]
                for caller, callee in self.calls
            ],
            "delegations": [
                [definition_key_document(caller), definition_key_document(callee), permission]
                for caller, callee, permission in self.delegations
            ],
            "session": None if self.session is None else self.session.to_document(),
            "effects": [list(item) for item in self.effects],
        }

    @classmethod
    def from_document(cls, value: object) -> BindingPin:
        if not isinstance(value, dict):
            raise ValueError("a binding pin must be a document")
        document = cast(dict[str, object], value)
        action = _definition_key_from_document(document.get("action"))
        commit_requirement = document.get("commit_requirement")
        if commit_requirement is not None and not isinstance(commit_requirement, str):
            raise ValueError("commit_requirement must be a string or null")
        writes = document.get("writes")
        calls = document.get("calls")
        delegations = document.get("delegations")
        effects = document.get("effects")
        if not all(isinstance(item, list) for item in (writes, calls, delegations, effects)):
            raise ValueError("binding pin collections must be lists")
        parsed_writes: list[tuple[str, str, str, str]] = []
        for item in cast(list[object], writes):
            values = cast(list[object], item)
            if len(values) != 4 or any(not isinstance(value, str) for value in values):
                raise ValueError("a binding write must hold four strings")
            parsed_writes.append(cast(tuple[str, str, str, str], tuple(values)))
        parsed_calls: list[tuple[DefinitionKey, DefinitionKey]] = []
        for item in cast(list[object], calls):
            values = cast(list[object], item)
            if len(values) != 2:
                raise ValueError("a binding call must hold caller and callee")
            parsed_calls.append(
                (
                    _definition_key_from_document(values[0]),
                    _definition_key_from_document(values[1]),
                )
            )
        parsed_delegations: list[tuple[DefinitionKey, DefinitionKey, str]] = []
        for item in cast(list[object], delegations):
            values = cast(list[object], item)
            permission = values[2] if len(values) == 3 else None
            if len(values) != 3 or not isinstance(permission, str):
                raise ValueError("a binding delegation is malformed")
            parsed_delegations.append(
                (
                    _definition_key_from_document(values[0]),
                    _definition_key_from_document(values[1]),
                    permission,
                )
            )
        parsed_effects: list[tuple[str, str, str, str, str]] = []
        for item in cast(list[object], effects):
            values = cast(list[object], item)
            if len(values) != 5 or any(not isinstance(value, str) for value in values):
                raise ValueError("a binding effect must hold five strings")
            parsed_effects.append(cast(tuple[str, str, str, str, str], tuple(values)))
        session_value = document.get("session")
        session = None if session_value is None else SessionBindingPin.from_document(session_value)
        return cls(
            action,
            commit_requirement,
            tuple(parsed_writes),
            tuple(parsed_calls),
            tuple(parsed_delegations),
            session,
            tuple(parsed_effects),
        )


@dataclass(frozen=True, slots=True)
class ProviderPin:
    """The physical provider and capabilities the binding trusts."""

    name: str
    kind: str
    capabilities: tuple[str, ...]
    session: str

    def __post_init__(self) -> None:
        if not self.name or not self.kind or not self.session:
            raise ValueError("a provider pin needs name, kind and session.")

    def to_document(self) -> dict[str, object]:
        return {
            "name": self.name,
            "kind": self.kind,
            "capabilities": list(self.capabilities),
            "session": self.session,
        }

    @classmethod
    def from_document(cls, value: object) -> ProviderPin:
        if not isinstance(value, dict):
            raise ValueError("a provider pin must be a document")
        document = cast(dict[str, object], value)
        name = document.get("name")
        kind = document.get("kind")
        capabilities = document.get("capabilities")
        session = document.get("session")
        if (
            not isinstance(name, str)
            or not isinstance(kind, str)
            or not isinstance(session, str)
            or not isinstance(capabilities, list)
            or any(not isinstance(item, str) for item in cast(list[object], capabilities))
        ):
            raise ValueError("a provider pin is malformed")
        return cls(name, kind, tuple(cast(list[str], capabilities)), session)


@dataclass(frozen=True, slots=True)
class RuntimePin:
    """The exact installed root wheel and distribution inventory."""

    root_wheel_digest: str
    inventory: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if not self.root_wheel_digest.startswith(_DIGEST_PATTERN) or not self.inventory:
            raise ValueError("a runtime pin needs a root digest and inventory.")

    def to_document(self) -> dict[str, object]:
        return {
            "root_wheel_digest": self.root_wheel_digest,
            "inventory": [list(item) for item in self.inventory],
        }

    @classmethod
    def from_document(cls, value: object) -> RuntimePin:
        if not isinstance(value, dict):
            raise ValueError("a runtime pin must be a document")
        document = cast(dict[str, object], value)
        digest = document.get("root_wheel_digest")
        inventory = document.get("inventory")
        if not isinstance(digest, str) or not isinstance(inventory, list):
            raise ValueError("a runtime pin is malformed")
        items: list[tuple[str, str]] = []
        for item in cast(list[object], inventory):
            values = cast(list[object], item)
            if len(values) != 2 or any(not isinstance(value, str) for value in values):
                raise ValueError("runtime inventory entries must be name/version pairs")
            items.append((cast(str, values[0]), cast(str, values[1])))
        return cls(digest, tuple(items))


def _record_document(record: RevisionRecord) -> dict[str, object]:
    return {
        "revision": record.revision,
        "wheel": record.wheel.to_dict(),
        "ontology": record.ontology.to_dict(),
        "wheel_digest": record.wheel_digest,
        "ontology_digest": record.ontology_digest,
        "compatibility": {
            "mapping": record.compatibility.mapping,
            "schema": record.compatibility.schema,
            "codec": record.compatibility.codec,
        },
        "logic": [
            {
                "name": item.name,
                "version": item.version,
                "role": item.role,
                "digest": item.digest,
            }
            for item in record.logic
        ],
    }


def _record_from_document(value: object) -> RevisionRecord:
    if not isinstance(value, dict):
        raise ValueError("a revision record must be a document")
    document = cast(dict[str, object], value)
    revision = document.get("revision")
    wheel = document.get("wheel")
    ontology = document.get("ontology")
    wheel_digest = document.get("wheel_digest")
    ontology_digest = document.get("ontology_digest")
    compatibility = document.get("compatibility")
    logic = document.get("logic")
    if (
        not isinstance(revision, str)
        or not isinstance(wheel, dict)
        or not isinstance(ontology, dict)
        or not isinstance(wheel_digest, str)
        or not isinstance(ontology_digest, str)
        or not isinstance(compatibility, dict)
        or not isinstance(logic, list)
    ):
        raise ValueError("a revision record is malformed")
    axes = cast(dict[str, object], compatibility)
    mapping = axes.get("mapping")
    schema = axes.get("schema")
    codec = axes.get("codec")
    if not all(isinstance(item, str) for item in (mapping, schema, codec)):
        raise ValueError("a revision record compatibility is malformed")
    components: list[LogicComponent] = []
    for item in cast(list[object], logic):
        if not isinstance(item, dict):
            raise ValueError("a logic component must be a document")
        component = cast(dict[str, object], item)
        name = component.get("name")
        version = component.get("version")
        role = component.get("role")
        digest = component.get("digest")
        if not all(isinstance(value, str) for value in (name, version, role, digest)):
            raise ValueError("a logic component is malformed")
        components.append(
            LogicComponent(
                cast(str, name),
                cast(str, version),
                cast(str, role),
                cast(str, digest),
            )
        )
    wheel_ref = cast(dict[str, object], wheel)
    ontology_ref = cast(dict[str, object], ontology)
    return RevisionRecord(
        revision,
        ArtifactRef(
            cast(str, wheel_ref["kind"]),
            cast(str, wheel_ref["name"]),
            cast(str, wheel_ref["version"]),
        ),
        ArtifactRef(
            cast(str, ontology_ref["kind"]),
            cast(str, ontology_ref["name"]),
            cast(str, ontology_ref["version"]),
        ),
        wheel_digest,
        ontology_digest,
        Compatibility(cast(str, mapping), cast(str, schema), cast(str, codec)),
        tuple(components),
    )


@dataclass(frozen=True, slots=True)
class ExecutionBindingTrust:
    """Separately provisioned expectations for one exact revision's execution."""

    revision: str
    record: RevisionRecord
    operation: DefinitionKey
    graph: GraphPin
    binding: BindingPin
    provider: ProviderPin
    runtime: RuntimePin

    def __post_init__(self) -> None:
        if self.revision != self.record.revision:
            raise ValueError("the trust revision disagrees with its record.")
        if self.operation != self.binding.action:
            raise ValueError("the trusted operation disagrees with the binding action.")
        if self.binding.session is None:
            raise ValueError("a trusted execution binding needs a physical session.")
        if (
            self.binding.session.provider != self.provider.name
            or self.binding.session.session != self.provider.session
        ):
            raise ValueError("the binding session disagrees with the trusted provider.")

    def to_document(self) -> dict[str, object]:
        return {
            "format": TRUST_FORMAT,
            "revision": self.revision,
            "record": _record_document(self.record),
            "operation": definition_key_document(self.operation),
            "graph": self.graph.to_document(),
            "binding": self.binding.to_document(),
            "provider": self.provider.to_document(),
            "runtime": self.runtime.to_document(),
        }

    @classmethod
    def from_document(cls, value: object) -> ExecutionBindingTrust:
        if not isinstance(value, dict):
            raise ValueError("an execution binding trust record must be a document")
        document = cast(dict[str, object], value)
        if document.get("format") != TRUST_FORMAT:
            raise ValueError("unsupported execution binding trust format")
        revision = document.get("revision")
        if not isinstance(revision, str):
            raise ValueError("an execution binding trust record needs a revision")
        return cls(
            revision,
            _record_from_document(document.get("record")),
            _definition_key_from_document(document.get("operation")),
            GraphPin.from_document(document.get("graph")),
            BindingPin.from_document(document.get("binding")),
            ProviderPin.from_document(document.get("provider")),
            RuntimePin.from_document(document.get("runtime")),
        )


@dataclass(frozen=True, slots=True)
class ExecutionBindingReceipt:
    """Separate axes of one verified execution binding."""

    revision: str
    logical_operation: DefinitionKey
    graph_digest: str
    wheel_digest: str
    ontology_digest: str
    closure: tuple[LogicComponent, ...]
    binding_action: DefinitionKey
    provider: str
    session: str
    mapping: str
    schema: str
    codec: str
    database_identity: str
    ddl_digest: str
    inventory: tuple[tuple[str, str], ...]
    row_revisions: tuple[tuple[str, str, str, int], ...] = ()

    def operator_receipt(self) -> dict[str, object]:
        """Return a path-redacted receipt suitable for lab evidence."""
        return {
            "revision": self.revision,
            "logical_operation": definition_key_document(self.logical_operation),
            "graph_digest": self.graph_digest,
            "artifact": {
                "wheel_digest": self.wheel_digest,
                "ontology_digest": self.ontology_digest,
                "closure": [
                    {
                        "name": item.name,
                        "version": item.version,
                        "role": item.role,
                        "digest": item.digest,
                    }
                    for item in self.closure
                ],
            },
            "binding": {
                "action": definition_key_document(self.binding_action),
                "provider": self.provider,
                "session": self.session,
                "mapping": self.mapping,
                "schema": self.schema,
                "codec": self.codec,
                "database_identity": self.database_identity,
                "ddl_digest": self.ddl_digest,
            },
            "runtime": {
                "inventory": [list(item) for item in self.inventory],
            },
            "row_revisions": [list(item) for item in self.row_revisions],
        }


__all__: Final = [
    "BindingPin",
    "ExecutionBindingReceipt",
    "ExecutionBindingRefused",
    "ExecutionBindingTrust",
    "GraphPin",
    "ProviderPin",
    "RuntimePin",
    "SessionBindingPin",
    "SourcePin",
    "TRUST_FORMAT",
]
