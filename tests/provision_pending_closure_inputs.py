"""Provision the pending-closure lab from verified evolution candidate inputs.

The pending lab adds a declared approval condition to the existing tier-2
Procurement–Finance Action.  This provisioner builds two independent root and
domain artifacts from the current source tree, derives the expected operation,
graph, binding and provider in a separate process, and writes one digest-locked
trust document.  It reuses the already verified candidate-input provenance; it
does not read a package index or derive expected facts from the observations a
gate checks.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast

import provision_exact_binding_inputs as exact

from codology.artifacts.build import (
    ONTOLOGY,
    WHEEL,
    ArtifactProvenance,
    PinnedComponent,
    build_ontology,
    load_lock_closure,
    verify_artifact,
)
from codology.artifacts.candidate import PACKAGE, WheelPin
from codology.artifacts.channel import ArtifactRef
from codology.artifacts.revision_resolution import Compatibility, RevisionRecord

BASELINE = "7876be59d4938ef8cc5bd1f77faf5fe07e1b09ea"
ROOT_REVISION = "evolution-pending-root"
PENDING_LAB = "examples/evolution_pending/lab.py"
PENDING_FILES = ("__init__.py", "lab.py")

_FACTS = r"""
import json
from examples.atomic_approval import wiring
from examples.evolution_pending import lab
from codology.host.execution_binding_records import BindingPin
from codology.host.exact_binding import graph_fingerprint

