"""Build/provenance prep evidence for S40-T03 (no publish, no sign).

Extracts the exact committed source tree for the pinned revision with
``git archive``, builds wheel+sdist twice with the existing
``codology.artifacts.build.build_package`` machinery, verifies provenance
and tamper refusal, derives an SBOM draft from the archived ``uv.lock``,
then admits and clean-installs the ``[host]`` candidate (non-editable,
hash-pinned, child origin checked) via the existing candidate seams.
Writes the build manifest and SBOM draft beside this script.
Exit 0 only when every case passes. Nothing is published or signed.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path
from typing import cast

REPO = Path(__file__).resolve().parents[3]
REVISION = "c1564ecc583203d5cc7c4510080f79dfaaf16d85"
EXPECTED_VERSION = "0.1.0"
EXTRAS = ("host",)
ROOTS = ("argon2-cffi",)
SHARED_WHEELHOUSE = REPO / ".tmp" / "dependency-wheelhouse"
SCRATCH = REPO / ".tmp" / "s40-t03-build"
MANIFEST_PATH = Path(__file__).with_name("S40-T03-A1-build-manifest.json")
SBOM_PATH = Path(__file__).with_name("S40-T03-A1-sbom-draft.json")

GAPS = [
    "OD-M6-02-license: license terms for publication undecided (GAP)",
    "OD-M6-02-channel: publication channel and retention undecided (GAP)",
    "OD-M6-02-signing: signing/attestation authority and format undecided (GAP)",
    "OD-M6-02-policy: dependency/provenance admission policy undecided (GAP)",
    "publish: not performed by this prep task",
    "sign: not performed by this prep task",
]

_CHILD_SMOKE = r"""
import importlib.metadata
import json
import pathlib
import sys

import codology
import codology.declarations as declarations

