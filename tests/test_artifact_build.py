"""Focused behavior for provenance-bearing artifact builds.

The cases build small real packages with the project backend, then check
version, digest, file list, the complete lock-pinned dependency closure and the
fail-closed paths. No artifact is published and no shared environment is used.
"""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from codology.artifacts.build import (
    ArtifactProvenance,
    DigestMismatch,
    ForbiddenFile,
    MissingDependency,
    MissingSource,
    PackageBuild,
    PinnedComponent,
    VersionMismatch,
    build_ontology,
    build_package,
    check_wheel_importable,
    load_lock_closure,
    read_provenance,
    rebuild_wheel_from_sdist,
    verify_artifact,
    write_lock_requirements,
)

_REPO = Path(__file__).resolve().parents[1]
_WORK = _REPO / ".tmp" / f"artifact-build-{uuid.uuid4().hex[:8]}"


def _write_source(
    root: Path,
    version: str,
    *,
    dependency: str | None = None,
    test_module: bool = False,
) -> Path:
    (root / "src" / "artifact_fixture").mkdir(parents=True)
    requirements = f'dependencies = ["{dependency}"]' if dependency else "dependencies = []"
    (root / "pyproject.toml").write_text(
        "[build-system]\n"
        'requires = ["hatchling>=1.27"]\n'
        'build-backend = "hatchling.build"\n\n'
        "[project]\n"
        'name = "artifact-fixture"\n'
        'dynamic = ["version"]\n'
        'requires-python = ">=3.13"\n'
        f"{requirements}\n\n"
        "[tool.hatch.version]\n"
        'path = "src/artifact_fixture/__init__.py"\n\n'
        "[tool.hatch.build.targets.wheel]\n"
        'packages = ["src/artifact_fixture"]\n',
        encoding="utf-8",
    )
    (root / "README.md").write_text("fixture package\n", encoding="utf-8")
    init = (
        '"""Small build fixture."""\n\n'
        f'__version__ = "{version}"\n\n\n'
        "def answer() -> int:\n    return 42\n"
    )
    (root / "src" / "artifact_fixture" / "__init__.py").write_text(init, encoding="utf-8")
    handler = (
        '"""Declared handler module."""\n\n'
        "def transform(value: int) -> int:\n    return value + 1\n"
    )
    (root / "src" / "artifact_fixture" / "handler.py").write_text(handler, encoding="utf-8")
    if test_module:
        (root / "src" / "artifact_fixture" / "test_secret.py").write_text(
            "# placeholder for a forbidden test module\n", encoding="utf-8"
        )
    return root


def _write_lock(
    root: Path, packages: Sequence[tuple[str, str, Sequence[str], Sequence[str]]] = ()
) -> Path:
    lines = ["version = 1", 'requires-python = ">=3.13"', ""]
    for name, version, dependencies, hashes in packages:
        lines.extend(
            [
                "[[package]]",
                f'name = "{name}"',
                f'version = "{version}"',
                'source = { registry = "https://pypi.org/simple" }',
            ]
        )
        if dependencies:
            rendered = ", ".join(f'{{ name = "{item}" }}' for item in dependencies)
            lines.append(f"dependencies = [{rendered}]")
        if hashes:
            sdist = hashes[0]
            lines.append(
                f'sdist = {{ url = "https://example.invalid/{name}.tar.gz", hash = "{sdist}" }}'
            )
            wheels = ", ".join(
                f'{{ url = "https://example.invalid/{name}-{index}.whl", hash = "{item}" }}'
                for index, item in enumerate(hashes)
            )
            lines.append(f"wheels = [{wheels}]")
        lines.append("")
    lock = root / "uv.lock"
    lock.write_text("\n".join(lines), encoding="utf-8")
    return lock


@pytest.fixture(scope="module")
def workspace() -> Iterator[Path]:
    _WORK.mkdir(parents=True, exist_ok=True)
    yield _WORK
    shutil.rmtree(_WORK, ignore_errors=True)


@pytest.fixture(scope="module")
def built(workspace: Path) -> PackageBuild:
    source = _write_source(workspace / "clean-source", "1.0.0")
    lock = _write_lock(source)
    return build_package(source, workspace / "clean-out", revision="source-a", lock_path=lock)


