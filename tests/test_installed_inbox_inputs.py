"""Focused input and install evidence for one governed-inbox candidate.

The positive case installs a real, non-editable candidate and runs a child from
a staged application that is separate from both the wheel inputs and the source
checkout. Every mismatch case is refused before admission, installation or a
consumer launch, so a broken trust input cannot open the lane.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

import pytest
from inbox_candidate_inputs import (
    APP_FILES,
    CONFIG_NAME,
    EXPECTED_REVISION,
    EXTRAS,
    FIXTURE_MANIFEST,
    ROOTS,
    InboxCandidateInputError,
    load,
    provision,
)

from codology.artifacts.candidate import PACKAGE, admit_candidate
from codology.artifacts.candidate_install import install_candidate

_REPO = Path(__file__).resolve().parents[1]
_DEPENDENCY_WHEELHOUSE = Path(
    os.environ.get(
        "CODOLOGY_INBOX_DEPENDENCY_WHEELHOUSE",
        str(_REPO / ".tmp" / "sprint-20-t01-inputs" / "wheelhouse"),
    )
)
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")

# The child proves three distinct facts: the installed package comes from this
# environment, the staged application comes from the staged app tree, and merely
# importing the installed package pulls no checkout, tests or conformance code.
_PROBE = """\
import json
import pathlib
import sys

