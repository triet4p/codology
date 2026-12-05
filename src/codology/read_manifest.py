"""Trusted read-closure manifests over a linked shared-contract graph.

A read closure pins one exact root Composition or Function and every exact
Interface, Composition, concrete member and Function declaration its linked
references reach. It uses a separate strict format, ``codology.manifest/2``, so
the ``codology.manifest/1`` Action manifest keeps its roles and meaning
unchanged.

Every entry carries the SHA-256 of the source module that defines the
declaration. Resolution recomputes those digests from the bytes the host
actually loaded and re-derives the roles and root contract from the linked
graph, so a caller cannot prove a closure with identity strings or a copied
digest alone. Nothing here grants row authority: per-member grants, query
policy and provider capability stay host-owned decisions made after the
closure is verified. Anonymous Value/ObjectType targets have no durable
revision identity and are covered only by the digest of the revision that
declares them, exactly as in the ``/1`` manifest.
"""

# pyright: reportPrivateUsage=false
from __future__ import annotations

import hashlib
import json
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal, Protocol, cast

from codology.linking import LinkedDeclarations, LinkedDefinition
from codology.manifest import (
    ARTIFACT_DIGEST_PREFIX,
    ArtifactRevision,
    ClosureMismatch,
    DigestMismatch,
    InvalidManifest,
    KindMismatch,
    ManifestError,
    MissingArtifact,
    UnsupportedArtifact,
    _artifact_digest,
    _closure_detail,
    _decode_revision,
    _loaded,
    _revision,
    _revision_document,
    _revision_sets,
)
from codology.snapshot import DefinitionKey, definition_kind

READ_MANIFEST_FORMAT: Final = "codology.manifest/2"

_ROOT_ROLE: Final = "root"
_INTERFACES: Final = "interfaces"
_COMPOSITIONS: Final = "compositions"
_MEMBERS: Final = "members"
_FUNCTIONS: Final = "functions"
_ONTOLOGY: Final = "ontology"
_GROUPS: Final = (_INTERFACES, _COMPOSITIONS, _MEMBERS, _FUNCTIONS, _ONTOLOGY)

_ALLOWED_KINDS: Final = {
    _INTERFACES: frozenset({"Interface"}),
    _COMPOSITIONS: frozenset({"Composition"}),
    _MEMBERS: frozenset({"ObjectType"}),
    _FUNCTIONS: frozenset({"Function"}),
    _ONTOLOGY: frozenset({"ObjectType", "Value"}),
}
_ROOT_KINDS: Final = frozenset({"Composition", "Function"})
_READ_KINDS: Final = frozenset({"Composition", "Function", "Interface", "ObjectType", "Value"})

_MANIFEST_KEYS: Final = frozenset(
    {
        "format",
        "root",
        "contract",
        "interfaces",
        "compositions",
        "members",
        "functions",
        "ontology",
    }
)
_KEY_KEYS: Final = frozenset({"identity", "version"})
_REFERENCE_LIMIT: Final = 1024

ReadRefusalReason = Literal["missing_pin", "invalid_pin", "wrong_root"]


