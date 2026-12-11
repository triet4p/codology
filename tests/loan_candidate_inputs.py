"""Trusted input contract for one installed exact-Loan candidate.

The host config joins an independently pinned ``[host]`` wheel set with a
byte-pinned snapshot of the governed-read application the Loan journey
slice needs: consumer, declarations, host wiring, the Library fixture
mapping, the Book and Loan creation modules, the lending gate and the
small lab modules their imports need. Every record is rehashed from
local files before admission, installation or a consumer launch exists,
so a missing or changed pin is refused at the input boundary rather
than rescued by a default, an index or the checkout.

This is a lab provisioner: it builds the root wheel offline twice, copies only
locked dependency wheels from an already populated local wheelhouse, and stages
the reviewed application outside the checkout's import path. It never puts the
source tree, the full conformance tree or a package index on the consumer's
import path.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from candidate_provision_support import (
    CandidateInputError,
    CandidateInputs,
    CandidateInputSpec,
    load_candidate_inputs,
    provision_candidate,
    run_candidate_main,
)

FORMAT: Literal["codology.loan-candidate-inputs/1"] = "codology.loan-candidate-inputs/1"
CONFIG_NAME = "loan-candidate-host.json"
SNAPSHOT_NAME = "installed_loan_app_snapshot.json"
LOCK_NAME = "uv.lock"
EXPECTED_REVISION = "9134199fff1fac2624bb2b02694d38efa505f396"
EXPECTED_ROOT_DIGEST = "sha256:14ad8624abd3e9abfd5eddf8d09f0ac0f30d46556ad0aa08618cedd734148958"
EXTRAS: tuple[str, ...] = ("host",)
ROOTS: tuple[str, ...] = ("argon2-cffi",)
FIXTURE_INPUT = "examples/governed_read/mapping.py"
ROLE_FILES: Mapping[str, str] = {
    "consumer": "examples/governed_read/consumer.py",
    "declarations": "examples/governed_read/model.py",
    "wiring": "examples/governed_read/wiring.py",
    "fixture": FIXTURE_INPUT,
    "loan_write": "examples/governed_read/loan_creation_write.py",
    "loan_lend": "examples/governed_read/loan_lending.py",
}
APP_FILES: tuple[str, ...] = (
    "conformance/fieldmap.py",
    "conformance/fixtures.py",
    "conformance/links.py",
    "examples/__init__.py",
    "examples/atomic_approval/__init__.py",
    "examples/atomic_approval/wiring.py",
    "examples/governed_read/__init__.py",
    "examples/governed_read/book_creation.py",
    "examples/governed_read/book_creation_admission.py",
    "examples/governed_read/book_creation_write.py",
    "examples/governed_read/book_mapping.py",
    "examples/governed_read/consumer.py",
    "examples/governed_read/loan_creation.py",
    "examples/governed_read/loan_creation_admission.py",
    "examples/governed_read/loan_creation_write.py",
    "examples/governed_read/loan_lending.py",
    "examples/governed_read/loan_link_mapping.py",
    "examples/governed_read/loan_mapping.py",
    "examples/governed_read/mapping.py",
    "examples/governed_read/model.py",
    "examples/governed_read/wiring.py",
    "examples/procurement_finance/__init__.py",
    "examples/procurement_finance/common.py",
    "examples/procurement_finance/finance.py",
    "examples/procurement_finance/model.py",
    "examples/procurement_finance/procurement.py",
    "examples/procurement_finance/runtime.py",
)


class LoanCandidateInputError(CandidateInputError):
    """A trusted input record is missing, inconsistent or disagrees with real bytes."""

    label = "loan"


LoanCandidateInputs = CandidateInputs

_SPEC = CandidateInputSpec(
    error_type=LoanCandidateInputError,
    format=FORMAT,
    config_name=CONFIG_NAME,
    snapshot_name=SNAPSHOT_NAME,
    snapshot_format="codology.loan-app-snapshot/1",
    expected_revision=EXPECTED_REVISION,
    expected_root_digest=EXPECTED_ROOT_DIGEST,
    lock_name=LOCK_NAME,
    extras=EXTRAS,
    roots=ROOTS,
    role_files=tuple(ROLE_FILES.items()),
    app_files=APP_FILES,
    label="loan",
    verify_root_digest_on_load=True,
)


def load(root: Path) -> LoanCandidateInputs:
    """Rehash every trusted record before any admission, install or consumer run."""
    return load_candidate_inputs(_SPEC, root)


def provision(
    root: Path,
    source_root: Path,
    dependency_wheelhouse: Path,
    *,
    revision: str = EXPECTED_REVISION,
) -> Path:
    """Build one pinned candidate and stage the reviewed Loan app from local inputs."""
    return provision_candidate(_SPEC, root, source_root, dependency_wheelhouse, revision=revision)


def main() -> None:
    run_candidate_main(_SPEC, __doc__, Path(__file__).resolve().parents[1])


if __name__ == "__main__":
    main()
