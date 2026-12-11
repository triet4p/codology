"""Shared provisioning mechanics for installed-candidate test support.

Only mechanical orchestration lives here: content and file digests,
subprocess runs, lock-closure wheel pinning, application staging from a
pinned snapshot, git-archive materialization of a pinned revision, and
the candidate-input load/provision engine parametrized by a lane spec.

Each lane module keeps its trust pins separate — format/config/snapshot
names, expected revision and root digest, role and app file lists,
snapshot bytes, closure expectations — and keeps its own oracle
expectations. This module never derives an expected value from the code
under test and never merges lane oracles or expected rows.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tomllib
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import ClassVar, cast
from urllib.parse import urlparse

from codology.artifacts.build import (
    PROVENANCE_FORMAT,
    WHEEL,
    ArtifactBuildError,
    ArtifactProvenance,
    archive_files,
    artifact_version,
    digest_path,
    load_lock_closure,
    verify_artifact,
    write_provenance,
)
from codology.artifacts.candidate import (
    DEPENDENCY,
    PACKAGE,
    TRANSITIVE,
    CandidatePins,
    WheelPin,
)
from codology.artifacts.channel import ArtifactRef
from codology.artifacts.wheels import wheel_matches_platform

__all__ = [
    "CandidateInputError",
    "CandidateInputSpec",
    "CandidateInputs",
    "build_root_wheel",
    "clean_environment",
    "content_digest",
    "dependency_pins",
    "load_candidate_inputs",
    "materialize_revision",
    "provision_candidate",
    "run_candidate_main",
    "run_command",
    "sha256_file",
    "stage_app",
]

_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
_SNAPSHOT_ROOT = Path(__file__).resolve().parent
CLEAN_ENVIRONMENT_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")


class CandidateInputError(ValueError):
    """Base for lane errors: a trusted input record disagrees with real bytes."""

    label: ClassVar[str] = "candidate"

    def __init__(self, reason: str) -> None:
        super().__init__(f"{self.label} candidate input refused: " + reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class CandidateInputs:
    """The validated join of one candidate wheel set and one app snapshot."""

    root: Path
    candidate: CandidatePins
    wheelhouse: Path
    app: Path
    app_files: tuple[tuple[str, str], ...]
    role_digests: tuple[tuple[str, str], ...]
    fixture_digest: str
    revision: str
    extras: tuple[str, ...]
    roots: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CandidateInputSpec:
    """One lane's trust pins for the shared candidate-input engine.

    ``verify_root_digest_on_load`` is False only where the lane's load
    path historically admitted the wheel set without comparing the root
    package pin to ``expected_root_digest`` (the provision path still
    compares it); lanes that check on load keep True.
    """

    error_type: type[CandidateInputError]
    format: str
    config_name: str
    snapshot_name: str
    snapshot_format: str
    expected_revision: str
    expected_root_digest: str
    lock_name: str
    extras: tuple[str, ...]
    roots: tuple[str, ...]
    role_files: tuple[tuple[str, str], ...]
    app_files: tuple[str, ...]
    label: str
    verify_root_digest_on_load: bool


def content_digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def run_command(
    command: Sequence[str],
    cwd: Path,
    *,
    failure_prefix: str = "command failed: ",
    stderr_limit: int | None = 2000,
    strip_output: bool = False,
) -> str:
    completed = subprocess.run(list(command), capture_output=True, text=True, check=False, cwd=cwd)
    if completed.returncode != 0:
        detail = completed.stderr.strip()
        if stderr_limit is not None:
            detail = detail[-stderr_limit:]
        raise RuntimeError(failure_prefix + " ".join(command) + " | " + detail)
    return completed.stdout.strip() if strip_output else completed.stdout


def clean_environment(
    remove_keys: Sequence[str] = CLEAN_ENVIRONMENT_KEYS,
    *,
    uv_no_index: bool = False,
) -> dict[str, str]:
    environment = os.environ.copy()
    for key in remove_keys:
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    if uv_no_index:
        environment["UV_NO_INDEX"] = "1"
    return environment


def dependency_pins(
    source: Path,
    wheelhouse: Path,
    output_wheelhouse: Path,
    *,
    roots: Sequence[str],
    extras: Sequence[str],
    expected_closure: Sequence[tuple[str, str, str]] | None = None,
) -> tuple[WheelPin, ...]:
    """Copy the locked dependency wheels for ``roots``/``extras`` into a wheelhouse.

    With ``expected_closure`` the closure is asserted against the lane's
    pinned expectation and a wheel must match the lock hash and the
    closure digest; without it a missing wheel is a RuntimeError.
    """
    lock_path = source / "uv.lock"
    lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    records = {str(item["name"]): item for item in lock["package"]}
    closure = load_lock_closure(lock_path, list(roots), extras=list(extras))
    if expected_closure is not None:
        observed = tuple((item.name, item.version, item.kind) for item in closure)
        assert observed == tuple(expected_closure)
    pins: list[WheelPin] = []
    output_wheelhouse.mkdir(parents=True)
    for component in closure:
        record = cast(dict[str, object], records[component.name])
        compatible: list[tuple[Path, str]] = []
        for wheel in cast(list[object], record.get("wheels", [])):
            entry = cast(dict[str, object], wheel)
            filename = Path(urlparse(str(entry["url"])).path).name
            candidate = wheelhouse / filename
            digest = str(entry["hash"])
            if (
                candidate.is_file()
                and wheel_matches_platform(filename)
                and sha256_file(candidate) == digest
                and (expected_closure is None or digest == component.digest)
            ):
                compatible.append((candidate, digest))
        if expected_closure is not None:
            assert len(compatible) == 1, f"expected one locked wheel for {component.name}"
        elif len(compatible) != 1:
            raise RuntimeError(f"expected one locally available locked wheel for {component.name}")
        candidate, digest = compatible[0]
        destination = output_wheelhouse / candidate.name
        shutil.copy2(candidate, destination)
        kind = DEPENDENCY if component.kind == DEPENDENCY else TRANSITIVE
        pin_digest = component.digest if expected_closure is not None else digest
        pins.append(WheelPin(component.name, component.version, kind, destination.name, pin_digest))
    return tuple(pins)


def build_root_wheel(
    source: Path,
    output: Path,
    *,
    revision: str,
    roots: Sequence[str],
    extras: Sequence[str],
    repo_root: Path,
) -> tuple[Path, ArtifactProvenance]:
    output.mkdir(parents=True)
    run_command(
        ["uv", "build", "--wheel", "--offline", "--out-dir", str(output), str(source)], repo_root
    )
    wheels = sorted(output.glob("*.whl"))
    assert len(wheels) == 1
    wheel = wheels[0]
    provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=WHEEL,
        name="codology",
        version=artifact_version(wheel, WHEEL),
        digest=digest_path(wheel),
        revision=revision,
        files=archive_files(wheel, WHEEL),
        closure=load_lock_closure(source / "uv.lock", list(roots), extras=list(extras)),
    )
    return wheel, provenance


def stage_app(
    source: Path,
    app: Path,
    names: Sequence[str],
    snapshot: Mapping[str, str] | None = None,
) -> dict[str, str]:
    digests: dict[str, str] = {}
    for name in names:
        original = source / name
        digest = sha256_file(original)
        if snapshot is not None:
            assert digest == snapshot[name], f"staged app bytes changed: {name}"
        digests[name] = digest
        target = app.joinpath(*PurePosixPath(name).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target)
    return digests


def materialize_revision(root: Path, repo_root: Path, revision: str) -> Path:
    archive = subprocess.run(
        ["git", "archive", revision], capture_output=True, check=False, cwd=repo_root
    )
    if archive.returncode != 0:
        raise RuntimeError("git archive of the pinned revision failed: " + archive.stderr.decode())
    source = root / "source"
    source.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:") as bundle:
        bundle.extractall(source, filter="data")
    return source


def _document(spec: CandidateInputSpec, root: Path, name: str, reason: str) -> dict[str, object]:
    path = root / name
    if not path.is_file():
        raise spec.error_type(reason)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise spec.error_type(reason) from exc
    if not isinstance(document, dict):
        raise spec.error_type(reason)
    return cast(dict[str, object], document)


def _relative(spec: CandidateInputSpec, value: object, reason: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or value.startswith("/") or "\\" in value:
        raise spec.error_type(reason)
    path = PurePosixPath(value)
    if ".." in path.parts:
        raise spec.error_type(reason)
    return path


def _snapshot(spec: CandidateInputSpec) -> dict[str, str]:
    """Read the reviewed, checked-in byte snapshot held outside the input root."""
    document = _document(spec, _SNAPSHOT_ROOT, spec.snapshot_name, "missing_app_snapshot")
    if document.get("format") != spec.snapshot_format:
        raise spec.error_type("wrong_app_snapshot_format")
    if document.get("revision") != spec.expected_revision:
        raise spec.error_type("app_snapshot_revision_mismatch")
    records = document.get("files")
    if not isinstance(records, list):
        raise spec.error_type("invalid_app_snapshot")
    files: dict[str, str] = {}
    for item in cast(list[object], records):
        if not isinstance(item, dict):
            raise spec.error_type("invalid_app_snapshot")
        record_item = cast(dict[str, object], item)
        path = _relative(spec, record_item.get("path"), "invalid_app_snapshot")
        digest = record_item.get("digest")
        if (
            path.as_posix() not in spec.app_files
            or not isinstance(digest, str)
            or not _DIGEST_RE.fullmatch(digest)
        ):
            raise spec.error_type("invalid_app_snapshot")
        files[path.as_posix()] = digest
    if tuple(sorted(files)) != spec.app_files:
        raise spec.error_type("incomplete_app_snapshot")
    return files


def _roles(
    spec: CandidateInputSpec,
    record: Mapping[str, object],
    files: Mapping[str, str],
    snapshot: Mapping[str, str],
) -> tuple[tuple[str, str], ...]:
    roles_record = record.get("roles")
    if not isinstance(roles_record, Mapping):
        raise spec.error_type("missing_role_pins")
    pins = cast(Mapping[str, object], roles_record)
    observed: dict[str, str] = {}
    for role, source in spec.role_files:
        value = pins.get(role)
        if not isinstance(value, str) or not _DIGEST_RE.fullmatch(value):
            raise spec.error_type("missing_role_pin")
        if value != files[source] or value != snapshot[source]:
            raise spec.error_type("role_digest_mismatch")
        observed[role] = value
    return tuple(sorted(observed.items()))


def _app(
    spec: CandidateInputSpec,
    root: Path,
    record: Mapping[str, object],
    snapshot: Mapping[str, str],
) -> tuple[Path, tuple[tuple[str, str], ...], tuple[tuple[str, str], ...], str]:
    relative = _relative(spec, record.get("directory"), "missing_staged_app")
    app = root.joinpath(*relative.parts)
    if not app.is_dir():
        raise spec.error_type("missing_staged_app")
    entries = record.get("files")
    if not isinstance(entries, list):
        raise spec.error_type("invalid_app_pin")
    files: dict[str, str] = {}
    for item in cast(list[object], entries):
        if not isinstance(item, dict):
            raise spec.error_type("invalid_app_pin")
        record_item = cast(dict[str, object], item)
        path = _relative(spec, record_item.get("artifact_path"), "invalid_app_pin")
        digest = record_item.get("digest")
        source = record_item.get("source")
        if (
            path.as_posix() not in spec.app_files
            or not isinstance(digest, str)
            or not _DIGEST_RE.fullmatch(digest)
        ):
            raise spec.error_type("invalid_app_pin")
        if source != path.as_posix():
            raise spec.error_type("invalid_app_pin")
        staged = app.joinpath(*path.parts)
        if not staged.is_file():
            raise spec.error_type("missing_app_file")
        observed = content_digest(staged.read_bytes())
        if observed != digest or observed != snapshot[path.as_posix()]:
            raise spec.error_type("app_digest_mismatch")
        files[path.as_posix()] = observed
    if tuple(sorted(files)) != spec.app_files:
        raise spec.error_type("incomplete_app_pin")
    roles = _roles(spec, record, files, snapshot)
    fixture_digest = dict(roles)["fixture"]
    return app, tuple(sorted(files.items())), roles, fixture_digest


def _candidate(
    spec: CandidateInputSpec, root: Path, record: Mapping[str, object]
) -> tuple[CandidatePins, Path]:
    relative = _relative(spec, record.get("wheelhouse"), "missing_wheelhouse")
    wheelhouse = root.joinpath(*relative.parts)
    if not wheelhouse.is_dir():
        raise spec.error_type("missing_wheelhouse")
    roots = record.get("roots")
    if roots != list(spec.roots):
        raise spec.error_type("missing_candidate_roots")
    if record.get("revision") != spec.expected_revision:
        raise spec.error_type("wrong_revision")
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
        raise spec.error_type("invalid_candidate_pin") from exc
    if pins.provenance.revision != spec.expected_revision:
        raise spec.error_type("wrong_revision")
    package_pins = [wheel for wheel in pins.wheels if wheel.kind == PACKAGE]
    if len(package_pins) != 1:
        raise spec.error_type("candidate_root_ambiguous")
    if spec.verify_root_digest_on_load and package_pins[0].digest != spec.expected_root_digest:
        raise spec.error_type("candidate_root_digest_mismatch")
    for wheel in pins.wheels:
        path = wheelhouse / wheel.filename
        if not path.is_file():
            raise spec.error_type("missing_candidate_wheel")
        if digest_path(path) != wheel.digest:
            raise spec.error_type("candidate_wheel_digest_mismatch")
    try:
        verify_artifact(
            wheelhouse / package_pins[0].filename,
            pins.provenance,
            trusted_digest=pins.provenance.digest,
        )
    except (ArtifactBuildError, ValueError) as exc:
        raise spec.error_type("candidate_provenance_mismatch") from exc
    return pins, wheelhouse


def load_candidate_inputs(spec: CandidateInputSpec, root: Path) -> CandidateInputs:
    """Rehash every trusted record before any admission, install or consumer run."""
    root = root.resolve()
    if not root.is_dir():
        raise spec.error_type("missing_input_root")
    config = _document(spec, root, spec.config_name, "missing_input_config")
    if config.get("format") != spec.format:
        raise spec.error_type("wrong_input_format")
    if any(key in config for key in ("candidates", "variants")):
        raise spec.error_type("multiple_candidates")
    extras = config.get("extras")
    if not isinstance(extras, list) or tuple(cast(list[object], extras)) != spec.extras:
        raise spec.error_type("wrong_extras")
    if config.get("revision") != spec.expected_revision:
        raise spec.error_type("wrong_revision")
    app_record = config.get("app")
    if not isinstance(app_record, Mapping):
        raise spec.error_type("missing_app")
    app, app_files, roles, fixture_digest = _app(
        spec, root, cast(Mapping[str, object], app_record), _snapshot(spec)
    )
    candidate_record = config.get("candidate")
    if not isinstance(candidate_record, Mapping):
        raise spec.error_type("invalid_candidate_pin")
    pins, wheelhouse = _candidate(spec, root, cast(Mapping[str, object], candidate_record))
    lock_path = root / spec.lock_name
    if not lock_path.is_file() or sha256_file(lock_path) != config.get("lock_digest"):
        raise spec.error_type("lock_digest_mismatch")
    return CandidateInputs(
        root=root,
        candidate=pins,
        wheelhouse=wheelhouse,
        app=app,
        app_files=app_files,
        role_digests=roles,
        fixture_digest=fixture_digest,
        revision=spec.expected_revision,
        extras=spec.extras,
        roots=spec.roots,
    )


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _run_lab(command: Sequence[str], cwd: Path) -> str:
    return run_command(
        command, cwd, failure_prefix="lab command failed: ", stderr_limit=None, strip_output=True
    )


def _materialize_source(spec: CandidateInputSpec, source_root: Path) -> Path:
    """Check out the reviewed commit in an ignored, detached Git worktree."""
    source_root = source_root.resolve()
    observed = _run_lab(
        ["git", "rev-parse", "--verify", f"{spec.expected_revision}^{{commit}}"], source_root
    )
    if observed != spec.expected_revision:
        raise RuntimeError("reviewed revision is not present in the source repository")
    source = source_root / ".tmp" / f"{spec.label}-source-{uuid.uuid4().hex[:10]}"
    if source.exists():
        raise RuntimeError("materialized source path already exists")
    source.parent.mkdir(parents=True, exist_ok=True)
    _run_lab(
        ["git", "worktree", "add", "--detach", "--quiet", str(source), spec.expected_revision],
        source_root,
    )
    return source


def _discard_source(source_root: Path, source: Path) -> None:
    """Remove the temporary worktree and its Git registration."""
    completed = subprocess.run(
        ["git", "worktree", "remove", "--force", str(source)],
        cwd=source_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        shutil.rmtree(source, ignore_errors=True)


def _check_revision(spec: CandidateInputSpec, source_root: Path) -> None:
    """Verify the materialized source is exactly the clean reviewed revision."""
    observed = _run_lab(["git", "rev-parse", "HEAD"], source_root)
    if observed != spec.expected_revision:
        raise RuntimeError("provisioning source is not the reviewed revision")
    dirty = _run_lab(["git", "status", "--porcelain"], source_root)
    if dirty:
        raise RuntimeError("provisioning source has uncommitted changes")


def _build_root(
    spec: CandidateInputSpec, source_root: Path, output: Path, revision: str
) -> tuple[Path, ArtifactProvenance]:
    output.mkdir(parents=True)
    _run_lab(
        ["uv", "build", "--wheel", "--offline", "--out-dir", str(output), str(source_root)],
        source_root,
    )
    wheels = list(output.glob("*.whl"))
    if len(wheels) != 1:
        raise RuntimeError("offline root build did not produce exactly one wheel")
    wheel = wheels[0]
    closure = load_lock_closure(source_root / "uv.lock", list(spec.roots), extras=list(spec.extras))
    provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=WHEEL,
        name="codology",
        version=artifact_version(wheel, WHEEL),
        digest=digest_path(wheel),
        revision=revision,
        files=archive_files(wheel, WHEEL),
        closure=closure,
    )
    write_provenance(wheel.with_name(wheel.name + ".provenance.json"), provenance)
    return wheel, provenance


def _stage_app(
    spec: CandidateInputSpec,
    source_root: Path,
    app: Path,
    snapshot: Mapping[str, str],
) -> tuple[list[dict[str, object]], dict[str, str]]:
    manifest: list[dict[str, object]] = []
    roles: dict[str, str] = {}
    for name in spec.app_files:
        original = source_root / name
        digest = sha256_file(original)
        if digest != snapshot[name]:
            raise RuntimeError(f"reviewed {spec.label} application bytes changed: " + name)
        relative = PurePosixPath(name)
        target = app.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target)
        manifest.append(
            {
                "artifact_path": name,
                "digest": digest,
                "size": target.stat().st_size,
                "source": name,
            }
        )
        for role, source in spec.role_files:
            if name == source:
                roles[role] = digest
    return manifest, roles


def _wheel_pin_record(pin: WheelPin) -> dict[str, str]:
    return {
        "name": pin.name,
        "version": pin.version,
        "kind": pin.kind,
        "filename": pin.filename,
        "digest": pin.digest,
    }


def _provision_from(
    spec: CandidateInputSpec,
    root: Path,
    source_root: Path,
    app_source: Path,
    dependency_wheelhouse: Path,
    revision: str,
) -> Path:
    """Build from the materialized revision; stage app bytes only from the pinned snapshot."""
    _check_revision(spec, source_root)
    snapshot = _snapshot(spec)
    root.mkdir(parents=True)

    builds = [
        _build_root(spec, source_root, root / f"root-{label}", revision) for label in ("a", "b")
    ]
    wheel, provenance = builds[0]
    if provenance.digest != builds[1][1].digest or provenance.files != builds[1][1].files:
        raise RuntimeError("independent offline root builds produced different bytes")
    if provenance.digest != spec.expected_root_digest:
        raise RuntimeError("reviewed wheel digest differs from the recorded candidate proof")

    wheelhouse = root / "wheelhouse"
    dependency_pin_list = dependency_pins(
        source_root,
        dependency_wheelhouse,
        wheelhouse,
        roots=spec.roots,
        extras=spec.extras,
    )
    shutil.copy2(wheel, wheelhouse / wheel.name)
    shutil.copy2(wheel.with_name(wheel.name + ".provenance.json"), root)

    app = root / "app"
    manifest, roles = _stage_app(spec, app_source, app, snapshot)

    candidate = {
        "ref": ArtifactRef(WHEEL, "codology", provenance.version).to_dict(),
        "revision": revision,
        "provenance": provenance.to_dict(),
        "roots": list(spec.roots),
        "wheelhouse": "wheelhouse",
        "wheels": [
            _wheel_pin_record(
                WheelPin("codology", provenance.version, PACKAGE, wheel.name, provenance.digest)
            ),
            *(_wheel_pin_record(item) for item in dependency_pin_list),
        ],
    }
    uv_version = _run_lab(["uv", "--version"], source_root).split()[1]
    profile = {
        "platform": (
            "win_amd64"
            if platform.system() == "Windows" and platform.machine().lower() in ("amd64", "x86_64")
            else f"{platform.system().lower()}_{platform.machine().lower()}"
        ),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "uv": uv_version,
    }
    shutil.copy2(source_root / spec.lock_name, root / spec.lock_name)
    lock_digest = sha256_file(source_root / spec.lock_name)
    config = {
        "app": {"directory": "app", "files": manifest, "roles": roles},
        "candidate": candidate,
        "lock_digest": lock_digest,
        "extras": list(spec.extras),
        "format": spec.format,
        "profile": profile,
        "revision": revision,
    }
    config_path = root / spec.config_name
    _write_json(config_path, config)
    _write_json(root / "source-manifest.json", {"files": manifest, "revision": revision})
    _write_json(
        root / "build-observation.json",
        {
            "baseline_revision": revision,
            "root_builds": [
                {"digest": item[1].digest, "path": str(item[0].relative_to(root))}
                for item in builds
            ],
            "dependency_pins": [_wheel_pin_record(item) for item in dependency_pin_list],
            "profile": profile,
            "app_pin": roles,
        },
    )
    for label in ("a", "b"):
        shutil.rmtree(root / f"root-{label}", ignore_errors=True)
    load_candidate_inputs(spec, root)
    return config_path


def provision_candidate(
    spec: CandidateInputSpec,
    root: Path,
    source_root: Path,
    dependency_wheelhouse: Path,
    *,
    revision: str,
) -> Path:
    """Build one pinned candidate and stage the reviewed app from local inputs."""
    source_root = source_root.resolve()
    dependency_wheelhouse = dependency_wheelhouse.resolve()
    root = root.resolve()
    if revision != spec.expected_revision or not dependency_wheelhouse.is_dir() or root.exists():
        raise ValueError(
            "provisioning needs the reviewed revision, a local wheelhouse and a new root"
        )
    if not source_root.is_dir():
        raise ValueError("provisioning source is missing")
    source = _materialize_source(spec, source_root)
    try:
        return _provision_from(spec, root, source, source_root, dependency_wheelhouse, revision)
    finally:
        _discard_source(source_root, source)


def run_candidate_main(
    spec: CandidateInputSpec, description: str | None, default_source: Path
) -> None:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--source", type=Path, default=default_source)
    parser.add_argument("--dependency-wheelhouse", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(
        provision_candidate(
            spec,
            args.output,
            args.source,
            args.dependency_wheelhouse,
            revision=spec.expected_revision,
        )
    )