class ReadClosureRefused(ManifestError):
    """A host-catalog read closure cannot be bound to the requested root."""

    def __init__(self, reason: ReadRefusalReason) -> None:
        super().__init__("read closure pin refused")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class PinnedReadManifest:
    """The exact read closure one operation pins, grouped by role."""

    root: ArtifactRevision
    contract: DefinitionKey
    interfaces: tuple[ArtifactRevision, ...] = ()
    compositions: tuple[ArtifactRevision, ...] = ()
    members: tuple[ArtifactRevision, ...] = ()
    functions: tuple[ArtifactRevision, ...] = ()
    ontology: tuple[ArtifactRevision, ...] = ()
    manifest_format: str = READ_MANIFEST_FORMAT

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.root), ArtifactRevision):
            raise TypeError("PinnedReadManifest.root must be an ArtifactRevision.")
        if not isinstance(cast(object, self.contract), DefinitionKey):
            raise TypeError("PinnedReadManifest.contract must be a DefinitionKey.")
        if self.manifest_format != READ_MANIFEST_FORMAT:
            raise InvalidManifest(
                f"manifest format {self.manifest_format!r} is not {READ_MANIFEST_FORMAT!r}."
            )
        if self.root.kind not in _ROOT_KINDS:
            raise InvalidManifest(
                f"a read closure root must be a Composition or Function, not a {self.root.kind}."
            )
        contract_identity = cast(object, self.contract.identity)
        contract_version = cast(object, self.contract.version)
        if not isinstance(contract_identity, str) or not isinstance(contract_version, str):
            raise InvalidManifest("a read closure contract must name an exact identity/version.")
        if not self.contract.identity.strip() or not self.contract.version.strip():
            raise InvalidManifest("a read closure contract must name an exact identity/version.")

        seen = {self.root.key}
        for group in _GROUPS:
            raw: object = getattr(self, group)
            if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
                raise TypeError(f"PinnedReadManifest.{group} must be a sequence of revisions.")
            entries = tuple(cast(Sequence[ArtifactRevision], raw))
            for entry in entries:
                if not isinstance(cast(object, entry), ArtifactRevision):
                    raise TypeError(
                        f"PinnedReadManifest.{group} may only hold ArtifactRevision values."
                    )
                allowed = _ALLOWED_KINDS[group]
                if entry.kind not in allowed:
                    raise InvalidManifest(
                        f"revision {entry.identity!r} at version {entry.version!r} is a "
                        f"{entry.kind}, which cannot be pinned as {group!r}; "
                        f"expected {sorted(allowed)}."
                    )
                if entry.key in seen:
                    raise InvalidManifest(
                        f"revision {entry.identity!r} at version {entry.version!r} "
                        "is pinned more than once."
                    )
                seen.add(entry.key)
            object.__setattr__(self, group, tuple(sorted(entries)))

        if not self.members:
            raise InvalidManifest("a read closure must pin at least one concrete member.")
        if self.contract not in {entry.key for entry in self.interfaces}:
            raise InvalidManifest(
                "the read closure contract must be one of the pinned interface revisions."
            )
        if self.root.kind == "Function" and not self.compositions:
            raise InvalidManifest(
                "a Function read closure must pin its declared composition dependency."
            )

    @property
    def entries(self) -> tuple[ArtifactRevision, ...]:
        """Every pinned revision, root first."""
        return (
            self.root,
            *self.interfaces,
            *self.compositions,
            *self.members,
            *self.functions,
            *self.ontology,
        )

    def find(self, identity: str, version: str) -> ArtifactRevision | None:
        """Return the pinned revision for exactly ``identity`` at ``version``, if any."""
        for entry in self.entries:
            if entry.identity == identity and entry.version == version:
                return entry
        return None


@dataclass(frozen=True, slots=True)
class ResolvedReadClosure:
    """A verified read manifest and the linked definitions it resolved to."""

    manifest: PinnedReadManifest
    definitions: Mapping[DefinitionKey, LinkedDefinition]
    source: LinkedDeclarations

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.manifest), PinnedReadManifest):
            raise TypeError("ResolvedReadClosure.manifest must be a PinnedReadManifest.")
        if not isinstance(cast(object, self.source), LinkedDeclarations):
            raise TypeError(
                "ResolvedReadClosure.source must be the LinkedDeclarations it came from."
            )
        definitions = dict(self.definitions)
        expected = {entry.key for entry in self.manifest.entries}
        if set(definitions) != expected:
            raise InvalidManifest(
                "a resolved read closure must map exactly the revisions the manifest pins."
            )
        if self.manifest.contract not in definitions:
            raise InvalidManifest(
                "a resolved read closure must contain the pinned contract interface."
            )
        object.__setattr__(self, "definitions", MappingProxyType(definitions))

    @property
    def root(self) -> LinkedDefinition:
        """The pinned root Composition or Function as linked on this host."""
        return self.lookup(self.manifest.root.key)

    @property
    def interface(self) -> LinkedDefinition:
        """The exact Interface the root Composition or Function contract pins."""
        return self.lookup(self.manifest.contract)

    @property
    def members(self) -> tuple[LinkedDefinition, ...]:
        """The pinned concrete member definitions in exact key order."""
        return tuple(self.lookup(entry.key) for entry in self.manifest.members)

    def lookup(self, key: DefinitionKey) -> LinkedDefinition:
        """Return the linked definition resolved for exactly ``key``."""
        if not isinstance(cast(object, key), DefinitionKey):
            raise TypeError("ResolvedReadClosure.lookup() expects an exact DefinitionKey.")
        try:
            return self.definitions[key]
        except KeyError as exc:
            raise MissingArtifact(
                f"the resolved read closure has no revision {key.identity!r} "
                f"at version {key.version!r}.",
                identity=key.identity,
                version=key.version,
            ) from exc


