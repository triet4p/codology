"""Provenance-bearing artifact builds from a pinned source revision.

The Python distribution is built as a wheel and a source distribution. The
ontology and its handlers are bundled as a separate, independently versioned
archive. Every artifact is identified by version, byte digest, file list and
dependency closure; provenance is written beside the artifacts but outside
their payload, so a digest carried inside an artifact is never trusted on its
own.

This module builds and checks local candidates only. It does not publish,
sign, install into a shared environment, or claim product support.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

WHEEL: Final = "wheel"
SDIST: Final = "sdist"
ONTOLOGY: Final = "ontology"
ONTOLOGY_FORMAT: Final = "codology.ontology/1"
PROVENANCE_FORMAT: Final = "codology.artifact-provenance/1"

_DIGEST_PATTERN: Final = re.compile(r"sha256:[0-9a-f]{64}")
_VERSION_LINE: Final = re.compile(r"^Version:\s*(\S+)\s*$", re.MULTILINE)
_REQUIRES_PATTERN: Final = re.compile(
    r"^Requires-Dist:\s*([A-Za-z0-9][A-Za-z0-9._-]*)([^\n]*)$", re.MULTILINE
)
_PIN_PATTERN: Final = re.compile(r"==\s*([^\s;]+)")
_FORBIDDEN_PARTS: Final = frozenset(
    {
        ".git",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".pyright",
        ".tmp",
        "tests",
        "test",
        "examples",
        "conformance",
        "experiments",
        "dist",
        "build",
    }
)
_FORBIDDEN_NAMES: Final = frozenset(
    {".env", "id_rsa", "id_ed25519", "credentials.json", "secrets.json", "conftest.py"}
)
_FORBIDDEN_SUFFIXES: Final = (
    ".key",
    ".pem",
    ".p12",
    ".pfx",
    ".env",
    ".local",
    ".pyc",
    ".pyo",
    ".sqlite",
    ".db",
)


class ArtifactBuildError(ValueError):
    """An artifact candidate cannot be built, identified or admitted."""


class MissingSource(ArtifactBuildError):
    """A pinned source tree or one of its declared files is absent."""


class MissingDependency(ArtifactBuildError):
    """A declared dependency has no pinned record or is not in the closure."""


class VersionMismatch(ArtifactBuildError):
    """The artifact version differs from the pinned or trusted version."""


class DigestMismatch(ArtifactBuildError):
    """Recomputed bytes differ from the separately held digest."""


class ForbiddenFile(ArtifactBuildError):
    """An artifact carries a secret, local, dev or test file."""


@dataclass(frozen=True, slots=True)
class ArtifactFile:
    """One file inside an artifact, identified by its byte digest."""

    path: str
    digest: str
    size: int


@dataclass(frozen=True, slots=True)
class PinnedComponent:
    """One exact component in an artifact's dependency closure."""

    name: str
    version: str
    kind: str
    digest: str


