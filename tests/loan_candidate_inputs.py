"""Trusted input contract for one installed exact-Loan candidate.

The host config joins an independently pinned ``[host]`` wheel set with a
byte-pinned snapshot of the governed-read application the Loan journey
slice needs: consumer, declarations, host wiring, the Library fixture
mapping, the Book and Loan creation modules, the lending gate and the
small lab modules their imports need. Every record is rehashed from
local files before admission, installation or a consumer launch exists,
so a missing or changed pin is refused at the input boundary rather
than rescued by a default, an index or the checkout.

This is a lab provisioner: it builds the root wheel offline twice, copies only
locked dependency wheels from an already populated local wheelhouse, and stages
the reviewed application outside the checkout's import path. It never puts the
source tree, the full conformance tree or a package index on the consumer's
import path.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import shutil
import sqlite3
import subprocess
import tomllib
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal, cast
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

FORMAT: Literal["codology.loan-candidate-inputs/1"] = "codology.loan-candidate-inputs/1"
CONFIG_NAME = "loan-candidate-host.json"
SNAPSHOT_NAME = "installed_loan_app_snapshot.json"
LOCK_NAME = "uv.lock"
EXPECTED_REVISION = "9134199fff1fac2624bb2b02694d38efa505f396"
EXPECTED_ROOT_DIGEST = "sha256:14ad8624abd3e9abfd5eddf8d09f0ac0f30d46556ad0aa08618cedd734148958"
EXTRAS: tuple[str, ...] = ("host",)
ROOTS: tuple[str, ...] = ("argon2-cffi",)
FIXTURE_INPUT = "examples/governed_read/mapping.py"
ROLE_FILES: Mapping[str, str] = {
    "consumer": "examples/governed_read/consumer.py",
    "declarations": "examples/governed_read/model.py",
    "wiring": "examples/governed_read/wiring.py",
    "fixture": FIXTURE_INPUT,
    "loan_write": "examples/governed_read/loan_creation_write.py",
    "loan_lend": "examples/governed_read/loan_lending.py",
}
APP_FILES: tuple[str, ...] = (
    "conformance/fieldmap.py",
    "conformance/fixtures.py",
    "conformance/links.py",
    "examples/__init__.py",
    "examples/atomic_approval/__init__.py",
    "examples/atomic_approval/wiring.py",
    "examples/governed_read/__init__.py",
    "examples/governed_read/book_creation.py",
    "examples/governed_read/book_creation_admission.py",
    "examples/governed_read/book_creation_write.py",
    "examples/governed_read/book_mapping.py",
    "examples/governed_read/consumer.py",
    "examples/governed_read/loan_creation.py",
    "examples/governed_read/loan_creation_admission.py",
    "examples/governed_read/loan_creation_write.py",
    "examples/governed_read/loan_lending.py",
    "examples/governed_read/loan_link_mapping.py",
    "examples/governed_read/loan_mapping.py",
    "examples/governed_read/mapping.py",
    "examples/governed_read/model.py",
    "examples/governed_read/wiring.py",
    "examples/procurement_finance/__init__.py",
    "examples/procurement_finance/common.py",
    "examples/procurement_finance/finance.py",
    "examples/procurement_finance/model.py",
    "examples/procurement_finance/procurement.py",
    "examples/procurement_finance/runtime.py",
)

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_SNAPSHOT_ROOT = Path(__file__).resolve().parent


class LoanCandidateInputError(ValueError):
    """A trusted input record is missing, inconsistent or disagrees with real bytes."""

    def __init__(self, reason: str) -> None:
        super().__init__("loan candidate input refused: " + reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class LoanCandidateInputs:
    """The validated join of one candidate wheel set and one Loan app snapshot."""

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


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _document(root: Path, name: str, reason: str) -> dict[str, object]:
    path = root / name
    if not path.is_file():
        raise LoanCandidateInputError(reason)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LoanCandidateInputError(reason) from exc
    if not isinstance(document, dict):
        raise LoanCandidateInputError(reason)
    return cast(dict[str, object], document)


def _relative(value: object, reason: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or value.startswith("/") or "\\" in value:
        raise LoanCandidateInputError(reason)
    path = PurePosixPath(value)
    if ".." in path.parts:
        raise LoanCandidateInputError(reason)
    return path


def _snapshot() -> dict[str, str]:
    """Read the reviewed, checked-in byte snapshot held outside the input root."""
    document = _document(_SNAPSHOT_ROOT, SNAPSHOT_NAME, "missing_app_snapshot")
    if document.get("format") != "codology.loan-app-snapshot/1":
        raise LoanCandidateInputError("wrong_app_snapshot_format")
    if document.get("revision") != EXPECTED_REVISION:
        raise LoanCandidateInputError("app_snapshot_revision_mismatch")
    records = document.get("files")
    if not isinstance(records, list):
        raise LoanCandidateInputError("invalid_app_snapshot")
    files: dict[str, str] = {}
    for item in cast(list[object], records):
        if not isinstance(item, dict):
            raise LoanCandidateInputError("invalid_app_snapshot")
        record_item = cast(dict[str, object], item)
        path = _relative(record_item.get("path"), "invalid_app_snapshot")
        digest = record_item.get("digest")
        if (
            path.as_posix() not in APP_FILES
            or not isinstance(digest, str)
            or not _DIGEST.fullmatch(digest)
        ):
            raise LoanCandidateInputError("invalid_app_snapshot")
        files[path.as_posix()] = digest
    if tuple(sorted(files)) != APP_FILES:
        raise LoanCandidateInputError("incomplete_app_snapshot")
    return files


def _roles(
    record: Mapping[str, object], files: Mapping[str, str], snapshot: Mapping[str, str]
) -> tuple[tuple[str, str], ...]:
    roles_record = record.get("roles")
    if not isinstance(roles_record, Mapping):
        raise LoanCandidateInputError("missing_role_pins")
    pins = cast(Mapping[str, object], roles_record)
    observed: dict[str, str] = {}
    for role, source in ROLE_FILES.items():
        value = pins.get(role)
        if not isinstance(value, str) or not _DIGEST.fullmatch(value):
            raise LoanCandidateInputError("missing_role_pin")
        if value != files[source] or value != snapshot[source]:
            raise LoanCandidateInputError("role_digest_mismatch")
        observed[role] = value
    return tuple(sorted(observed.items()))


def _app(
    root: Path, record: Mapping[str, object], snapshot: Mapping[str, str]
) -> tuple[Path, tuple[tuple[str, str], ...], tuple[tuple[str, str], ...], str]:
    relative = _relative(record.get("directory"), "missing_staged_app")
    app = root.joinpath(*relative.parts)
    if not app.is_dir():
        raise LoanCandidateInputError("missing_staged_app")
    entries = record.get("files")
    if not isinstance(entries, list):
        raise LoanCandidateInputError("invalid_app_pin")
    files: dict[str, str] = {}
    for item in cast(list[object], entries):
        if not isinstance(item, dict):
            raise LoanCandidateInputError("invalid_app_pin")
        record_item = cast(dict[str, object], item)
        path = _relative(record_item.get("artifact_path"), "invalid_app_pin")
        digest = record_item.get("digest")
        source = record_item.get("source")
        if (
            path.as_posix() not in APP_FILES
            or not isinstance(digest, str)
            or not _DIGEST.fullmatch(digest)
        ):
            raise LoanCandidateInputError("invalid_app_pin")
        if source != path.as_posix():
            raise LoanCandidateInputError("invalid_app_pin")
        staged = app.joinpath(*path.parts)
        if not staged.is_file():
            raise LoanCandidateInputError("missing_app_file")
        observed = _digest(staged.read_bytes())
        if observed != digest or observed != snapshot[path.as_posix()]:
            raise LoanCandidateInputError("app_digest_mismatch")
        files[path.as_posix()] = observed
    if tuple(sorted(files)) != APP_FILES:
        raise LoanCandidateInputError("incomplete_app_pin")
    roles = _roles(record, files, snapshot)
    fixture_digest = dict(roles)["fixture"]
    return app, tuple(sorted(files.items())), roles, fixture_digest


def _candidate(root: Path, record: Mapping[str, object]) -> tuple[CandidatePins, Path]:
    relative = _relative(record.get("wheelhouse"), "missing_wheelhouse")
    wheelhouse = root.joinpath(*relative.parts)
    if not wheelhouse.is_dir():
        raise LoanCandidateInputError("missing_wheelhouse")
    roots = record.get("roots")
    if roots != list(ROOTS):
        raise LoanCandidateInputError("missing_candidate_roots")
    if record.get("revision") != EXPECTED_REVISION:
        raise LoanCandidateInputError("wrong_revision")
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
        raise LoanCandidateInputError("invalid_candidate_pin") from exc
    if pins.provenance.revision != EXPECTED_REVISION:
        raise LoanCandidateInputError("wrong_revision")
    package_pins = [wheel for wheel in pins.wheels if wheel.kind == PACKAGE]
    if len(package_pins) != 1:
        raise LoanCandidateInputError("candidate_root_ambiguous")
    if package_pins[0].digest != EXPECTED_ROOT_DIGEST:
        raise LoanCandidateInputError("candidate_root_digest_mismatch")
    for wheel in pins.wheels:
        path = wheelhouse / wheel.filename
        if not path.is_file():
            raise LoanCandidateInputError("missing_candidate_wheel")
        if digest_path(path) != wheel.digest:
            raise LoanCandidateInputError("candidate_wheel_digest_mismatch")
    try:
        verify_artifact(
            wheelhouse / package_pins[0].filename,
            pins.provenance,
            trusted_digest=pins.provenance.digest,
        )
    except (ArtifactBuildError, ValueError) as exc:
        raise LoanCandidateInputError("candidate_provenance_mismatch") from exc
    return pins, wheelhouse


def load(root: Path) -> LoanCandidateInputs:
    """Rehash every trusted record before any admission, install or consumer run."""
    root = root.resolve()
    if not root.is_dir():
        raise LoanCandidateInputError("missing_input_root")
    config = _document(root, CONFIG_NAME, "missing_input_config")
    if config.get("format") != FORMAT:
        raise LoanCandidateInputError("wrong_input_format")
    if any(key in config for key in ("candidates", "variants")):
        raise LoanCandidateInputError("multiple_candidates")
    extras = config.get("extras")
    if not isinstance(extras, list) or tuple(cast(list[object], extras)) != EXTRAS:
        raise LoanCandidateInputError("wrong_extras")
    if config.get("revision") != EXPECTED_REVISION:
        raise LoanCandidateInputError("wrong_revision")
    app_record = config.get("app")
    if not isinstance(app_record, Mapping):
        raise LoanCandidateInputError("missing_app")
    app, app_files, roles, fixture_digest = _app(
        root, cast(Mapping[str, object], app_record), _snapshot()
    )
    candidate_record = config.get("candidate")
    if not isinstance(candidate_record, Mapping):
        raise LoanCandidateInputError("invalid_candidate_pin")
    pins, wheelhouse = _candidate(root, cast(Mapping[str, object], candidate_record))
    lock_path = root / LOCK_NAME
    if not lock_path.is_file() or _sha256(lock_path) != config.get("lock_digest"):
        raise LoanCandidateInputError("lock_digest_mismatch")
    return LoanCandidateInputs(
        root=root,
        candidate=pins,
        wheelhouse=wheelhouse,
        app=app,
        app_files=app_files,
        role_digests=roles,
        fixture_digest=fixture_digest,
        revision=EXPECTED_REVISION,
        extras=EXTRAS,
        roots=ROOTS,
    )


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _run(command: Sequence[str], cwd: Path) -> str:
    completed = subprocess.run(list(command), capture_output=True, text=True, check=False, cwd=cwd)
    if completed.returncode != 0:
        raise RuntimeError(
            "lab command failed: " + " ".join(command) + " | " + completed.stderr.strip()
        )
    return completed.stdout.strip()


def _materialize_source(source_root: Path) -> Path:
    """Check out the reviewed commit in an ignored, detached Git worktree."""
    source_root = source_root.resolve()
    observed = _run(
        ["git", "rev-parse", "--verify", f"{EXPECTED_REVISION}^{{commit}}"], source_root
    )
    if observed != EXPECTED_REVISION:
        raise RuntimeError("reviewed revision is not present in the source repository")
    source = source_root / ".tmp" / f"loan-source-{uuid.uuid4().hex[:10]}"
    if source.exists():
        raise RuntimeError("materialized source path already exists")
    source.parent.mkdir(parents=True, exist_ok=True)
    _run(
        ["git", "worktree", "add", "--detach", "--quiet", str(source), EXPECTED_REVISION],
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


def _check_revision(source_root: Path) -> None:
    """Verify the materialized source is exactly the clean reviewed revision."""
    observed = _run(["git", "rev-parse", "HEAD"], source_root)
    if observed != EXPECTED_REVISION:
        raise RuntimeError("provisioning source is not the reviewed revision")
    dirty = _run(["git", "status", "--porcelain"], source_root)
    if dirty:
        raise RuntimeError("provisioning source has uncommitted changes")


def _build_root(source_root: Path, output: Path, revision: str) -> tuple[Path, ArtifactProvenance]:
    output.mkdir(parents=True)
    _run(
        ["uv", "build", "--wheel", "--offline", "--out-dir", str(output), str(source_root)],
        source_root,
    )
    wheels = list(output.glob("*.whl"))
    if len(wheels) != 1:
        raise RuntimeError("offline root build did not produce exactly one wheel")
    wheel = wheels[0]
    closure = load_lock_closure(source_root / "uv.lock", list(ROOTS), extras=list(EXTRAS))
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


def _dependency_pins(
    source_root: Path, source_wheelhouse: Path, output_wheelhouse: Path
) -> tuple[WheelPin, ...]:
    lock_path = source_root / "uv.lock"
    lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    records = {str(item["name"]): item for item in lock["package"]}
    closure = load_lock_closure(lock_path, list(ROOTS), extras=list(EXTRAS))
    pins: list[WheelPin] = []
    output_wheelhouse.mkdir(parents=True)
    for component in closure:
        record = records[component.name]
        compatible: list[tuple[Path, str]] = []
        for wheel in record.get("wheels", []):
            filename = Path(urlparse(str(wheel["url"])).path).name
            source = source_wheelhouse / filename
            digest = str(wheel["hash"])
            if source.is_file() and wheel_matches_platform(filename) and _sha256(source) == digest:
                compatible.append((source, digest))
        if len(compatible) != 1:
            raise RuntimeError(f"expected one locally available locked wheel for {component.name}")
        source, digest = compatible[0]
        destination = output_wheelhouse / source.name
        shutil.copy2(source, destination)
        kind = DEPENDENCY if component.kind == DEPENDENCY else TRANSITIVE
        pins.append(WheelPin(component.name, component.version, kind, destination.name, digest))
    return tuple(pins)


def _stage_app(
    source_root: Path, app: Path, snapshot: Mapping[str, str]
) -> tuple[list[dict[str, object]], dict[str, str]]:
    manifest: list[dict[str, object]] = []
    roles: dict[str, str] = {}
    for name in APP_FILES:
        original = source_root / name
        digest = _sha256(original)
        if digest != snapshot[name]:
            raise RuntimeError("reviewed loan application bytes changed: " + name)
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
        for role, source in ROLE_FILES.items():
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


def provision(
    root: Path,
    source_root: Path,
    dependency_wheelhouse: Path,
    *,
    revision: str = EXPECTED_REVISION,
) -> Path:
    """Build one pinned candidate and stage the reviewed Loan app from local inputs."""
    source_root = source_root.resolve()
    dependency_wheelhouse = dependency_wheelhouse.resolve()
    root = root.resolve()
    if revision != EXPECTED_REVISION or not dependency_wheelhouse.is_dir() or root.exists():
        raise ValueError(
            "provisioning needs the reviewed revision, a local wheelhouse and a new root"
        )
    if not source_root.is_dir():
        raise ValueError("provisioning source is missing")
    source = _materialize_source(source_root)
    try:
        return _provision_from(root, source, source_root, dependency_wheelhouse, revision)
    finally:
        _discard_source(source_root, source)


def _provision_from(
    root: Path, source_root: Path, app_source: Path, dependency_wheelhouse: Path, revision: str
) -> Path:
    """Build from the materialized revision; stage app bytes only from the pinned snapshot."""
    _check_revision(source_root)
    snapshot = _snapshot()
    root.mkdir(parents=True)

    builds = [_build_root(source_root, root / f"root-{label}", revision) for label in ("a", "b")]
    wheel, provenance = builds[0]
    if provenance.digest != builds[1][1].digest or provenance.files != builds[1][1].files:
        raise RuntimeError("independent offline root builds produced different bytes")
    if provenance.digest != EXPECTED_ROOT_DIGEST:
        raise RuntimeError("reviewed wheel digest differs from the recorded candidate proof")

    wheelhouse = root / "wheelhouse"
    dependency_pins = _dependency_pins(source_root, dependency_wheelhouse, wheelhouse)
    shutil.copy2(wheel, wheelhouse / wheel.name)
    shutil.copy2(wheel.with_name(wheel.name + ".provenance.json"), root)

    app = root / "app"
    manifest, roles = _stage_app(app_source, app, snapshot)

    candidate = {
        "ref": ArtifactRef(WHEEL, "codology", provenance.version).to_dict(),
        "revision": revision,
        "provenance": provenance.to_dict(),
        "roots": list(ROOTS),
        "wheelhouse": "wheelhouse",
        "wheels": [
            _wheel_pin_record(
                WheelPin("codology", provenance.version, PACKAGE, wheel.name, provenance.digest)
            ),
            *(_wheel_pin_record(item) for item in dependency_pins),
        ],
    }
    uv_version = _run(["uv", "--version"], source_root).split()[1]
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
    shutil.copy2(source_root / LOCK_NAME, root / LOCK_NAME)
    lock_digest = _sha256(source_root / LOCK_NAME)
    config = {
        "app": {"directory": "app", "files": manifest, "roles": roles},
        "candidate": candidate,
        "lock_digest": lock_digest,
        "extras": list(EXTRAS),
        "format": FORMAT,
        "profile": profile,
        "revision": revision,
    }
    config_path = root / CONFIG_NAME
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
            "dependency_pins": [_wheel_pin_record(item) for item in dependency_pins],
            "profile": profile,
            "app_pin": roles,
        },
    )
    for label in ("a", "b"):
        shutil.rmtree(root / f"root-{label}", ignore_errors=True)
    load(root)
    return config_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--dependency-wheelhouse", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(provision(args.output, args.source, args.dependency_wheelhouse))


if __name__ == "__main__":
    main()
