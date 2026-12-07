"""Admit one exact local candidate wheel set against separate trusted pins.

The seam accepts an explicit candidate reference, a provenance record held
outside the wheelhouse and a per-wheel pin set covering the root wheel plus its
complete dependency closure. Pins are cross-checked with the selected profile
closure in the project lock, then with the local wheel bytes. Missing, extra,
duplicate, wrong-platform or byte-changed wheels are refused before anything is
installed or imported.

Admission copies the verified bytes into a dedicated directory and writes a
hash-pinned installer input there, so a later change to the staging wheelhouse
cannot alter what the installer consumes. No index is contacted and no new
registry, publication format or download service is created.
"""

from __future__ import annotations

import io
import re
import shutil
import tempfile
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from codology.artifacts.build import (
    WHEEL,
    ArtifactBuildError,
    ArtifactProvenance,
    PinnedComponent,
    digest_bytes,
    load_lock_closure,
    verify_artifact,
)
from codology.artifacts.channel import ArtifactRef
from codology.artifacts.wheels import (
    WheelName,
    canonical_distribution_name,
    parse_wheel_filename,
    wheel_matches_platform,
)

PACKAGE: Final = "package"
DEPENDENCY: Final = "dependency"
TRANSITIVE: Final = "transitive"

_DIGEST_PATTERN: Final = re.compile(r"sha256:[0-9a-f]{64}")
_NAME_LINE: Final = re.compile(r"^Name:\s*(\S.*?)\s*$", re.MULTILINE | re.IGNORECASE)
_VERSION_LINE: Final = re.compile(r"^Version:\s*(\S+)\s*$", re.MULTILINE | re.IGNORECASE)


class CandidateAdmissionError(ValueError):
    """The local candidate wheel set cannot be admitted under its pins."""


@dataclass(frozen=True, slots=True)
class WheelPin:
    """An externally established expectation for one exact wheel file."""

    name: str
    version: str
    kind: str
    filename: str
    digest: str

    def __post_init__(self) -> None:
        if not self.name or not self.version or not self.filename:
            raise CandidateAdmissionError("wheel pin is incomplete")
        if self.kind not in (PACKAGE, DEPENDENCY, TRANSITIVE):
            raise CandidateAdmissionError("wheel pin has an unknown component kind")
        if (
            self.filename != self.filename.replace("/", "")
            or self.filename != self.filename.replace("\\", "")
            or not self.filename.lower().endswith(".whl")
        ):
            raise CandidateAdmissionError("wheel pin has no plain wheel filename")
        if not _DIGEST_PATTERN.fullmatch(self.digest):
            raise CandidateAdmissionError("wheel pin has no SHA-256 digest")


@dataclass(frozen=True, slots=True)
class CandidatePins:
    """The trusted identity of one candidate and every wheel it needs."""

    ref: ArtifactRef
    revision: str
    provenance: ArtifactProvenance
    wheels: tuple[WheelPin, ...]


@dataclass(frozen=True, slots=True)
class AdmittedWheel:
    """One verified wheel inside the admitted candidate set."""

    name: str
    version: str
    kind: str
    filename: str
    digest: str
    path: Path


@dataclass(frozen=True, slots=True)
class CandidateAdmission:
    """The verified candidate set and the input an installer may consume."""

    ref: ArtifactRef
    revision: str
    provenance: ArtifactProvenance
    inventory: tuple[AdmittedWheel, ...]
    directory: Path
    requirements_path: Path


def _key(name: str, version: str) -> tuple[str, str]:
    return (canonical_distribution_name(name), version)


def _root_pin(pins: CandidatePins) -> WheelPin:
    roots = [item for item in pins.wheels if item.kind == PACKAGE]
    if len(roots) != 1:
        raise CandidateAdmissionError("candidate pins must name exactly one root wheel")
    return roots[0]