before = set(sys.modules)
import codology
leaked = sorted(
    name
    for name in set(sys.modules) - before
    if name.startswith(("examples", "tests", "conformance"))
)
app = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(app))
from examples.domain_read import consumer, fixture
from examples.domain_read import declarations, manifest, request
installed_origin = pathlib.Path(codology.__file__).resolve()
environment = pathlib.Path(sys.prefix).resolve()
site_dirs = [pathlib.Path(item).resolve() for item in sys.path if "site-packages" in item]
print(json.dumps({
    "app_modules_from_stage": all(
        pathlib.Path(module.__file__).resolve().is_relative_to(app)
        for module in (consumer, fixture, declarations, manifest, request)
    ),
    "installed_from_site_packages": any(
        installed_origin.is_relative_to(site) and site.is_relative_to(environment)
        for site in site_dirs
    ),
    "checkout_imports": leaked,
}))
"""


@pytest.fixture(scope="session")
def provisioned() -> Iterator[Path]:
    root = _REPO / ".tmp" / f"inbox-candidate-inputs-provision-{uuid.uuid4().hex[:10]}"
    try:
        provision(root, _REPO, _DEPENDENCY_WHEELHOUSE)
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def inputs_root(provisioned: Path) -> Iterator[Path]:
    root = _REPO / ".tmp" / f"inbox-candidate-inputs-case-{uuid.uuid4().hex[:10]}"
    shutil.copytree(provisioned, root)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _edit_config(root: Path, change: Callable[[dict[str, object]], None]) -> None:
    path = root / CONFIG_NAME
    document = cast(dict[str, object], json.loads(path.read_text(encoding="utf-8")))
    change(document)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _wheels(document: dict[str, object]) -> list[dict[str, object]]:
    candidate = cast(dict[str, object], document["candidate"])
    return cast(list[dict[str, object]], candidate["wheels"])


def _app_files(document: dict[str, object]) -> list[dict[str, object]]:
    app = cast(dict[str, object], document["app"])
    return cast(list[dict[str, object]], app["files"])


def _missing_app(root: Path) -> None:
    (root / "app" / "examples" / "domain_read" / "consumer.py").unlink()


def _changed_app(root: Path) -> None:
    path = root / "app" / "examples" / "domain_read" / "fixture.py"
    path.write_bytes(path.read_bytes() + b"# drift\n")


def _missing_wheel_hash(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        _wheels(document)[0].pop("digest")

    _edit_config(root, change)


def _wrong_wheel_hash(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        _wheels(document)[-1]["digest"] = "sha256:" + "0" * 64

    _edit_config(root, change)


def _missing_wheel_file(root: Path) -> None:
    (root / "wheelhouse" / "argon2_cffi-25.1.0-py3-none-any.whl").unlink()


def _changed_wheel_bytes(root: Path) -> None:
    path = root / "wheelhouse" / "codology-0.1.0-py3-none-any.whl"
    path.write_bytes(path.read_bytes() + b"tamper")


def _wrong_revision(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        document["revision"] = "not-the-reviewed-revision"

    _edit_config(root, change)


def _wrong_extras(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        document["extras"] = ["host", "postgres"]

    _edit_config(root, change)


def _multiple_candidates(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        document["candidates"] = [{"version": "1"}, {"version": "2"}]

    _edit_config(root, change)


def _missing_provenance(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        cast(dict[str, object], document["candidate"]).pop("provenance")

    _edit_config(root, change)


def _wrong_provenance_digest(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        candidate = cast(dict[str, object], document["candidate"])
        provenance = cast(dict[str, object], candidate["provenance"])
        provenance["digest"] = "sha256:" + "0" * 64

    _edit_config(root, change)


def _wrong_manifest_digest(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        app = cast(dict[str, object], document["app"])
        app["fixture_manifest_digest"] = "sha256:" + "0" * 64

    _edit_config(root, change)


def _missing_app_pin(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        app = cast(dict[str, object], document["app"])
        app["files"] = [
            item for item in _app_files(document) if item["artifact_path"] != FIXTURE_MANIFEST
        ]

    _edit_config(root, change)


def _wrong_lock_digest(root: Path) -> None:
    path = root / "uv.lock"
    path.write_bytes(path.read_bytes() + b"# drift\n")


_DAMAGES: dict[str, tuple[Callable[[Path], None], str]] = {
    "missing_app": (_missing_app, "missing_app_file"),
    "changed_app": (_changed_app, "app_digest_mismatch"),
    "missing_wheel_hash": (_missing_wheel_hash, "invalid_candidate_pin"),
    "wrong_wheel_hash": (_wrong_wheel_hash, "candidate_wheel_digest_mismatch"),
    "missing_wheel_file": (_missing_wheel_file, "missing_candidate_wheel"),
    "changed_wheel_bytes": (_changed_wheel_bytes, "candidate_wheel_digest_mismatch"),
    "wrong_revision": (_wrong_revision, "wrong_revision"),
    "wrong_extras": (_wrong_extras, "wrong_extras"),
    "multiple_candidates": (_multiple_candidates, "multiple_candidates"),
    "missing_provenance": (_missing_provenance, "invalid_candidate_pin"),
    "wrong_provenance_digest": (_wrong_provenance_digest, "candidate_provenance_mismatch"),
    "wrong_manifest_digest": (_wrong_manifest_digest, "fixture_manifest_mismatch"),
    "missing_app_pin": (_missing_app_pin, "incomplete_app_pin"),
    "wrong_lock_digest": (_wrong_lock_digest, "lock_digest_mismatch"),
}


def test_provisioned_root_builds_are_independent_and_identical(provisioned: Path) -> None:
    observation = json.loads((provisioned / "build-observation.json").read_text(encoding="utf-8"))

    assert observation["baseline_revision"] == EXPECTED_REVISION
    digests = [item["digest"] for item in observation["root_builds"]]
    assert len(digests) == 2 and digests[0] == digests[1]
    assert [item["name"] for item in observation["dependency_pins"]] == [
        "argon2-cffi",
        "argon2-cffi-bindings",
        "cffi",
        "pycparser",
    ]


def test_trusted_inputs_pin_the_reviewed_app_and_candidate(inputs_root: Path) -> None:
    inputs = load(inputs_root)

    assert inputs.revision == EXPECTED_REVISION
    assert inputs.extras == EXTRAS
    assert inputs.roots == ROOTS
    assert tuple(path for path, _ in inputs.app_files) == APP_FILES
    assert inputs.fixture_manifest_digest == next(
        digest for path, digest in inputs.app_files if path == FIXTURE_MANIFEST
    )
    assert inputs.wheelhouse.is_relative_to(inputs_root)
    assert inputs.app.is_relative_to(inputs_root)
    assert len([wheel for wheel in inputs.candidate.wheels if wheel.kind == PACKAGE]) == 1


def test_validated_inputs_admit_install_and_child_uses_staged_app(inputs_root: Path) -> None:
    inputs = load(inputs_root)
    admitted = admit_candidate(
        inputs.candidate,
        wheelhouse=inputs.wheelhouse,
        destination=inputs_root / "admitted",
        lock_path=inputs_root / "uv.lock",
        roots=list(inputs.roots),
        extras=list(inputs.extras),
    )
    installed = install_candidate(
        admitted,
        environment=inputs_root / "environment",
        working_directory=inputs.app,
    )

    expected = (
        ("argon2-cffi", "25.1.0"),
        ("argon2-cffi-bindings", "26.2.0"),
        ("cffi", "2.1.1"),
        ("codology", "0.1.0"),
        ("pycparser", "3.12"),
    )
    assert installed.inventory == expected
    assert installed.module_origin.is_relative_to(installed.environment)

    probe = inputs.app / "probe.py"
    probe.write_text(_PROBE, encoding="utf-8")
    environment = os.environ.copy()
    for key in _CLEAN_ENV_KEYS:
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    completed = subprocess.run(
        [str(installed.python), "-I", str(probe)],
        capture_output=True,
        text=True,
        check=False,
        cwd=inputs.app,
        env=environment,
    )
    assert completed.returncode == 0, completed.stderr
    observation = json.loads(completed.stdout)
    assert observation["installed_from_site_packages"] is True
    assert observation["app_modules_from_stage"] is True
    assert observation["checkout_imports"] == []


@pytest.mark.parametrize("damage", sorted(_DAMAGES))
def test_bad_input_is_refused_before_lane_opens(inputs_root: Path, damage: str) -> None:
    break_input, reason = _DAMAGES[damage]
    break_input(inputs_root)

    with pytest.raises(InboxCandidateInputError) as caught:
        load(inputs_root)

    assert caught.value.reason == reason
    assert not (inputs_root / "admitted").exists()
    assert not (inputs_root / "environment").exists()
    assert not (inputs_root / "app" / "probe.py").exists()
