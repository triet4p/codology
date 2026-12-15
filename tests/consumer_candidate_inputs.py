"""Trusted input contract for one installed integrated-consumer candidate.

A host config joins three independently held records: the exact candidate
wheel set, a byte-pinned snapshot of the integrated consumer application
(app, automation job and AI requester builds beside the conditional-approval
graph, schema, fixture and runtime wiring), and the reviewed source revision
that produced both. A fourth record, the consumer profile, pins the consumer
contract version, the exact runtime child build and the definition versions
of the pinned journey, including the newer-default revision set staged in the
same graph file as the pair an upgrade lane consumes. Every record is
rehashed from local files before any admission, installation or consumer
launch exists, so a missing or changed pin is refused at the input boundary
rather than rescued by a default, a package index or the checkout.

The provisioner is a lab tool: it builds the root wheel offline twice, copies
only locked dependency wheels from an already populated local wheelhouse, and
stages the reviewed application files beside the candidate. It never puts the
source tree, the full conformance tree or a package index on the consumer's
import path.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from candidate_provision_support import (
    CandidateInputError,
    CandidateInputs,
    CandidateInputSpec,
    load_candidate_inputs,
    provision_candidate,
)

from codology.artifacts.candidate import CandidateAdmission, admit_candidate

FORMAT: Literal["codology.consumer-candidate-inputs/1"] = "codology.consumer-candidate-inputs/1"
CONFIG_NAME = "consumer-candidate-host.json"
SNAPSHOT_NAME = "installed_consumer_app_snapshot.json"
LOCK_NAME = "uv.lock"
EXPECTED_REVISION = "bfa0534e94880771e82d3d46ffedd82c28a3a700"
EXPECTED_ROOT_DIGEST = "sha256:4ccb31a2720adaf10cb7a40a402e9e08cb409e9c5ae439e1fbb29775b65a9b29"
EXPECTED_PACKAGE_INVENTORY: tuple[tuple[str, str], ...] = (
    ("argon2-cffi", "25.1.0"),
    ("argon2-cffi-bindings", "26.2.0"),
    ("cffi", "2.1.1"),
    ("codology", "0.1.0"),
    ("pycparser", "3.12"),
)
EXTRAS: tuple[str, ...] = ("host",)
ROOTS: tuple[str, ...] = ("argon2-cffi",)
EXPECTED_CONTRACT = "m4-consumer/1.0.0"
EXPECTED_OMP_PIN = "omp/19.4.11"
EXPECTED_DEFINITIONS: dict[str, str] = {
    "finance.budget": "1.0.0",
    "finance.reserve_budget": "1.0.0",
    "procurement.approve_purchase_order": "2.0.0",
    "procurement.finance_projection": "1.0.0",
    "procurement.purchase_order": "1.0.0",
}
EXPECTED_PAIRED: dict[str, str] = {
    "file": "examples/conditional_approval/declarations.py",
    "paired_child_version": "1.1.0",
    "paired_version": "2.1.0",
    "pinned_version": "2.0.0",
    "role": "paired_graph",
}
ROLE_FILES: tuple[tuple[str, str], ...] = (
    ("app", "examples/conditional_approval/inbox_app.py"),
    ("ai", "examples/conditional_approval/ai_consumer.py"),
    ("automation", "examples/conditional_approval/automation_job.py"),
    ("durable_runtime", "examples/conditional_approval/durable_budget.py"),
    ("example_consumer", "examples/conditional_approval/consumer.py"),
    ("fixture", "examples/conditional_approval/database.py"),
    ("function_graph", "examples/conditional_approval/host_acceptance_support.py"),
    ("graph", "examples/conditional_approval/declarations.py"),
    ("observer", "examples/conditional_approval/host_acceptance_observer.py"),
    ("paired_graph", "examples/conditional_approval/declarations.py"),
    ("runtime_wiring", "examples/conditional_approval/wiring.py"),
    ("schema", "examples/conditional_approval/database.py"),
)
APP_FILES: tuple[str, ...] = (
    "examples/__init__.py",
    "examples/conditional_approval/__init__.py",
    "examples/conditional_approval/ai_consumer.py",
    "examples/conditional_approval/automation_job.py",
    "examples/conditional_approval/consumer.py",
    "examples/conditional_approval/database.py",
    "examples/conditional_approval/declarations.py",
    "examples/conditional_approval/durable_budget.py",
    "examples/conditional_approval/host_acceptance_observer.py",
    "examples/conditional_approval/host_acceptance_support.py",
    "examples/conditional_approval/inbox_app.py",
    "examples/conditional_approval/wiring.py",
)


class ConsumerCandidateInputError(CandidateInputError):
    """A trusted integrated-consumer record disagrees with its separate pins."""

    label = "consumer"


@dataclass(frozen=True, slots=True)
class ConsumerCandidateInputs:
    """The validated join of one candidate wheel set, one app snapshot and one profile."""

    inputs: CandidateInputs
    profile: dict[str, object]


_SPEC = CandidateInputSpec(
    error_type=ConsumerCandidateInputError,
    format=FORMAT,
    config_name=CONFIG_NAME,
    snapshot_name=SNAPSHOT_NAME,
    snapshot_format="codology.consumer-app-snapshot/1",
    expected_revision=EXPECTED_REVISION,
    expected_root_digest=EXPECTED_ROOT_DIGEST,
    lock_name=LOCK_NAME,
    extras=EXTRAS,
    roots=ROOTS,
    role_files=ROLE_FILES,
    app_files=APP_FILES,
    label="consumer",
    verify_root_digest_on_load=True,
)


def consumer_profile() -> dict[str, object]:
    """Return the separate trust record for contract, runtime and definition pins."""
    return {
        "contract": EXPECTED_CONTRACT,
        "definitions": dict(EXPECTED_DEFINITIONS),
        "omp_pin": EXPECTED_OMP_PIN,
        "paired": dict(EXPECTED_PAIRED),
    }


def _profile(root: Path) -> dict[str, object]:
    config_path = root / CONFIG_NAME
    if not config_path.is_file():
        raise ConsumerCandidateInputError("missing_input_config")
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ConsumerCandidateInputError("missing_m4_profile")
    document = cast(dict[str, object], raw)
    profile = document.get("m4_profile")
    if not isinstance(profile, dict):
        raise ConsumerCandidateInputError("missing_m4_profile")
    typed = cast(dict[str, object], profile)
    if typed.get("contract") != EXPECTED_CONTRACT:
        raise ConsumerCandidateInputError("wrong_contract_pin")
    if typed.get("omp_pin") != EXPECTED_OMP_PIN:
        raise ConsumerCandidateInputError("wrong_omp_pin")
    if typed.get("definitions") != EXPECTED_DEFINITIONS:
        raise ConsumerCandidateInputError("wrong_definition_pin")
    if typed.get("paired") != EXPECTED_PAIRED:
        raise ConsumerCandidateInputError("wrong_paired_pin")
    return typed


def load(root: Path) -> ConsumerCandidateInputs:
    """Rehash every trusted record before any admission, install or consumer run."""
    inputs = load_candidate_inputs(_SPEC, root.resolve())
    return ConsumerCandidateInputs(inputs=inputs, profile=_profile(inputs.root))


def admit(root: Path, destination: Path) -> CandidateAdmission:
    """Load the trusted records, then admit; a refused load creates nothing."""
    loaded = load(root)
    return admit_candidate(
        loaded.inputs.candidate,
        wheelhouse=loaded.inputs.wheelhouse,
        destination=destination,
        lock_path=loaded.inputs.root / LOCK_NAME,
        roots=list(loaded.inputs.roots),
        extras=list(loaded.inputs.extras),
    )


def probe_omp_version(executable: str = "omp") -> str:
    """Return the runtime child build reported on this host."""
    completed = subprocess.run(
        [executable, "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        raise ConsumerCandidateInputError("omp_runtime_unavailable")
    return completed.stdout.strip().splitlines()[0].strip()


def verify_runtime_pins(observed_omp_version: str, launcher_pin: str) -> None:
    """Refuse any runtime or launcher build other than the separate trust pin."""
    if observed_omp_version != EXPECTED_OMP_PIN:
        raise ConsumerCandidateInputError("wrong_omp_runtime")
    if launcher_pin != EXPECTED_OMP_PIN:
        raise ConsumerCandidateInputError("wrong_launcher_pin")


def provision(
    root: Path,
    source_root: Path,
    dependency_wheelhouse: Path,
    *,
    revision: str = EXPECTED_REVISION,
) -> Path:
    """Build one pinned candidate and stage the reviewed consumer app locally."""
    config_path = provision_candidate(
        _SPEC, root, source_root, dependency_wheelhouse, revision=revision
    )
    document = json.loads(config_path.read_text(encoding="utf-8"))
    cast(dict[str, object], document)["m4_profile"] = consumer_profile()
    config_path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    load(root)
    return config_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dependency-wheelhouse", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    print(
        provision(
            args.output,
            args.source,
            args.dependency_wheelhouse,
            revision=EXPECTED_REVISION,
        )
    )


if __name__ == "__main__":
    main()
