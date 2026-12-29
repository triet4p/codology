"""Workspace verification and hand-written protection for generated packages.

A generation manifest records the canonical metadata and per-file digests of
one generated package. It separates three observable states: a fresh workspace,
a stale workspace whose IR/tool/options changed, and a workspace whose generated
files were edited locally. Hand-written files are tracked by path and never
claimed by regeneration.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final, cast

from codology.author.generate_api import (
    GenerateDiagnostic,
    GeneratedPackage,
)

MANIFEST_NAME: Final = ".codology-package.json"
MANIFEST_FORMAT: Final = "codology.package-manifest/1"
VERIFY_STATUSES: Final[frozenset[str]] = frozenset(
    {"fresh", "stale", "modified", "missing", "unverified"}
)
_SKIP_DIRS: Final[frozenset[str]] = frozenset(
    {".git", "node_modules", "target", "dist", "__pycache__"}
)


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _comparable_path(path: Path) -> str:
    """Normalize Windows extended-length prefixes before containment comparison."""
    text = os.path.normcase(str(path))
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text


def resolve_within_root(root: Path, relative: str | Path) -> Path | None:
    """Resolve a relative child across symlinks and Windows junctions.

    Returns the resolved path when it stays inside ``root`` (including a junction
    that points back into the same tree), or ``None`` when it escapes. Shared by
    CLI manifest checks and workspace reads/writes.
    """
    resolved_root = root.resolve()
    candidate = (root / relative).resolve()
    root_key = _comparable_path(resolved_root)
    target_key = _comparable_path(candidate)
    separator = os.sep
    if target_key != root_key and not target_key.startswith(root_key.rstrip(separator) + separator):
        return None
    return candidate


class PackageVerifyError(Exception):
    """A manifest or workspace protection failure carrying a structured diagnostic."""

    def __init__(self, diagnostic: GenerateDiagnostic) -> None:
        self.diagnostic = diagnostic
        super().__init__(str(diagnostic))


@dataclass(frozen=True, slots=True)
class PackageManifest:
    """Recorded identity and generated file digests from one generation."""

    format: str
    package_digest: str
    files: Mapping[str, str]
    metadata: Mapping[str, object]

    def to_dict(self) -> dict[str, object]:
        return {
            "format": self.format,
            "package_digest": self.package_digest,
            "files": dict(self.files),
            "metadata": dict(self.metadata),
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.to_dict())

    @classmethod
    def from_bytes(cls, raw: bytes) -> PackageManifest:
        def invalid(reason: str) -> PackageVerifyError:
            return PackageVerifyError(
                GenerateDiagnostic(
                    code="invalid_manifest",
                    message=f"generation manifest is not valid: {reason}",
                    path=MANIFEST_NAME,
                    stage="generation",
                    details={"reason": reason},
                )
            )

        decoded: object = None
        failure: PackageVerifyError | None = None
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            failure = invalid("invalid_json")
        if failure is not None:
            raise failure
        if not isinstance(decoded, dict):
            raise invalid("invalid_document")
        document = cast(dict[str, object], decoded)
        if document.get("format") != MANIFEST_FORMAT:
            raise invalid("unsupported_format")
        digest = document.get("package_digest")
        files = document.get("files")
        metadata = document.get("metadata")
        if (
            not isinstance(digest, str)
            or not isinstance(files, dict)
            or not isinstance(metadata, dict)
        ):
            raise invalid("missing_fields")
        file_map = cast(dict[object, object], files)
        metadata_map = cast(dict[object, object], metadata)
        if not all(
            isinstance(key, str) and isinstance(value, str) for key, value in file_map.items()
        ):
            raise invalid("invalid_file_digests")
        if not all(isinstance(key, str) for key in metadata_map):
            raise invalid("invalid_metadata")
        return cls(
            format=MANIFEST_FORMAT,
            package_digest=digest,
            files=MappingProxyType(
                {cast(str, key): cast(str, value) for key, value in file_map.items()}
            ),
            metadata=MappingProxyType(
                {cast(str, key): value for key, value in metadata_map.items()}
            ),
        )


@dataclass(frozen=True, slots=True)
class PackageVerification:
    """Observable comparison of a workspace against one expected generated package."""

    status: str
    target: str
    expected_digest: str
    recorded_digest: str | None
    stale: bool
    changed_metadata: tuple[str, ...]
    modified_paths: tuple[str, ...]
    missing_paths: tuple[str, ...]
    handwritten_paths: tuple[str, ...]
    file_count: int

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "target": self.target,
            "expected_digest": self.expected_digest,
            "recorded_digest": self.recorded_digest,
            "stale": self.stale,
            "changed_metadata": list(self.changed_metadata),
            "modified_paths": list(self.modified_paths),
            "missing_paths": list(self.missing_paths),
            "handwritten_paths": list(self.handwritten_paths),
            "file_count": self.file_count,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.to_dict())


def build_manifest(package: GeneratedPackage) -> PackageManifest:
    """Build the sidecar record for one in-memory generated package."""
    return PackageManifest(
        format=MANIFEST_FORMAT,
        package_digest=package.digest,
        files=MappingProxyType({path: _sha256(content) for path, content in package.files.items()}),
        metadata=MappingProxyType(package.metadata.to_dict()),
    )


def load_manifest(path: Path) -> PackageManifest:
    """Read one generation manifest, or raise ``PackageVerifyError``."""
    raw = b""
    failure: PackageVerifyError | None = None
    try:
        raw = path.read_bytes()
    except OSError as error:
        failure = PackageVerifyError(
            GenerateDiagnostic(
                code="invalid_manifest",
                message=f"could not read generation manifest: {type(error).__name__}",
                path=MANIFEST_NAME,
                stage="generation",
                details={"reason": "read_failed"},
            )
        )
    if failure is not None:
        raise failure
    return PackageManifest.from_bytes(raw)


def _handwritten_files(
    directory: Path, generated: Mapping[str, bytes], manifest_name: str
) -> tuple[str, ...]:
    """List non-generated files using resolved identities, deduplicated once each.

    Traversal is deterministic depth-first pre-order: entries are examined in
    ascending ``name`` order per directory, files are classified before
    descending into subdirectories, and subdirectories are pushed in reverse so
    ``stack.pop()`` visits them in ascending name order with each branch fully
    explored before its next sibling. A resolved directory identity is marked
    visited only when that directory is actually descended into, so an earlier
    lexical path wins over a later junction to the same target. A file reached
    through an internal junction is generated when its resolved identity
    matches a claimed generated file, and aliases of the same hand-written file
    are reported once at the first lexical path encountered.
    """
    claimed = set(generated) | {manifest_name}
    claimed_identities = {_comparable_path((directory / path).resolve()) for path in claimed}
    found: list[str] = []
    seen_files: set[str] = set()
    visited: set[str] = set()
    stack: list[Path] = [directory]
    while stack:
        current = stack.pop()
        current_identity = _comparable_path(current.resolve())
        if current_identity in visited:
            continue
        visited.add(current_identity)
        try:
            entries = sorted(current.iterdir(), key=lambda item: item.name)
        except OSError:
            continue
        children: list[Path] = []
        for item in entries:
            relative_path = item.relative_to(directory)
            resolved = resolve_within_root(directory, relative_path)
            if resolved is None:
                continue
            identity = _comparable_path(resolved)
            if item.is_dir():
                if (
                    identity in visited
                    or item.is_symlink()
                    or item.name in _SKIP_DIRS
                    or item.name.startswith(".codology-")
                ):
                    continue
                children.append(item)
            elif item.is_file() and not item.is_symlink():
                if identity in claimed_identities or identity in seen_files:
                    continue
                seen_files.add(identity)
                found.append(relative_path.as_posix())
        stack.extend(reversed(children))
    return tuple(sorted(found))


def check_protected_files(
    directory: Path, package: GeneratedPackage, manifest: PackageManifest | None
) -> None:
    """Refuse regeneration of any output path not cleanly tracked as generated.

    With a prior manifest, a pre-existing file at an output path must be tracked
    in that manifest with matching bytes, otherwise regeneration refuses before
    staging. Without a prior manifest the path-based generated file set applies:
    files outside that set are hand-written and stay untouched.
    """
    if manifest is None:
        return
    tracked = manifest.files
    for relative in package.files:
        target = directory / relative
        if not (target.is_symlink() or target.exists()):
            continue
        recorded = tracked.get(relative)
        resolved = resolve_within_root(directory, relative)
        if resolved is None:
            raise PackageVerifyError(
                GenerateDiagnostic(
                    code="generated_file_modified",
                    message="output path resolves outside workspace",
                    path=relative,
                    stage="generation",
                    details={"reason": "output_escape"},
                )
            )
        if target.is_symlink() or not target.is_file():
            raise PackageVerifyError(
                GenerateDiagnostic(
                    code="generated_file_modified",
                    message="output path is not a regular file",
                    path=relative,
                    stage="generation",
                    details={"reason": "not_regular_file"},
                )
            )
        actual = _sha256(target.read_bytes())
        if recorded is None:
            raise PackageVerifyError(
                GenerateDiagnostic(
                    code="generated_file_modified",
                    message="untracked output path exists in workspace",
                    path=relative,
                    stage="generation",
                    details={"reason": "untracked_collision", "actual_sha256": actual},
                )
            )
        if actual != recorded:
            raise PackageVerifyError(
                GenerateDiagnostic(
                    code="generated_file_modified",
                    message="generated file changed since generation",
                    path=relative,
                    stage="generation",
                    details={"expected_sha256": recorded, "actual_sha256": actual},
                )
            )


def verify_package(
    package: GeneratedPackage,
    directory: Path,
    manifest: PackageManifest | None = None,
    *,
    manifest_name: str = MANIFEST_NAME,
) -> PackageVerification:
    """Compare workspace generated files and recorded provenance to one expected package."""
    expected = package.metadata.to_dict()
    recorded = manifest
    if recorded is None:
        default_path = directory / manifest_name
        if default_path.is_file() and not default_path.is_symlink():
            recorded = load_manifest(default_path)

    changed_metadata: tuple[str, ...] = ()
    stale = False
    if recorded is not None:
        previous = recorded.metadata
        changed_metadata = tuple(
            sorted(
                key
                for key in set(expected) | set(previous)
                if expected.get(key) != previous.get(key)
            )
        )
        stale = bool(changed_metadata) or recorded.package_digest != package.digest

    modified: list[str] = []
    missing: list[str] = []
    manifest_drift = False
    for relative, content in package.files.items():
        target = directory / relative
        if target.is_symlink() or not target.exists():
            missing.append(relative)
            continue
        if not target.is_file() or resolve_within_root(directory, relative) is None:
            modified.append(relative)
            continue
        actual_bytes = target.read_bytes()
        actual_hash = _sha256(actual_bytes)
        recorded_hash = None if recorded is None else recorded.files.get(relative)
        # A clean old generation differs from a new expected package because
        # the IR/tool/options changed; that is staleness, not a local edit.
        if actual_bytes != content and recorded_hash != actual_hash:
            modified.append(relative)
        if recorded is not None and recorded_hash != actual_hash:
            manifest_drift = True

    handwritten = _handwritten_files(directory, package.files, manifest_name)
    if missing:
        status = "missing"
    elif modified or manifest_drift:
        status = "modified"
    elif stale:
        status = "stale"
    elif recorded is None:
        status = "unverified"
    else:
        status = "fresh"

    return PackageVerification(
        status=status,
        target=package.target,
        expected_digest=package.digest,
        recorded_digest=None if recorded is None else recorded.package_digest,
        stale=stale,
        changed_metadata=changed_metadata,
        modified_paths=tuple(sorted(modified)),
        missing_paths=tuple(sorted(missing)),
        handwritten_paths=handwritten,
        file_count=len(package.files),
    )


__all__ = [
    "MANIFEST_FORMAT",
    "MANIFEST_NAME",
    "VERIFY_STATUSES",
    "PackageManifest",
    "PackageVerification",
    "PackageVerifyError",
    "build_manifest",
    "check_protected_files",
    "load_manifest",
    "resolve_within_root",
    "verify_package",
]