def _check_pin_set(pins: CandidatePins) -> WheelPin:
    if pins.ref.kind != WHEEL:
        raise CandidateAdmissionError("candidate reference is not a wheel")
    if not pins.revision:
        raise CandidateAdmissionError("candidate pins have no revision")
    provenance = pins.provenance
    if provenance.kind != WHEEL:
        raise CandidateAdmissionError("candidate provenance is not for a wheel")
    if (
        _key(provenance.name, provenance.version) != _key(pins.ref.name, pins.ref.version)
        or provenance.revision != pins.revision
    ):
        raise CandidateAdmissionError("candidate provenance disagrees with the reference")
    root = _root_pin(pins)
    if _key(root.name, root.version) != _key(pins.ref.name, pins.ref.version):
        raise CandidateAdmissionError("root wheel pin disagrees with the reference")
    if root.digest != provenance.digest:
        raise CandidateAdmissionError("root wheel pin disagrees with provenance")

    seen: set[tuple[str, str]] = set()
    seen_names: set[str] = set()
    for pin in pins.wheels:
        identity = _key(pin.name, pin.version)
        name = canonical_distribution_name(pin.name)
        if identity in seen or name in seen_names:
            raise CandidateAdmissionError("candidate pins repeat a wheel")
        seen.add(identity)
        seen_names.add(name)

    closure_identities: set[tuple[str, str]] = set()
    closure_names: set[str] = set()
    for component in provenance.closure:
        identity = _key(component.name, component.version)
        name = canonical_distribution_name(component.name)
        if identity in closure_identities or name in closure_names:
            raise CandidateAdmissionError("candidate provenance closure repeats a wheel")
        closure_identities.add(identity)
        closure_names.add(name)

    dependencies = {
        _key(item.name, item.version): item for item in pins.wheels if item.kind != PACKAGE
    }
    closure = {_key(item.name, item.version): item for item in provenance.closure}
    missing = set(closure) - set(dependencies)
    extra = set(dependencies) - set(closure)
    if missing or extra:
        raise CandidateAdmissionError("candidate pins do not cover the provenance closure")
    for identity, component in closure.items():
        pin = dependencies[identity]
        if (
            pin.kind != component.kind
            or pin.version != component.version
            or pin.digest != component.digest
        ):
            raise CandidateAdmissionError("candidate pin disagrees with provenance closure")
    if _key(pins.ref.name, pins.ref.version) in closure:
        raise CandidateAdmissionError("candidate closure repeats the root wheel")
    return root


def _check_lock(pins: CandidatePins, locked: Sequence[PinnedComponent]) -> None:
    pinned = {_key(item.name, item.version): item for item in pins.wheels if item.kind != PACKAGE}
    resolved = {_key(item.name, item.version): item for item in locked}
    if set(pinned) != set(resolved):
        raise CandidateAdmissionError("candidate pins do not match the selected profile")
    for identity, component in resolved.items():
        pin = pinned[identity]
        if (
            pin.version != component.version
            or pin.kind != component.kind
            or pin.digest != component.digest
        ):
            raise CandidateAdmissionError("candidate pin disagrees with the profile lock")


def _scan_wheelhouse(wheelhouse: Path, pins: CandidatePins) -> dict[str, tuple[WheelName, Path]]:
    if not wheelhouse.is_dir():
        raise CandidateAdmissionError("candidate wheelhouse is absent")
    files = sorted(
        path
        for path in wheelhouse.iterdir()
        if path.is_file() and path.name.lower().endswith(".whl")
    )
    if not files:
        raise CandidateAdmissionError("candidate wheelhouse has no wheels")
    found: dict[str, tuple[WheelName, Path]] = {}
    for path in files:
        try:
            parsed = parse_wheel_filename(path.name)
        except ValueError as exc:
            raise CandidateAdmissionError("candidate wheelhouse holds a malformed wheel") from exc
        if not wheel_matches_platform(path.name):
            raise CandidateAdmissionError("candidate wheel does not match this host")
        if parsed.name in found:
            raise CandidateAdmissionError("candidate wheelhouse repeats a distribution")
        found[parsed.name] = (parsed, path)

    pinned = {canonical_distribution_name(item.name): item for item in pins.wheels}
    if set(found) != set(pinned):
        raise CandidateAdmissionError("candidate wheelhouse does not match its pins")
    for name, pin in pinned.items():
        parsed, path = found[name]
        if parsed.version != pin.version or path.name != pin.filename:
            raise CandidateAdmissionError("candidate wheel filename disagrees with its pin")
    return found


