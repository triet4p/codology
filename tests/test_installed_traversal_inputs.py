"""Focused input and install evidence for one governed-traversal candidate.

The positive case installs a real, non-editable candidate and runs a child from
a staged traversal application that is separate from both the wheel inputs and
the source checkout. Every mismatch case is refused before admission,
installation or a consumer launch, so a broken trust input cannot open the lane.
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
from traversal_candidate_inputs import (
    APP_FILES,
    CONFIG_NAME,
    EXPECTED_REVISION,
    EXPECTED_ROOT_DIGEST,
    EXTRAS,
    FIXTURE_INPUT,
    ROLE_FILES,
    ROOTS,
    TraversalCandidateInputError,
    load,
    provision,
)

from codology.artifacts.candidate import PACKAGE, admit_candidate
from codology.artifacts.candidate_install import install_candidate

_REPO = Path(__file__).resolve().parents[1]
_DEPENDENCY_WHEELHOUSE = Path(
    os.environ.get(
        "CODOLOGY_TRAVERSAL_DEPENDENCY_WHEELHOUSE",
        str(_REPO / ".tmp" / "sprint-20-t01-inputs" / "wheelhouse"),
    )
)
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
_EXPECTED_INVENTORY = (
    ("argon2-cffi", "25.1.0"),
    ("argon2-cffi-bindings", "26.2.0"),
    ("cffi", "2.1.1"),
    ("codology", "0.1.0"),
    ("pycparser", "3.12"),
)

# The child proves four distinct facts: the installed package comes from this
# environment, its distribution inventory matches the admitted wheel set, the
# staged traversal modules (including the pinned consumer bytes) come from the
# staged app tree, and merely importing them pulls no checkout, tests or full
# conformance tree onto the consumer path.
_PROBE = """\
import hashlib
import importlib.metadata
import json
import pathlib
import sys

app = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(app))
before = set(sys.modules)
import codology
from examples.governed_read import consumer, mapping, model, wiring
from conformance import links
from examples.procurement_finance import runtime as finance_runtime

origin = pathlib.Path(codology.__file__).resolve()
environment = pathlib.Path(sys.prefix).resolve()
site_dirs = [pathlib.Path(item).resolve() for item in sys.path if "site-packages" in item]
inventory = sorted(
    (item.metadata["Name"].lower().replace("_", "-"), item.version)
    for item in importlib.metadata.distributions()
)

def under_app(module):
    source = getattr(module, "__file__", None)
    if source:
        return pathlib.Path(source).resolve().is_relative_to(app)
    paths = list(getattr(module, "__path__", []))
    return bool(paths) and all(pathlib.Path(item).resolve().is_relative_to(app) for item in paths)

