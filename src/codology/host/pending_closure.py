"""Host-owned closure bytes retained beside one waiting execution.

A waiting execution names an exact revision, but a revision pin alone does not
prove the candidate and dependency bytes still exist when an operator later
resumes it.  This module retains those exact bytes in a content-addressed store
and builds one immutable, canonical closure record.  The invoking host writes
that record into the ledger payload in the same transaction that exposes
``AWAITING_APPROVAL``: bytes are copied first, then the row commits, so a crash
can leave unreachable bytes but never a serviceable pending execution without
its closure.

The store also rebuilds a fresh candidate environment from the retained bytes
and re-runs the pre-dispatch execution-binding gate on resume.  It adds no
garbage collector, registry, retention window, public protocol or authority
source; expected facts still come from the separately provisioned trust record.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast
from uuid import uuid4

from codology import __file__ as codology_file
from codology.actions.binding import BoundAction
from codology.actions.waiting import AwaitingExecution
from codology.adapters.sqlite.preflight import HostPreflight
from codology.artifacts.build import ArtifactProvenance, digest_path
from codology.artifacts.candidate import (
    PACKAGE,
    AdmittedWheel,
    CandidateAdmission,
)
from codology.artifacts.candidate_install import InstalledCandidate, install_candidate
from codology.artifacts.channel import (
    ONTOLOGY,
    ArtifactRef,
    ArtifactUnavailable,
    PulledArtifact,
)
from codology.artifacts.revision_resolution import (
    Compatibility,
    ResolutionPolicy,
    ResolvedRevision,
    RevisionCatalog,
    decode_pin,
    resolve,
)
from codology.host.exact_binding import verify_execution_binding
from codology.host.execution_binding_records import ExecutionBindingTrust
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey
from codology.model.validation import AuthorValidation

CLOSURE_FORMAT: Final = "codology.pending-closure/1"

_BODY_KEYS: Final = frozenset(
    {
        "format",
        "execution_id",
        "revision",
        "pin",
        "trust",
        "root",
        "ontology",
        "wheels",
        "source_manifest",
    }
)
_DOCUMENT_KEYS: Final = _BODY_KEYS | {"record_digest"}
_WHEEL_KEYS: Final = frozenset({"name", "version", "kind", "filename", "digest"})
_DOCUMENT_KEYS_BY_ARTIFACT: Final = frozenset({"filename", "digest", "provenance"})


class PendingClosureError(ValueError):
    """A pending closure is absent, malformed, changed or not executable here."""


@dataclass(frozen=True, slots=True)
class RetainedWheel:
    """One exact dependency wheel retained for a waiting execution."""

    name: str
    version: str
    kind: str
    filename: str
    digest: str

    def __post_init__(self) -> None:
        for value in (self.name, self.version, self.kind, self.filename):
            if not value or value != value.strip():
                raise PendingClosureError("a retained wheel needs exact text fields.")
        _plain_filename(self.filename)
        if not self.filename.lower().endswith(".whl"):
            raise PendingClosureError("a retained wheel filename must end in .whl.")
        _digest_hex(self.digest)

    def document(self) -> dict[str, str]:
        return {
            "name": self.name,
            "version": self.version,
            "kind": self.kind,
            "filename": self.filename,
            "digest": self.digest,
        }

    @classmethod
    def from_document(cls, value: object) -> RetainedWheel:
        if not isinstance(value, dict):
            raise PendingClosureError("a retained wheel must be a document.")
        document = cast(dict[str, object], value)
        if frozenset(document) != _WHEEL_KEYS:
            raise PendingClosureError("a retained wheel has unexpected or missing fields.")
        name = document["name"]
        version = document["version"]
        kind = document["kind"]
        filename = document["filename"]
        digest = document["digest"]
        if not all(isinstance(item, str) for item in (name, version, kind, filename, digest)):
            raise PendingClosureError("a retained wheel needs string fields.")
        return cls(
            cast(str, name),
            cast(str, version),
            cast(str, kind),
            cast(str, filename),
            cast(str, digest),
        )


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _digest(value: object) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _digest_hex(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.startswith("sha256:")
        or len(value) != len("sha256:") + 64
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise PendingClosureError("a retained artifact needs a SHA-256 digest.")
    return value


def _plain_filename(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or value in (".", "..")
        or "/" in value
        or "\\" in value
    ):
        raise PendingClosureError("an artifact filename must be a plain file name.")
    return value


def _document_field(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PendingClosureError(f"{label} must be a non-empty string.")
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError) as exc:
        raise PendingClosureError(f"{label} is not a JSON document.") from exc
    if not isinstance(parsed, dict):
        raise PendingClosureError(f"{label} must be a JSON object.")
    return value


def _artifact_document(value: object, label: str) -> str:
    text = _document_field(value, label)
    parsed = cast(dict[str, object], json.loads(text))
    if frozenset(parsed) != _DOCUMENT_KEYS_BY_ARTIFACT:
        raise PendingClosureError(f"{label} has unexpected or missing fields.")
    _plain_filename(parsed["filename"])
    if not isinstance(parsed["digest"], str):
        raise PendingClosureError(f"{label} needs a digest.")
    _digest_hex(parsed["digest"])
    if not isinstance(parsed["provenance"], dict):
        raise PendingClosureError(f"{label} needs a provenance document.")
    ArtifactProvenance.from_dict(cast(dict[str, object], parsed["provenance"]))
    return text


@dataclass(frozen=True, slots=True)
class PendingClosureRecord:
    """An immutable execution-to-closure association stored in the ledger row."""

    format: str
    execution_id: str
    revision: str
    pin: str
    trust: str
    root: str
    ontology: str
    wheels: tuple[RetainedWheel, ...]
    source_manifest: str
    record_digest: str

    def body(self) -> dict[str, object]:
        return {
            "format": self.format,
            "execution_id": self.execution_id,
            "revision": self.revision,
            "pin": self.pin,
            "trust": self.trust,
            "root": self.root,
            "ontology": self.ontology,
            "wheels": [item.document() for item in self.wheels],
            "source_manifest": self.source_manifest,
        }

    def document(self) -> dict[str, object]:
        document = self.body()
        document["record_digest"] = self.record_digest
        return document

    def pin_document(self) -> dict[str, object]:
        return cast(dict[str, object], json.loads(self.pin))

    def trust_document(self) -> dict[str, object]:
        return cast(dict[str, object], json.loads(self.trust))

    def root_document(self) -> dict[str, object]:
        return cast(dict[str, object], json.loads(self.root))

    def ontology_document(self) -> dict[str, object]:
        return cast(dict[str, object], json.loads(self.ontology))

    def source_manifest_document(self) -> dict[str, object]:
        return cast(dict[str, object], json.loads(self.source_manifest))

    @classmethod
    def from_document(cls, value: object) -> PendingClosureRecord:
        if not isinstance(value, dict):
            raise PendingClosureError("a pending closure must be a document.")
        document = cast(dict[str, object], value)
        if frozenset(document) != _DOCUMENT_KEYS:
            raise PendingClosureError("a pending closure has unexpected or missing fields.")
        body = {key: document[key] for key in _BODY_KEYS}
        expected = _digest(body)
        if document["record_digest"] != expected:
            raise PendingClosureError("the pending closure digest does not match its content.")
        if document["format"] != CLOSURE_FORMAT:
            raise PendingClosureError("unsupported pending closure format.")
        execution_id = document["execution_id"]
        revision = document["revision"]
        if not isinstance(execution_id, str) or not execution_id.strip():
            raise PendingClosureError("a pending closure needs an execution id.")
        if not isinstance(revision, str) or not revision.strip():
            raise PendingClosureError("a pending closure needs an exact revision.")
        pin = _document_field(document["pin"], "pin")
        trust = _document_field(document["trust"], "trust")
        source_manifest = _document_field(document["source_manifest"], "source_manifest")
        root = _artifact_document(document["root"], "root")
        ontology = _artifact_document(document["ontology"], "ontology")
        wheels_value = document["wheels"]
        if not isinstance(wheels_value, list):
            raise PendingClosureError("a pending closure needs a wheel inventory list.")
        wheels = tuple(
            RetainedWheel.from_document(item) for item in cast(list[object], wheels_value)
        )
        return cls(
            CLOSURE_FORMAT,
            execution_id,
            revision,
            pin,
            trust,
            root,
            ontology,
            wheels,
            source_manifest,
            expected,
        )

    @classmethod
    def build(
        cls,
        *,
        execution_id: str,
        revision: str,
        pin: dict[str, object],
        trust: dict[str, object],
        root: dict[str, object],
        ontology: dict[str, object],
        wheels: Sequence[RetainedWheel],
        source_manifest: dict[str, object],
    ) -> PendingClosureRecord:
        body = {
            "format": CLOSURE_FORMAT,
            "execution_id": execution_id,
            "revision": revision,
            "pin": _canonical(pin),
            "trust": _canonical(trust),
            "root": _canonical(root),
            "ontology": _canonical(ontology),
            "wheels": [item.document() for item in wheels],
            "source_manifest": _canonical(source_manifest),
        }
        return cls(
            CLOSURE_FORMAT,
            execution_id,
            revision,
            cast(str, body["pin"]),
            cast(str, body["trust"]),
            cast(str, body["root"]),
            cast(str, body["ontology"]),
            tuple(wheels),
            cast(str, body["source_manifest"]),
            _digest(body),
        )


class _RetainedSource:
    """Serve the exact root wheel and ontology retained for one closure."""

    def __init__(self, store: PendingClosureStore, record: PendingClosureRecord) -> None:
        self._store = store
        self._record = record
        self._root = record.root_document()
        self._ontology = record.ontology_document()

    def pull(self, ref: ArtifactRef) -> PulledArtifact:
        root = self._record.trust_document()["record"]
        root_ref = ArtifactRef(
            **cast(Mapping[str, str], cast(dict[str, object], root)["wheel"])
        )
        ontology_ref = ArtifactRef(
            **cast(Mapping[str, str], cast(dict[str, object], root)["ontology"])
        )
        if ref == root_ref:
            document = self._root
        elif ref == ontology_ref:
            document = self._ontology
        else:
            raise ArtifactUnavailable("the retained closure does not name this artifact.")
        provenance = ArtifactProvenance.from_dict(document["provenance"])
        digest = cast(str, document["digest"])
        path = self._store.blob_path(digest)
        if digest_path(path) != digest:
            raise ArtifactUnavailable("a retained artifact changed after it was sealed.")
        return PulledArtifact(
            ref, provenance.revision, path, provenance, digest, provenance.closure
        )


class PendingClosureStore:
    """Content-addressed bytes plus the exact record a ledger row carries."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    @property
    def root(self) -> Path:
        return self._root

    def blob_path(self, digest: str) -> Path:
        return self._root / "blobs" / _digest_hex(digest).removeprefix("sha256:")

    def _retain(self, source: Path, digest: str) -> None:
        if not source.is_file():
            raise PendingClosureError("a retained artifact source is absent.")
        if digest_path(source) != digest:
            raise PendingClosureError("a retained artifact source changes its digest.")
        target = self.blob_path(digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            if digest_path(target) != digest:
                raise PendingClosureError("a retained blob changed after it was sealed.")
            return
        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        try:
            shutil.copyfile(source, temporary)
            if digest_path(temporary) != digest:
                raise PendingClosureError("a copied retained artifact changes its digest.")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    def _artifact(
        self, *, filename: str, digest: str, provenance: ArtifactProvenance
    ) -> dict[str, object]:
        return {
            "filename": filename,
            "digest": digest,
            "provenance": provenance.to_dict(),
        }

    def seal(
        self,
        *,
        execution_id: str,
        trust: ExecutionBindingTrust,
        resolved: ResolvedRevision,
        installed: InstalledCandidate,
    ) -> PendingClosureRecord:
        """Retain the exact bytes and build the record for one waiting execution."""
        if not execution_id.strip():
            raise PendingClosureError("a sealing execution needs an execution id.")
        if not isinstance(cast(object, trust), ExecutionBindingTrust):
            raise TypeError("seal() expects an ExecutionBindingTrust.")
        if resolved.pin.revision != trust.revision or resolved.record != trust.record:
            raise PendingClosureError("the resolved revision is not the trusted revision.")
        if resolved.wheel.digest != trust.runtime.root_wheel_digest:
            raise PendingClosureError("the resolved root wheel is not the trusted runtime.")
        if resolved.ontology.digest != trust.record.ontology_digest:
            raise PendingClosureError("the resolved ontology is not the trusted artifact.")
        if installed.admission.ref != trust.record.wheel:
            raise PendingClosureError("the admitted candidate names another root reference.")
        if installed.admission.provenance.digest != trust.runtime.root_wheel_digest:
            raise PendingClosureError("the admitted candidate names another root wheel.")
        if tuple(sorted(installed.inventory)) != tuple(sorted(trust.runtime.inventory)):
            raise PendingClosureError("the installed inventory is not the trusted runtime.")
        root_name = _canonical_name(trust.record.wheel.name)
        admitted = {_canonical_name(item.name): item for item in installed.admission.inventory}
        expected = {
            _canonical_name(name): version for name, version in trust.runtime.inventory
        }
        if set(admitted) != set(expected):
            raise PendingClosureError("the admitted inventory does not cover the trusted runtime.")
        root_wheel = admitted[root_name]
        if (
            root_wheel.kind != PACKAGE
            or root_wheel.digest != trust.runtime.root_wheel_digest
            or root_wheel.version != expected[root_name]
        ):
            raise PendingClosureError("the admitted root wheel is not the trusted runtime.")
        logic = {_canonical_name(item.name): item for item in trust.record.logic}
        retained: list[RetainedWheel] = []
        for name, version in sorted(expected.items()):
            if name == root_name:
                continue
            wheel = admitted[name]
            if wheel.version != version:
                raise PendingClosureError(
                    "an admitted dependency differs from the trusted runtime."
                )
            pinned = logic.get(name)
            if pinned is not None and pinned.digest != wheel.digest:
                raise PendingClosureError(
                    "an admitted dependency differs from the trusted closure."
                )
            self._retain(wheel.path, wheel.digest)
            retained.append(
                RetainedWheel(wheel.name, wheel.version, wheel.kind, wheel.filename, wheel.digest)
            )
        self._retain(resolved.wheel.path, resolved.wheel.digest)
        self._retain(resolved.ontology.path, resolved.ontology.digest)
        return PendingClosureRecord.build(
            execution_id=execution_id,
            revision=trust.revision,
            pin=resolved.pin.document(),
            trust=trust.to_document(),
            root=self._artifact(
                filename=resolved.wheel.path.name,
                digest=resolved.wheel.digest,
                provenance=resolved.wheel.provenance,
            ),
            ontology=self._artifact(
                filename=resolved.ontology.path.name,
                digest=resolved.ontology.digest,
                provenance=resolved.ontology.provenance,
            ),
            wheels=tuple(retained),
            source_manifest=trust.graph.to_document(),
        )

    def bind(
        self,
        *,
        trust: ExecutionBindingTrust,
        resolved: ResolvedRevision,
        installed: InstalledCandidate,
    ) -> PendingClosureBinder:
        """Return the invoke callback that seals one waiting execution."""
        return PendingClosureBinder(self, trust, resolved, installed)

    def load(self, payload: str | None) -> PendingClosureRecord:
        """Read one closure and refuse when any retained byte is absent or changed."""
        if payload is None:
            raise PendingClosureError("the pending execution carries no closure receipt.")
        try:
            parsed: object = json.loads(payload)
        except (TypeError, ValueError) as exc:
            raise PendingClosureError(
                "the pending closure receipt is not a JSON document."
            ) from exc
        record = PendingClosureRecord.from_document(parsed)
        trust = ExecutionBindingTrust.from_document(record.trust_document())
        pin = decode_pin(record.pin)
        if pin is None or pin.revision != record.revision or trust.revision != record.revision:
            raise PendingClosureError("the pending closure pin is not the trusted revision.")
        if pin.document() != record.pin_document():
            raise PendingClosureError("the pending closure pin document changed.")
        if trust.graph.to_document() != record.source_manifest_document():
            raise PendingClosureError("the pending closure source manifest changed.")
        root = record.root_document()
        ontology = record.ontology_document()
        if (
            root["digest"] != trust.runtime.root_wheel_digest
            or root["digest"] != trust.record.wheel_digest
        ):
            raise PendingClosureError("the pending closure root wheel is not the trusted runtime.")
        ontology_provenance = cast(dict[str, object], ontology["provenance"])
        if (
            ontology["digest"] != trust.record.ontology_digest
            or ontology_provenance["kind"] != ONTOLOGY
        ):
            raise PendingClosureError("the pending closure ontology is not the trusted artifact.")
        self._verify_wheels(record, trust)
        for digest in (cast(str, root["digest"]), cast(str, ontology["digest"])):
            path = self.blob_path(digest)
            if not path.is_file() or digest_path(path) != digest:
                raise PendingClosureError("a retained closure artifact is missing or changed.")
        return record

    def _verify_wheels(
        self, record: PendingClosureRecord, trust: ExecutionBindingTrust
    ) -> None:
        root_name = _canonical_name(trust.record.wheel.name)
        expected = {
            _canonical_name(name): version
            for name, version in trust.runtime.inventory
            if _canonical_name(name) != root_name
        }
        retained = {_canonical_name(item.name): item for item in record.wheels}
        if set(retained) != set(expected):
            raise PendingClosureError(
                "the retained dependency inventory is not the trusted runtime."
            )
        logic = {_canonical_name(item.name): item for item in trust.record.logic}
        for name, version in expected.items():
            wheel = retained[name]
            if wheel.version != version:
                raise PendingClosureError(
                    "a retained dependency differs from the trusted runtime."
                )
            pinned = logic.get(name)
            if pinned is not None and pinned.digest != wheel.digest:
                raise PendingClosureError(
                    "a retained dependency differs from the trusted closure."
                )
            path = self.blob_path(wheel.digest)
            if not path.is_file() or digest_path(path) != wheel.digest:
                raise PendingClosureError("a retained dependency is missing or changed.")

    def admission(self, record: PendingClosureRecord) -> CandidateAdmission:
        """Build the admitted candidate view over the retained blobs."""
        trust = ExecutionBindingTrust.from_document(record.trust_document())
        root = record.root_document()
        provenance = ArtifactProvenance.from_dict(root["provenance"])
        inventory: list[AdmittedWheel] = [
            AdmittedWheel(
                trust.record.wheel.name,
                trust.record.wheel.version,
                PACKAGE,
                cast(str, root["filename"]),
                cast(str, root["digest"]),
                self.blob_path(cast(str, root["digest"])),
            )
        ]
        inventory.extend(
            AdmittedWheel(
                item.name,
                item.version,
                item.kind,
                item.filename,
                item.digest,
                self.blob_path(item.digest),
            )
            for item in record.wheels
        )
        return CandidateAdmission(
            trust.record.wheel,
            trust.revision,
            provenance,
            tuple(inventory),
            self._root,
            self._root / "requirements-not-installed.txt",
        )

    def source(self, record: PendingClosureRecord) -> _RetainedSource:
        """Return the artifact source backed only by retained bytes."""
        return _RetainedSource(self, record)

    def installed(self, record: PendingClosureRecord) -> InstalledCandidate:
        """Describe the candidate environment that should be running the resume."""
        return InstalledCandidate(
            admission=self.admission(record),
            environment=Path(sys.prefix).resolve(),
            python=Path(sys.executable).resolve(),
            module_origin=Path(codology_file).resolve(),
            inventory=tuple(
                (cast(str, name), cast(str, version))
                for name, version in cast(
                    list[list[object]],
                    cast(dict[str, object], record.trust_document()["runtime"])["inventory"],
                )
            ),
        )

    def restore(
        self,
        record: PendingClosureRecord,
        *,
        environment: Path,
        working_directory: Path,
    ) -> InstalledCandidate:
        """Install a fresh candidate environment using only retained bytes."""
        target = environment.resolve()
        if target.exists():
            raise PendingClosureError("a restored environment path must not already exist.")
        admission_dir = target.parent / f"{target.name}-admission"
        if admission_dir.exists():
            raise PendingClosureError("a restored admission path must not already exist.")
        admission_dir.mkdir(parents=True)
        wheels_dir = admission_dir / "wheels"
        wheels_dir.mkdir()
        try:
            record_root = record.root_document()
            trust = ExecutionBindingTrust.from_document(record.trust_document())
            provenance = ArtifactProvenance.from_dict(record_root["provenance"])
            root_wheel = AdmittedWheel(
                trust.record.wheel.name,
                trust.record.wheel.version,
                PACKAGE,
                cast(str, record_root["filename"]),
                cast(str, record_root["digest"]),
                wheels_dir / cast(str, record_root["filename"]),
            )
            inventory: list[AdmittedWheel] = [root_wheel]
            for item in record.wheels:
                inventory.append(
                    AdmittedWheel(
                        item.name,
                        item.version,
                        item.kind,
                        item.filename,
                        item.digest,
                        wheels_dir / item.filename,
                    )
                )
            for wheel in inventory:
                blob = self.blob_path(wheel.digest)
                if not blob.is_file() or digest_path(blob) != wheel.digest:
                    raise PendingClosureError("a retained artifact is missing or changed.")
                shutil.copyfile(blob, wheel.path)
                if digest_path(wheel.path) != wheel.digest:
                    raise PendingClosureError("a restored wheel changes its digest.")
            requirements = admission_dir / "requirements.txt"
            requirements.write_text(
                "\n".join(f"{wheel.path} --hash={wheel.digest}" for wheel in inventory) + "\n",
                encoding="utf-8",
            )
            admission = CandidateAdmission(
                trust.record.wheel,
                trust.revision,
                provenance,
                tuple(inventory),
                admission_dir,
                requirements,
            )
            return install_candidate(
                admission,
                environment=target,
                working_directory=working_directory.resolve(),
            )
        except BaseException:
            shutil.rmtree(admission_dir, ignore_errors=True)
            raise


def _canonical_name(name: str) -> str:
    return name.lower().replace("_", "-")


@dataclass(frozen=True, slots=True)
class PendingClosureBinder:
    """Seal one waiting execution against inspected candidate bytes."""

    store: PendingClosureStore
    trust: ExecutionBindingTrust
    resolved: ResolvedRevision
    installed: InstalledCandidate

    def seal(self, awaiting: AwaitingExecution) -> str:
        if awaiting.action != self.trust.operation:
            raise PendingClosureError("the waiting action is not the trusted operation.")
        record = self.store.seal(
            execution_id=awaiting.execution_id,
            trust=self.trust,
            resolved=self.resolved,
            installed=self.installed,
        )
        return _canonical(record.document())


@dataclass(frozen=True, slots=True)
class PendingClosureGate:
    """Recheck a retained closure and the live binding before resume work."""

    store: PendingClosureStore
    validation: AuthorValidation
    host: HostPreflight
    active: Compatibility
    row_revisions: Callable[[object], Sequence[tuple[DefinitionKey, str, int]]] | None = None

    def verify(
        self,
        payload: str | None,
        *,
        execution_id: str,
        linked: LinkedDeclarations,
        bound: BoundAction,
        provider: object,
    ) -> PendingClosureRecord:
        record = self.store.load(payload)
        if record.execution_id != execution_id:
            raise PendingClosureError("the retained closure names another execution.")
        trust = ExecutionBindingTrust.from_document(record.trust_document())
        pin = decode_pin(record.pin)
        if pin is None:
            raise PendingClosureError("the retained closure has no exact pin.")
        catalog = RevisionCatalog((trust.record,), trust.revision)
        resolved = resolve(
            ResolutionPolicy(catalog, self.active, self.store.source(record)), pin
        )
        rows = () if self.row_revisions is None else tuple(self.row_revisions(provider))
        verify_execution_binding(
            trust,
            pin=pin,
            resolved=resolved,
            installed=self.store.installed(record),
            linked=linked,
            bound=bound,
            validation=self.validation,
            host=self.host,
            active=self.active,
            provider=getattr(provider, "binding_provider", provider),
            row_revisions=rows,
        )
        return record


__all__: Final = [
    "CLOSURE_FORMAT",
    "PendingClosureBinder",
    "PendingClosureError",
    "PendingClosureGate",
    "PendingClosureRecord",
    "PendingClosureStore",
    "RetainedWheel",
]
