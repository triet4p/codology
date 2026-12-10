"""Trusted input contract for one pair of queue-contract app bundles.

A host config joins three independently held records: one exact candidate
wheel set built twice from the frozen base revision, a byte-pinned snapshot
of the baseline bundle, and a byte-pinned snapshot of the extended bundle.
Every record is rehashed from local files before any admission, installation
or consumer launch exists, so a missing or changed pin — a wheel, a
dependency, the lock file, or either bundle, including the two bundles
crossed into each other's stage — is refused at the input boundary rather
than rescued by a default, a package index or the checkout.

The provisioner is a lab tool: it materializes the frozen revision in a
detached worktree under the output root, builds the root wheel offline twice
there and compares the digests, copies only locked dependency wheels from an
already populated local wheelhouse, and stages both reviewed bundles beside
the candidate. It never writes a wheel into an installed environment's
import path and never makes ``examples/`` or ``tests/`` a runtime dependency
of the wheel.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import shutil
import subprocess
import tomllib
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

FORMAT: Literal["codology.inbox-contract-inputs/1"] = "codology.inbox-contract-inputs/1"
CONFIG_NAME = "inbox-contract-host.json"
LOCK_NAME = "uv.lock"
SNAPSHOT_NAME = "inbox_contract_app_snapshot.json"
EXPECTED_REVISION = "02115e504746884657b072fdc8533e8f6d2077db"
EXTRAS: tuple[str, ...] = ("host",)
ROOTS: tuple[str, ...] = ("argon2-cffi",)
BUNDLES: tuple[str, ...] = ("baseline", "extended")
BASELINE_FILES: tuple[str, ...] = (
    "examples/inbox_contract/__init__.py",
    "examples/inbox_contract/baseline.py",
    "examples/inbox_contract/contract.py",
    "examples/inbox_contract/request.py",
)
EXTENDED_FILES: tuple[str, ...] = (
    "examples/inbox_contract/__init__.py",
    "examples/inbox_contract/extended.py",
    "examples/inbox_contract/contract.py",
    "examples/inbox_contract/request.py",
)
BUNDLE_FILES: dict[str, tuple[str, ...]] = {
    "baseline": BASELINE_FILES,
    "extended": EXTENDED_FILES,
}

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_SNAPSHOT_ROOT = Path(__file__).resolve().parent


class InboxContractInputError(ValueError):
    """A trusted input record is missing, inconsistent or disagrees with real bytes."""

    def __init__(self, reason: str) -> None:
        super().__init__("inbox contract input refused: " + reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class BundleInputs:
    """One staged app bundle, rehashed against the checked-in snapshot."""

    app: Path
    files: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class InboxContractInputs:
    """The validated join of one candidate wheel set and two app bundles."""

    root: Path
    candidate: CandidatePins
    wheelhouse: Path
    bundles: dict[str, BundleInputs]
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
        raise InboxContractInputError(reason)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InboxContractInputError(reason) from exc
    if not isinstance(document, dict):
        raise InboxContractInputError(reason)
    return cast(dict[str, object], document)


def _relative(value: object, reason: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or value.startswith("/") or "\\" in value:
        raise InboxContractInputError(reason)
    path = PurePosixPath(value)
    if ".." in path.parts:
        raise InboxContractInputError(reason)
    return path


def _snapshot() -> dict[str, object]:
    """Read the checked-in trust snapshot held outside every input root."""
    document = _document(_SNAPSHOT_ROOT, SNAPSHOT_NAME, "missing_app_snapshot")
    if document.get("format") != "codology.inbox-contract-app-snapshot/1":
        raise InboxContractInputError("invalid_app_snapshot")
    if document.get("revision") != EXPECTED_REVISION:
        raise InboxContractInputError("app_snapshot_revision_mismatch")
    lock_digest = document.get("lock_digest")
    if not isinstance(lock_digest, str) or not _DIGEST.fullmatch(lock_digest):
        raise InboxContractInputError("invalid_app_snapshot")
    root_wheel_raw = document.get("root_wheel")
    if not isinstance(root_wheel_raw, Mapping):
        raise InboxContractInputError("invalid_app_snapshot")
    root_wheel: Mapping[str, object] = cast(Mapping[str, object], root_wheel_raw)
    wheel_name = root_wheel.get("filename")
    wheel_digest = root_wheel.get("digest")
    if (
        not isinstance(wheel_name, str)
        or not wheel_name.endswith(".whl")
        or not isinstance(wheel_digest, str)
        or not _DIGEST.fullmatch(wheel_digest)
    ):
        raise InboxContractInputError("invalid_app_snapshot")
    records_raw = document.get("bundles")
    records: Mapping[str, object] = cast(Mapping[str, object], records_raw)
    if not isinstance(records_raw, Mapping) or tuple(sorted(records)) != tuple(sorted(BUNDLES)):
        raise InboxContractInputError("incomplete_app_snapshot")
    bundles: dict[str, dict[str, str]] = {}
    for bundle in BUNDLES:
        entries = cast(Mapping[str, object], records[bundle]).get("files")
        if not isinstance(entries, list):
            raise InboxContractInputError("invalid_app_snapshot")
        files: dict[str, str] = {}
        for item in cast(list[object], entries):
            if not isinstance(item, dict):
                raise InboxContractInputError("invalid_app_snapshot")
            record_item = cast(dict[str, object], item)
            path = _relative(record_item.get("path"), "invalid_app_snapshot")
            digest = record_item.get("digest")
            if (
                path.as_posix() not in BUNDLE_FILES[bundle]
                or not isinstance(digest, str)
                or not _DIGEST.fullmatch(digest)
            ):
                raise InboxContractInputError("invalid_app_snapshot")
            files[path.as_posix()] = digest
        if tuple(sorted(files)) != tuple(sorted(BUNDLE_FILES[bundle])):
            raise InboxContractInputError("incomplete_app_snapshot")
        bundles[bundle] = files
    return {
        "lock_digest": lock_digest,
        "root_wheel": {"filename": wheel_name, "digest": wheel_digest},
        "bundles": bundles,
    }


def _app(
    root: Path,
    bundle: str,
    record: Mapping[str, object],
    snapshot_files: Mapping[str, str],
) -> BundleInputs:
    relative = _relative(record.get("directory"), "missing_staged_app")
    app = root.joinpath(*relative.parts)
    if not app.is_dir() or relative != PurePosixPath(f"app-{bundle}"):
        raise InboxContractInputError("missing_staged_app")
    entries = record.get("files")
    if not isinstance(entries, list):
        raise InboxContractInputError("invalid_bundle_pin")
    files: dict[str, str] = {}
    for item in cast(list[object], entries):
        if not isinstance(item, dict):
            raise InboxContractInputError("invalid_bundle_pin")
        record_item = cast(dict[str, object], item)
        path = _relative(record_item.get("artifact_path"), "invalid_bundle_pin")
        digest = record_item.get("digest")
        source = record_item.get("source")
        if path.as_posix() not in BUNDLE_FILES[bundle]:
            raise InboxContractInputError("bundle_mismatch")
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            raise InboxContractInputError("invalid_bundle_pin")
        if not isinstance(source, str) or not source.startswith("examples/inbox_contract/"):
            raise InboxContractInputError("invalid_bundle_pin")
        staged = app.joinpath(*path.parts)
        if not staged.is_file():
            raise InboxContractInputError("missing_app_file")
        observed = _digest(staged.read_bytes())
        if observed != digest or observed != snapshot_files[path.as_posix()]:
            raise InboxContractInputError("app_digest_mismatch")
        files[path.as_posix()] = observed
    if tuple(sorted(files)) != tuple(sorted(BUNDLE_FILES[bundle])):
        raise InboxContractInputError("incomplete_bundle_pin")
    staged_files = {
        path.relative_to(app).as_posix()
        for path in app.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }
    if staged_files != set(BUNDLE_FILES[bundle]):
        raise InboxContractInputError("bundle_mismatch")
    return BundleInputs(app=app, files=tuple(sorted(files.items())))


def _candidate(
    root: Path, record: Mapping[str, object], snapshot: Mapping[str, object]
) -> tuple[CandidatePins, Path]:
    relative = _relative(record.get("wheelhouse"), "missing_wheelhouse")
    wheelhouse = root.joinpath(*relative.parts)
    if not wheelhouse.is_dir():
        raise InboxContractInputError("missing_wheelhouse")
    roots = record.get("roots")
    if roots != list(ROOTS):
        raise InboxContractInputError("missing_candidate_roots")
    if record.get("revision") != EXPECTED_REVISION:
        raise InboxContractInputError("wrong_revision")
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
        raise InboxContractInputError("invalid_candidate_pin") from exc
    if pins.provenance.revision != EXPECTED_REVISION:
        raise InboxContractInputError("wrong_revision")
    package_pins = [wheel for wheel in pins.wheels if wheel.kind == PACKAGE]
    if len(package_pins) != 1:
        raise InboxContractInputError("candidate_root_ambiguous")
    root_wheel = cast(Mapping[str, object], snapshot["root_wheel"])
    if (
        package_pins[0].filename != root_wheel["filename"]
        or package_pins[0].digest != root_wheel["digest"]
        or pins.provenance.digest != root_wheel["digest"]
    ):
        raise InboxContractInputError("candidate_wheel_digest_mismatch")
    pin_names = {wheel.filename for wheel in pins.wheels}
    on_disk = {path.name for path in wheelhouse.glob("*.whl")}
    if on_disk - pin_names:
        raise InboxContractInputError("extra_candidate_wheel")
    for wheel in pins.wheels:
        path = wheelhouse / wheel.filename
        if not path.is_file():
            raise InboxContractInputError("missing_candidate_wheel")
        if digest_path(path) != wheel.digest:
            raise InboxContractInputError("candidate_wheel_digest_mismatch")
    try:
        verify_artifact(
            wheelhouse / package_pins[0].filename,
            pins.provenance,
            trusted_digest=pins.provenance.digest,
        )
    except (ArtifactBuildError, ValueError) as exc:
        raise InboxContractInputError("candidate_provenance_mismatch") from exc
    return pins, wheelhouse


def load(root: Path) -> InboxContractInputs:
    """Rehash every trusted record before any admission, install or consumer run."""
    root = root.resolve()
    if not root.is_dir():
        raise InboxContractInputError("missing_input_root")
    config = _document(root, CONFIG_NAME, "missing_input_config")
    if config.get("format") != FORMAT:
        raise InboxContractInputError("wrong_input_format")
    if any(key in config for key in ("candidates", "variants")):
        raise InboxContractInputError("multiple_candidates")
    extras = config.get("extras")
    if not isinstance(extras, list) or tuple(cast(list[object], extras)) != EXTRAS:
        raise InboxContractInputError("wrong_extras")
    if config.get("revision") != EXPECTED_REVISION:
        raise InboxContractInputError("wrong_revision")
    snapshot = _snapshot()
    lock_path = root / LOCK_NAME
    if (
        not lock_path.is_file()
        or _sha256(lock_path) != config.get("lock_digest")
        or _sha256(lock_path) != snapshot["lock_digest"]
    ):
        raise InboxContractInputError("lock_digest_mismatch")
    bundles_raw = config.get("bundles")
    bundles_record: Mapping[str, object] = cast(Mapping[str, object], bundles_raw)
    if not isinstance(bundles_raw, Mapping) or tuple(sorted(bundles_record)) != tuple(
        sorted(BUNDLES)
    ):
        raise InboxContractInputError("missing_bundle")
    snapshot_bundles = cast(Mapping[str, Mapping[str, str]], snapshot["bundles"])
    bundles = {
        bundle: _app(
            root,
            bundle,
            cast(Mapping[str, object], bundles_record[bundle])
            if isinstance(bundles_record[bundle], Mapping)
            else {},
            snapshot_bundles[bundle],
        )
        for bundle in BUNDLES
    }
    candidate_record = config.get("candidate")
    if not isinstance(candidate_record, Mapping):
        raise InboxContractInputError("invalid_candidate_pin")
    pins, wheelhouse = _candidate(root, cast(Mapping[str, object], candidate_record), snapshot)
    return InboxContractInputs(
        root=root,
        candidate=pins,
        wheelhouse=wheelhouse,
        bundles=bundles,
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


def _stage_bundle(
    source_root: Path, bundle: str, app: Path, snapshot_files: Mapping[str, str]
) -> list[dict[str, object]]:
    manifest: list[dict[str, object]] = []
    for name in BUNDLE_FILES[bundle]:
        original = source_root / name
        digest = _sha256(original)
        if digest != snapshot_files[name]:
            raise RuntimeError("reviewed application bytes changed: " + name)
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
    return manifest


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
    """Build one pinned candidate and stage both reviewed bundles from local inputs."""
    source_root = source_root.resolve()
    dependency_wheelhouse = dependency_wheelhouse.resolve()
    root = root.resolve()
    if revision != EXPECTED_REVISION or not dependency_wheelhouse.is_dir() or root.exists():
        raise ValueError(
            "provisioning needs the reviewed revision, a local wheelhouse and a new root"
        )
    if not source_root.is_dir():
        raise ValueError("provisioning source is missing")
    snapshot = _snapshot()
    snapshot_bundles = cast(Mapping[str, Mapping[str, str]], snapshot["bundles"])
    root_wheel = cast(Mapping[str, object], snapshot["root_wheel"])
    _run(["git", "rev-parse", "--verify", revision + "^{commit}"], source_root)
    root.mkdir(parents=True)
    worktree = root / "source"
    try:
        _run(
            ["git", "worktree", "add", "--detach", str(worktree), revision],
            source_root,
        )
        if _run(["git", "status", "--porcelain"], worktree):
            raise RuntimeError("materialized base revision is not clean")
        builds = [_build_root(worktree, root / f"root-{label}", revision) for label in ("a", "b")]
        wheel, provenance = builds[0]
        if provenance.digest != builds[1][1].digest or provenance.files != builds[1][1].files:
            raise RuntimeError("independent offline root builds produced different bytes")
        if wheel.name != root_wheel["filename"] or provenance.digest != root_wheel["digest"]:
            raise RuntimeError("rebuilt root wheel does not match the pinned digest")

        wheelhouse = root / "wheelhouse"
        dependency_pins = _dependency_pins(worktree, dependency_wheelhouse, wheelhouse)
        shutil.copy2(wheel, wheelhouse / wheel.name)
        shutil.copy2(wheel.with_name(wheel.name + ".provenance.json"), root)

        bundle_records: dict[str, object] = {}
        bundle_observation: dict[str, object] = {}
        for bundle in BUNDLES:
            app = root / f"app-{bundle}"
            manifest = _stage_bundle(source_root, bundle, app, snapshot_bundles[bundle])
            bundle_records[bundle] = {"directory": f"app-{bundle}", "files": manifest}
            bundle_observation[bundle] = [
                {"path": item["artifact_path"], "digest": item["digest"]} for item in manifest
            ]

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
        uv_version = _run(["uv", "--version"], worktree).split()[-1]
        profile = {
            "platform": (
                "win_amd64"
                if platform.system() == "Windows"
                and platform.machine().lower() in ("amd64", "x86_64")
                else f"{platform.system().lower()}_{platform.machine().lower()}"
            ),
            "python": platform.python_version(),
            "uv": uv_version,
        }
        shutil.copy2(worktree / LOCK_NAME, root / LOCK_NAME)
        lock_digest = _sha256(worktree / LOCK_NAME)
        if lock_digest != snapshot["lock_digest"]:
            raise RuntimeError("base lock file does not match the pinned digest")
        config = {
            "bundles": bundle_records,
            "candidate": candidate,
            "lock_digest": lock_digest,
            "extras": list(EXTRAS),
            "format": FORMAT,
            "profile": profile,
            "revision": revision,
        }
        config_path = root / CONFIG_NAME
        _write_json(config_path, config)
        _write_json(
            root / "build-observation.json",
            {
                "baseline_revision": revision,
                "root_builds": [
                    {"digest": item[1].digest, "path": str(item[0].relative_to(root))}
                    for item in builds
                ],
                "dependency_pins": [_wheel_pin_record(item) for item in dependency_pins],
                "lock_digest": lock_digest,
                "root_wheel_digest": provenance.digest,
                "bundles": bundle_observation,
            },
        )
    finally:
        if worktree.exists():
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(worktree)],
                capture_output=True,
                text=True,
                check=False,
                cwd=source_root,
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
    parser.add_argument("--revision", default=EXPECTED_REVISION)
    args = parser.parse_args()
    print(provision(args.output, args.source, args.dependency_wheelhouse, revision=args.revision))


if __name__ == "__main__":
    main()