staged = (consumer, mapping, model, wiring, links, finance_runtime)
leaked = sorted(
    name for name in set(sys.modules) - before
    if name.split(".")[0] in ("examples", "conformance", "tests")
    and not under_app(sys.modules[name])
)
print(json.dumps({
    "installed_from_site_packages": any(
        origin.is_relative_to(site) and site.is_relative_to(environment)
        for site in site_dirs
    ),
    "inventory": inventory,
    "app_modules_from_stage": all(under_app(module) for module in staged),
    "consumer_sha256": "sha256:" + hashlib.sha256(
        pathlib.Path(consumer.__file__).read_bytes()
    ).hexdigest(),
    "checkout_imports": leaked,
}, sort_keys=True))
"""


@pytest.fixture(scope="session")
def provisioned() -> Iterator[Path]:
    root = _REPO / ".tmp" / f"traversal-candidate-inputs-provision-{uuid.uuid4().hex[:10]}"
    try:
        provision(root, _REPO, _DEPENDENCY_WHEELHOUSE)
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def inputs_root(provisioned: Path) -> Iterator[Path]:
    root = _REPO / ".tmp" / f"traversal-candidate-inputs-case-{uuid.uuid4().hex[:10]}"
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


def _files(document: dict[str, object]) -> list[dict[str, object]]:
    app = cast(dict[str, object], document["app"])
    return cast(list[dict[str, object]], app["files"])


def _roles(document: dict[str, object]) -> dict[str, str]:
    app = cast(dict[str, object], document["app"])
    return cast(dict[str, str], app["roles"])


def _app_file(root: Path, name: str) -> Path:
    return root / "app" / Path(*name.split("/"))


def _drop_file_pin(document: dict[str, object], name: str) -> None:
    app = cast(dict[str, object], document["app"])
    app["files"] = [item for item in _files(document) if item["artifact_path"] != name]


def _drop_role_pin(document: dict[str, object], role: str) -> None:
    _roles(document).pop(role)


def _wrong_role_pin(document: dict[str, object], role: str) -> None:
    _roles(document)[role] = "sha256:" + "0" * 64


def _missing_consumer(root: Path) -> None:
    _app_file(root, ROLE_FILES["consumer"]).unlink()


def _changed_consumer(root: Path) -> None:
    path = _app_file(root, ROLE_FILES["consumer"])
    path.write_bytes(path.read_bytes() + b"# drift\n")


def _changed_declarations(root: Path) -> None:
    path = _app_file(root, ROLE_FILES["declarations"])
    path.write_bytes(path.read_bytes() + b"# drift\n")


def _changed_wiring(root: Path) -> None:
    path = _app_file(root, ROLE_FILES["wiring"])
    path.write_bytes(path.read_bytes() + b"# drift\n")


def _changed_fixture(root: Path) -> None:
    path = _app_file(root, FIXTURE_INPUT)
    path.write_bytes(path.read_bytes() + b"# drift\n")


def _missing_wheel_hash(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        _wheels(document)[0].pop("digest")

    _edit_config(root, change)


def _wrong_wheel_hash(root: Path) -> None:
    _edit_config(
        root, lambda document: _wheels(document)[-1].__setitem__("digest", "sha256:" + "0" * 64)
    )


def _missing_wheel_file(root: Path) -> None:
    pin = next(item for item in _wheel_pins(root) if item["name"] == "argon2-cffi")
    (root / "wheelhouse" / str(pin["filename"])).unlink()


def _wheel_pins(root: Path) -> list[dict[str, object]]:
    document = cast(dict[str, object], json.loads((root / CONFIG_NAME).read_text(encoding="utf-8")))
    return _wheels(document)


def _changed_root_wheel(root: Path) -> None:
    pin = next(item for item in _wheel_pins(root) if item["kind"] == PACKAGE)
    path = root / "wheelhouse" / str(pin["filename"])
    path.write_bytes(path.read_bytes() + b"tamper")


def _changed_dependency(root: Path) -> None:
    pin = next(item for item in _wheel_pins(root) if item["name"] == "cffi")
    path = root / "wheelhouse" / str(pin["filename"])
    path.write_bytes(path.read_bytes() + b"tamper")


def _wrong_revision(root: Path) -> None:
    _edit_config(
        root, lambda document: document.__setitem__("revision", "not-the-reviewed-revision")
    )


def _wrong_extras(root: Path) -> None:
    _edit_config(root, lambda document: document.__setitem__("extras", ["host", "postgres"]))


def _multiple_candidates(root: Path) -> None:
    _edit_config(
        root,
        lambda document: document.__setitem__("candidates", [{"version": "1"}, {"version": "2"}]),
    )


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


def _wrong_lock_digest(root: Path) -> None:
    path = root / "uv.lock"
    path.write_bytes(path.read_bytes() + b"# drift\n")


_DAMAGES: dict[str, tuple[Callable[[Path], None], str]] = {
    "missing_consumer": (_missing_consumer, "missing_app_file"),
    "changed_consumer": (_changed_consumer, "app_digest_mismatch"),
    "changed_declarations": (_changed_declarations, "app_digest_mismatch"),
    "changed_wiring": (_changed_wiring, "app_digest_mismatch"),
    "changed_fixture": (_changed_fixture, "app_digest_mismatch"),
    "missing_consumer_pin": (
        lambda root: _edit_config(root, lambda document: _drop_role_pin(document, "consumer")),
        "missing_role_pin",
    ),
    "wrong_consumer_pin": (
        lambda root: _edit_config(root, lambda document: _wrong_role_pin(document, "consumer")),
        "role_digest_mismatch",
    ),
    "missing_wiring_pin": (
        lambda root: _edit_config(root, lambda document: _drop_role_pin(document, "wiring")),
        "missing_role_pin",
    ),
    "missing_fixture_pin": (
        lambda root: _edit_config(root, lambda document: _drop_role_pin(document, "fixture")),
        "missing_role_pin",
    ),
    "missing_consumer_file_pin": (
        lambda root: _edit_config(
            root, lambda document: _drop_file_pin(document, ROLE_FILES["consumer"])
        ),
        "incomplete_app_pin",
    ),
    "missing_wheel_hash": (_missing_wheel_hash, "invalid_candidate_pin"),
    "wrong_wheel_hash": (_wrong_wheel_hash, "candidate_wheel_digest_mismatch"),
    "missing_wheel_file": (_missing_wheel_file, "missing_candidate_wheel"),
    "changed_root_wheel": (_changed_root_wheel, "candidate_wheel_digest_mismatch"),
    "changed_dependency": (_changed_dependency, "candidate_wheel_digest_mismatch"),
    "wrong_revision": (_wrong_revision, "wrong_revision"),
    "wrong_extras": (_wrong_extras, "wrong_extras"),
    "multiple_candidates": (_multiple_candidates, "multiple_candidates"),
    "missing_provenance": (_missing_provenance, "invalid_candidate_pin"),
    "wrong_provenance_digest": (_wrong_provenance_digest, "candidate_provenance_mismatch"),
    "wrong_lock_digest": (_wrong_lock_digest, "lock_digest_mismatch"),
}


def test_provisioned_root_builds_are_independent_and_identical(provisioned: Path) -> None:
    observation = json.loads((provisioned / "build-observation.json").read_text(encoding="utf-8"))

    assert observation["baseline_revision"] == EXPECTED_REVISION
    digests = [item["digest"] for item in observation["root_builds"]]
    assert len(digests) == 2 and digests[0] == digests[1]
    assert digests[0] == EXPECTED_ROOT_DIGEST
    assert [item["name"] for item in observation["dependency_pins"]] == [
        "argon2-cffi",
        "argon2-cffi-bindings",
        "cffi",
        "pycparser",
    ]


def test_trusted_inputs_pin_traversal_app_and_candidate(inputs_root: Path) -> None:
    inputs = load(inputs_root)

    assert inputs.revision == EXPECTED_REVISION
    assert inputs.extras == EXTRAS
    assert inputs.roots == ROOTS
    assert tuple(path for path, _ in inputs.app_files) == APP_FILES
    assert dict(inputs.role_digests) == {
        role: next(digest for path, digest in inputs.app_files if path == source)
        for role, source in ROLE_FILES.items()
    }
    assert inputs.fixture_digest == dict(inputs.role_digests)["fixture"]
    assert inputs.wheelhouse.is_relative_to(inputs_root)
    assert inputs.app.is_relative_to(inputs_root)
    assert len([wheel for wheel in inputs.candidate.wheels if wheel.kind == PACKAGE]) == 1


def test_validated_inputs_admit_install_and_child_uses_staged_consumer(inputs_root: Path) -> None:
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

    assert installed.inventory == _EXPECTED_INVENTORY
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
    assert [tuple(item) for item in observation["inventory"]] == list(_EXPECTED_INVENTORY)
    assert observation["app_modules_from_stage"] is True
    assert observation["consumer_sha256"] == dict(inputs.role_digests)["consumer"]
    assert observation["checkout_imports"] == []


@pytest.mark.parametrize("damage", sorted(_DAMAGES))
def test_bad_input_is_refused_before_lane_opens(inputs_root: Path, damage: str) -> None:
    break_input, reason = _DAMAGES[damage]
    break_input(inputs_root)

    with pytest.raises(TraversalCandidateInputError) as caught:
        load(inputs_root)

    assert caught.value.reason == reason
    assert not (inputs_root / "admitted").exists()
    assert not (inputs_root / "environment").exists()
    assert not (inputs_root / "app" / "probe.py").exists()
    assert not list((inputs_root / "app").rglob("*.sqlite3"))
