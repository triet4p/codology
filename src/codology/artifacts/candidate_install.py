"""Install an admitted wheel set into a verified isolated Python environment."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from codology.artifacts.build import digest_path
from codology.artifacts.candidate import CandidateAdmission


class CandidateInstallError(RuntimeError):
    """An admitted candidate could not be installed or verified."""


@dataclass(frozen=True, slots=True)
class InstalledCandidate:
    """A verified non-editable installation of one admitted candidate."""

    admission: CandidateAdmission
    environment: Path
    python: Path
    module_origin: Path
    inventory: tuple[tuple[str, str], ...]


_VERIFY_SCRIPT: Final = r'''
import importlib.metadata
import json
import pathlib
import sys

expected = [tuple(item) for item in json.loads(__EXPECTED_INVENTORY__)]
import codology
origin = pathlib.Path(codology.__file__).resolve()
environment = pathlib.Path(sys.prefix).resolve()
site_dirs = [pathlib.Path(p).resolve() for p in sys.path if p and "site-packages" in p]
if not any(
    origin.is_relative_to(site) and site.is_relative_to(environment)
    for site in site_dirs
):
    raise SystemExit(
        "candidate import did not originate from this environment's site-packages"
    )
observed = sorted(
    (distribution.metadata["Name"].lower().replace("_", "-"), distribution.version)
    for distribution in importlib.metadata.distributions()
)
if observed != expected:
    raise SystemExit(
        "installed distribution inventory does not match admitted wheels: "
        + repr((observed, expected))
    )
print(json.dumps({"origin": str(origin), "inventory": observed}, sort_keys=True))
'''


def _python_path(environment: Path) -> Path:
    windows = environment / "Scripts" / "python.exe"
    return windows if windows.is_file() else environment / "bin" / "python"


def _process_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV"):
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["UV_NO_INDEX"] = "1"
    return environment


def install_candidate(
    admission: CandidateAdmission,
    *,
    environment: Path,
    working_directory: Path,
    uv: str = "uv",
) -> InstalledCandidate:
    """Install only admitted local wheels and verify the child interpreter's view.

    ``environment`` must be a new, absent path. ``working_directory`` is the
    consumer's launch directory and must not be inside the admitted wheel set or
    target environment.
    """
    target = environment.resolve()
    cwd = working_directory.resolve()
    admitted = admission.directory.resolve()
    if target.exists():
        raise CandidateInstallError("candidate environment must not already exist")
    if not admission.requirements_path.is_file() or not admission.inventory:
        raise CandidateInstallError("admission has no usable wheel inventory")
    source_tree = Path(__file__).resolve().parents[2]
    if cwd.is_relative_to(source_tree):
        raise CandidateInstallError("consumer working directory is inside the Python source tree")
    if cwd == admitted or admitted in cwd.parents or cwd == target or target in cwd.parents:
        raise CandidateInstallError(
            "consumer working directory overlaps installer inputs or environment"
        )
    if not cwd.is_dir():
        raise CandidateInstallError("consumer working directory does not exist")
    expected_lines = [
        f"{(admitted / 'wheels' / item.filename)} --hash={item.digest}"
        for item in admission.inventory
    ]
    if admission.requirements_path.read_text(encoding="utf-8") != "\n".join(expected_lines) + "\n":
        raise CandidateInstallError("admitted requirements no longer match the wheel inventory")
    wheels_directory = (admitted / "wheels").resolve()
    for item in admission.inventory:
        path = item.path.resolve()
        if not path.is_relative_to(wheels_directory) or path.name != item.filename:
            raise CandidateInstallError("admitted wheel path is outside its immutable wheel directory")
        if digest_path(path) != item.digest:
            raise CandidateInstallError("admitted wheel bytes changed after admission")

    process_env = _process_environment()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        created = subprocess.run(
            [uv, "venv", str(target)],
            capture_output=True,
            text=True,
            check=False,
            cwd=cwd,
            env=process_env,
        )
        if created.returncode != 0:
            raise CandidateInstallError(
                "could not create fresh candidate environment: " + created.stderr.strip()
            )

        python = _python_path(target)
        if not python.is_file():
            raise CandidateInstallError("uv did not create the candidate Python interpreter")
        installed = subprocess.run(
            [
                uv,
                "pip",
                "install",
                "--python",
                str(python),
                "--no-index",
                "--no-build",
                "--require-hashes",
                "-r",
                str(admission.requirements_path.resolve()),
            ],
            capture_output=True,
            text=True,
            check=False,
            cwd=cwd,
            env=process_env,
        )
        if installed.returncode != 0:
            raise CandidateInstallError("admitted wheels did not install: " + installed.stderr.strip())

        expected = sorted(
            (item.name.lower().replace("_", "-"), item.version) for item in admission.inventory
        )
        script = _VERIFY_SCRIPT.replace("__EXPECTED_INVENTORY__", repr(json.dumps(expected)))
        verified = subprocess.run(
            [str(python), "-I", "-c", script],
            capture_output=True,
            text=True,
            check=False,
            cwd=cwd,
            env=process_env,
        )
        if verified.returncode != 0:
            raise CandidateInstallError(
                "installed candidate verification failed: " + verified.stderr.strip()
            )
        try:
            result = json.loads(verified.stdout)
            origin = Path(result["origin"]).resolve()
            inventory = tuple((str(name), str(version)) for name, version in result["inventory"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CandidateInstallError("installed candidate returned invalid verification data") from exc
        if inventory != tuple(expected):
            raise CandidateInstallError("installed distribution inventory differs from admitted wheels")
        return InstalledCandidate(admission, target, python, origin, inventory)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise


__all__: Final = ["CandidateInstallError", "InstalledCandidate", "install_candidate"]