@dataclass(frozen=True, slots=True)
class ArtifactProvenance:
    """The external identification record for one built artifact."""

    format: str
    kind: str
    name: str
    version: str
    digest: str
    revision: str
    files: tuple[ArtifactFile, ...]
    closure: tuple[PinnedComponent, ...]

    def to_dict(self) -> dict[str, object]:
        """Return a canonical, JSON-serialisable record."""
        return {
            "format": self.format,
            "kind": self.kind,
            "name": self.name,
            "version": self.version,
            "digest": self.digest,
            "revision": self.revision,
            "files": [
                {"path": item.path, "digest": item.digest, "size": item.size} for item in self.files
            ],
            "closure": [
                {
                    "name": item.name,
                    "version": item.version,
                    "kind": item.kind,
                    "digest": item.digest,
                }
                for item in self.closure
            ],
        }

    @classmethod
    def from_dict(cls, value: object) -> ArtifactProvenance:
        """Read a record, rejecting missing, unknown or malformed fields."""
        data = _record(value, "provenance")
        expected = {
            "format",
            "kind",
            "name",
            "version",
            "digest",
            "revision",
            "files",
            "closure",
        }
        if set(data) != expected:
            raise ArtifactBuildError("provenance fields are missing or unknown")
        if _text(data, "format") != PROVENANCE_FORMAT:
            raise ArtifactBuildError("unsupported provenance format")
        kind = _text(data, "kind")
        if kind not in (WHEEL, SDIST, ONTOLOGY):
            raise ArtifactBuildError("unsupported artifact kind")
        digest = _text(data, "digest")
        if not _DIGEST_PATTERN.fullmatch(digest):
            raise ArtifactBuildError("provenance digest is not a SHA-256 value")
        files = tuple(_read_file(item) for item in _sequence(data["files"], "files"))
        closure = tuple(_read_component(item) for item in _sequence(data["closure"], "closure"))
        if not files:
            raise ArtifactBuildError("provenance has no files")
        record = cls(
            format=PROVENANCE_FORMAT,
            kind=kind,
            name=_text(data, "name"),
            version=_text(data, "version"),
            digest=digest,
            revision=_text(data, "revision"),
            files=files,
            closure=closure,
        )
        _reject_forbidden(item.path for item in record.files)
        _validate_closure(record.closure)
        return record


@dataclass(frozen=True, slots=True)
class PackageBuild:
    """The wheel and sdist produced from one pinned package source."""

    wheel_path: Path
    sdist_path: Path
    wheel: ArtifactProvenance
    sdist: ArtifactProvenance