linked = lab.linked()
digest, sources = graph_fingerprint(linked)
bound = lab.bound()
deployment_provider = lab.deployment_provider()
print(json.dumps({
    "graph": {"digest": digest, "sources": [item.to_document() for item in sources]},
    "operation": {"identity": wiring.APPROVE_KEY.identity, "version": wiring.APPROVE_KEY.version},
    "binding": BindingPin.from_bound(bound).to_document(),
    "provider": {
        "name": deployment_provider.name,
        "kind": deployment_provider.kind,
        "capabilities": sorted(item.value for item in deployment_provider.capabilities),
        "session": wiring.SESSION,
    },
}, sort_keys=True))
"""


def _read_t01(root: Path) -> tuple[dict[str, object], dict[str, object]]:
    trust_path = root / "candidate-trust.json"
    if not trust_path.is_file():
        raise RuntimeError("T01 candidate trust manifest is absent")
    trust = cast(dict[str, object], json.loads(trust_path.read_text(encoding="utf-8")))
    source = cast(
        dict[str, object],
        json.loads((root / "source-manifest.json").read_text(encoding="utf-8")),
    )
    if trust.get("revision") != BASELINE:
        raise RuntimeError("T01 trust manifest does not name the selected baseline")
    return trust, source


def _verify_t01_artifacts(
    root: Path, trust: dict[str, object]
) -> tuple[Path, dict[str, object], list[dict[str, object]]]:
    root_record = cast(dict[str, object], trust["root"])
    provenance = ArtifactProvenance.from_dict(root_record["provenance"])
    wheel = root / "wheelhouse" / str(root_record["filename"])
    verify_artifact(wheel, provenance, trusted_digest=provenance.digest)
    candidates = cast(list[dict[str, object]], trust["candidates"])
    domains: list[dict[str, object]] = []
    for candidate in candidates:
        domain = cast(dict[str, object], candidate["domain"])
        archive = root / str(domain["filename"])
        domain_provenance = ArtifactProvenance.from_dict(domain["provenance"])
        verify_artifact(archive, domain_provenance, trusted_digest=str(domain["digest"]))
        domains.append(domain)
    return wheel, root_record, domains


def _copy_t01_dependencies(
    source_root: Path, t01_root: Path, t01_record: dict[str, object], output: Path
) -> tuple[WheelPin, ...]:
    output.mkdir(parents=True, exist_ok=True)
    pins: list[WheelPin] = []
    for record in cast(list[dict[str, object]], t01_record["wheels"]):
        if record["kind"] == PACKAGE:
            continue
        source = t01_root / "wheelhouse" / str(record["filename"])
        if not source.is_file() or exact._sha256(source) != str(record["digest"]):
            raise RuntimeError("T01 dependency wheel bytes disagree with their pin")
        shutil.copy2(source, output / source.name)
        pins.append(
            WheelPin(
                str(record["name"]),
                str(record["version"]),
                str(record["kind"]),
                str(record["filename"]),
                str(record["digest"]),
            )
        )
    expected = load_lock_closure(source_root / "uv.lock", ["argon2-cffi"], extras=["host"])
    if sorted((exact._canonical_name(item.name), item.version) for item in pins) != sorted(
        (exact._canonical_name(item.name), item.version) for item in expected
    ):
        raise RuntimeError("T01 dependency pins do not match the selected lock closure")
    return tuple(pins)


def _stage_app(source_root: Path, output: Path, version: str) -> Path:
    fixture = {"1.0.0": "b1", "2.0.0": "b2"}[version]
    groups: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("atomic_approval", ("__init__.py", "consumer.py", "database.py", "wiring.py")),
        (
            "procurement_finance",
            (
                "__init__.py",
                "common.py",
                "finance.py",
                "model.py",
                "procurement.py",
                "runtime.py",
            ),
        ),
        ("evolution_candidate", ("__init__.py", f"{fixture}.py")),
        ("evolution_binding", ("__init__.py", "lab.py")),
        ("evolution_pending", PENDING_FILES),
    )
    app = output / f"app-{version}"
    for package, files in groups:
        target_dir = app / "examples" / package
        target_dir.mkdir(parents=True)
        for filename in files:
            shutil.copy2(source_root / "examples" / package / filename, target_dir / filename)
    return app


def _modules(app: Path) -> list[str]:
    fixture = next(path.stem for path in (app / "examples" / "evolution_candidate").glob("b*.py"))
    groups = {
        "atomic_approval": ("__init__.py", "consumer.py", "database.py", "wiring.py"),
        "procurement_finance": (
            "__init__.py",
            "common.py",
            "finance.py",
            "model.py",
            "procurement.py",
            "runtime.py",
        ),
        "evolution_candidate": ("__init__.py", f"{fixture}.py"),
        "evolution_binding": ("__init__.py", "lab.py"),
        "evolution_pending": PENDING_FILES,
    }
    return [
        f"{package}/{filename}" for package, filenames in groups.items() for filename in filenames
    ]


def _build_domain(
    app: Path,
    output: Path,
    *,
    version: str,
    revision: str,
    root_pin: PinnedComponent,
    closure: tuple[PinnedComponent, ...],
) -> tuple[Path, ArtifactProvenance]:
    return build_ontology(
        app / "examples",
        _modules(app),
        output,
        name="procurement-finance",
        version=version,
        revision=revision,
        closure=closure,
        package=root_pin,
    )


def _facts(app: Path) -> dict[str, object]:
    import os

    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
    }
    environment["PYTHONNOUSERSITE"] = "1"
    environment["UV_NO_INDEX"] = "1"
    completed = subprocess.run(
        [sys.executable, "-c", _FACTS],
        capture_output=True,
        text=True,
        check=False,
        cwd=app,
        env=environment,
    )
    if completed.returncode != 0:
        raise RuntimeError("pending closure fact extraction failed: " + completed.stderr.strip())
    return cast(dict[str, object], json.loads(completed.stdout))


def provision(source_root: Path, t01_root: Path, output_root: Path) -> Path:
    source_root = source_root.resolve()
    t01_root = t01_root.resolve()
    output_root = output_root.resolve()
    scratch_text = os.environ.get("CODOLOGY_EVOLUTION_SCRATCH")
    if not scratch_text:
        raise ValueError("the explicit lab scratch root is required")
    scratch_root = Path(scratch_text).resolve()
    if output_root.exists() or not (
        output_root.is_relative_to(source_root) or output_root.is_relative_to(scratch_root)
    ):
        raise ValueError("output must be new and inside the source or explicit lab scratch root")

    trust, source_manifest = _read_t01(t01_root)
    _, t01_record, domains = _verify_t01_artifacts(t01_root, trust)
    builds = [exact._build_root(source_root, output_root / f"root-{label}") for label in ("a", "b")]
    if builds[0][1].digest != builds[1][1].digest or builds[0][1].files != builds[1][1].files:
        raise RuntimeError("independent root builds produced different wheel bytes")
    root_wheel, root_provenance = builds[0]
    root_pin = PinnedComponent("codology", root_provenance.version, PACKAGE, root_provenance.digest)
    dependency_pins = _copy_t01_dependencies(
        source_root, t01_root, t01_record, output_root / "wheelhouse"
    )
    shutil.copy2(root_wheel, output_root / "wheelhouse" / root_wheel.name)
    root_record = {
        "filename": root_wheel.name,
        "provenance": root_provenance.to_dict(),
        "revision": root_provenance.revision,
        "ref": {"kind": WHEEL, "name": "codology", "version": root_provenance.version},
        "wheels": [
            {
                "name": "codology",
                "version": root_provenance.version,
                "kind": PACKAGE,
                "filename": root_wheel.name,
                "digest": root_provenance.digest,
            },
            *(
                {
                    "name": pin.name,
                    "version": pin.version,
                    "kind": pin.kind,
                    "filename": pin.filename,
                    "digest": pin.digest,
                }
                for pin in dependency_pins
            ),
        ],
    }
    inventory = tuple(
        sorted(
            (
                (exact._canonical_name("codology"), root_provenance.version),
                *((exact._canonical_name(pin.name), pin.version) for pin in dependency_pins),
            )
        )
    )
    consumer_sha256 = hashlib.sha256(
        (source_root / "examples" / "atomic_approval" / "consumer.py").read_bytes()
    ).hexdigest()

    records: list[dict[str, object]] = []
    sources: list[dict[str, object]] = []
    candidates = cast(list[dict[str, object]], trust["candidates"])
    for candidate, _domain in zip(candidates, domains, strict=True):
        version = str(candidate["domain_version"])
        app = _stage_app(source_root, output_root, version)
        consumer = hashlib.sha256(
            (app / "examples" / "atomic_approval" / "consumer.py").read_bytes()
        ).hexdigest()
        if consumer != consumer_sha256:
            raise RuntimeError("the staged app does not contain the trusted consumer")
        pending_lab = app / PENDING_LAB
        facts = _facts(app)
        source_digest = next(
            str(item["source_digest"])
            for item in cast(list[dict[str, object]], source_manifest)
            if str(item["candidate_version"]) == version
        )
        domain_builds = [
            _build_domain(
                app,
                output_root / f"domain-{version}-{label}",
                version=version,
                revision="fixture-source-sha256:" + source_digest,
                root_pin=root_pin,
                closure=(
                    root_pin,
                    *load_lock_closure(source_root / "uv.lock", ["argon2-cffi"], extras=["host"]),
                ),
            )
            for label in ("a", "b")
        ]
        if (
            domain_builds[0][1].digest != domain_builds[1][1].digest
            or domain_builds[0][1].files != domain_builds[1][1].files
        ):
            raise RuntimeError(f"independent {version} domain builds produced different bytes")
        artifact, provenance = domain_builds[0]
        shutil.copy2(artifact, output_root / artifact.name)
        shutil.copy2(
            artifact.with_name(artifact.name + ".provenance.json"),
            output_root / (artifact.name + ".provenance.json"),
        )
        compatibility = Compatibility(
            "sqlite/procurement-finance",
            f"schema/procurement-finance/{version}",
            "codec/minor-money-percent",
        )
        record = RevisionRecord(
            f"evolution-pending-{version}",
            ArtifactRef(WHEEL, "codology", root_provenance.version),
            ArtifactRef(ONTOLOGY, provenance.name, provenance.version),
            root_provenance.digest,
            provenance.digest,
            compatibility,
            exact._logic(provenance),
        )
        operations = cast(dict[str, str], facts["operation"])
        graph = cast(dict[str, object], facts["graph"])
        binding = cast(dict[str, object], facts["binding"])
        provider = cast(dict[str, object], facts["provider"])
        record_trust = {
            "format": "codology.execution-binding-trust/1",
            "revision": record.revision,
            "record": {
                "revision": record.revision,
                "wheel": record.wheel.to_dict(),
                "ontology": record.ontology.to_dict(),
                "wheel_digest": record.wheel_digest,
                "ontology_digest": record.ontology_digest,
                "compatibility": {
                    "mapping": compatibility.mapping,
                    "schema": compatibility.schema,
                    "codec": compatibility.codec,
                },
                "logic": [
                    {
                        "name": item.name,
                        "version": item.version,
                        "role": item.role,
                        "digest": item.digest,
                    }
                    for item in record.logic
                ],
            },
            "operation": operations,
            "graph": graph,
            "binding": binding,
            "provider": provider,
            "runtime": {
                "root_wheel_digest": root_provenance.digest,
                "inventory": [list(item) for item in inventory],
            },
        }
        records.append(
            {
                "candidate_version": version,
                "domain_filename": artifact.name,
                "domain_digest": provenance.digest,
                "domain_provenance": provenance.to_dict(),
                "trust": record_trust,
            }
        )
        sources.append(
            {
                "candidate_version": version,
                "app": app.name,
                "lab_module_sha256": exact._sha256(pending_lab),
                "lab_module": PENDING_LAB,
            }
        )

    profile = {
        "python": platform.python_version(),
        "platform": (
            "win_amd64"
            if platform.system() == "Windows" and platform.machine().lower() in ("amd64", "x86_64")
            else f"{platform.system().lower()}_{platform.machine().lower()}"
        ),
        "uv": subprocess.run(
            ["uv", "--version"], capture_output=True, text=True, check=True
        ).stdout.split()[1],
    }
    document = {
        "format": "codology.pending-closure-inputs/1",
        "baseline": BASELINE,
        "root": root_record,
        "records": records,
        "sources": sources,
        "consumer_sha256": consumer_sha256,
        "profile": profile,
    }
    trust_path = output_root / "pending-closure-inputs.json"
    exact._write_json(trust_path, document)
    sidecar = output_root / "pending-closure-inputs.sha256"
    sidecar.write_text(
        exact._sha256(trust_path) + "  pending-closure-inputs.json\n", encoding="utf-8"
    )
    return output_root


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True, help="T01 provisioned input root")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    print(provision(args.source, args.inputs, args.output))


if __name__ == "__main__":
    main()
