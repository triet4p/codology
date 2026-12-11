"""Focused behavior for installing an admitted candidate in a fresh environment."""

from __future__ import annotations

import csv
import io
import shutil
import subprocess
import uuid
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import pytest

from codology.artifacts.build import (
    PROVENANCE_FORMAT,
    WHEEL,
    ArtifactProvenance,
    PinnedComponent,
    archive_files,
    digest_path,
)
from codology.artifacts.candidate import (
    DEPENDENCY,
    PACKAGE,
    CandidateAdmission,
    CandidatePins,
    WheelPin,
    admit_candidate,
)
from codology.artifacts.candidate_install import (
    CandidateInstallError,
    InstalledCandidate,
    install_candidate,
)
from codology.artifacts.channel import ArtifactRef

_REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def work() -> Iterator[Path]:
    path = _REPO / ".tmp" / f"candidate-install-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _wheel(directory: Path, name: str, version: str, *, requires: Sequence[str] = ()) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    normalized = name.replace("-", "_")
    dist_info = f"{normalized}-{version}.dist-info"
    path = directory / f"{normalized}-{version}-py3-none-any.whl"
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n" + "".join(
        f"Requires-Dist: {item}\n" for item in requires
    )
    package_file = f"{normalized}/__init__.py"
    entries = {
        f"{dist_info}/METADATA": metadata.encode(),
        f"{dist_info}/WHEEL": b"Wheel-Version: 1.0\nGenerator: test\n"
        b"Root-Is-Purelib: true\nTag: py3-none-any\n",
        package_file: f"__version__ = {version!r}\n".encode(),
    }
    record = io.StringIO(newline="")
    writer = csv.writer(record, lineterminator="\n")
    writer.writerows((filename, "", "") for filename in entries)
    writer.writerow((f"{dist_info}/RECORD", "", ""))
    entries[f"{dist_info}/RECORD"] = record.getvalue().encode()
    with zipfile.ZipFile(path, "w") as archive:
        for filename, data in entries.items():
            archive.writestr(filename, data)
    return path


