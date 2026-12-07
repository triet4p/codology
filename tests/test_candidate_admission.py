"""Focused behavior for local candidate wheel-set admission.

Each case builds small wheel fixtures and a synthetic lock. The positive case
checks the exact inventory, the copied bytes and the hash-pinned installer
input. Refusal cases cover missing, extra, duplicate, wrong-platform and
byte-changed wheels, and verify that a blocked admission leaves no candidate
environment or install receipt behind.
"""

from __future__ import annotations

import importlib.util
import shutil
import uuid
import zipfile
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path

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
    TRANSITIVE,
    CandidateAdmission,
    CandidateAdmissionError,
    CandidatePins,
    WheelPin,
    admit_candidate,
)
from codology.artifacts.channel import ArtifactRef

_REPO = Path(__file__).resolve().parents[1]
_WORK = _REPO / ".tmp" / f"candidate-admission-{uuid.uuid4().hex[:8]}"
_ROOT = ("candidate-fixture", "1.0.0")
_DEPENDENCY = ("demo-dep", "1.2.3")
_TRANSITIVE = ("demo-child", "4.5.6")


@pytest.fixture()
def work() -> Iterator[Path]:
    path = _WORK / uuid.uuid4().hex
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _wheel(
    directory: Path,
    name: str,
    version: str,
    *,
    requires: Sequence[str] = (),
    tag: str = "py3-none-any",
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    distribution = name.replace("-", "_")
    path = directory / f"{distribution}-{version}-{tag}.whl"
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n" + "".join(
        f"Requires-Dist: {item}\n" for item in requires
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{distribution}-{version}.dist-info/METADATA", metadata)
        archive.writestr(f"{distribution}/__init__.py", f"__version__ = {version!r}\n")
    return path


def _lock(root: Path, packages: Sequence[tuple[str, str, Sequence[str], str]]) -> Path:
    lines = ["version = 1", 'requires-python = ">=3.13"', ""]
    for name, version, dependencies, digest in packages:
        distribution = name.replace("-", "_")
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
        lines.append(
            'wheels = [{ url = "https://example.invalid/'
            f'{distribution}-{version}-py3-none-any.whl", hash = "{digest}" }}]'
        )
        lines.append("")
    path = root / "uv.lock"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _fixture(work: Path) -> tuple[Path, Path, Path, Path, CandidatePins]:
    wheelhouse = work / "wheelhouse"
    root = _wheel(wheelhouse, *_ROOT, requires=("demo-dep==1.2.3",))
    dependency = _wheel(wheelhouse, *_DEPENDENCY, requires=("demo-child",))
    transitive = _wheel(wheelhouse, *_TRANSITIVE)
    closure = (
        PinnedComponent(*_DEPENDENCY, DEPENDENCY, digest_path(dependency)),
        PinnedComponent(*_TRANSITIVE, TRANSITIVE, digest_path(transitive)),
    )
    provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=WHEEL,
        name=_ROOT[0],
        version=_ROOT[1],
        digest=digest_path(root),
        revision="rev-a",
        files=archive_files(root, WHEEL),
        closure=closure,
    )
    pins = CandidatePins(
        ref=ArtifactRef(WHEEL, *_ROOT),
        revision="rev-a",
        provenance=provenance,
        wheels=(
            WheelPin(*_ROOT, PACKAGE, root.name, digest_path(root)),
            WheelPin(*_DEPENDENCY, DEPENDENCY, dependency.name, digest_path(dependency)),
            WheelPin(*_TRANSITIVE, TRANSITIVE, transitive.name, digest_path(transitive)),
        ),
    )
    _lock(
        work,
        (
            (*_DEPENDENCY, ("demo-child",), digest_path(dependency)),
            (*_TRANSITIVE, (), digest_path(transitive)),
        ),
    )
    return wheelhouse, root, dependency, transitive, pins


def _admit(
    pins: CandidatePins,
    wheelhouse: Path,
    lock: Path,
    work: Path,
    extras: Sequence[str] = (),
) -> CandidateAdmission:
    return admit_candidate(
        pins,
        wheelhouse=wheelhouse,
        destination=work / "admitted",
        lock_path=lock,
        roots=["demo-dep"],
        extras=extras,
    )


