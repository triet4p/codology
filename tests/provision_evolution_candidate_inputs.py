"""Provision two offline Procurement–Finance candidate bundles from locked inputs."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import cast
from urllib.parse import urlparse

from codology.artifacts.build import (
    PROVENANCE_FORMAT,
    WHEEL,
    ArtifactProvenance,
    PinnedComponent,
    archive_files,
    artifact_version,
    build_ontology,
    digest_path,
    load_lock_closure,
    write_provenance,
)
from codology.artifacts.candidate import (
    DEPENDENCY,
    PACKAGE,
    TRANSITIVE,
    WheelPin,
)
from codology.artifacts.wheels import wheel_matches_platform

BASELINE = "7876be59d4938ef8cc5bd1f77faf5fe07e1b09ea"
_ROOT_SOURCES = {
    "atomic_approval": (
        "__init__.py",
        "consumer.py",
        "database.py",
        "wiring.py",
    ),
    "procurement_finance": (
        "__init__.py",
        "common.py",
        "finance.py",
        "model.py",
        "procurement.py",
        "runtime.py",
    ),
    "evolution_candidate": ("__init__.py",),
}


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _wheel_pin_record(pin: WheelPin) -> dict[str, str]:
    return {
        "name": pin.name,
        "version": pin.version,
        "kind": pin.kind,
        "filename": pin.filename,
        "digest": pin.digest,
    }


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _copy_sources(
    source_root: Path,
    stage: Path,
    fixture: str,
) -> list[dict[str, object]]:
    stage.mkdir(parents=True)
    source_files: dict[str, tuple[str, ...]] = dict(_ROOT_SOURCES)
    source_files["evolution_candidate"] = (*source_files["evolution_candidate"], fixture + ".py")
    manifest: list[dict[str, object]] = []
    for package, filenames in source_files.items():
        for filename in filenames:
            relative = Path(package) / filename
            original = source_root / "examples" / relative
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, target)
            manifest.append(
                {
                    "source": str(Path("examples") / relative).replace("\\", "/"),
                    "artifact_path": relative.as_posix(),
                    "digest": _sha256(target),
                    "size": target.stat().st_size,
                }
            )
    return manifest


def _build_domain(
    source_root: Path,
    output: Path,
    *,
    version: str,
    fixture: str,
    baseline_revision: str,
    root_pin: PinnedComponent,
    closure: tuple[PinnedComponent, ...],
) -> tuple[Path, ArtifactProvenance, list[dict[str, object]]]:
    stage = output / "source"
    manifest = _copy_sources(source_root, stage, fixture)
    snapshot = {
        "baseline_revision": baseline_revision,
        "candidate_version": version,
        "files": sorted(manifest, key=lambda item: str(item["artifact_path"])),
    }
    source_digest = hashlib.sha256(
        json.dumps(snapshot, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).hexdigest()
    revision = "fixture-source-sha256:" + source_digest
    modules = [
        f"{package}/{filename}"
        for package, filenames in {
            **_ROOT_SOURCES,
            "evolution_candidate": (*_ROOT_SOURCES["evolution_candidate"], fixture + ".py"),
        }.items()
        for filename in filenames
    ]
    artifact, provenance = build_ontology(
        stage,
        modules,
        output / "artifacts",
        name="procurement-finance",
        version=version,
        revision=revision,
        closure=closure,
        package=root_pin,
    )
    return (
        artifact,
        provenance,
        [
            {"candidate_version": version, "source_digest": source_digest, **item}
            for item in cast(list[dict[str, object]], snapshot["files"])
        ],
    )


def _build_root(source_root: Path, output: Path, revision: str) -> tuple[Path, ArtifactProvenance]:
    output.mkdir(parents=True)
    completed = subprocess.run(
        ["uv", "build", "--wheel", "--offline", "--out-dir", str(output), str(source_root)],
        capture_output=True,
        text=True,
        check=False,
        cwd=source_root,
    )
    if completed.returncode != 0:
        raise RuntimeError("offline root wheel build failed: " + completed.stderr.strip())
    wheels = list(output.glob("*.whl"))
    if len(wheels) != 1:
        raise RuntimeError("offline root build did not produce exactly one wheel")
    wheel = wheels[0]
    lock_closure = load_lock_closure(source_root / "uv.lock", ["argon2-cffi"], extras=["host"])
    provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=WHEEL,
        name="codology",
        version=artifact_version(wheel, WHEEL),
        digest=digest_path(wheel),
        revision=revision,
        files=archive_files(wheel, WHEEL),
        closure=lock_closure,
    )
    write_provenance(wheel.with_name(wheel.name + ".provenance.json"), provenance)
    return wheel, provenance


def _copy_dependencies(
    source_root: Path,
    source_wheelhouse: Path,
    output_wheelhouse: Path,
) -> tuple[WheelPin, ...]:
    lock_path = source_root / "uv.lock"
    lock: dict[str, object] = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    packages = cast(list[dict[str, object]], lock["package"])
    records = {str(item["name"]): item for item in packages}
    closure = load_lock_closure(lock_path, ["argon2-cffi"], extras=["host"])
    pins: list[WheelPin] = []
    output_wheelhouse.mkdir(parents=True)
    for component in closure:
        record = records[component.name]
        compatible: list[tuple[Path, str]] = []
        for wheel in cast(list[dict[str, object]], record.get("wheels", [])):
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


def provision(source_root: Path, dependency_wheelhouse: Path, output_root: Path) -> Path:
    source_root = source_root.resolve()
    dependency_wheelhouse = dependency_wheelhouse.resolve()
    output_root = output_root.resolve()
    if not output_root.is_relative_to(source_root) or output_root.exists():
        raise ValueError("output must be a new directory inside the source workspace")
    output_root.mkdir(parents=True)

    roots: list[tuple[Path, ArtifactProvenance]] = []
    for label in ("a", "b"):
        roots.append(_build_root(source_root, output_root / f"root-{label}", BASELINE))
    root_path_a, root_provenance_a = roots[0]
    _root_path_b, root_provenance_b = roots[1]
    if root_provenance_a.digest != root_provenance_b.digest:
        raise RuntimeError("independent offline root builds produced different wheel bytes")
    if root_provenance_a.files != root_provenance_b.files:
        raise RuntimeError("independent offline root builds have different file inventories")

    root_pin = PinnedComponent(
        "codology", root_provenance_a.version, PACKAGE, root_provenance_a.digest
    )
    dependency_pins = _copy_dependencies(
        source_root,
        dependency_wheelhouse,
        output_root / "wheelhouse",
    )
    shutil.copy2(root_path_a, output_root / "wheelhouse" / root_path_a.name)
    shutil.copy2(root_path_a.with_name(root_path_a.name + ".provenance.json"), output_root)
    closure = (
        root_pin,
        *load_lock_closure(source_root / "uv.lock", ["argon2-cffi"], extras=["host"]),
    )

    sources: list[dict[str, object]] = []
    candidates: list[dict[str, object]] = []
    for version, fixture in (("1.0.0", "b1"), ("2.0.0", "b2")):
        builds: list[tuple[Path, ArtifactProvenance, list[dict[str, object]]]] = []
        for label in ("a", "b"):
            builds.append(
                _build_domain(
                    source_root,
                    output_root / f"domain-{fixture}-{label}",
                    version=version,
                    fixture=fixture,
                    baseline_revision=BASELINE,
                    root_pin=root_pin,
                    closure=closure,
                )
            )
        artifact_a, provenance_a, source_manifest = builds[0]
        _artifact_b, provenance_b, _ = builds[1]
        if provenance_a.digest != provenance_b.digest or provenance_a.files != provenance_b.files:
            raise RuntimeError(f"independent {version} domain builds produced different bytes")
        destination = output_root / artifact_a.name
        shutil.copy2(artifact_a, destination)
        provenance_path = artifact_a.with_name(artifact_a.name + ".provenance.json")
        shutil.copy2(provenance_path, output_root / provenance_path.name)
        sources.extend(source_manifest)
        candidates.append(
            {
                "domain_version": version,
                "domain": {
                    "filename": destination.name,
                    "digest": provenance_a.digest,
                    "provenance": provenance_a.to_dict(),
                    "independent_build_digest": provenance_b.digest,
                },
            }
        )

    consumer = source_root / "examples" / "atomic_approval" / "consumer.py"
    root_record = {
        "filename": root_path_a.name,
        "ref": {"kind": WHEEL, "name": "codology", "version": root_provenance_a.version},
        "revision": BASELINE,
        "provenance": root_provenance_a.to_dict(),
        "wheels": [
            _wheel_pin_record(
                WheelPin(
                    "codology",
                    root_provenance_a.version,
                    PACKAGE,
                    root_path_a.name,
                    root_provenance_a.digest,
                )
            ),
            *(_wheel_pin_record(item) for item in dependency_pins),
        ],
    }
    uv_version = subprocess.run(
        ["uv", "--version"], capture_output=True, text=True, check=True
    ).stdout.split()[1]
    profile = {
        "python": platform.python_version(),
        "platform": (
            "win_amd64"
            if platform.system() == "Windows" and platform.machine().lower() in ("amd64", "x86_64")
            else f"{platform.system().lower()}_{platform.machine().lower()}"
        ),
        "uv": uv_version,
    }
    trust = {
        "revision": BASELINE,
        "profile": profile,
        "root": root_record,
        "consumer_sha256": hashlib.sha256(consumer.read_bytes()).hexdigest(),
        "candidates": candidates,
    }
    source_manifest_path = output_root / "source-manifest.json"
    _write_json(source_manifest_path, sources)
    _write_json(output_root / "candidate-trust.json", trust)
    _write_json(
        output_root / "build-observation.json",
        {
            "baseline_revision": BASELINE,
            "root_builds": [
                {"path": str(path.relative_to(output_root)), "digest": provenance.digest}
                for path, provenance in roots
            ],
            "domain_builds": [
                {
                    "domain_version": candidate["domain_version"],
                    "digest": cast(dict[str, object], candidate["domain"])["digest"],
                    "independent_digest": cast(dict[str, object], candidate["domain"])[
                        "independent_build_digest"
                    ],
                }
                for candidate in candidates
            ],
            "source_manifest_sha256": hashlib.sha256(source_manifest_path.read_bytes()).hexdigest(),
            "dependency_pins": [_wheel_pin_record(item) for item in dependency_pins],
        },
    )
    return output_root


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dependency-wheelhouse", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    print(provision(args.source, args.dependency_wheelhouse, args.output))


if __name__ == "__main__":
    main()