def _candidate(work: Path) -> CandidateAdmission:
    wheelhouse = work / "wheelhouse"
    root = _wheel(wheelhouse, "codology", "0.1.0", requires=("install-fixture-dep==1.2.3",))
    dependency = _wheel(wheelhouse, "install-fixture-dep", "1.2.3")
    lock = work / "uv.lock"
    lock.write_text(
        'version = 1\nrequires-python = ">=3.13"\n\n'
        '[[package]]\nname = "install-fixture-dep"\nversion = "1.2.3"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        f'wheels = [{{ url = "https://example.invalid/{dependency.name}", '
        f'hash = "{digest_path(dependency)}" }}]\n',
        encoding="utf-8",
    )
    dependency_pin = PinnedComponent(
        "install-fixture-dep", "1.2.3", DEPENDENCY, digest_path(dependency)
    )
    provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=WHEEL,
        name="codology",
        version="0.1.0",
        digest=digest_path(root),
        revision="test-revision",
        files=archive_files(root, WHEEL),
        closure=(dependency_pin,),
    )
    pins = CandidatePins(
        ref=ArtifactRef(WHEEL, "codology", "0.1.0"),
        revision="test-revision",
        provenance=provenance,
        wheels=(
            WheelPin("codology", "0.1.0", PACKAGE, root.name, digest_path(root)),
            WheelPin(
                "install-fixture-dep",
                "1.2.3",
                DEPENDENCY,
                dependency.name,
                digest_path(dependency),
            ),
        ),
    )
    return admit_candidate(
        pins,
        wheelhouse=wheelhouse,
        destination=work / "admitted",
        lock_path=lock,
        roots=["install-fixture-dep"],
    )


def _install(admission: CandidateAdmission, work: Path) -> InstalledCandidate:
    runner = work / "consumer"
    runner.mkdir(exist_ok=True)
    return install_candidate(
        admission,
        environment=work / "environment",
        working_directory=runner,
    )


def test_installs_only_admitted_wheels_and_verifies_child_origin_and_inventory(work: Path) -> None:
    admission = _candidate(work)

    installed = _install(admission, work)

    assert installed.module_origin.is_relative_to(installed.environment)
    assert "site-packages" in installed.module_origin.parts
    assert installed.inventory == (("codology", "0.1.0"), ("install-fixture-dep", "1.2.3"))
    assert installed.python.is_file()


def test_ignores_ambient_python_path_and_user_site_shadow(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    admission = _candidate(work)
    shadow = work / "shadow"
    shadow.mkdir()
    (shadow / "codology.py").write_text(
        "raise RuntimeError('ambient import used')\n", encoding="utf-8"
    )
    monkeypatch.setenv("PYTHONPATH", str(shadow))
    monkeypatch.setenv("PYTHONUSERBASE", str(shadow))

    installed = _install(admission, work)

    assert installed.module_origin.is_relative_to(installed.environment)


def test_rejects_wheel_replaced_after_admission_before_environment_is_returned(work: Path) -> None:
    admission = _candidate(work)
    admission.inventory[0].path.write_bytes(b"replaced after admission")
    runner = work / "consumer"
    runner.mkdir()

    with pytest.raises(CandidateInstallError, match="bytes changed after admission"):
        install_candidate(
            admission,
            environment=work / "environment",
            working_directory=runner,
        )

    assert not (work / "environment").exists()


def test_rejects_package_imported_outside_the_candidate_environment(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    admission = _candidate(work)
    shadow = work / "shadow" / "codology"
    shadow.mkdir(parents=True)
    (shadow / "__init__.py").write_text("__version__ = '0.1.0'\n", encoding="utf-8")
    original_run = subprocess.run
    injected = False

    def shadow_import(command: Sequence[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal injected
        result = cast(subprocess.CompletedProcess[str], original_run(command, **cast(Any, kwargs)))
        if not injected and "--require-hashes" in command:
            injected = True
            python = Path(command[command.index("--python") + 1])
            site_packages = python.parent.parent / "Lib" / "site-packages"
            (site_packages / "shadow-path.pth").write_text(
                f"import sys; sys.path.insert(0, {str(shadow.parent)!r})\n",
                encoding="utf-8",
            )
        return result

    monkeypatch.setattr(subprocess, "run", shadow_import)

    with pytest.raises(CandidateInstallError, match="origin"):
        _install(admission, work)

    assert injected
    assert not (work / "environment").exists()


def test_rejects_installed_inventory_that_exceeds_admission(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    admission = _candidate(work)
    extra = _wheel(work / "extra", "unadmitted-extra", "9.9.9")
    original_run = subprocess.run
    injected = False

    def install_extra(command: Sequence[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal injected
        result = cast(subprocess.CompletedProcess[str], original_run(command, **cast(Any, kwargs)))
        if not injected and "--require-hashes" in command:
            injected = True
            python = command[command.index("--python") + 1]
            original_run(
                ["uv", "pip", "install", "--python", python, str(extra)],
                cwd=cast(str | Path, kwargs["cwd"]),
                env=cast(Mapping[str, str], kwargs["env"]),
                capture_output=True,
                text=True,
                check=True,
            )
        return result

    monkeypatch.setattr(subprocess, "run", install_extra)

    with pytest.raises(CandidateInstallError, match="inventory"):
        _install(admission, work)

    assert injected
    assert not (work / "environment").exists()


def test_refuses_reused_environment_without_changing_it(work: Path) -> None:
    admission = _candidate(work)
    environment = work / "environment"
    environment.mkdir()
    marker = environment / "owned.txt"
    marker.write_text("keep", encoding="utf-8")
    runner = work / "consumer"
    runner.mkdir()

    with pytest.raises(CandidateInstallError, match="must not already exist"):
        install_candidate(admission, environment=environment, working_directory=runner)

    assert marker.read_text(encoding="utf-8") == "keep"
