"""Provision the exact-binding lab trust record from the current source tree.

The provisioner builds two independent root wheels, copies the lock-pinned
dependency wheels from a verified wheelhouse, stages both domain app bundles
from the current examples, and derives the expected operation graph, binding
and provider from that staged source in a separate process.  The resulting
``execution-trust.json`` is the separately provisioned expectation side of the
pre-dispatch gate; the test receives its digest out of band.
"""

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

from codology.artifacts.build import (
    ONTOLOGY,
    PROVENANCE_FORMAT,
    WHEEL,
    ArtifactProvenance,
    PinnedComponent,
    archive_files,
    artifact_version,
    build_ontology,
    digest_path,
    load_lock_closure,
)
from codology.artifacts.candidate import PACKAGE, WheelPin
from codology.artifacts.channel import ArtifactRef
from codology.artifacts.revision_resolution import Compatibility, LogicComponent, RevisionRecord

_FIXTURES = {"1.0.0": "b1", "2.0.0": "b2"}
ROOT_REVISION = "evolution-binding-root"
LAB_FILES = ("__init__.py", "lab.py")

_FACTS = r"""
import json
from examples.atomic_approval import wiring
from examples.evolution_binding import lab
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


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_name(name: str) -> str:
    return name.lower().replace("_", "-")


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _source_digest(app: Path, modules: list[str]) -> str:
    manifest = [
        {"path": module, "sha256": _sha256(app / "examples" / module)} for module in sorted(modules)
    ]
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _build_root(source_root: Path, output: Path) -> tuple[Path, ArtifactProvenance]:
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
    closure = load_lock_closure(source_root / "uv.lock", ["argon2-cffi"], extras=["host"])
    provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=WHEEL,
        name="codology",
        version=artifact_version(wheel, WHEEL),
        digest=digest_path(wheel),
        revision=ROOT_REVISION,
        files=archive_files(wheel, WHEEL),
        closure=closure,
    )
    return wheel, provenance


def _copy_dependencies(
    source_root: Path, dependency_root: Path, output: Path
) -> tuple[WheelPin, ...]:
    output.mkdir(parents=True)
    wheelhouse = dependency_root / "wheelhouse"
    by_digest: dict[str, Path] = {}
    for path in sorted(wheelhouse.glob("*.whl")):
        by_digest[_sha256(path)] = path
    pins: list[WheelPin] = []
    for component in load_lock_closure(source_root / "uv.lock", ["argon2-cffi"], extras=["host"]):
        source = by_digest.get(component.digest)
        if source is None:
            raise RuntimeError(f"no verified wheelhouse file matches {component.name}")
        shutil.copy2(source, output / source.name)
        pins.append(
            WheelPin(
                component.name,
                component.version,
                component.kind,
                source.name,
                component.digest,
            )
        )
    return tuple(pins)


def _app_files(version: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    return (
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
        ("evolution_candidate", ("__init__.py", f"{_FIXTURES[version]}.py")),
        ("evolution_binding", LAB_FILES),
    )


def _stage_app(source_root: Path, output: Path, version: str) -> Path:
    app = output / f"app-{version}"
    for package, filenames in _app_files(version):
        target_dir = app / "examples" / package
        target_dir.mkdir(parents=True)
        for filename in filenames:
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
        "evolution_binding": LAB_FILES,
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
    environment = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV"):
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    completed = subprocess.run(
        [sys.executable, "-c", _FACTS],
        capture_output=True,
        text=True,
        check=False,
        cwd=app,
        env=environment,
    )
    if completed.returncode != 0:
        raise RuntimeError("binding fact extraction failed: " + completed.stderr.strip())
    return cast(dict[str, object], json.loads(completed.stdout))


def _logic(provenance: ArtifactProvenance) -> tuple[LogicComponent, ...]:
    components: list[LogicComponent] = []
    roots = 0
    for item in provenance.closure:
        role = "root" if item.kind == PACKAGE and item.name == "codology" else "child"
        roots += role == "root"
        components.append(LogicComponent(item.name, item.version, role, item.digest))
    if roots != 1:
        raise RuntimeError("the domain closure does not contain exactly one root package")
    return tuple(components)


def provision(source_root: Path, dependency_root: Path, output_root: Path) -> Path:
    source_root = source_root.resolve()
    dependency_root = dependency_root.resolve()
    output_root = output_root.resolve()
    if not output_root.is_relative_to(source_root) or output_root.exists():
        raise ValueError("output must be a new directory inside the source workspace")
    output_root.mkdir(parents=True)

    builds: list[tuple[Path, ArtifactProvenance]] = []
    for label in ("a", "b"):
        builds.append(_build_root(source_root, output_root / f"root-{label}"))
    if builds[0][1].digest != builds[1][1].digest or builds[0][1].files != builds[1][1].files:
        raise RuntimeError("independent root builds produced different wheel bytes")
    root_wheel, root_provenance = builds[0]
    root_pin = PinnedComponent("codology", root_provenance.version, PACKAGE, root_provenance.digest)
    dependency_pins = _copy_dependencies(source_root, dependency_root, output_root / "wheelhouse")
    shutil.copy2(root_wheel, output_root / "wheelhouse" / root_wheel.name)
    root_record = {
        "filename": root_wheel.name,
        "ref": {"kind": WHEEL, "name": "codology", "version": root_provenance.version},
        "revision": ROOT_REVISION,
        "provenance": root_provenance.to_dict(),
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
                (_canonical_name("codology"), root_provenance.version),
                *((_canonical_name(pin.name), pin.version) for pin in dependency_pins),
            )
        )
    )
    consumer_sha256 = hashlib.sha256(
        (source_root / "examples" / "atomic_approval" / "consumer.py").read_bytes()
    ).hexdigest()

    records: list[dict[str, object]] = []
    sources: list[dict[str, object]] = []
    for version in ("1.0.0", "2.0.0"):
        app = _stage_app(source_root, output_root, version)
        consumer = hashlib.sha256(
            (app / "examples" / "atomic_approval" / "consumer.py").read_bytes()
        ).hexdigest()
        if consumer != consumer_sha256:
            raise RuntimeError("the staged app does not contain the current consumer")
        lab_module = app / "examples" / "evolution_binding" / "lab.py"
        facts = _facts(app)
        source_digest = _source_digest(app, _modules(app))
        domain_builds: list[tuple[Path, ArtifactProvenance]] = []
        for label in ("a", "b"):
            domain_builds.append(
                _build_domain(
                    app,
                    output_root / f"domain-{version}-{label}",
                    version=version,
                    revision="fixture-source-sha256:" + source_digest,
                    root_pin=root_pin,
                    closure=(
                        root_pin,
                        *load_lock_closure(
                            source_root / "uv.lock", ["argon2-cffi"], extras=["host"]
                        ),
                    ),
                )
            )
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
            f"evolution-binding-{version}",
            ArtifactRef(WHEEL, "codology", root_provenance.version),
            ArtifactRef(ONTOLOGY, provenance.name, provenance.version),
            root_provenance.digest,
            provenance.digest,
            compatibility,
            _logic(provenance),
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
                "lab_module_sha256": _sha256(lab_module),
                "lab_module": "examples/evolution_binding/lab.py",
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
        "format": "codology.execution-binding-inputs/1",
        "provisioned_from": "current-source-tree",
        "root": root_record,
        "records": records,
        "sources": sources,
        "consumer_sha256": consumer_sha256,
        "profile": profile,
    }
    trust_path = output_root / "execution-trust.json"
    _write_json(trust_path, document)
    sidecar = output_root / "execution-trust.sha256"
    sidecar.write_text(_sha256(trust_path) + "  execution-trust.json\n", encoding="utf-8")
    return output_root


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--inputs", type=Path, required=True, help="verified dependency wheelhouse root"
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    print(provision(args.source, args.inputs, args.output))


if __name__ == "__main__":
    main()