def test_build_package_records_version_digests_files_and_closure(
    built: PackageBuild, workspace: Path
) -> None:
    assert built.wheel.version == "1.0.0"
    assert built.sdist.version == "1.0.0"
    assert built.wheel.digest.startswith("sha256:")
    assert built.sdist.digest != built.wheel.digest
    assert built.wheel.files
    assert not built.wheel.closure
    assert (built.wheel_path.with_suffix(".provenance.json")).is_file()
    assert read_provenance(built.wheel_path.with_suffix(".provenance.json")) == built.wheel
    verify_artifact(built.wheel_path, built.wheel)
    verify_artifact(built.sdist_path, built.sdist)


def test_build_package_records_full_transitive_closure(workspace: Path) -> None:
    source = _write_source(workspace / "dep-source", "1.0.0", dependency="demo-dep==1.2.3")
    lock = _write_lock(
        source,
        (
            ("demo-dep", "1.2.3", ("demo-child",), ("sha256:" + "a" * 64,)),
            ("demo-child", "4.5.6", (), ("sha256:" + "b" * 64,)),
        ),
    )
    result = build_package(source, workspace / "dep-out", revision="r", lock_path=lock)
    assert result.wheel.closure == (
        PinnedComponent("demo-dep", "1.2.3", "dependency", "sha256:" + "a" * 64),
        PinnedComponent("demo-child", "4.5.6", "transitive", "sha256:" + "b" * 64),
    )
    verify_artifact(result.wheel_path, result.wheel)


def test_project_lock_closure_is_complete() -> None:
    lock = _REPO / "uv.lock"
    closure = load_lock_closure(lock, ["argon2-cffi"], ("host",))
    assert [(item.name, item.version, item.kind) for item in closure] == [
        ("argon2-cffi", "25.1.0", "dependency"),
        ("argon2-cffi-bindings", "26.2.0", "transitive"),
        ("cffi", "2.1.1", "transitive"),
        ("pycparser", "3.12", "transitive"),
    ]
    assert all(item.digest.startswith("sha256:") for item in closure)


def test_lock_closure_rejects_missing_transitive_package(workspace: Path) -> None:
    lock = _write_lock(
        workspace, (("demo-dep", "1.2.3", ("absent-child",), ("sha256:" + "a" * 64)),)
    )
    with pytest.raises(MissingDependency):
        load_lock_closure(lock, ["demo-dep"])


def test_lock_closure_rejects_tampered_transitive_digest(workspace: Path) -> None:
    lock = _write_lock(
        workspace,
        (
            ("demo-dep", "1.2.3", ("demo-child",), ("sha256:" + "a" * 64)),
            ("demo-child", "4.5.6", (), ("tampered-digest",)),
        ),
    )
    with pytest.raises(MissingDependency):
        load_lock_closure(lock, ["demo-dep"])


def test_verify_artifact_rejects_tampered_payload(built: PackageBuild, workspace: Path) -> None:
    tampered = workspace / "tampered.whl"
    tampered.write_bytes(built.wheel_path.read_bytes() + b"tamper")
    with pytest.raises(DigestMismatch):
        verify_artifact(tampered, built.wheel)


def test_verify_artifact_rejects_wrong_trusted_digest(built: PackageBuild) -> None:
    with pytest.raises(DigestMismatch):
        verify_artifact(built.wheel_path, built.wheel, trusted_digest="sha256:" + "0" * 64)


def test_verify_artifact_rejects_absent_artifact(built: PackageBuild, workspace: Path) -> None:
    with pytest.raises(MissingSource):
        verify_artifact(workspace / "absent.whl", built.wheel)


def test_build_package_rejects_missing_source(workspace: Path) -> None:
    lock = _write_lock(workspace)
    with pytest.raises(MissingSource):
        build_package(
            workspace / "no-such-source",
            workspace / "missing-out",
            revision="r",
            lock_path=lock,
        )


def test_hashed_requirements_cover_the_locked_chain(built: PackageBuild, workspace: Path) -> None:
    lock = _REPO / "uv.lock"
    requirements = write_lock_requirements(
        lock,
        built.wheel_path,
        workspace / "locked-requirements.txt",
        roots=["argon2-cffi"],
        extras=("host",),
    )
    text = requirements.read_text(encoding="utf-8")
    for name in ("argon2-cffi", "argon2-cffi-bindings", "cffi", "pycparser"):
        assert f"{name}==" in text
    assert text.count("--hash=sha256:") >= 5


def test_build_package_rejects_wrong_dependency_pin(workspace: Path) -> None:
    source = _write_source(workspace / "wrong-pin-source", "1.0.0", dependency="demo-dep==1.2.3")
    lock = _write_lock(source, (("demo-dep", "9.9.9", (), ("sha256:" + "a" * 64,)),))
    with pytest.raises(VersionMismatch):
        build_package(source, workspace / "wrong-pin-out", revision="r", lock_path=lock)