def _record(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ArtifactBuildError(f"{label} must be a mapping")
    source = cast(dict[object, object], value)
    return {str(key): item for key, item in source.items()}


def _text(data: dict[str, object], key: str) -> str:
    value = data[key]
    if not isinstance(value, str) or not value:
        raise ArtifactBuildError(f"{key} must be a non-empty string")
    return value


def _sequence(value: object, label: str) -> tuple[object, ...]:
    if not isinstance(value, list):
        raise ArtifactBuildError(f"{label} must be a list")
    return tuple(cast(list[object], value))


def _read_file(value: object) -> ArtifactFile:
    data = _record(value, "file")
    if set(data) != {"path", "digest", "size"}:
        raise ArtifactBuildError("file fields are missing or unknown")
    size = data["size"]
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise ArtifactBuildError("file size is invalid")
    digest = _text(data, "digest")
    if not _DIGEST_PATTERN.fullmatch(digest):
        raise ArtifactBuildError("file digest is not a SHA-256 value")
    return ArtifactFile(_text(data, "path"), digest, size)


def _read_component(value: object) -> PinnedComponent:
    data = _record(value, "component")
    if set(data) != {"name", "version", "kind", "digest"}:
        raise ArtifactBuildError("component fields are missing or unknown")
    digest = _text(data, "digest")
    if not _DIGEST_PATTERN.fullmatch(digest):
        raise ArtifactBuildError("component digest is not a SHA-256 value")
    return PinnedComponent(_text(data, "name"), _text(data, "version"), _text(data, "kind"), digest)


def digest_bytes(data: bytes) -> str:
    """Identify bytes by SHA-256 with a fixed prefix."""
    return "sha256:" + hashlib.sha256(data).hexdigest()


def digest_path(path: Path) -> str:
    """Identify one file's bytes without reading its name or metadata."""
    return digest_bytes(path.read_bytes())


def _reject_forbidden(names: Iterable[str]) -> None:
    for name in names:
        posix = name.replace("\\", "/")
        if posix.startswith("/") or re.match(r"^[A-Za-z]:", posix):
            raise ForbiddenFile(f"artifact path is absolute: {posix}")
        parts = [part for part in posix.split("/") if part]
        if not parts or ".." in parts:
            raise ForbiddenFile(f"artifact path escapes its root: {posix}")
        for part in parts:
            if part in _FORBIDDEN_PARTS or part in _FORBIDDEN_NAMES:
                raise ForbiddenFile(f"artifact carries a disallowed path: {posix}")
        base = parts[-1]
        lowered = base.lower()
        if (
            base.startswith("test_")
            or base.endswith("_test.py")
            or lowered in _FORBIDDEN_NAMES
            or lowered.endswith(_FORBIDDEN_SUFFIXES)
        ):
            raise ForbiddenFile(f"artifact carries a disallowed file: {posix}")


def _validate_closure(closure: Sequence[PinnedComponent]) -> None:
    seen: set[tuple[str, str, str]] = set()
    for component in closure:
        if not component.name or not component.version or not component.kind:
            raise MissingDependency("closure component is unnamed or unversioned")
        if not _DIGEST_PATTERN.fullmatch(component.digest):
            raise MissingDependency("closure component has no trusted digest")
        identity = (component.name, component.version, component.kind)
        if identity in seen:
            raise MissingDependency("closure repeats a component")
        seen.add(identity)


def _archive_entries(path: Path, kind: str) -> list[tuple[str, bytes]]:
    if kind == WHEEL:
        with zipfile.ZipFile(path) as archive:
            return [
                (name, archive.read(name))
                for name in sorted(archive.namelist())
                if not name.endswith("/")
            ]
    if kind in (SDIST, ONTOLOGY):
        with tarfile.open(path, "r:gz") as archive:
            entries: list[tuple[str, bytes]] = []
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                stream = archive.extractfile(member)
                if stream is None:
                    raise ArtifactBuildError(f"unreadable archive member: {member.name}")
                entries.append((member.name, stream.read()))
            return sorted(entries)
    raise ArtifactBuildError(f"unsupported artifact kind: {kind}")


def archive_files(path: Path, kind: str) -> tuple[ArtifactFile, ...]:
    """List every file of an artifact with its recomputed digest."""
    return tuple(
        ArtifactFile(name, digest_bytes(data), len(data))
        for name, data in _archive_entries(path, kind)
    )


def artifact_version(path: Path, kind: str) -> str:
    """Read the version published inside the artifact itself."""
    entries = _archive_entries(path, kind)
    if kind == ONTOLOGY:
        for name, data in entries:
            if Path(name).name == "manifest.json":
                manifest = _record(json.loads(data.decode("utf-8")), "ontology manifest")
                if "format" not in manifest or _text(manifest, "format") != ONTOLOGY_FORMAT:
                    raise ArtifactBuildError("ontology manifest has an unknown format")
                return _text(manifest, "version")
        raise ArtifactBuildError("ontology manifest is absent")
    suffix = "METADATA" if kind == WHEEL else "PKG-INFO"
    for name, data in entries:
        if name.endswith("/" + suffix) or name == suffix:
            match = _VERSION_LINE.search(data.decode("utf-8"))
            if match is None:
                raise ArtifactBuildError(f"{suffix} has no version")
            return match.group(1)
    raise ArtifactBuildError(f"{suffix} is absent")


def _make_provenance(
    kind: str,
    name: str,
    path: Path,
    version: str,
    revision: str,
    closure: Sequence[PinnedComponent],
) -> ArtifactProvenance:
    _validate_closure(closure)
    files = archive_files(path, kind)
    _reject_forbidden(item.path for item in files)
    return ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=kind,
        name=name,
        version=version,
        digest=digest_path(path),
        revision=revision,
        files=files,
        closure=tuple(closure),
    )


