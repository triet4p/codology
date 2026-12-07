"""Trusted input contract for one installed approval candidate.

A host config joins two independently pinned records: the exact operation
source (manifest, artifact and dependency bytes) and the candidate wheel set.
Both are rehashed from local files before any host, admission or installation
exists, so a missing or wrong hash or application file is refused at the input
boundary rather than rescued by a default.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal, cast

from codology.artifacts.build import (
    PROVENANCE_FORMAT,
    WHEEL,
    ArtifactBuildError,
    ArtifactProvenance,
    PinnedComponent,
    archive_files,
    digest_path,
    verify_artifact,
)
from codology.artifacts.candidate import (
    DEPENDENCY,
    PACKAGE,
    CandidatePins,
    WheelPin,
)
from codology.artifacts.channel import ArtifactRef
from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    OperationPinRefused,
    TrustedOperationPin,
    VerifiedOperationPin,
    resolve_operation_pin,
)

FORMAT = "codology.approval-candidate-inputs/1"
CONFIG_NAME = "approval-candidate-host.json"
PIN_REFERENCE = "approval-action-pin"

_EXTRAS = ("host",)
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_OPERATION_KIND: Literal["Action"] = "Action"
_OPERATION_IDENTITY = "procurement.approve_purchase_order"
_OPERATION_VERSION = "1"
_ROOT_NAME = "codology"
_ROOT_VERSION = "0.1.0"
_ROOT_REVISION = "approval-candidate-revision"
_DEP_NAME = "approval-fixture-dep"
_DEP_VERSION = "1.2.3"
_ARTIFACT_FILE = "approve.py"
_DEPENDENCIES = (
    ("finance.budget", "1", "budget.py"),
    ("procurement.order", "1", "order.py"),
)
_GRAPH_FILES = (
    ("approve.py", "class ApprovePurchaseOrder:\n    approval = 'finance_director'\n"),
    ("budget.py", "class Budget:\n    pass\n"),
    ("lab.py", "GRAPH_VERSION = '1'\n"),
    ("order.py", "class PurchaseOrder:\n    pass\n"),
)


class ApprovalCandidateInputError(ValueError):
    """A host input record is missing, inconsistent or disagrees with real bytes."""

    def __init__(self, reason: str) -> None:
        super().__init__("approval candidate input refused: " + reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ApprovalCandidateInputs:
    """The validated join of an operation source pin and one candidate wheel set."""

    root: Path
    operation: OperationIdentity
    pin_reference: str
    verified_pin: VerifiedOperationPin
    candidate: CandidatePins
    wheelhouse: Path
    roots: tuple[str, ...]
    extras: tuple[str, ...]
    graph_files: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class _Catalog:
    reference: str
    pin: TrustedOperationPin

    def find(self, pin_reference: str) -> TrustedOperationPin | None:
        return self.pin if pin_reference == self.reference else None


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _document(root: Path, name: str) -> Mapping[str, object]:
    path = root / name
    if not path.is_file():
        raise ApprovalCandidateInputError("missing_input_document")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApprovalCandidateInputError("invalid_input_document") from exc
    if not isinstance(value, dict):
        raise ApprovalCandidateInputError("invalid_input_document")
    return cast(Mapping[str, object], value)


def _relative(value: object, reason: str) -> PurePosixPath:
    if not isinstance(value, str) or not value:
        raise ApprovalCandidateInputError(reason)
    relative = PurePosixPath(value)
    if relative.is_absolute() or ".." in relative.parts or "." in relative.parts:
        raise ApprovalCandidateInputError(reason)
    return relative


def _pinned_file(root: Path, record: object, label: str) -> tuple[str, bytes, str]:
    if not isinstance(record, Mapping):
        raise ApprovalCandidateInputError(f"missing_{label}_pin")
    fields = cast(Mapping[str, object], record)
    expected = fields.get("sha256")
    if not isinstance(expected, str) or _DIGEST.fullmatch(expected) is None:
        raise ApprovalCandidateInputError(f"missing_{label}_hash")
    relative = _relative(fields.get("file"), f"missing_{label}_file")
    path = root.joinpath(*relative.parts)
    if not path.is_file():
        raise ApprovalCandidateInputError(f"missing_{label}_file")
    content = path.read_bytes()
    if _digest(content) != expected:
        raise ApprovalCandidateInputError(f"{label}_digest_mismatch")
    return relative.as_posix(), content, expected


def _graph(root: Path, record: Mapping[str, object]) -> tuple[str, tuple[tuple[str, str], ...]]:
    version = record.get("version")
    if not isinstance(version, str) or not version:
        raise ApprovalCandidateInputError("missing_graph_version")
    files = record.get("files")
    if not isinstance(files, Sequence) or isinstance(files, (str, bytes)) or not files:
        raise ApprovalCandidateInputError("missing_app")
    pinned: dict[str, str] = {}
    for item in cast(Sequence[object], files):
        name, _, digest = _pinned_file(root, item, "app")
        if name in pinned:
            raise ApprovalCandidateInputError("duplicate_app_pin")
        pinned[name] = digest
    return version, tuple(sorted(pinned.items()))


def _operation(
    root: Path,
    record: Mapping[str, object],
    graph_files: tuple[tuple[str, str], ...],
    graph_version: str,
) -> tuple[str, OperationIdentity, VerifiedOperationPin]:
    reference = record.get("pin_reference")
    if not isinstance(reference, str) or not reference:
        raise ApprovalCandidateInputError("missing_operation_pin")
    identity_record = record.get("operation")
    if not isinstance(identity_record, Mapping):
        raise ApprovalCandidateInputError("missing_operation_identity")
    identity_fields = cast(Mapping[str, object], identity_record)
    identity = identity_fields.get("identity")
    version = identity_fields.get("version")
    if not isinstance(identity, str) or not identity or not isinstance(version, str) or not version:
        raise ApprovalCandidateInputError("missing_operation_identity")
    if identity_fields.get("kind") != _OPERATION_KIND:
        raise ApprovalCandidateInputError("wrong_operation_kind")
    if version != graph_version:
        raise ApprovalCandidateInputError("graph_operation_mismatch")
    operation = OperationIdentity(identity, version, _OPERATION_KIND)
    _, manifest_bytes, manifest_digest = _pinned_file(
        root, record.get("manifest"), "operation_manifest"
    )
    artifact_name, artifact_bytes, artifact_digest = _pinned_file(
        root, record.get("artifact"), "operation_artifact"
    )
    dependency_records = record.get("dependencies")
    if (
        not isinstance(dependency_records, Sequence)
        or isinstance(dependency_records, (str, bytes))
        or not dependency_records
    ):
        raise ApprovalCandidateInputError("missing_operation_dependency")
    declared: list[DependencyPin] = []
    artifacts: list[tuple[str, str, bytes]] = []
    graph_names = {name for name, _ in graph_files}
    for item in cast(Sequence[object], dependency_records):
        name, content, digest = _pinned_file(root, item, "operation_dependency")
        if not isinstance(item, Mapping):
            raise ApprovalCandidateInputError("missing_operation_identity")
        fields = cast(Mapping[str, object], item)
        dep_identity = fields.get("identity")
        dep_version = fields.get("version")
        if (
            not isinstance(dep_identity, str)
            or not dep_identity
            or not isinstance(dep_version, str)
            or not dep_version
        ):
            raise ApprovalCandidateInputError("missing_operation_identity")
        declared.append(DependencyPin(dep_identity, dep_version, digest))
        artifacts.append((dep_identity, dep_version, content))
        if name not in graph_names:
            raise ApprovalCandidateInputError("operation_source_not_in_graph")
    if artifact_name not in graph_names:
        raise ApprovalCandidateInputError("operation_source_not_in_graph")
    pin = TrustedOperationPin(
        operation=operation,
        manifest_bytes=manifest_bytes,
        manifest_digest=manifest_digest,
        artifact_bytes=artifact_bytes,
        artifact_digest=artifact_digest,
        dependencies=tuple(sorted(declared)),
        dependency_artifacts=tuple(sorted(artifacts)),
    )
    try:
        verified = resolve_operation_pin(reference, operation, _Catalog(reference, pin))
    except OperationPinRefused as exc:
        raise ApprovalCandidateInputError("operation_" + exc.reason) from exc
    if verified is None:
        raise ApprovalCandidateInputError("operation_pin_unverified")
    return reference, operation, verified


def _candidate(
    root: Path, record: Mapping[str, object]
) -> tuple[CandidatePins, Path, tuple[str, ...]]:
    relative = _relative(record.get("wheelhouse"), "missing_wheelhouse")
    wheelhouse = root.joinpath(*relative.parts)
    if not wheelhouse.is_dir():
        raise ApprovalCandidateInputError("missing_wheelhouse")
    roots = record.get("roots")
    valid_roots = (
        isinstance(roots, Sequence)
        and not isinstance(roots, (str, bytes))
        and bool(cast(Sequence[object], roots))
        and all(isinstance(item, str) and item for item in cast(Sequence[object], roots))
    )
    if not valid_roots:
        raise ApprovalCandidateInputError("missing_candidate_roots")
    try:
        pins = CandidatePins(
            ref=ArtifactRef(**cast(dict[str, str], record["ref"])),
            revision=str(record["revision"]),
            provenance=ArtifactProvenance.from_dict(cast(dict[str, object], record["provenance"])),
            wheels=tuple(
                WheelPin(**cast(dict[str, str], item))
                for item in cast(list[object], record["wheels"])
            ),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ApprovalCandidateInputError("invalid_candidate_pin") from exc
    package_pins = [wheel for wheel in pins.wheels if wheel.kind == PACKAGE]
    if len(package_pins) != 1:
        raise ApprovalCandidateInputError("candidate_root_ambiguous")
    for wheel in pins.wheels:
        path = wheelhouse / wheel.filename
        if not path.is_file():
            raise ApprovalCandidateInputError("missing_candidate_wheel")
        if digest_path(path) != wheel.digest:
            raise ApprovalCandidateInputError("candidate_wheel_digest_mismatch")
    try:
        verify_artifact(
            wheelhouse / package_pins[0].filename,
            pins.provenance,
            trusted_digest=pins.provenance.digest,
        )
    except (ArtifactBuildError, ValueError) as exc:
        raise ApprovalCandidateInputError("candidate_provenance_mismatch") from exc
    return pins, wheelhouse, tuple(cast(Sequence[str], roots))


def load(root: Path) -> ApprovalCandidateInputs:
    """Validate the host config and its pinned bytes without starting a host."""
    root = root.resolve()
    if not root.is_dir():
        raise ApprovalCandidateInputError("missing_input_root")
    config = _document(root, CONFIG_NAME)
    if config.get("format") != FORMAT:
        raise ApprovalCandidateInputError("wrong_input_format")
    if any(key in config for key in ("candidates", "variants")):
        raise ApprovalCandidateInputError("multiple_candidates")
    extras = config.get("extras")
    if not isinstance(extras, list) or tuple(cast(list[object], extras)) != _EXTRAS:
        raise ApprovalCandidateInputError("wrong_extras")
    graph_record = config.get("graph")
    if not isinstance(graph_record, Mapping):
        raise ApprovalCandidateInputError("missing_app")
    graph_version, graph_files = _graph(root, cast(Mapping[str, object], graph_record))
    operation_record = config.get("operation_source")
    if not isinstance(operation_record, Mapping):
        raise ApprovalCandidateInputError("missing_operation_pin")
    reference, operation, verified = _operation(
        root, cast(Mapping[str, object], operation_record), graph_files, graph_version
    )
    candidate_record = config.get("candidate")
    if not isinstance(candidate_record, Mapping):
        raise ApprovalCandidateInputError("invalid_candidate_pin")
    pins, wheelhouse, roots = _candidate(root, cast(Mapping[str, object], candidate_record))
    return ApprovalCandidateInputs(
        root=root,
        operation=operation,
        pin_reference=reference,
        verified_pin=verified,
        candidate=pins,
        wheelhouse=wheelhouse,
        roots=roots,
        extras=_EXTRAS,
        graph_files=graph_files,
    )


def _wheel(directory: Path, name: str, version: str, *, requires: Sequence[str] = ()) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    normalized = name.replace("-", "_")
    dist_info = f"{normalized}-{version}.dist-info"
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n" + "".join(
        f"Requires-Dist: {item}\n" for item in requires
    )
    entries = {
        f"{dist_info}/METADATA": metadata.encode(),
        f"{dist_info}/WHEEL": (
            b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        ),
        f"{normalized}/__init__.py": f"__version__ = {version!r}\n".encode(),
    }
    record = io.StringIO(newline="")
    writer = csv.writer(record, lineterminator="\n")
    writer.writerows((filename, "", "") for filename in entries)
    writer.writerow((f"{dist_info}/RECORD", "", ""))
    entries[f"{dist_info}/RECORD"] = record.getvalue().encode()
    path = directory / f"{normalized}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        for filename, data in entries.items():
            archive.writestr(filename, data)
    return path


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def provision(root: Path) -> Path:
    """Write a small, offline input fixture and return its host config path."""
    if root.exists():
        raise ValueError("the input root must be new")
    root.mkdir(parents=True)
    wheelhouse = root / "wheelhouse"
    root_wheel = _wheel(
        wheelhouse, _ROOT_NAME, _ROOT_VERSION, requires=(f"{_DEP_NAME}=={_DEP_VERSION}",)
    )
    dependency = _wheel(wheelhouse, _DEP_NAME, _DEP_VERSION)
    (root / "uv.lock").write_text(
        'version = 1\nrequires-python = ">=3.13"\n\n'
        f'[[package]]\nname = "{_DEP_NAME}"\nversion = "{_DEP_VERSION}"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        f'wheels = [{{ url = "https://example.invalid/{dependency.name}", '
        f'hash = "{digest_path(dependency)}" }}]\n',
        encoding="utf-8",
    )
    provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=WHEEL,
        name=_ROOT_NAME,
        version=_ROOT_VERSION,
        digest=digest_path(root_wheel),
        revision=_ROOT_REVISION,
        files=archive_files(root_wheel, WHEEL),
        closure=(PinnedComponent(_DEP_NAME, _DEP_VERSION, DEPENDENCY, digest_path(dependency)),),
    )
    graph = root / "graph"
    graph.mkdir()
    for name, source in _GRAPH_FILES:
        (graph / name).write_text(source, encoding="utf-8")
    operation = OperationIdentity(_OPERATION_IDENTITY, _OPERATION_VERSION, _OPERATION_KIND)
    dependencies = tuple(
        DependencyPin(identity, version, _digest((graph / name).read_bytes()))
        for identity, version, name in sorted(_DEPENDENCIES)
    )
    manifest = json.dumps(
        {
            "format": "codology.operation-pin/1",
            "operation": {
                "identity": operation.identity,
                "version": operation.version,
                "kind": operation.kind,
            },
            "artifact_digest": _digest((graph / _ARTIFACT_FILE).read_bytes()),
            "dependencies": [
                {"identity": item.identity, "version": item.version, "digest": item.digest}
                for item in dependencies
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    (root / "operation-manifest.json").write_bytes(manifest)
    config = {
        "format": FORMAT,
        "extras": list(_EXTRAS),
        "graph": {
            "version": _OPERATION_VERSION,
            "files": [
                {"file": f"graph/{name}", "sha256": _digest((graph / name).read_bytes())}
                for name, _ in sorted(_GRAPH_FILES)
            ],
        },
        "operation_source": {
            "pin_reference": PIN_REFERENCE,
            "operation": {
                "identity": operation.identity,
                "version": operation.version,
                "kind": operation.kind,
            },
            "manifest": {"file": "operation-manifest.json", "sha256": _digest(manifest)},
            "artifact": {
                "file": f"graph/{_ARTIFACT_FILE}",
                "sha256": _digest((graph / _ARTIFACT_FILE).read_bytes()),
            },
            "dependencies": [
                {
                    "identity": identity,
                    "version": version,
                    "file": f"graph/{name}",
                    "sha256": _digest((graph / name).read_bytes()),
                }
                for identity, version, name in sorted(_DEPENDENCIES)
            ],
        },
        "candidate": {
            "ref": {"kind": WHEEL, "name": _ROOT_NAME, "version": _ROOT_VERSION},
            "revision": _ROOT_REVISION,
            "provenance": provenance.to_dict(),
            "wheels": [
                {
                    "name": _ROOT_NAME,
                    "version": _ROOT_VERSION,
                    "kind": PACKAGE,
                    "filename": root_wheel.name,
                    "digest": digest_path(root_wheel),
                },
                {
                    "name": _DEP_NAME,
                    "version": _DEP_VERSION,
                    "kind": DEPENDENCY,
                    "filename": dependency.name,
                    "digest": digest_path(dependency),
                },
            ],
            "wheelhouse": "wheelhouse",
            "roots": [_DEP_NAME],
        },
    }
    config_path = root / CONFIG_NAME
    _write_json(config_path, config)
    return config_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(provision(args.output))


if __name__ == "__main__":
    main()