class ReadClosureCatalog(Protocol):
    """Host-owned lookup of independently trusted read-closure manifests."""

    def find(self, reference: str) -> PinnedReadManifest | None: ...


def pin_read_manifest(linked: LinkedDeclarations, root: DefinitionKey) -> PinnedReadManifest:
    """Pin the full linked read closure reachable from one exact root."""
    if not isinstance(cast(object, linked), LinkedDeclarations):
        raise TypeError("pin_read_manifest() expects the LinkedDeclarations produced by link().")
    if not isinstance(cast(object, root), DefinitionKey):
        raise TypeError("pin_read_manifest() expects a version-explicit DefinitionKey.")

    item = _loaded(linked, root)
    root_kind = definition_kind(item.definition.declaration)
    if root_kind not in _ROOT_KINDS:
        raise UnsupportedArtifact(
            f"the read closure root {root.identity!r} at version {root.version!r} is a "
            f"{root_kind}; expected Composition or Function."
        )

    roles, contract = _read_shape(linked, root)
    grouped: dict[str, list[ArtifactRevision]] = {group: [] for group in _GROUPS}
    root_revision: ArtifactRevision | None = None
    for key, role in roles.items():
        revision = _revision(_loaded(linked, key))
        if role == _ROOT_ROLE:
            root_revision = revision
            continue
        grouped[role].append(revision)
    if root_revision is None:
        raise InvalidManifest("the pinned read closure root is missing from its own closure.")
    return PinnedReadManifest(
        root=root_revision,
        contract=contract,
        interfaces=tuple(grouped[_INTERFACES]),
        compositions=tuple(grouped[_COMPOSITIONS]),
        members=tuple(grouped[_MEMBERS]),
        functions=tuple(grouped[_FUNCTIONS]),
        ontology=tuple(grouped[_ONTOLOGY]),
    )


def encode_read_manifest(manifest: PinnedReadManifest) -> str:
    """Encode a read manifest as canonical JSON so it can be stored and compared."""
    if not isinstance(cast(object, manifest), PinnedReadManifest):
        raise TypeError("encode_read_manifest() expects a PinnedReadManifest.")
    document = {
        "format": manifest.manifest_format,
        "root": _revision_document(manifest.root),
        "contract": _key_document(manifest.contract),
        "interfaces": [_revision_document(entry) for entry in manifest.interfaces],
        "compositions": [_revision_document(entry) for entry in manifest.compositions],
        "members": [_revision_document(entry) for entry in manifest.members],
        "functions": [_revision_document(entry) for entry in manifest.functions],
        "ontology": [_revision_document(entry) for entry in manifest.ontology],
    }
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def decode_read_manifest(payload: str) -> PinnedReadManifest:
    """Decode strict read-manifest JSON, rejecting malformed, repeated or unknown fields."""
    if not isinstance(cast(object, payload), str):
        raise TypeError(
            "decode_read_manifest() expects the JSON text produced by encode_read_manifest()."
        )
    try:
        decoded: object = json.loads(payload, object_pairs_hook=_strict_object)
    except InvalidManifest:
        raise
    except (TypeError, ValueError) as exc:
        raise InvalidManifest("the read manifest is not valid JSON.") from exc
    if not isinstance(decoded, dict):
        raise InvalidManifest("the read manifest must be a JSON object.")
    document = cast(Mapping[object, object], decoded)
    if cast(frozenset[str], frozenset(document)) != _MANIFEST_KEYS:
        raise InvalidManifest(
            f"the read manifest must have exactly the fields {sorted(_MANIFEST_KEYS)}."
        )
    encoded_format = document["format"]
    if not isinstance(encoded_format, str):
        raise InvalidManifest("the read manifest format must be a string.")
    root = _decode_revision(document["root"])
    contract = _decode_key(document["contract"])
    groups: dict[str, tuple[ArtifactRevision, ...]] = {}
    for group in _GROUPS:
        raw = document[group]
        if not isinstance(raw, list):
            raise InvalidManifest(f"read manifest field {group!r} must be a list.")
        groups[group] = tuple(_decode_revision(item) for item in cast(list[object], raw))
    return PinnedReadManifest(
        root=root,
        contract=contract,
        interfaces=groups[_INTERFACES],
        compositions=groups[_COMPOSITIONS],
        members=groups[_MEMBERS],
        functions=groups[_FUNCTIONS],
        ontology=groups[_ONTOLOGY],
        manifest_format=encoded_format,
    )