def _metadata_fields(data: bytes) -> tuple[str, str]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            records = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
            if len(records) != 1:
                raise CandidateAdmissionError("wheel has no single metadata record")
            text = archive.read(records[0]).decode("utf-8")
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError) as exc:
        raise CandidateAdmissionError("wheel payload cannot be read") from exc
    name = _NAME_LINE.search(text)
    version = _VERSION_LINE.search(text)
    if name is None or version is None:
        raise CandidateAdmissionError("wheel metadata has no name or version")
    return name.group(1), version.group(1)


def _admit_wheel(pin: WheelPin, source: Path, wheels_dir: Path) -> AdmittedWheel:
    data = source.read_bytes()
    if digest_bytes(data) != pin.digest:
        raise CandidateAdmissionError("candidate wheel bytes disagree with their pin")
    name, version = _metadata_fields(data)
    if _key(name, version) != _key(pin.name, pin.version):
        raise CandidateAdmissionError("candidate wheel metadata disagrees with its pin")
    target = wheels_dir / pin.filename
    with target.open("xb") as stream:
        stream.write(data)
    return AdmittedWheel(pin.name, pin.version, pin.kind, pin.filename, pin.digest, target)


def admit_candidate(
    pins: CandidatePins,
    *,
    wheelhouse: Path,
    destination: Path,
    lock_path: Path,
    roots: Sequence[str],
    extras: Sequence[str] = (),
) -> CandidateAdmission:
    """Admit the exact local wheel set and write its pinned installer input."""
    root = _check_pin_set(pins)
    try:
        locked = load_lock_closure(lock_path, roots, extras)
    except ArtifactBuildError as exc:
        raise CandidateAdmissionError("selected profile closure is not pinned") from exc
    _check_lock(pins, locked)
    found = _scan_wheelhouse(wheelhouse, pins)

    target = destination.resolve()
    if target.exists():
        raise CandidateAdmissionError("admission destination already exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{target.name}-", dir=target.parent))
    try:
        wheels_dir = temporary / "wheels"
        wheels_dir.mkdir()
        inventory: list[AdmittedWheel] = []
        for pin in [root, *(item for item in pins.wheels if item.kind != PACKAGE)]:
            _, source = found[canonical_distribution_name(pin.name)]
            inventory.append(_admit_wheel(pin, source, wheels_dir))
        try:
            verify_artifact(
                wheels_dir / root.filename,
                pins.provenance,
                trusted_digest=root.digest,
            )
        except ArtifactBuildError as exc:
            raise CandidateAdmissionError("root wheel disagrees with its provenance") from exc

        requirements = temporary / "requirements.txt"
        lines = [f"{target / 'wheels' / item.filename} --hash={item.digest}" for item in inventory]
        requirements.write_text("\n".join(lines) + "\n", encoding="utf-8")
        temporary.rename(target)
        inventory = [replace(item, path=target / "wheels" / item.filename) for item in inventory]
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return CandidateAdmission(
        ref=pins.ref,
        revision=pins.revision,
        provenance=pins.provenance,
        inventory=tuple(inventory),
        directory=target,
        requirements_path=target / "requirements.txt",
    )


__all__ = [
    "AdmittedWheel",
    "CandidateAdmission",
    "CandidateAdmissionError",
    "CandidatePins",
    "DEPENDENCY",
    "PACKAGE",
    "TRANSITIVE",
    "WheelPin",
    "admit_candidate",
]