def _refused(
    pins: CandidatePins,
    wheelhouse: Path,
    lock: Path,
    work: Path,
    extras: Sequence[str] = (),
) -> None:
    with pytest.raises(CandidateAdmissionError):
        _admit(pins, wheelhouse, lock, work, extras)
    assert not (work / "admitted").exists()
    assert not list(work.rglob("requirements.txt"))
    assert not list(work.rglob("site-packages"))
    assert importlib.util.find_spec("candidate_fixture") is None


def _profile_lock(work: Path, dependency: Path, transitive: Path) -> Path:
    path = work / "uv.lock"
    path.write_text(
        'version = 1\nrequires-python = ">=3.13"\n\n'
        "[[package]]\n"
        'name = "demo-dep"\n'
        'version = "1.2.3"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        'optional-dependencies = { host = [{ name = "demo-child" }] }\n'
        'wheels = [{ url = "https://example.invalid/demo_dep-1.2.3-py3-none-any.whl", '
        f'hash = "{digest_path(dependency)}" }}]\n\n'
        "[[package]]\n"
        'name = "demo-child"\n'
        'version = "4.5.6"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        'wheels = [{ url = "https://example.invalid/demo_child-4.5.6-py3-none-any.whl", '
        f'hash = "{digest_path(transitive)}" }}]\n',
        encoding="utf-8",
    )
    return path


def test_profile_extras_select_the_host_closure(work: Path) -> None:
    wheelhouse, _, dependency, transitive, pins = _fixture(work)
    lock = _profile_lock(work, dependency, transitive)
    admission = _admit(pins, wheelhouse, lock, work, ("host",))
    assert [item.name for item in admission.inventory] == [
        "candidate-fixture",
        "demo-dep",
        "demo-child",
    ]


def test_refuses_profile_closure_without_selected_extra(work: Path) -> None:
    wheelhouse, _, dependency, transitive, pins = _fixture(work)
    lock = _profile_lock(work, dependency, transitive)
    _refused(pins, wheelhouse, lock, work)


def test_refuses_malformed_wheel_file(work: Path) -> None:
    wheelhouse, _, _, _, pins = _fixture(work)
    (wheelhouse / "broken.whl").write_text("not a wheel archive", encoding="utf-8")
    _refused(pins, wheelhouse, work / "uv.lock", work)


def test_admits_exact_local_wheel_set_and_writes_pinned_input(work: Path) -> None:
    wheelhouse, root, dependency, transitive, pins = _fixture(work)
    expected = [
        ("candidate-fixture", "1.0.0", PACKAGE, root.name, digest_path(root)),
        ("demo-dep", "1.2.3", DEPENDENCY, dependency.name, digest_path(dependency)),
        ("demo-child", "4.5.6", TRANSITIVE, transitive.name, digest_path(transitive)),
    ]
    admission = _admit(pins, wheelhouse, work / "uv.lock", work)
    observed = [
        (item.name, item.version, item.kind, item.filename, item.digest)
        for item in admission.inventory
    ]
    assert observed == expected
    for item in admission.inventory:
        assert digest_path(item.path) == item.digest
        assert item.path.parent == admission.directory / "wheels"

    requirements = admission.requirements_path.read_text(encoding="utf-8")
    for item in admission.inventory:
        assert str(admission.directory / "wheels" / item.filename) in requirements
        assert f"--hash={item.digest}" in requirements

    admitted = {item.name: item for item in admission.inventory}
    dependency.write_bytes(b"staging changed after admission")
    root.write_bytes(b"staging changed after admission")
    assert digest_path(admitted["demo-dep"].path) == expected[1][4]
    assert digest_path(admitted["candidate-fixture"].path) == expected[0][4]
    assert admission.requirements_path.read_text(encoding="utf-8") == requirements
    with pytest.raises(CandidateAdmissionError):
        admit_candidate(
            pins,
            wheelhouse=wheelhouse,
            destination=work / "admitted-second",
            lock_path=work / "uv.lock",
            roots=["demo-dep"],
        )
    assert not (work / "admitted-second").exists()


def test_refuses_missing_pin(work: Path) -> None:
    wheelhouse, _, _, _, pins = _fixture(work)
    _refused(replace(pins, wheels=pins.wheels[:2]), wheelhouse, work / "uv.lock", work)


def test_refuses_extra_pin(work: Path) -> None:
    wheelhouse, _, _, _, pins = _fixture(work)
    extra = WheelPin(
        "unpinned", "9.9.9", DEPENDENCY, "unpinned-9.9.9-py3-none-any.whl", "sha256:" + "0" * 64
    )
    _refused(replace(pins, wheels=(*pins.wheels, extra)), wheelhouse, work / "uv.lock", work)


def test_refuses_pin_disagreeing_with_lock_digest(work: Path) -> None:
    wheelhouse, _, dependency, _, pins = _fixture(work)
    wrong = replace(pins.wheels[1], digest="sha256:" + "1" * 64)
    _refused(
        replace(pins, wheels=(pins.wheels[0], wrong, pins.wheels[2])),
        wheelhouse,
        work / "uv.lock",
        work,
    )
    assert dependency.is_file()


def test_refuses_missing_lock_pin(work: Path) -> None:
    wheelhouse, _, dependency, _, pins = _fixture(work)
    lock = _lock(work, ((*_DEPENDENCY, ("demo-child",), digest_path(dependency)),))
    _refused(pins, wheelhouse, lock, work)


def test_refuses_replaced_root_wheel(work: Path) -> None:
    wheelhouse, root, _, _, pins = _fixture(work)
    root.write_bytes(root.read_bytes() + b"replacement")
    _refused(pins, wheelhouse, work / "uv.lock", work)


def test_refuses_missing_transitive_wheel(work: Path) -> None:
    wheelhouse, _, _, transitive, pins = _fixture(work)
    transitive.unlink()
    _refused(pins, wheelhouse, work / "uv.lock", work)


def test_refuses_extra_wheel(work: Path) -> None:
    wheelhouse, _, _, _, pins = _fixture(work)
    _wheel(wheelhouse, "unrelated", "9.9.9")
    _refused(pins, wheelhouse, work / "uv.lock", work)


def test_refuses_duplicate_distribution(work: Path) -> None:
    wheelhouse, _, _, _, pins = _fixture(work)
    _wheel(wheelhouse, "demo-dep", "2.0.0")
    _refused(pins, wheelhouse, work / "uv.lock", work)


def test_refuses_tampered_transitive_bytes_with_same_name_and_version(work: Path) -> None:
    wheelhouse, _, _, transitive, pins = _fixture(work)
    with zipfile.ZipFile(transitive, "a") as archive:
        archive.writestr("demo_child/extra.py", "TAMPERED = True\n")
    _refused(pins, wheelhouse, work / "uv.lock", work)


def test_refuses_wheel_outside_host_platform(work: Path) -> None:
    wheelhouse = work / "wheelhouse"
    root = _wheel(wheelhouse, *_ROOT, tag="py2-none-any")
    dependency = _wheel(wheelhouse, *_DEPENDENCY)
    transitive = _wheel(wheelhouse, *_TRANSITIVE)
    closure = (
        PinnedComponent(*_DEPENDENCY, DEPENDENCY, digest_path(dependency)),
        PinnedComponent(*_TRANSITIVE, TRANSITIVE, digest_path(transitive)),
    )
    pins = CandidatePins(
        ref=ArtifactRef(WHEEL, *_ROOT),
        revision="rev-a",
        provenance=ArtifactProvenance(
            format=PROVENANCE_FORMAT,
            kind=WHEEL,
            name=_ROOT[0],
            version=_ROOT[1],
            digest=digest_path(root),
            revision="rev-a",
            files=archive_files(root, WHEEL),
            closure=closure,
        ),
        wheels=(
            WheelPin(*_ROOT, PACKAGE, root.name, digest_path(root)),
            WheelPin(*_DEPENDENCY, DEPENDENCY, dependency.name, digest_path(dependency)),
            WheelPin(*_TRANSITIVE, TRANSITIVE, transitive.name, digest_path(transitive)),
        ),
    )
    lock = _lock(
        work,
        (
            (*_DEPENDENCY, ("demo-child",), digest_path(dependency)),
            (*_TRANSITIVE, (), digest_path(transitive)),
        ),
    )
    _refused(pins, wheelhouse, lock, work)