def test_build_package_rejects_version_mismatch(workspace: Path) -> None:
    source = _write_source(workspace / "version-source", "1.0.0")
    with pytest.raises(VersionMismatch):
        build_package(
            source,
            workspace / "version-out",
            revision="r",
            lock_path=_write_lock(source),
            expected_version="2.0.0",
        )


def test_build_package_rejects_forbidden_test_module(workspace: Path) -> None:
    source = _write_source(workspace / "forbidden-source", "1.0.0", test_module=True)
    with pytest.raises(ForbiddenFile):
        build_package(
            source, workspace / "forbidden-out", revision="r", lock_path=_write_lock(source)
        )


def test_build_ontology_keeps_provenance_outside_payload(
    built: PackageBuild, workspace: Path
) -> None:
    package = PinnedComponent(
        "artifact-fixture", built.wheel.version, "package", built.wheel.digest
    )
    definition = PinnedComponent(
        "fixture.handler", built.wheel.version, "definition", built.wheel.digest
    )
    artifact, provenance = build_ontology(
        workspace / "clean-source" / "src" / "artifact_fixture",
        ["__init__.py", "handler.py"],
        workspace / "ontology-out",
        name="fixture-ontology",
        version="1.0.0",
        revision="source-a",
        closure=(package, definition),
        package=package,
    )
    assert provenance.version == "1.0.0"
    assert len(provenance.files) == 3
    assert not any(item.path.endswith(".provenance.json") for item in provenance.files)
    record_path = artifact.with_name(artifact.name + ".provenance.json")
    assert record_path.is_file()
    assert read_provenance(record_path) == provenance
    verify_artifact(artifact, provenance)


def test_build_ontology_rejects_missing_package_in_closure(
    built: PackageBuild, workspace: Path
) -> None:
    definition = PinnedComponent(
        "fixture.handler", built.wheel.version, "definition", built.wheel.digest
    )
    with pytest.raises(MissingDependency):
        build_ontology(
            workspace / "clean-source" / "src" / "artifact_fixture",
            ["handler.py"],
            workspace / "ontology-fail-out",
            name="fixture-ontology",
            version="1.0.0",
            revision="source-a",
            closure=(definition,),
            package=PinnedComponent(
                "artifact-fixture", built.wheel.version, "package", built.wheel.digest
            ),
        )


def test_build_ontology_rejects_missing_module(built: PackageBuild, workspace: Path) -> None:
    package = PinnedComponent(
        "artifact-fixture", built.wheel.version, "package", built.wheel.digest
    )
    with pytest.raises(MissingSource):
        build_ontology(
            workspace / "clean-source" / "src" / "artifact_fixture",
            ["absent.py"],
            workspace / "ontology-missing-out",
            name="fixture-ontology",
            version="1.0.0",
            revision="source-a",
            closure=(package,),
        )


def test_rebuilt_wheel_from_sdist_is_importable(built: PackageBuild, workspace: Path) -> None:
    rebuilt_path, rebuilt = rebuild_wheel_from_sdist(
        built.sdist_path,
        workspace / "rebuilt-out",
        revision="source-a",
        expected_version="1.0.0",
        closure=built.wheel.closure,
    )
    assert rebuilt.version == "1.0.0"
    verify_artifact(rebuilt_path, rebuilt)
    source = check_wheel_importable(
        rebuilt_path,
        workspace / "clean-env",
        module="artifact_fixture",
        expected_version="1.0.0",
        lock_path=_write_lock(workspace),
    )
    assert "site-packages" in source.replace("\\", "/")


def test_rebuild_wheel_from_sdist_rejects_version_mismatch(
    built: PackageBuild, workspace: Path
) -> None:
    with pytest.raises(VersionMismatch):
        rebuild_wheel_from_sdist(
            built.sdist_path,
            workspace / "rebuilt-fail-out",
            revision="source-a",
            expected_version="2.0.0",
        )


def test_provenance_record_rejects_bad_digest(built: PackageBuild, workspace: Path) -> None:
    document = built.wheel.to_dict()
    document["digest"] = "sha256:" + "0" * 64
    path = workspace / "bad-record.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(DigestMismatch):
        verify_artifact(
            built.wheel_path,
            ArtifactProvenance.from_dict(document),
            trusted_digest=built.wheel.digest,
        )
    assert read_provenance(path) == ArtifactProvenance.from_dict(document)