origin = pathlib.Path(codology.__file__).resolve()
observed = sorted(
    (d.metadata["Name"].lower().replace("_", "-"), d.version)
    for d in importlib.metadata.distributions()
)
print(json.dumps({
    "origin": str(origin),
    "version": codology.__version__,
    "declarations": hasattr(declarations, "__all__"),
    "inventory": observed,
}, sort_keys=True))
"""


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def record(cases: list[dict[str, object]], name: str, passed: bool, detail: object) -> None:
    cases.append({"case": name, "status": "PASS" if passed else "FAIL", "detail": detail})
    print(f"{'PASS' if passed else 'FAIL'} {name}: {detail}", flush=True)


def extract_exact_source(destination: Path) -> Path:
    completed = subprocess.run(
        ["git", "archive", REVISION],
        cwd=REPO,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError("git archive failed: " + completed.stderr.decode("utf-8", "replace"))
    destination.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(completed.stdout), mode="r:") as archive:
        archive.extractall(destination, filter="data")
    return destination


def write_sbom(lock_path: Path, closure_names: set[str]) -> dict[str, object]:
    document = cast(dict[str, object], tomllib.loads(lock_path.read_text(encoding="utf-8")))
    packages = cast(list[dict[str, object]], document.get("package", []))
    components: list[dict[str, object]] = []
    for entry in sorted(packages, key=lambda item: (str(item.get("name")), str(item.get("version")))):
        hashes: list[dict[str, str]] = []
        for key in ("sdist",):
            item = entry.get(key)
            if isinstance(item, dict) and isinstance(item.get("hash"), str):
                algo, _, value = item["hash"].partition(":")
                hashes.append({"alg": algo.upper(), "content": value})
        for item in cast(list[dict[str, object]], entry.get("wheels", [])):
            value = item.get("hash")
            if isinstance(value, str):
                algo, _, digest = value.partition(":")
                hashes.append({"alg": algo.upper(), "content": digest})
        source = entry.get("source")
        source_text = ""
        if isinstance(source, dict):
            source_text = str(source.get("registry", ""))
        components.append(
            {
                "type": "library",
                "name": entry.get("name"),
                "version": entry.get("version"),
                "purl": f"pkg:pypi/{entry.get('name')}@{entry.get('version')}",
                "scope": (
                    "host-closure"
                    if str(entry.get("name")).lower().replace("_", "-") in closure_names
                    else "lock-other"
                ),
                "externalReferences": (
                    [{"type": "distribution", "url": source_text}] if source_text else []
                ),
                "hashes": hashes,
            }
        )
    sbom: dict[str, object] = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "metadata": {
            "component": {
                "type": "application",
                "name": "codology",
                "version": EXPECTED_VERSION,
                "purl": f"pkg:pypi/codology@{EXPECTED_VERSION}",
            },
            "properties": [
                {"name": "codology:draft", "value": "true"},
                {"name": "codology:source-revision", "value": REVISION},
                {"name": "codology:lock-sha256", "value": sha256_file(lock_path)},
            ],
        },
        "components": components,
        "notes": (
            "DRAFT generated from uv.lock for S40-T03 prep only. No SBOM/attestation "
            "policy, channel, license, or signing claim is made (OD-M6-02 GAP)."
        ),
    }
    SBOM_PATH.write_text(json.dumps(sbom, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return sbom


def main() -> int:
    sys.path.insert(0, str(REPO / "tests"))
    from candidate_provision_support import build_root_wheel  # noqa: E402

    from codology.artifacts.build import (
        SDIST,
        ArtifactProvenance,
        DigestMismatch,
        ForbiddenFile,
        PROVENANCE_FORMAT,
        archive_files,
        artifact_version,
        digest_path,
        verify_artifact,
    )
    from codology.artifacts.candidate import (
        PACKAGE,
        CandidateAdmissionError,
        CandidatePins,
        WheelPin,
        admit_candidate,
    )
    from codology.artifacts.candidate_install import install_candidate
    from codology.artifacts.channel import ArtifactRef
    from codology.artifacts.wheels import parse_wheel_filename

    cases: list[dict[str, object]] = []
    manifest: dict[str, object] = {
        "task": "S40-T03",
        "attempt": "S40-T03-A1",
        "revision": REVISION,
        "version": EXPECTED_VERSION,
        "extras": list(EXTRAS),
        "gaps": GAPS,
        "published": False,
        "signed": False,
    }
    if SCRATCH.exists():
        shutil.rmtree(SCRATCH)
    SCRATCH.mkdir(parents=True)
    try:
        source = extract_exact_source(SCRATCH / "source")
        build_inputs = {
            "pyproject.toml": sha256_file(source / "pyproject.toml"),
            "uv.lock": sha256_file(source / "uv.lock"),
            "src/codology/__init__.py": sha256_file(source / "src/codology/__init__.py"),
        }
        (source / "src" / "codology" / "__init__.py").read_text(encoding="utf-8")
        record(cases, "extract-exact-source", True, build_inputs)
        manifest["build_inputs"] = build_inputs

        wheel_a_path, wheel_a = build_root_wheel(
            source,
            SCRATCH / "build-a",
            revision=REVISION,
            roots=list(ROOTS),
            extras=list(EXTRAS),
            repo_root=REPO,
        )
        wheel_b_path, wheel_b = build_root_wheel(
            source,
            SCRATCH / "build-b",
            revision=REVISION,
            roots=list(ROOTS),
            extras=list(EXTRAS),
            repo_root=REPO,
        )
        sdist_dir = SCRATCH / "build-sdist"
        sdist_dir.mkdir()
        sdist_run = subprocess.run(
            ["uv", "build", "--sdist", "--offline", "--out-dir", str(sdist_dir), str(source)],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
        )
        if sdist_run.returncode != 0:
            raise RuntimeError(f"uv build --sdist failed: {sdist_run.stderr.strip()}")
        sdist_paths = sorted(sdist_dir.glob("*.tar.gz"))
        if len(sdist_paths) != 1:
            raise RuntimeError("sdist build did not produce exactly one sdist")
        sdist_path = sdist_paths[0]
        sdist_files = archive_files(sdist_path, SDIST)
        sdist_version = artifact_version(sdist_path, SDIST)
        sdist_digest = digest_path(sdist_path)
        sdist_categories = sorted(
            {
                part
                for item in sdist_files
                for part in item.path.replace("\\", "/").split("/")
                if part in ("tests", "conformance", "examples", "experiments")
            }
        )
        sdist_provenance = ArtifactProvenance(
            format=PROVENANCE_FORMAT,
            kind=SDIST,
            name="codology",
            version=sdist_version,
            digest=sdist_digest,
            revision=REVISION,
            files=sdist_files,
            closure=wheel_a.closure,
        )
        sdist_refused = False
        sdist_refusal_detail = ""
        try:
            verify_artifact(sdist_path, sdist_provenance, trusted_digest=sdist_digest)
        except ForbiddenFile as exc:
            sdist_refused = True
            sdist_refusal_detail = str(exc)
        identical = wheel_a.digest == wheel_b.digest and sdist_version == EXPECTED_VERSION
        record(
            cases,
            "build-twice-identical-wheel",
            identical,
            {
                "wheel": wheel_a.digest,
                "wheel_b": wheel_b.digest,
                "wheel_files": len(wheel_a.files),
            },
        )
        record(
            cases,
            "sdist-built-version-inventory",
            sdist_version == EXPECTED_VERSION,
            {
                "sdist": sdist_digest,
                "version": sdist_version,
                "sdist_files": len(sdist_files),
                "dev_tree_categories_present": sdist_categories,
            },
        )
        record(
            cases,
            "sdist-provenance-refused-carries-dev-trees",
            sdist_refused and bool(sdist_categories),
            sdist_refusal_detail,
        )
        manifest["wheel"] = {
            "filename": wheel_a_path.name,
            "digest": wheel_a.digest,
            "files": [
                {"path": item.path, "digest": item.digest, "size": item.size}
                for item in wheel_a.files
            ],
        }
        manifest["sdist"] = {
            "filename": sdist_path.name,
            "digest": sdist_digest,
            "version": sdist_version,
            "files": [
                {"path": item.path, "digest": item.digest, "size": item.size}
                for item in sdist_files
            ],
            "admission": (
                "refused-by-existing-provenance-policy: default hatch sdist carries "
                "dev trees; recorded as inventory only pending OD-M6-02 sdist policy"
            ),
        }
        manifest["closure"] = [
            {"name": item.name, "version": item.version, "kind": item.kind, "digest": item.digest}
            for item in wheel_a.closure
        ]

        verify_artifact(wheel_a_path, wheel_a, trusted_digest=wheel_a.digest)
        verify_artifact(wheel_b_path, wheel_a, trusted_digest=wheel_a.digest)
        record(cases, "provenance-verify", True, wheel_a.digest)

        tampered = SCRATCH / "tampered" / wheel_a_path.name
        tampered.parent.mkdir(parents=True)
        data = bytearray(wheel_a_path.read_bytes())
        data[len(data) // 2] ^= 0xFF
        tampered.write_bytes(bytes(data))
        refused = False
        try:
            verify_artifact(tampered, wheel_a, trusted_digest=wheel_a.digest)
        except DigestMismatch:
            refused = True
        record(cases, "tampered-wheel-refused", refused, digest_path(tampered))

        sbom = write_sbom(
            source / "uv.lock",
            {item.name for item in wheel_a.closure},
        )
        components = cast(list[object], sbom["components"])
        host_count = sum(
            1
            for item in components
            if isinstance(item, dict) and item.get("scope") == "host-closure"
        )
        record(
            cases,
            "sbom-draft-from-lock",
            host_count == len(wheel_a.closure),
            {"components": len(components), "host_closure": host_count, "path": SBOM_PATH.name},
        )
        manifest["sbom"] = {
            "components": len(components),
            "host_closure_components": host_count,
            "path": SBOM_PATH.name,
        }

        wheelhouse = SCRATCH / "wheelhouse"
        wheelhouse.mkdir()
        shutil.copy2(wheel_a_path, wheelhouse / wheel_a_path.name)
        pins: list[WheelPin] = [
            WheelPin("codology", EXPECTED_VERSION, "package",
                     wheel_a_path.name, wheel_a.digest)
        ]
        for component in wheel_a.closure:
            match: Path | None = None
            for candidate in sorted(SHARED_WHEELHOUSE.glob("*.whl")):
                parsed = parse_wheel_filename(candidate.name)
                if (
                    parsed.name == component.name
                    and parsed.version == component.version
                    and digest_path(candidate) == component.digest
                ):
                    match = candidate
                    break
            if match is None:
                raise RuntimeError(f"no lock-matching wheelhouse wheel for {component.name}")
            shutil.copy2(match, wheelhouse / match.name)
            pins.append(
                WheelPin(component.name, component.version, component.kind, match.name, component.digest)
            )
        candidate_pins = CandidatePins(
            ref=ArtifactRef("wheel", "codology", EXPECTED_VERSION),
            revision=REVISION,
            provenance=wheel_a,
            wheels=tuple(pins),
        )
        admission = admit_candidate(
            candidate_pins,
            wheelhouse=wheelhouse,
            destination=SCRATCH / "admission",
            lock_path=source / "uv.lock",
            roots=list(ROOTS),
            extras=list(EXTRAS),
        )
        record(
            cases,
            "admit-host-candidate",
            len(admission.inventory) == 1 + len(wheel_a.closure),
            {
                "inventory": [
                    [item.name, item.version, item.kind] for item in admission.inventory
                ]
            },
        )

        bad_house = SCRATCH / "wheelhouse-bad"
        bad_house.mkdir()
        for path in wheelhouse.iterdir():
            shutil.copy2(path, bad_house / path.name)
        bad_root = bad_house / wheel_a_path.name
        raw = bytearray(bad_root.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        bad_root.write_bytes(bytes(raw))
        bad_destination = SCRATCH / "admission-bad"
        admit_refused = False
        try:
            admit_candidate(
                candidate_pins,
                wheelhouse=bad_house,
                destination=bad_destination,
                lock_path=source / "uv.lock",
                roots=list(ROOTS),
                extras=list(EXTRAS),
            )
        except CandidateAdmissionError:
            admit_refused = True
        record(
            cases,
            "tampered-admission-refused-before-destination",
            admit_refused and not bad_destination.exists(),
            {"destination_created": bad_destination.exists()},
        )

        consumer = SCRATCH / "consumer"
        consumer.mkdir()
        installed = install_candidate(
            admission,
            environment=SCRATCH / "env",
            working_directory=consumer,
        )
        expected_inventory = sorted(
            [(item.name.lower().replace("_", "-"), item.version) for item in admission.inventory]
        )
        record(
            cases,
            "clean-install-host-candidate",
            list(installed.inventory) == expected_inventory,
            {"inventory": list(installed.inventory), "origin": str(installed.module_origin)},
        )

        env = dict(os.environ)
        for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV"):
            env.pop(key, None)
        env["PYTHONNOUSERSITE"] = "1"
        smoke = subprocess.run(
            [str(installed.python), "-I", "-c", _CHILD_SMOKE],
            cwd=consumer,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        smoke_ok = False
        smoke_detail: object = smoke.stderr.strip()
        if smoke.returncode == 0:
            observed = json.loads(smoke.stdout)
            origin = Path(observed["origin"]).resolve()
            site_ok = "site-packages" in origin.parts and origin.is_relative_to(
                (SCRATCH / "env").resolve()
            )
            smoke_ok = bool(
                site_ok
                and observed["version"] == EXPECTED_VERSION
                and observed["declarations"]
                and [tuple(item) for item in observed["inventory"]] == expected_inventory
            )
            smoke_detail = observed
        record(cases, "child-origin-smoke", smoke_ok, smoke_detail)
    except Exception as exc:  # noqa: BLE001 - evidence script records the failure verbatim
        record(cases, "fatal", False, f"{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(SCRATCH, ignore_errors=True)
        manifest["teardown"] = "removed"
        manifest["platform"] = platform.platform()
        manifest["cases"] = cases
        MANIFEST_PATH.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    passed = all(case["status"] == "PASS" for case in cases) and len(cases) >= 8
    print(f"{'PASS' if passed else 'FAIL'} overall: {sum(c['status'] == 'PASS' for c in cases)}/{len(cases)} cases")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