def read_manifest_digest(manifest: PinnedReadManifest) -> str:
    """Identify a read manifest by its canonical bytes, not by a name or version."""
    encoded = encode_read_manifest(manifest)
    return ARTIFACT_DIGEST_PREFIX + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def resolve_read_manifest(
    manifest: PinnedReadManifest,
    deployments: LinkedDeclarations | Sequence[LinkedDeclarations],
) -> ResolvedReadClosure:
    """Resolve a read manifest against host-held linked deployments, or fail closed.

    Each deployment is one immutable linked graph and may hold only one version
    per identity, so old and new pins are kept in separate deployments. A
    deployment qualifies only when every pinned revision is loaded at its exact
    version, the linked read closure and root contract are exactly the pinned
    ones, and every artifact's actual digest and kind match. No default version
    is consulted.
    """
    if not isinstance(cast(object, manifest), PinnedReadManifest):
        raise TypeError("resolve_read_manifest() expects a PinnedReadManifest.")
    sets = _revision_sets(deployments)
    candidates = tuple(linked for linked in sets if _holds_root(linked, manifest.root))
    if not candidates:
        raise MissingArtifact(
            f"no deployment loaded the pinned read root {manifest.root.identity!r} at "
            f"version {manifest.root.version!r}; the pinned closure is missing.",
            identity=manifest.root.identity,
            version=manifest.root.version,
        )

    failures: list[ManifestError] = []
    for linked in candidates:
        try:
            return _verify_read_set(linked, manifest)
        except ManifestError as exc:
            failures.append(exc)
            continue
    raise failures[0]


def resolve_read_closure(
    reference: str,
    expected_root: DefinitionKey,
    catalog: ReadClosureCatalog,
    deployments: LinkedDeclarations | Sequence[LinkedDeclarations],
) -> ResolvedReadClosure:
    """Bind a host-catalog raise record to one exact root and resolve its closure.

    ``expected_root`` comes from host-resolved definition state, while the
    manifest itself comes only from the trusted catalog. A caller-supplied
    identity string is never accepted as closure proof.
    """
    if not isinstance(cast(object, expected_root), DefinitionKey):
        raise TypeError("resolve_read_closure() expects an exact DefinitionKey.")
    if (
        not isinstance(cast(object, reference), str)
        or not reference
        or reference.strip() != reference
        or len(reference) > _REFERENCE_LIMIT
    ):
        raise ReadClosureRefused("invalid_pin")
    manifest = catalog.find(reference)
    if manifest is None:
        raise ReadClosureRefused("missing_pin")
    if not isinstance(cast(object, manifest), PinnedReadManifest):
        raise ReadClosureRefused("invalid_pin")
    if manifest.root.key != expected_root:
        raise ReadClosureRefused("wrong_root")
    return resolve_read_manifest(manifest, deployments)


