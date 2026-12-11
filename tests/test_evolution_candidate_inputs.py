"""Verify the fixed Procurement–Finance consumer across two installed candidates."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import cast
from uuid import uuid4

import pytest

from codology.artifacts.build import ArtifactProvenance, verify_artifact
from codology.artifacts.candidate import (
    CandidateAdmissionError,
    CandidatePins,
    WheelPin,
    admit_candidate,
)
from codology.artifacts.candidate_install import InstalledCandidate, install_candidate
from codology.artifacts.channel import ArtifactRef

_REPO = Path(__file__).resolve().parents[1]
_WORKER = r"""
import json
import platform
import sqlite3
import sys
from pathlib import Path
from codology import ReadDenied, __file__ as codology_file
from examples.atomic_approval import consumer
from examples.atomic_approval import wiring

kind = sys.argv[2]
database = Path(sys.argv[1])
if kind == "1.0.0":
    from examples.evolution_candidate import b1

    domain = b1
else:
    from examples.evolution_candidate import b2

    domain = b2
domain.build_database(database)
principal = wiring.alice()
provider = wiring.sqlite_provider(database)
page = consumer.find_orders(provider, principal, wiring.grants_for(principal))
try:
    consumer.find_orders(provider, wiring.outsider(), wiring.grants_for(wiring.outsider()))
except ReadDenied:
    unauthorized_refused = True
else:
    unauthorized_refused = False
report = {
    "keys": sorted(row.key for row in page.rows),
    "statuses": sorted(str(row.values["status"]) for row in page.rows),
    "count": page.count,
    "unauthorized_refused": unauthorized_refused,
    "python_version": platform.python_version(),
    "platform": (
        "win_amd64"
        if platform.system() == "Windows" and platform.machine().lower() in ("amd64", "x86_64")
        else f"{platform.system().lower()}_{platform.machine().lower()}"
    ),
    "consumer_origin": str(Path(consumer.__file__).resolve()),
    "codology_origin": str(Path(codology_file).resolve()),
    "python_prefix": str(Path(sys.prefix).resolve()),
    "working_directory": str(Path.cwd().resolve()),
}
report["domain_version"] = domain.VERSION
if kind == "2.0.0":
    report["field_declared"] = "source_reference" in domain.PurchaseOrder.__annotations__
    with sqlite3.connect(database) as connection:
        field = next(
            item
            for item in connection.execute("PRAGMA table_info(purchase_orders)")
            if item[1] == "source_reference"
        )
    report["field_nullable"] = field[3] == 0
    report["canary"] = domain.read_canary(database)