def write_provenance(path: Path, provenance: ArtifactProvenance) -> Path:
    """Store a record beside an artifact, outside the artifact payload."""
    path.write_text(
        json.dumps(provenance.to_dict(), sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    return path


def read_provenance(path: Path) -> ArtifactProvenance:
    """Load and validate a separately held provenance record."""
    document = json.loads(path.read_text(encoding="utf-8"))
    return ArtifactProvenance.from_dict(document)


def verify_artifact(
    path: Path,
    provenance: ArtifactProvenance,
    *,
    trusted_digest: str | None = None,
) -> None:
    """Admit an artifact only when bytes, version, files and closure agree."""
    if trusted_digest is not None and trusted_digest != provenance.digest:
        raise DigestMismatch("trusted digest does not match the provenance record")
    if not path.is_file():
        raise MissingSource(f"artifact is absent: {path}")
    if digest_path(path) != provenance.digest:
        raise DigestMismatch("artifact bytes changed since provenance was written")
    if archive_files(path, provenance.kind) != provenance.files:
        raise DigestMismatch("artifact file list or file digests changed")
    if artifact_version(path, provenance.kind) != provenance.version:
        raise VersionMismatch("artifact version differs from the provenance record")
    _reject_forbidden(item.path for item in provenance.files)
    _validate_closure(provenance.closure)


def _runtime_requirements(
    wheel_path: Path, extras: Sequence[str] = ()
) -> tuple[tuple[str, str | None], ...]:
    """Return declared runtime requirements for the selected extras."""
    entries = _archive_entries(wheel_path, WHEEL)
    metadata = b""
    for name, data in entries:
        if name.endswith(".dist-info/METADATA"):
            metadata = data
            break
    selected = {name.lower().replace("_", "-") for name in extras}
    result: list[tuple[str, str | None]] = []
    for name, tail in _REQUIRES_PATTERN.findall(metadata.decode("utf-8")):
        marker = re.search(r"extra\s*==\s*'([^']+)'", tail)
        if marker is not None:
            chosen = marker.group(1).lower().replace("_", "-")
            if chosen not in selected:
                continue
        pin = _PIN_PATTERN.search(tail)
        result.append((name.lower().replace("_", "-"), pin.group(1) if pin else None))
    return tuple(result)


def _run_uv_build(source: Path, out_dir: Path, *, wheel_only: bool) -> tuple[Path, Path | None]:
    if not source.is_dir():
        raise MissingSource(f"pinned source tree is absent: {source}")
    out_dir.mkdir(parents=True, exist_ok=True)
    before = set(out_dir.iterdir())
    command = ["uv", "build", "--out-dir", str(out_dir)]
    if wheel_only:
        command.append("--wheel")
    command.append(str(source))
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise ArtifactBuildError(
            "uv build failed: " + (completed.stderr.strip() or completed.stdout.strip())
        )
    fresh = set(out_dir.iterdir()) - before
    wheels = sorted(path for path in fresh if path.suffix == ".whl")
    if len(wheels) != 1:
        raise MissingSource("build did not produce exactly one wheel")
    sdists = sorted(path for path in fresh if path.name.endswith(".tar.gz"))
    if wheel_only:
        return wheels[0], None
    if len(sdists) != 1:
        raise MissingSource("build did not produce exactly one source distribution")
    return wheels[0], sdists[0]


def _canonical_name(name: str) -> str:
    return name.lower().replace("_", "-")


def _platform_tokens() -> tuple[str, ...]:
    machine = platform.machine().lower()
    system = platform.system()
    if system == "Windows":
        if machine in ("amd64", "x86_64"):
            return ("win_amd64",)
        return ("win32",) if machine in ("x86", "i386") else ()
    if system == "Darwin":
        return ("macosx",)
    if machine in ("amd64", "x86_64"):
        return ("manylinux", "musllinux", "linux_x86_64")
    if machine in ("aarch64", "arm64"):
        return ("manylinux", "musllinux", "linux_aarch64")
    return ()


def _wheel_matches(filename: str) -> bool:
    parts = filename.lower().removesuffix(".whl").split("-")
    if len(parts) < 5:
        return False
    python_tag, abi_tag, wheel_platform = parts[2], parts[3], parts[4]
    if python_tag in ("py3", "py2.py3") and wheel_platform == "any":
        return True
    tokens = _platform_tokens()
    if not tokens or not any(token in wheel_platform for token in tokens):
        return False
    if python_tag in ("py3", "py2.py3") or "abi3" in abi_tag:
        return True
    current = sys.version_info.major * 100 + sys.version_info.minor
    if python_tag.startswith("cp") and python_tag[2:].isdigit():
        return int(python_tag[2:]) <= current
    return False


def _lock_entries(lock_path: Path) -> tuple[dict[str, object], ...]:
    if not lock_path.is_file():
        raise MissingDependency(f"dependency lock is absent: {lock_path}")
    document = _record(tomllib.loads(lock_path.read_text(encoding="utf-8")), "lock")
    packages = _sequence(document.get("package", []), "package")
    return tuple(_record(item, "package") for item in packages)


def _locked_digest(entry: Mapping[str, object]) -> str:
    for item in _sequence(entry.get("wheels", []), "wheels"):
        wheel = _record(item, "wheel")
        url, digest = wheel.get("url"), wheel.get("hash")
        if (
            isinstance(url, str)
            and isinstance(digest, str)
            and _wheel_matches(url.rsplit("/", 1)[-1])
        ):
            return digest
    if "sdist" in entry:
        sdist = _record(entry["sdist"], "sdist")
        digest = sdist.get("hash")
        if isinstance(digest, str):
            return digest
    raise MissingDependency("locked package has no usable digest")


def load_lock_closure(
    lock_path: Path, roots: Sequence[str], extras: Sequence[str] = ()
) -> tuple[PinnedComponent, ...]:
    """Read the complete transitive closure pinned by a uv lock file."""
    entries = _lock_entries(lock_path)
    index: dict[str, Mapping[str, object]] = {}
    for entry in entries:
        name, version = entry.get("name"), entry.get("version")
        if isinstance(name, str) and isinstance(version, str):
            index[_canonical_name(name)] = entry
    direct = {_canonical_name(name) for name in roots}
    pending = list(direct)
    seen: set[str] = set()
    closure: list[PinnedComponent] = []
    while pending:
        name = pending.pop(0)
        if name in seen:
            continue
        seen.add(name)
        entry = index.get(name)
        if entry is None:
            raise MissingDependency(f"lock has no pinned record for {name}")
        version_value = entry.get("version")
        if not isinstance(version_value, str):
            raise MissingDependency(f"lock has no version for {name}")
        closure.append(
            PinnedComponent(
                name,
                version_value,
                "dependency" if name in direct else "transitive",
                _locked_digest(entry),
            )
        )
        dependencies = _sequence(entry.get("dependencies", []), "dependencies")
        optional = _record(entry.get("optional-dependencies", {}), "optional-dependencies")
        groups = [dependencies]
        for extra in extras:
            groups.append(_sequence(optional.get(extra, []), "optional dependency"))
        for group in groups:
            for item in group:
                dependency = _record(item, "dependency")
                dependency_name = dependency.get("name")
                if isinstance(dependency_name, str):
                    pending.append(_canonical_name(dependency_name))
    _validate_closure(closure)
    return tuple(closure)


def write_lock_requirements(
    lock_path: Path,
    wheel_path: Path,
    out_path: Path,
    *,
    roots: Sequence[str],
    extras: Sequence[str] = (),
) -> Path:
    """Write hash-checked requirements for the wheel and its locked closure."""
    index: dict[str, Mapping[str, object]] = {}
    for entry in _lock_entries(lock_path):
        name = entry.get("name")
        if isinstance(name, str):
            index[_canonical_name(name)] = entry
    lines = [f"{wheel_path} --hash={digest_path(wheel_path)}"]
    for component in load_lock_closure(lock_path, roots, extras):
        entry = index.get(component.name)
        if entry is None:
            raise MissingDependency(f"lock has no pinned record for {component.name}")
        hashes: list[str] = []
        for item in _sequence(entry.get("wheels", []), "wheels"):
            wheel = _record(item, "wheel")
            digest = wheel.get("hash")
            if isinstance(digest, str):
                hashes.append(digest)
        if "sdist" in entry:
            sdist = _record(entry["sdist"], "sdist")
            digest = sdist.get("hash")
            if isinstance(digest, str):
                hashes.append(digest)
        if not hashes:
            raise MissingDependency(f"lock has no hashes for {component.name}")
        pins = " ".join(f"--hash={item}" for item in sorted(set(hashes)))
        lines.append(f"{component.name}=={component.version} {pins}")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def build_package(
    source_root: Path,
    out_dir: Path,
    *,
    revision: str,
    lock_path: Path,
    extras: Sequence[str] = (),
    expected_version: str | None = None,
) -> PackageBuild:
    """Build and record the wheel, sdist and complete locked dependency closure."""
    wheel_path, sdist_path = _run_uv_build(source_root, out_dir, wheel_only=False)
    assert sdist_path is not None
    version = artifact_version(wheel_path, WHEEL)
    if expected_version is not None and version != expected_version:
        raise VersionMismatch(f"package version {version} is not {expected_version}")
    if artifact_version(sdist_path, SDIST) != version:
        raise VersionMismatch("sdist version differs from the wheel version")
    requirements = _runtime_requirements(wheel_path, extras)
    roots = [name for name, _ in requirements]
    closure = list(load_lock_closure(lock_path, roots, extras))
    locked = {item.name: item.version for item in closure}
    for name, pin in requirements:
        if name not in locked:
            raise MissingDependency(f"no pinned lock record for runtime dependency {name}")
        if pin is not None and locked[name] != pin:
            raise VersionMismatch(f"dependency {name} is not pinned to {pin}")
    wheel = _make_provenance(WHEEL, "codology", wheel_path, version, revision, closure)
    sdist = _make_provenance(SDIST, "codology", sdist_path, version, revision, closure)
    write_provenance(wheel_path.with_suffix(".provenance.json"), wheel)
    sdist_record = sdist_path.name.replace(".tar.gz", ".provenance.json")
    write_provenance(sdist_path.with_name(sdist_record), sdist)
    return PackageBuild(wheel_path, sdist_path, wheel, sdist)


def _write_ontology_archive(
    path: Path,
    *,
    name: str,
    version: str,
    revision: str,
    files: Sequence[ArtifactFile],
    closure: Sequence[PinnedComponent],
    sources: Mapping[str, bytes],
) -> None:
    manifest = {
        "format": ONTOLOGY_FORMAT,
        "name": name,
        "version": version,
        "revision": revision,
        "files": [{"path": item.path, "digest": item.digest, "size": item.size} for item in files],
        "closure": [
            {
                "name": item.name,
                "version": item.version,
                "kind": item.kind,
                "digest": item.digest,
            }
            for item in closure
        ],
    }
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    with (
        path.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz,
        tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as archive,
    ):
        members = [("manifest.json", payload), *sorted(sources.items())]
        for member_name, data in members:
            info = tarfile.TarInfo(member_name)
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(data))


def build_ontology(
    source_root: Path,
    module_paths: Sequence[str],
    out_dir: Path,
    *,
    name: str,
    version: str,
    revision: str,
    closure: Sequence[PinnedComponent],
    package: PinnedComponent | None = None,
) -> tuple[Path, ArtifactProvenance]:
    """Bundle pinned ontology/handler modules into a separate artifact."""
    if not source_root.is_dir():
        raise MissingSource(f"pinned source tree is absent: {source_root}")
    if not closure:
        raise MissingDependency("ontology closure is empty")
    _validate_closure(closure)
    if package is not None and not any(
        item.kind == "package" and item.name == package.name for item in closure
    ):
        raise MissingDependency("ontology closure omits its pinned package")
    sources: dict[str, bytes] = {}
    files: list[ArtifactFile] = []
    for relative in module_paths:
        _reject_forbidden([relative])
        target = source_root / relative
        if not target.is_file():
            raise MissingSource(f"declared ontology module is absent: {relative}")
        data = target.read_bytes()
        sources[relative] = data
        files.append(ArtifactFile(relative, digest_bytes(data), len(data)))
    if not files:
        raise MissingSource("no ontology modules were declared")
    out_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = out_dir / f"{name}-{version}.ontology.tar.gz"
    _write_ontology_archive(
        artifact_path,
        name=name,
        version=version,
        revision=revision,
        files=tuple(files),
        closure=tuple(closure),
        sources=sources,
    )
    provenance = _make_provenance(ONTOLOGY, name, artifact_path, version, revision, closure)
    write_provenance(artifact_path.with_name(artifact_path.name + ".provenance.json"), provenance)
    return artifact_path, provenance


def rebuild_wheel_from_sdist(
    sdist_path: Path,
    out_dir: Path,
    *,
    revision: str,
    expected_version: str,
    closure: Sequence[PinnedComponent] = (),
) -> tuple[Path, ArtifactProvenance]:
    """Build a wheel from an sdist and check it is a usable, named artifact."""
    version = artifact_version(sdist_path, SDIST)
    if version != expected_version:
        raise VersionMismatch(f"sdist version {version} is not {expected_version}")
    out_dir.mkdir(parents=True, exist_ok=True)
    extracted = Path(tempfile.mkdtemp(prefix="sdist-source-", dir=out_dir))
    with tarfile.open(sdist_path, "r:gz") as archive:
        archive.extractall(extracted, filter="data")
    roots = [path for path in extracted.iterdir() if (path / "pyproject.toml").is_file()]
    if len(roots) != 1:
        raise MissingSource("sdist does not contain exactly one buildable source tree")
    wheel_dir = out_dir / "rebuilt-wheel"
    wheel_path, _ = _run_uv_build(roots[0], wheel_dir, wheel_only=True)
    if artifact_version(wheel_path, WHEEL) != version:
        raise VersionMismatch("wheel rebuilt from sdist has a different version")
    provenance = _make_provenance(WHEEL, "codology", wheel_path, version, revision, closure)
    write_provenance(wheel_path.with_suffix(".provenance.json"), provenance)
    return wheel_path, provenance


def check_wheel_importable(
    wheel_path: Path,
    env_dir: Path,
    *,
    module: str,
    expected_version: str,
    lock_path: Path,
    extras: Sequence[str] = (),
) -> str:
    """Install a hash-pinned wheel into a fresh env and import it there."""
    if not wheel_path.is_file():
        raise MissingSource(f"wheel is absent: {wheel_path}")
    env_dir.parent.mkdir(parents=True, exist_ok=True)
    created = subprocess.run(
        ["uv", "venv", str(env_dir)], capture_output=True, text=True, check=False
    )
    if created.returncode != 0:
        raise ArtifactBuildError("could not create a clean environment: " + created.stderr.strip())
    python = env_dir / "Scripts" / "python.exe"
    if not python.is_file():
        python = env_dir / "bin" / "python"
    roots = [name for name, _ in _runtime_requirements(wheel_path, extras)]
    requirements = write_lock_requirements(
        lock_path,
        wheel_path,
        env_dir.parent / "locked-requirements.txt",
        roots=roots,
        extras=extras,
    )
    installed = subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(python),
            "--require-hashes",
            "-r",
            str(requirements),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if installed.returncode != 0:
        raise ArtifactBuildError("wheel did not install cleanly: " + installed.stderr.strip())
    code = (
        f"import {module}; import pathlib; "
        f"assert {module}.__version__ == {expected_version!r}; "
        f"print(pathlib.Path({module}.__file__).resolve())"
    )
    imported = subprocess.run(
        [str(python), "-c", code],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(env_dir.parent),
    )
    if imported.returncode != 0:
        raise ArtifactBuildError(
            "installed wheel could not be imported: " + imported.stderr.strip()
        )
    return imported.stdout.strip()


__all__ = [
    "ArtifactBuildError",
    "ArtifactFile",
    "ArtifactProvenance",
    "DigestMismatch",
    "ForbiddenFile",
    "MissingDependency",
    "MissingSource",
    "ONTOLOGY",
    "ONTOLOGY_FORMAT",
    "PackageBuild",
    "PinnedComponent",
    "PROVENANCE_FORMAT",
    "SDIST",
    "VersionMismatch",
    "WHEEL",
    "archive_files",
    "artifact_version",
    "build_ontology",
    "build_package",
    "check_wheel_importable",
    "digest_bytes",
    "digest_path",
    "load_lock_closure",
    "rebuild_wheel_from_sdist",
    "verify_artifact",
    "write_lock_requirements",
]