def _read_shape(
    linked: LinkedDeclarations,
    root: DefinitionKey,
) -> tuple[dict[DefinitionKey, str], DefinitionKey]:
    item = _loaded(linked, root)
    root_kind = definition_kind(item.definition.declaration)
    if root_kind not in _ROOT_KINDS:
        raise UnsupportedArtifact(
            f"the read closure root {root.identity!r} at version {root.version!r} is a "
            f"{root_kind}; expected Composition or Function."
        )

    reachable: dict[DefinitionKey, LinkedDefinition] = {root: item}
    queue: deque[LinkedDefinition] = deque([item])
    while queue:
        current = queue.popleft()
        for reference in current.references:
            target = reference.target
            identity = target.identity
            version = target.version
            if identity is None or version is None:
                continue
            key = DefinitionKey(identity, version)
            if key in reachable:
                continue
            loaded = _loaded(linked, key)
            reachable[key] = loaded
            queue.append(loaded)

    kinds = {
        key: definition_kind(loaded.definition.declaration) for key, loaded in reachable.items()
    }
    for key, kind in kinds.items():
        if kind in _READ_KINDS:
            continue
        raise UnsupportedArtifact(
            f"the read closure reaches {key.identity!r} at version {key.version!r}, "
            f"which is a {kind}; a read closure pins only Composition, Function, "
            "Interface, ObjectType and Value revisions."
        )

    members: set[DefinitionKey] = set()
    for key, kind in kinds.items():
        if kind != "Composition":
            continue
        edges = [edge for edge in reachable[key].references if edge.field == "member"]
        if not edges:
            raise InvalidManifest(
                f"the composition {key.identity!r} at version {key.version!r} has no "
                "declared member closure."
            )
        for edge in edges:
            member_key = _edge_key(edge.target.identity, edge.target.version, key)
            if kinds.get(member_key) != "ObjectType":
                raise InvalidManifest(
                    f"the composition {key.identity!r} names member "
                    f"{member_key.identity!r} at version {member_key.version!r} as a "
                    f"{kinds.get(member_key)}, not an ObjectType."
                )
            members.add(member_key)

    contract = _contract_key(root_kind, item, reachable, kinds)
    if kinds.get(contract) != "Interface":
        raise InvalidManifest(
            f"the read closure contract {contract.identity!r} at version "
            f"{contract.version!r} is not a pinned Interface."
        )

    roles: dict[DefinitionKey, str] = {root: _ROOT_ROLE}
    for key, kind in kinds.items():
        if key == root:
            continue
        if kind == "Interface":
            roles[key] = _INTERFACES
        elif kind == "Composition":
            roles[key] = _COMPOSITIONS
        elif kind == "Function":
            roles[key] = _FUNCTIONS
        elif key in members:
            roles[key] = _MEMBERS
        else:
            roles[key] = _ONTOLOGY
    return roles, contract


def _contract_key(
    root_kind: str,
    root_item: LinkedDefinition,
    reachable: Mapping[DefinitionKey, LinkedDefinition],
    kinds: Mapping[DefinitionKey, str],
) -> DefinitionKey:
    if root_kind == "Composition":
        contracts = _edge_keys(root_item, "contract")
        if len(contracts) != 1:
            raise InvalidManifest(
                "a Composition read root must pin exactly one contract interface."
            )
        return contracts[0]

    dependencies = _edge_keys(root_item, "dependency")
    if len(dependencies) != 1:
        raise InvalidManifest(
            "a Function read root must pin exactly one declared composition dependency."
        )
    dependency = dependencies[0]
    if kinds.get(dependency) != "Composition":
        raise InvalidManifest(
            f"the Function dependency {dependency.identity!r} at version "
            f"{dependency.version!r} is not a pinned Composition."
        )
    composition = reachable.get(dependency)
    if composition is None:
        raise MissingArtifact(
            f"the Function dependency {dependency.identity!r} at version "
            f"{dependency.version!r} is missing from the linked closure.",
            identity=dependency.identity,
            version=dependency.version,
        )
    contracts = _edge_keys(composition, "contract")
    if len(contracts) != 1:
        raise InvalidManifest("the Function dependency must pin exactly one contract interface.")
    return contracts[0]


def _edge_keys(item: LinkedDefinition, field: str) -> list[DefinitionKey]:
    keys: list[DefinitionKey] = []
    for reference in item.references:
        if reference.field != field:
            continue
        target = reference.target
        if target.identity is None or target.version is None:
            continue
        keys.append(DefinitionKey(target.identity, target.version))
    return keys


def _edge_key(identity: str | None, version: str | None, owner: DefinitionKey) -> DefinitionKey:
    if identity is None or version is None:
        raise UnsupportedArtifact(
            f"the composition {owner.identity!r} at version {owner.version!r} names a "
            "member without a durable identity."
        )
    return DefinitionKey(identity, version)