print(json.dumps(report, sort_keys=True))
"""


class _Lab:
    def __init__(
        self,
        version: str,
        root: Path,
        installed: InstalledCandidate,
        app: Path,
        report: dict[str, object],
    ) -> None:
        self.version = version
        self.root = root
        self.installed = installed
        self.app = app
        self.report = report


def _scratch_root() -> Path:
    scratch_text = os.environ.get("CODOLOGY_EVOLUTION_SCRATCH")
    if not scratch_text:
        pytest.fail("authorized outside-checkout scratch root must be explicit")
    scratch_root = Path(scratch_text).resolve()
    if scratch_root.is_relative_to(_REPO):
        pytest.fail("candidate scratch root must be outside the checkout")
    scratch_root.mkdir(parents=True, exist_ok=True)
    return scratch_root


def _read_input() -> tuple[Path, dict[str, object]]:
    input_text = os.environ.get("CODOLOGY_EVOLUTION_INPUTS")
    trust_text = os.environ.get("CODOLOGY_EVOLUTION_TRUST")
    if not input_text or not trust_text:
        pytest.fail("candidate input root and independent trust manifest must be explicit")
    input_root = Path(input_text).resolve()
    trust_path = Path(trust_text).resolve()
    if trust_path.is_relative_to(input_root / "wheelhouse"):
        pytest.fail("candidate trust manifest must be outside the wheelhouse")
    trust = cast(dict[str, object], json.loads(trust_path.read_text(encoding="utf-8")))
    profile = cast(dict[str, str], trust["profile"])
    actual_platform = (
        "win_amd64"
        if platform.system() == "Windows" and platform.machine().lower() in ("amd64", "x86_64")
        else f"{platform.system().lower()}_{platform.machine().lower()}"
    )
    uv_version = subprocess.run(
        ["uv", "--version"], capture_output=True, text=True, check=True
    ).stdout.split()[1]
    if profile["python"] != platform.python_version():
        pytest.fail("candidate Python version differs from the independently locked toolchain")
    if profile["platform"] != actual_platform or profile["uv"] != uv_version:
        pytest.fail(
            "candidate platform or uv version differs from the independently locked toolchain"
        )
    return input_root, trust


def _pins(record: Mapping[str, object]) -> CandidatePins:
    return CandidatePins(
        ref=ArtifactRef(**cast(dict[str, str], record["ref"])),
        revision=str(record["revision"]),
        provenance=ArtifactProvenance.from_dict(cast(dict[str, object], record["provenance"])),
        wheels=tuple(
            WheelPin(**cast(dict[str, str], item)) for item in cast(list[object], record["wheels"])
        ),
    )


def _extract_verified_domain(
    archive: Path, destination: Path, domain: Mapping[str, object]
) -> None:
    provenance = ArtifactProvenance.from_dict(cast(dict[str, object], domain["provenance"]))
    verify_artifact(archive, provenance, trusted_digest=str(domain["digest"]))
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle.getmembers():
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or ".." in relative.parts:
                raise AssertionError("verified domain artifact contains an unsafe path")
            target = destination.joinpath(*relative.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise AssertionError("domain artifact contains a non-file member")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = bundle.extractfile(member)
            assert source is not None
            target.write_bytes(source.read())


def _candidate_lab(
    input_root: Path,
    trust: Mapping[str, object],
    candidate: Mapping[str, object],
) -> _Lab:
    version = str(candidate["domain_version"])
    root_record = cast(dict[str, object], trust["root"])
    pins = _pins(root_record)
    wheelhouse = input_root / "wheelhouse"
    workspace = _scratch_root() / f"evolution-candidate-{uuid4().hex}"
    app = workspace / "app"
    try:
        app.mkdir(parents=True)
        domain = cast(dict[str, object], candidate["domain"])
        archive = input_root / str(domain["filename"])
        _extract_verified_domain(archive, app / "examples", domain)
        consumer_digest = hashlib.sha256(
            (app / "examples" / "atomic_approval" / "consumer.py").read_bytes()
        ).hexdigest()
        if consumer_digest != str(trust["consumer_sha256"]):
            raise AssertionError(
                "candidate domain bundle does not contain the trusted fixed B1 consumer"
            )
        probe = app / "probe.py"
        probe.write_text(_WORKER, encoding="utf-8")
        admitted = admit_candidate(
            pins,
            wheelhouse=wheelhouse,
            destination=workspace / "admitted",
            lock_path=_REPO / "uv.lock",
            roots=["argon2-cffi"],
            extras=["host"],
        )
        with pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setenv("UV_PYTHON", sys.executable)
            installed = install_candidate(
                admitted,
                environment=workspace / "environment",
                working_directory=app,
            )
        database = workspace / "candidate.sqlite3"
        process_env = os.environ.copy()
        for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV"):
            process_env.pop(key, None)
        process_env["PYTHONNOUSERSITE"] = "1"
        process_env["UV_NO_INDEX"] = "1"
        completed = subprocess.run(
            [str(installed.python), str(probe), str(database), version],
            capture_output=True,
            text=True,
            check=False,
            cwd=app,
            env=process_env,
        )
        if completed.returncode != 0:
            raise AssertionError("installed B1 consumer failed: " + completed.stderr.strip())
        report = cast(dict[str, object], json.loads(completed.stdout))
        return _Lab(version, workspace, installed, app, report)
    except BaseException:
        shutil.rmtree(workspace, ignore_errors=True)
        raise


@pytest.fixture(scope="module")
def candidate_labs() -> Iterator[dict[str, _Lab]]:
    input_root, trust = _read_input()
    candidates = cast(list[dict[str, object]], trust["candidates"])
    labs: dict[str, _Lab] = {}
    try:
        for candidate in candidates:
            lab = _candidate_lab(input_root, trust, candidate)
            labs[lab.version] = lab
        yield labs
    finally:
        for lab in labs.values():
            shutil.rmtree(lab.root, ignore_errors=True)


def test_fixed_b1_consumer_observes_the_same_projection_on_b1_and_b2(
    candidate_labs: dict[str, _Lab],
) -> None:
    b1 = candidate_labs["1.0.0"]
    b2 = candidate_labs["2.0.0"]

    assert b1.report["keys"] == ["PO-1", "PO-2"]
    assert b1.report["statuses"] == ["PENDING_APPROVAL", "PENDING_APPROVAL"]
    assert b2.report["keys"] == b1.report["keys"]
    assert b2.report["statuses"] == b1.report["statuses"]
    assert b1.report["unauthorized_refused"] is True
    assert b2.report["unauthorized_refused"] is True
    assert b1.report["python_version"] == "3.13.17"
    assert b2.report["python_version"] == "3.13.17"
    assert b1.report["platform"] == "win_amd64"
    assert b2.report["platform"] == "win_amd64"
    assert b2.report["field_declared"] is True
    assert b2.report["field_nullable"] is True
    assert b2.report["domain_version"] == "2.0.0"
    assert b2.report["canary"] == "supplier-note-canary"
    assert b1.report["consumer_origin"] is not None
    assert b2.report["consumer_origin"] is not None
    assert Path(str(b1.report["consumer_origin"])).is_relative_to(b1.app)
    assert Path(str(b2.report["consumer_origin"])).is_relative_to(b2.app)
    assert Path(str(b1.report["codology_origin"])).is_relative_to(b1.installed.environment)
    assert Path(str(b2.report["codology_origin"])).is_relative_to(b2.installed.environment)
    assert Path(str(b1.report["python_prefix"])).resolve() == b1.installed.environment.resolve()
    assert Path(str(b2.report["python_prefix"])).resolve() == b2.installed.environment.resolve()
    assert Path(str(b1.report["working_directory"])).resolve() == b1.app.resolve()
    assert Path(str(b2.report["working_directory"])).resolve() == b2.app.resolve()
    assert not b1.app.is_relative_to(_REPO)
    assert not b2.app.is_relative_to(_REPO)
    assert not b1.installed.environment.is_relative_to(_REPO)
    assert not b2.installed.environment.is_relative_to(_REPO)


@pytest.mark.parametrize("damage", ["missing_root", "extra_wheel", "wrong_root_bytes"])
def test_admission_refuses_missing_extra_or_changed_root_wheel(damage: str) -> None:
    input_root, trust = _read_input()
    root_record = cast(dict[str, object], trust["root"])
    pins = _pins(root_record)
    workspace = _scratch_root() / f"evolution-root-refusal-{uuid4().hex}"
    wheelhouse = workspace / "wheelhouse"
    workspace.mkdir()
    try:
        shutil.copytree(input_root / "wheelhouse", wheelhouse)
        root_wheel = wheelhouse / str(root_record["filename"])
        if damage == "missing_root":
            root_wheel.unlink()
        elif damage == "extra_wheel":
            shutil.copy2(root_wheel, wheelhouse / "unlisted-1.0.0-py3-none-any.whl")
        else:
            root_wheel.write_bytes(root_wheel.read_bytes() + b"tampered")

        with pytest.raises(CandidateAdmissionError):
            admit_candidate(
                pins,
                wheelhouse=wheelhouse,
                destination=workspace / "admitted",
                lock_path=_REPO / "uv.lock",
                roots=["argon2-cffi"],
                extras=["host"],
            )

        assert not (workspace / "admitted").exists()
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


@pytest.mark.parametrize("missing", [True, False])
def test_admission_refuses_missing_or_extra_dependency_pins(missing: bool) -> None:
    _, trust = _read_input()
    pins = _pins(cast(dict[str, object], trust["root"]))
    workspace = _scratch_root() / f"evolution-pin-refusal-{uuid4().hex}"
    workspace.mkdir()
    try:
        if missing:
            changed = replace(pins, wheels=pins.wheels[:-1])
        else:
            extra = WheelPin(
                name="unlisted-dependency",
                version="1.0.0",
                kind="dependency",
                filename="unlisted_dependency-1.0.0-py3-none-any.whl",
                digest="sha256:" + "0" * 64,
            )
            changed = replace(pins, wheels=(*pins.wheels, extra))

        with pytest.raises(CandidateAdmissionError):
            admit_candidate(
                changed,
                wheelhouse=workspace / "not-read-until-pins-pass",
                destination=workspace / "admitted",
                lock_path=_REPO / "uv.lock",
                roots=["argon2-cffi"],
                extras=["host"],
            )

        assert not (workspace / "admitted").exists()
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def test_admission_refuses_a_same_name_version_dependency_with_wrong_bytes() -> None:
    input_root, trust = _read_input()
    root_record = cast(dict[str, object], trust["root"])
    pins = _pins(root_record)
    workspace = _scratch_root() / f"evolution-bytes-refusal-{uuid4().hex}"
    wheelhouse = workspace / "wheelhouse"
    workspace.mkdir()
    try:
        shutil.copytree(input_root / "wheelhouse", wheelhouse)
        dependency = next(pin for pin in pins.wheels if pin.kind == "transitive")
        damaged = wheelhouse / dependency.filename
        damaged.write_bytes(damaged.read_bytes() + b"tampered")

        with pytest.raises(CandidateAdmissionError, match="bytes disagree"):
            admit_candidate(
                pins,
                wheelhouse=wheelhouse,
                destination=workspace / "admitted",
                lock_path=_REPO / "uv.lock",
                roots=["argon2-cffi"],
                extras=["host"],
            )

        assert not (workspace / "admitted").exists()
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