def _verify_read_set(
    linked: LinkedDeclarations,
    manifest: PinnedReadManifest,
) -> ResolvedReadClosure:
    definitions: dict[DefinitionKey, LinkedDefinition] = {}
    for entry in manifest.entries:
        item = linked.definitions.get(entry.identity)
        if item is None or item.definition.version != entry.version:
            raise MissingArtifact(
                f"the pinned read revision {entry.identity!r} at version "
                f"{entry.version!r} is not loaded in this deployment.",
                identity=entry.identity,
                version=entry.version,
            )
        definitions[entry.key] = item

    for entry in manifest.entries:
        declaration = definitions[entry.key].definition.declaration
        kind = definition_kind(declaration)
        if kind != entry.kind:
            raise KindMismatch(
                f"the read revision {entry.identity!r} at version {entry.version!r} is a "
                f"{kind}, but the manifest pins a {entry.kind}.",
                identity=entry.identity,
                version=entry.version,
            )

    actual_roles, actual_contract = _read_shape(linked, manifest.root.key)
    expected_roles = _manifest_roles(manifest)
    if actual_roles != expected_roles:
        raise ClosureMismatch(_closure_detail(expected_roles, actual_roles))
    if actual_contract != manifest.contract:
        raise ClosureMismatch(
            "the linked read closure pins contract "
            f"{actual_contract.identity}@{actual_contract.version}, but the manifest "
            f"pins {manifest.contract.identity}@{manifest.contract.version}."
        )

    for entry in manifest.entries:
        declaration = definitions[entry.key].definition.declaration
        actual_digest = _artifact_digest(declaration)
        if actual_digest != entry.digest:
            raise DigestMismatch(
                f"the artifact loaded for {entry.identity!r} at version "
                f"{entry.version!r} hashes to {actual_digest}, but the read manifest "
                f"pins {entry.digest}.",
                identity=entry.identity,
                version=entry.version,
                expected=entry.digest,
                actual=actual_digest,
            )
    return ResolvedReadClosure(manifest, definitions, linked)


def _manifest_roles(manifest: PinnedReadManifest) -> dict[DefinitionKey, str]:
    roles = {manifest.root.key: _ROOT_ROLE}
    for group in _GROUPS:
        for entry in cast(Sequence[ArtifactRevision], getattr(manifest, group)):
            roles[entry.key] = group
    return roles


def _holds_root(linked: LinkedDeclarations, root: ArtifactRevision) -> bool:
    item = linked.definitions.get(root.identity)
    return item is not None and item.definition.version == root.version


def _key_document(key: DefinitionKey) -> dict[str, str]:
    return {"identity": key.identity, "version": key.version}


def _decode_key(value: object) -> DefinitionKey:
    if not isinstance(value, dict):
        raise InvalidManifest("the read manifest contract must be a JSON object.")
    document = cast(Mapping[object, object], value)
    if cast(frozenset[str], frozenset(document)) != _KEY_KEYS:
        raise InvalidManifest(
            f"the read manifest contract must have exactly the fields {sorted(_KEY_KEYS)}."
        )
    identity = document["identity"]
    version = document["version"]
    if not isinstance(identity, str) or not isinstance(version, str):
        raise InvalidManifest("the read manifest contract fields must be strings.")
    if not identity.strip() or not version.strip():
        raise InvalidManifest("the read manifest contract must name an exact identity/version.")
    return DefinitionKey(identity, version)


def _strict_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    document: dict[str, object] = {}
    for name, value in pairs:
        if name in document:
            raise InvalidManifest(f"the read manifest repeats field {name!r}.")
        document[name] = value
    return document


__all__ = [
    "PinnedReadManifest",
    "READ_MANIFEST_FORMAT",
    "ReadClosureCatalog",
    "ReadClosureRefused",
    "ReadRefusalReason",
    "ResolvedReadClosure",
    "decode_read_manifest",
    "encode_read_manifest",
    "pin_read_manifest",
    "read_manifest_digest",
    "resolve_read_closure",
    "resolve_read_manifest",
]
